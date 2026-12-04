"""End-to-end integration tests for Task 14: CareerCoordinator autonomous workflow."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.integrations.discovery.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
)
from pursue_api.integrations.discovery.adapters.career_page import CareerPageAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.integrations.employer_research.official_website import (
    OfficialWebsiteResearchProvider,
)
from pursue_api.main import create_app
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _BlockedGeminiProvider:
    provider_name = "gemini"

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"Autonomous coordinator workflow must never call Gemini '{name}'")


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


class _MockBoardState:
    """Mutable mock HTTP world for ATS boards, career pages, employer sites, and URLs."""

    def __init__(self) -> None:
        self.career_jobs: list[dict[str, Any]] = [
            {
                "id": "job-sec-1",
                "title": "Senior Python Security Engineer",
                "employer": "Aegis Systems",
                "location": "Remote",
                "work_arrangement": "remote",
                "description": "Build encrypted FastAPI and SQLCipher security services in Python.",
                "qualifications": ["Python", "FastAPI", "SQLCipher"],
                "url": "https://aegisco.example/jobs/sec-1",
            }
        ]
        self.career_fail: bool = False
        self.broken_employer_fail: bool = True
        self.live_url_status: int = 200
        self.requests: list[tuple[str, str]] = []
        self.employer_fetches: dict[str, int] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        host = (request.url.host or "").lower()
        path = request.url.path
        hdr_dump = " ".join(f"{k}:{v}" for k, v in request.headers.items())
        self.requests.append((url, hdr_dump))

        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")

        if host == "aegisco.example":
            if self.career_fail:
                return httpx.Response(503, text="Upstream temporary outage")
            if path in {"/", ""}:
                self.employer_fetches["aegisco.example"] = (
                    self.employer_fetches.get("aegisco.example", 0) + 1
                )
                return httpx.Response(
                    200,
                    text=(
                        "<html><head><title>Aegis Systems - Cloud Security</title>"
                        "<meta name='description' content='Aegis Systems builds local-first security platforms in Python and FastAPI.'/>"
                        "</head><body><h1>Aegis Systems</h1><p>Engineering uses Python and SQLCipher.</p></body></html>"
                    ),
                    headers={"Content-Type": "text/html"},
                )
            if path == "/careers":
                blocks_list = []
                for j in self.career_jobs:
                    ld: dict[str, Any] = {
                        "@context": "https://schema.org/",
                        "@type": "JobPosting",
                        "identifier": {"value": j["id"]},
                        "title": j["title"],
                        "description": j["description"],
                        "hiringOrganization": {"name": j["employer"]},
                        "url": j["url"],
                    }
                    if j.get("work_arrangement") == "remote":
                        ld["jobLocationType"] = "TELECOMMUTE"
                    else:
                        ld["jobLocationType"] = "ONSITE"
                        ld["jobLocation"] = {"@type": "Place", "address": j.get("location", "Onsite - New York, NY")}
                    blocks_list.append(
                        f'<script type="application/ld+json">{json.dumps(ld)}</script>'
                    )
                blocks = "\n".join(blocks_list)
                return httpx.Response(
                    200,
                    text=f"<html><body><h1>Aegis Careers</h1>{blocks}</body></html>",
                    headers={"Content-Type": "text/html"},
                )
            if path.startswith("/jobs/"):
                if self.live_url_status >= 400:
                    return httpx.Response(self.live_url_status, text="Job closed")
                return httpx.Response(200, text="<html><body><h1>Apply Now</h1></body></html>")

        if host == "brokenemp.example":
            self.employer_fetches["brokenemp.example"] = (
                self.employer_fetches.get("brokenemp.example", 0) + 1
            )
            if self.broken_employer_fail:
                raise httpx.ConnectError("Connection refused", request=request)
            return httpx.Response(
                200,
                text="<html><head><title>BrokenEmp</title></head><body>Data tools</body></html>",
            )

        if host == "goodhealth.example":
            self.employer_fetches["goodhealth.example"] = (
                self.employer_fetches.get("goodhealth.example", 0) + 1
            )
            return httpx.Response(
                200,
                text=(
                    "<html><head><title>GoodHealth Tech</title>"
                    "<meta name='description' content='Healthcare platform using Python.'/>"
                    "</head><body><h1>GoodHealth Tech</h1></body></html>"
                ),
            )

        if host == "boardhub.example" and path == "/multi-careers":
            return httpx.Response(
                200,
                text="""
                <html><body>
                <script type="application/ld+json">
                {
                  "@context": "https://schema.org/",
                  "@type": "JobPosting",
                  "identifier": {"value": "multi-1"},
                  "title": "Python Backend Developer",
                  "description": "Python FastAPI service development.",
                  "hiringOrganization": {"name": "BrokenEmp", "sameAs": "https://brokenemp.example"},
                  "jobLocationType": "TELECOMMUTE",
                  "url": "https://brokenemp.example/jobs/1"
                }
                </script>
                <script type="application/ld+json">
                {
                  "@context": "https://schema.org/",
                  "@type": "JobPosting",
                  "identifier": {"value": "multi-2"},
                  "title": "Python Platform Engineer",
                  "description": "Onsite only role in Boston, MA building Python cloud security and reliability.",
                  "hiringOrganization": {"name": "GoodHealth Tech", "sameAs": "https://goodhealth.example"},
                  "jobLocationType": "ONSITE",
                  "jobLocation": {"@type": "Place", "address": "Onsite - Boston, MA"},
                  "url": "https://goodhealth.example/jobs/2"
                }
                </script>
                </body></html>
                """,
                headers={"Content-Type": "text/html"},
            )

        if host == "boards-api.greenhouse.io" and "/schedco/" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 901,
                            "title": "Python Distributed Systems Engineer",
                            "location": {"name": "Remote"},
                            "absolute_url": "https://boards.greenhouse.io/schedco/jobs/901",
                            "content": "<p>Python and Rust distributed systems.</p>",
                            "updated_at": "2026-12-01T10:00:00Z",
                        }
                    ]
                },
            )

        return httpx.Response(404, text="Not found")


def _build_coordinator_app(tmp_path: Path, state: _MockBoardState):
    storage = SQLiteStorageBoundary(
        str(tmp_path / "coordinator.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(state.handler),
        dns_resolver=_pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_repo = SQLCipherDiscoveryRepository(storage)
    disc_svc = DiscoveryService(
        repository=disc_repo,
        adapters={
            "greenhouse": GreenhouseAdapter(http_client),
            "lever": LeverAdapter(http_client),
            "ashby": AshbyAdapter(http_client),
            "career_page": CareerPageAdapter(http_client),
        },
        dns_resolver=_pub_dns,
    )
    emp_repo = SQLCipherEmployerRepository(storage)
    emp_svc = EmployerIntelligenceService(
        repository=emp_repo,
        discovery_service=disc_svc,
        providers=[OfficialWebsiteResearchProvider(http_client)],
        http_client=http_client,
    )
    app = create_app(
        settings=Settings(_env_file=None, env="test"),
        database=storage,
        ai_provider=_BlockedGeminiProvider(),  # type: ignore[arg-type]
        discovery_service=disc_svc,
        employer_service=emp_svc,
    )
    return app, storage, disc_svc, emp_svc


def _auth_headers(app, owner_id: str = "local-default") -> dict[str, str]:
    token = app.state.api_token_store.get_token().get_secret_value()
    return {"Authorization": f"Bearer {token}", "X-Owner-ID": owner_id}


def test_end_to_end_discovery_lifecycle_updates_action_queue_and_is_idempotent(
    tmp_path: Path,
) -> None:
    state = _MockBoardState()
    app, _, _, _ = _build_coordinator_app(tmp_path, state)

    with TestClient(app) as client:
        hdrs = _auth_headers(app)

        # Sensitive PII that must never leave local boundary during discovery or employer research
        pii_markers = ["Alice SecretCandidate", "alice.secret@private.local", "SECRET-PHONE-9999"]
        prof = client.post(
            "/api/v1/profiles",
            headers=hdrs,
            json={
                "profile": {
                    "has_resume": True,
                    "identity": {
                        "headline": "Alice SecretCandidate - Staff Python Engineer",
                        "summary": "Contact alice.secret@private.local SECRET-PHONE-9999",
                        "years_of_experience": 6.0,
                        "seniority_level": "senior",
                        "has_formal_work_experience": True,
                    },
                    "skills": [
                        {"name": "Python", "proficiency": "expert", "years_used": 6.0},
                        {"name": "FastAPI", "proficiency": "advanced", "years_used": 4.0},
                        {"name": "SQLCipher", "proficiency": "advanced", "years_used": 2.0},
                    ],
                    "target_roles": [{"title": "Senior Python Security Engineer", "priority": "primary"}],
                    "preferences": {
                        "remote_preference": "remote_only",
                    },
                    "compensation": {
                        "currency": "USD",
                        "min_amount": 120000,
                        "max_amount": 160000,
                    },
                }
            },
        )
        assert prof.status_code == 201
        pid = prof.json()["profile_id"]

        # 1. Register career page and crawl -> NO manual intermediate API calls!
        src = client.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "career_page",
                "employer_name": "Aegis Systems",
                "career_page_url": "https://aegisco.example/careers",
            },
        ).json()
        crawl_1 = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_1.status_code == 200
        assert crawl_1.json()["jobs_new"] == 1

        # Verify Action Queue, Employer Intelligence, Vacancy Verification, and Relevance ALL exist automatically!
        decisions = client.get(f"/api/v1/profiles/{pid}/decisions", headers=hdrs)
        assert decisions.status_code == 200
        dec_items = decisions.json()["decisions"]
        assert len(dec_items) == 1
        job_id = dec_items[0]["job_id"]
        assert dec_items[0]["pursuit_classification"] in {"high_priority", "worth_exploring"}
        assert dec_items[0]["employer"] is not None
        assert dec_items[0]["employer"]["canonical_name"] == "Aegis Systems"

        cred = client.get(f"/api/v1/jobs/{job_id}/credibility", headers=hdrs).json()
        assert cred["latest_verification"]["status"] == "verified"
        assert cred["employer"]["industry"] is not None or cred["employer"]["summary"] is not None

        # Zero candidate PII leaked into outbound discovery/employer HTTP traffic
        for req_url, req_hdrs in state.requests:
            combined = f"{req_url} {req_hdrs}"
            for marker in pii_markers:
                assert marker not in combined

        # 2. Repeated identical crawl -> idempotent (no redundant employer research or duplicate history)
        emp_fetches_before = state.employer_fetches.get("aegisco.example", 0)
        hist_before = client.get(f"/api/v1/profiles/{pid}/decisions/{job_id}/history", headers=hdrs).json()["history"]

        crawl_repeat = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_repeat.status_code == 200
        assert crawl_repeat.json()["jobs_new"] == 0
        assert crawl_repeat.json()["jobs_updated"] == 0
        assert state.employer_fetches.get("aegisco.example", 0) == emp_fetches_before

        hist_after_repeat = client.get(f"/api/v1/profiles/{pid}/decisions/{job_id}/history", headers=hdrs).json()["history"]
        assert len(hist_after_repeat) == len(hist_before)

        coord_status = client.get("/api/v1/coordinator/status", headers=hdrs).json()
        assert coord_status["recent_discovery_runs"][0]["status"] == "skipped_no_changes"

        # 3. Subsequent crawl updates job-sec-1 AND adds a new job -> automatic evaluation & history append
        state.career_jobs[0]["title"] = "Principal Python Security Architect"
        state.career_jobs[0]["description"] = "Lead encrypted FastAPI, SQLCipher, and Kubernetes architecture."
        state.career_jobs.append(
            {
                "id": "job-go-2",
                "title": "Junior Frontend Intern",
                "employer": "Aegis Systems",
                "location": "Onsite - New York, NY",
                "work_arrangement": "onsite",
                "description": "Onsite only in New York HTML and CSS styling internship.",
                "qualifications": ["CSS"],
                "url": "https://aegisco.example/jobs/go-2",
            }
        )
        crawl_update = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_update.status_code == 200
        assert crawl_update.json()["jobs_new"] == 1
        assert crawl_update.json()["jobs_updated"] == 1

        # Employer was NOT redundantly re-researched since it's still fresh!
        assert state.employer_fetches.get("aegisco.example", 0) == emp_fetches_before

        hist_after_update = client.get(f"/api/v1/profiles/{pid}/decisions/{job_id}/history", headers=hdrs).json()["history"]
        assert len(hist_after_update) > len(hist_before)

        # Remote-only candidate excludes onsite internship from actionable queue cleanly!
        active_queue = client.get(f"/api/v1/profiles/{pid}/decisions", headers=hdrs).json()["decisions"]
        assert all(item["job"]["external_listing_id"] != "job-go-2" for item in active_queue)
        all_decisions = client.get(
            f"/api/v1/profiles/{pid}/decisions?include_do_not_pursue=true",
            headers=hdrs,
        ).json()["decisions"]
        assert len(all_decisions) == 2

        # 4. Failed crawl preserves previously valid Action Queue and does not corrupt intelligence
        state.career_fail = True
        crawl_fail = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_fail.status_code == 200
        assert crawl_fail.json()["status"] == "failed"
        preserved_queue = client.get(f"/api/v1/profiles/{pid}/decisions", headers=hdrs).json()["decisions"]
        assert len(preserved_queue) == 1
        assert preserved_queue[0]["job_id"] == job_id

        # 5. Listing disappears on clean recovery crawl -> EXPIRED & excluded from default Action Queue
        state.career_fail = False
        state.career_jobs = []
        crawl_expire = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_expire.status_code == 200
        assert crawl_expire.json()["jobs_expired"] == 2

        actionable_after_expire = client.get(
            f"/api/v1/profiles/{pid}/decisions", headers=hdrs
        ).json()["decisions"]
        assert actionable_after_expire == []

        detail_expired = client.get(
            f"/api/v1/profiles/{pid}/decisions/{job_id}", headers=hdrs
        ).json()
        assert detail_expired["decision"]["pursuit_classification"] == "do_not_pursue"
        assert detail_expired["decision"]["recommended_action"] == "skip"
        assert detail_expired["decision"]["verification"]["status"] == "expired"

        # 6. Listing reposted later -> restored to actionable queue automatically
        state.career_jobs = [
            {
                "id": "job-sec-1",
                "title": "Principal Python Security Architect",
                "employer": "Aegis Systems",
                "location": "Remote",
                "work_arrangement": "remote",
                "description": "Lead encrypted FastAPI, SQLCipher, and Kubernetes architecture.",
                "qualifications": ["Python", "FastAPI", "SQLCipher"],
                "url": "https://aegisco.example/jobs/sec-1",
            }
        ]
        crawl_repost = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdrs,
        )
        assert crawl_repost.status_code == 200
        assert crawl_repost.json()["jobs_reposted"] == 1
        restored_queue = client.get(
            f"/api/v1/profiles/{pid}/decisions", headers=hdrs
        ).json()["decisions"]
        assert len(restored_queue) == 1
        assert restored_queue[0]["job"]["status"] == "reposted"


def test_profile_strategy_updates_multi_profile_owner_isolation_and_employer_failure_isolation(
    tmp_path: Path,
) -> None:
    state = _MockBoardState()
    app, _, _, _ = _build_coordinator_app(tmp_path, state)

    with TestClient(app) as client:
        hdr_owner1 = _auth_headers(app, owner_id="local-default")
        hdr_owner2 = _auth_headers(app, owner_id="isolated-owner")

        # Owner 1 Profile A: Backend Python, remote-only hard constraint
        p_a = client.post(
            "/api/v1/profiles",
            headers=hdr_owner1,
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "proficiency": "expert", "years_used": 5.0}],
                    "target_roles": [{"title": "Python Platform Engineer", "priority": "primary"}],
                    "preferences": {"remote_preference": "remote_only"},
                }
            },
        ).json()["profile_id"]

        # Owner 1 Profile B: Frontend JavaScript (mismatch initially -> low priority / skip)
        p_b = client.post(
            "/api/v1/profiles",
            headers=hdr_owner1,
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Figma", "proficiency": "expert", "years_used": 5.0}],
                    "target_roles": [{"title": "Visual Designer", "priority": "primary"}],
                }
            },
        ).json()["profile_id"]

        # Owner 2 isolated profile
        p_other = client.post(
            "/api/v1/profiles",
            headers=hdr_owner2,
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "proficiency": "expert", "years_used": 5.0}],
                    "target_roles": [{"title": "Python Platform Engineer", "priority": "primary"}],
                }
            },
        ).json()["profile_id"]

        # Crawl multi-employer board where BrokenEmp throws ConnectError while GoodHealth succeeds
        src = client.post(
            "/api/v1/discovery/sources",
            headers=hdr_owner1,
            json={
                "adapter_type": "career_page",
                "employer_name": "BoardHub Aggregator",
                "career_page_url": "https://boardhub.example/multi-careers",
            },
        ).json()
        crawl = client.post(
            f"/api/v1/discovery/sources/{src['source_id']}/crawl",
            headers=hdr_owner1,
        )
        assert crawl.status_code == 200
        assert crawl.json()["jobs_new"] == 2

        # GoodHealth succeeded AND BrokenEmp error remained isolated: both jobs entered decisions cleanly!
        q_a = client.get(
            f"/api/v1/profiles/{p_a}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        q_b = client.get(
            f"/api/v1/profiles/{p_b}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        q_other = client.get(
            f"/api/v1/profiles/{p_other}/decisions?include_do_not_pursue=true",
            headers=hdr_owner2,
        ).json()["decisions"]

        assert len(q_a) == 2
        assert len(q_b) == 2
        assert q_other == []  # strict owner_id isolation!

        top_a_before = max(item["priority_score"] for item in q_a)
        top_b_before = max(item["priority_score"] for item in q_b)
        assert top_a_before > top_b_before

        # Profile B adds Python skill -> coordinator updates Profile B decisions automatically
        patch_b = client.patch(
            f"/api/v1/profiles/{p_b}",
            headers=hdr_owner1,
            json={
                "profile": {
                    "skills": [
                        {"name": "Figma", "proficiency": "expert", "years_used": 5.0},
                        {"name": "Python", "proficiency": "advanced", "years_used": 4.0},
                        {"name": "FastAPI", "proficiency": "advanced", "years_used": 3.0},
                    ],
                    "target_roles": [{"title": "Python Backend Developer", "priority": "primary"}],
                },
                "change_reason": "Updated backend skills",
            },
        )
        assert patch_b.status_code == 200
        q_b_after = client.get(
            f"/api/v1/profiles/{p_b}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        assert max(item["priority_score"] for item in q_b_after) > top_b_before

        # Strategy update activates hard location/work constraints -> Action Queue enforces immediately
        strat_put = client.put(
            f"/api/v1/profiles/{p_a}/strategy",
            headers=hdr_owner1,
            json={
                "strategy": {
                    "search_breadth": "focused",
                    "experience_flexibility": "exact",
                    "compensation_flexibility": "flexible_range",
                    "location_strategy": "remote_only",
                    "allowed_locations": [],
                    "career_direction": "target_roles_priority",
                    "hard_constraints": {
                        "enforce_work_arrangement": True,
                        "enforce_location": True,
                        "enforce_compensation_floor": False,
                        "enforce_employment_type": True,
                        "enforce_mandatory_licenses_or_clearances": True,
                    },
                    "temporary_mode": "none",
                },
                "change_summary": "Enforce strict remote-only arrangement",
            },
        )
        assert strat_put.status_code == 200
        q_a_after_strat = client.get(
            f"/api/v1/profiles/{p_a}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        by_emp = {d["employer"]["canonical_name"]: d for d in q_a_after_strat if d["employer"]}
        assert by_emp["GoodHealth Tech"]["pursuit_classification"] == "do_not_pursue"
        assert by_emp["GoodHealth Tech"]["recommended_action"] == "skip"

        # Temporary mode -> then revert-temporary also updates Action Queue automatically
        temp_put = client.put(
            f"/api/v1/profiles/{p_a}/strategy",
            headers=hdr_owner1,
            json={
                "strategy": {
                    "search_breadth": "expanded",
                    "experience_flexibility": "adjacent_lower",
                    "compensation_flexibility": "wider_exploration",
                    "location_strategy": "open_to_onsite",
                    "allowed_locations": ["Boston, MA"],
                    "career_direction": "include_adjacent_technical",
                    "hard_constraints": {"enforce_work_arrangement": False},
                    "temporary_mode": "temporary_broaden",
                    "temporary_mode_reason": "Explore broader market temporarily",
                },
                "change_summary": "Enable temporary broaden",
            },
        )
        assert temp_put.status_code == 200
        q_a_temp = client.get(
            f"/api/v1/profiles/{p_a}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        by_emp_temp = {d["employer"]["canonical_name"]: d for d in q_a_temp if d["employer"]}
        assert by_emp_temp["GoodHealth Tech"]["pursuit_classification"] != "do_not_pursue"

        rev_res = client.post(
            f"/api/v1/profiles/{p_a}/strategy/revert-temporary",
            headers=hdr_owner1,
        )
        assert rev_res.status_code == 200
        q_a_reverted = client.get(
            f"/api/v1/profiles/{p_a}/decisions?include_do_not_pursue=true",
            headers=hdr_owner1,
        ).json()["decisions"]
        by_emp_rev = {d["employer"]["canonical_name"]: d for d in q_a_reverted if d["employer"]}
        assert by_emp_rev["GoodHealth Tech"]["pursuit_classification"] == "do_not_pursue"

        # Evidence add & review + AI suggestion apply also trigger Action Queue refresh cleanly
        ev_add = client.post(
            f"/api/v1/profiles/{p_b}/evidence",
            headers=hdr_owner1,
            json={
                "attribute_path": "skills",
                "claim": "Built Rust and FastAPI microservices",
                "value": {"name": "Rust", "proficiency": "advanced"},
                "source_type": "user_provided",
                "verification_status": "unverified",
            },
        )
        assert ev_add.status_code == 201
        eid = ev_add.json()["evidence_id"]
        ev_rev = client.post(
            f"/api/v1/profiles/{p_b}/evidence/{eid}/review",
            headers=hdr_owner1,
            json={"verification_status": "confirmed", "resolution_note": "Confirmed project"},
        )
        assert ev_rev.status_code == 200

        ai_apply = client.post(
            "/api/v1/ai/resumes/suggestions/apply",
            headers=hdr_owner1,
            json={
                "profile_id": p_b,
                "accepted": [
                    {
                        "section": "skills",
                        "attribute_path": "skills",
                        "claim": "Added Kubernetes familiarity",
                        "value": {"name": "Kubernetes", "proficiency": "intermediate", "years_used": 1.0},
                        "claim_kind": "explicit_statement",
                        "source_reference": "resume.pdf",
                        "supporting_excerpt": "Deployed services with Kubernetes.",
                        "confidence": 0.72,
                    }
                ],
            },
        )
        assert ai_apply.status_code == 200
        status_res = client.get("/api/v1/coordinator/status", headers=hdr_owner1)
        assert status_res.status_code == 200
        reasons = [r["reason"] for r in status_res.json()["recent_profile_runs"]]
        assert "evidence_reviewed" in reasons
        assert "ai_suggestions_applied" in reasons
        assert "temporary_strategy_reverted" in reasons


@pytest.mark.anyio
async def test_scheduler_and_manual_crawls_share_identical_pipeline_and_explicit_refresh(
    tmp_path: Path,
) -> None:
    state = _MockBoardState()
    app, storage, _, _ = _build_coordinator_app(tmp_path, state)

    # First exercise manual crawl + explicit coordinator refresh endpoints via TestClient
    with TestClient(app) as client:
        hdrs = _auth_headers(app)
        pid = client.post(
            "/api/v1/profiles",
            headers=hdrs,
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "proficiency": "expert", "years_used": 5.0}],
                    "target_roles": [{"title": "Python Distributed Systems Engineer", "priority": "primary"}],
                }
            },
        ).json()["profile_id"]

        # Unauthenticated coordinator call must be rejected (Task 13 security boundary preserved)
        assert client.get("/api/v1/coordinator/status").status_code == 401

        src = client.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "SchedCo",
                "board_identifier": "schedco",
                "poll_interval_seconds": 60,
            },
        ).json()

        # Run scheduled crawl once via DiscoveryScheduler (same DiscoveryService -> CareerCoordinator path!)
        scheduler: DiscoveryScheduler = app.state.discovery_scheduler
        runs = await scheduler.run_due_sources_once()
        assert len(runs) == 1
        assert runs[0].trigger_type == "scheduled"
        assert runs[0].status == "succeeded"

        # Action Queue automatically populated from scheduled crawl without manual calls!
        dec_list = client.get(f"/api/v1/profiles/{pid}/decisions", headers=hdrs).json()["decisions"]
        assert len(dec_list) == 1
        job_id = dec_list[0]["job_id"]

        # Verify coordinator idempotency on duplicate replay of the same CrawlRunRecord
        dup_summary = await app.state.career_coordinator.on_discovery_completed(
            owner_id="local-default",
            crawl_run=runs[0],
        )
        assert dup_summary.status == "skipped_duplicate"

        # Explicit coordinator Action Queue & single-opportunity refresh endpoints work cleanly
        q_refresh = client.post(
            f"/api/v1/coordinator/profiles/{pid}/action-queue/refresh",
            headers=hdrs,
            json={"force_refresh": False, "verify_vacancies": True, "check_vacancy_urls": False},
        )
        assert q_refresh.status_code == 200
        assert q_refresh.json()["status"] == "completed"

        opp_refresh = client.post(
            f"/api/v1/coordinator/profiles/{pid}/opportunities/{job_id}/refresh",
            headers=hdrs,
            json={"research_employer": False, "verify_vacancy": True, "check_vacancy_url": False},
        )
        assert opp_refresh.status_code == 200
        assert opp_refresh.json()["job_id"] == job_id
        assert opp_refresh.json()["vacancy_verified"] is True

    storage.close()
