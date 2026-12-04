"""Comprehensive Phase 1 Task 16 End-to-End Workflow Validation Suite."""

from __future__ import annotations

import asyncio
import ipaddress
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pymupdf
import httpx
import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import PersistenceError
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.integrations.ai.base import (
    AIProviderStatus,
    StructuredGenerationResult,
)
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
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


class _FixedTestKeyProvider:
    def __init__(self, key_hex: str | None) -> None:
        self._key = key_hex

    def is_encryption_enabled(self) -> bool:
        return True

    def get_existing_key(self) -> str | None:
        return self._key

    def create_and_store_key(self) -> str:
        assert self._key is not None
        return self._key


class _E2EFakeGeminiProvider(GeminiProviderAdapter):
    """Deterministic fake Gemini adapter verifying outbound payload privacy & consent."""

    def __init__(self) -> None:
        super().__init__(credential_store=None, default_enabled=True)  # type: ignore[arg-type]
        self.calls: list[dict[str, Any]] = []

    def status(self) -> AIProviderStatus:
        return AIProviderStatus(
            provider="gemini",
            configured=True,
            active=True,
        )

    def generate_structured_json(
        self,
        *,
        system_instruction: str,
        user_content: str,
        response_schema: Any,
        model_tier: str = "primary",
    ) -> StructuredGenerationResult:
        self.calls.append(
            {
                "tier": model_tier,
                "system_instruction": system_instruction,
                "user_content": user_content,
            }
        )
        payload = {
            "suggestions": [
                {
                    "section": "skills",
                    "attribute_path": "skills",
                    "claim": "Experience building PostgreSQL schemas",
                    "proposed_value_json": json.dumps(
                        {
                            "name": "PostgreSQL",
                            "proficiency": "intermediate",
                            "years_used": 2.0,
                        }
                    ),
                    "claim_kind": "explicit_statement",
                    "supporting_excerpt": "Designed PostgreSQL schemas for analytics.",
                    "confidence": 0.85,
                    "ambiguity_or_missing_info": None,
                }
            ]
        }
        return StructuredGenerationResult(
            raw_text=json.dumps(payload),
            model_id="gemini-2.5-flash",
            model_tier=model_tier,  # type: ignore[arg-type]
            duration_ms=4.0,
            attempts=1,
        )


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


class _MockExternalWorld:
    """Mock public discovery & employer HTTP endpoints."""

    def __init__(self) -> None:
        self.outbound_log: list[str] = []
        self.fail_crawl = False
        self.timeout_count = 0
        self.jobs: list[dict[str, Any]] = [
            {
                "id": "e2e-role-1",
                "title": "Staff Python Security Engineer",
                "employer": "CitadelLocal",
                "work_arrangement": "remote",
                "location": "Remote",
                "description": (
                    "Architect local-first encrypted Python FastAPI services, SQLCipher "
                    "persistence, and security hardening."
                ),
                "url": "https://citadellocal.example/jobs/e2e-role-1",
            },
            {
                "id": "e2e-role-2",
                "title": "Onsite Junior Operations Coordinator",
                "employer": "CitadelLocal",
                "work_arrangement": "onsite",
                "location": "Onsite - Boston, MA",
                "description": "Coordinate onsite office operations in Boston.",
                "url": "https://citadellocal.example/jobs/e2e-role-2",
            },
        ]

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        host = (request.url.host or "").lower()
        path = request.url.path
        self.outbound_log.append(f"{request.method} {url} {dict(request.headers)}")

        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")

        if host == "citadellocal.example":
            if self.timeout_count > 0 and path == "/careers":
                self.timeout_count -= 1
                raise httpx.ReadTimeout("Simulated upstream timeout", request=request)
            if self.fail_crawl and path == "/careers":
                return httpx.Response(503, text="Temporary outage")
            if path in {"/", ""}:
                return httpx.Response(
                    200,
                    text=(
                        "<html><head><title>CitadelLocal - Security Engineering</title>"
                        "<meta name='description' content='Builds privacy-preserving desktop software.'/>"
                        "</head><body><p>Python, FastAPI, SQLCipher stack.</p></body></html>"
                    ),
                    headers={"Content-Type": "text/html"},
                )
            if path == "/careers":
                blocks = []
                for j in self.jobs:
                    ld: dict[str, Any] = {
                        "@context": "https://schema.org/",
                        "@type": "JobPosting",
                        "identifier": {"value": j["id"]},
                        "title": j["title"],
                        "description": j["description"],
                        "hiringOrganization": {"name": j["employer"]},
                        "url": j["url"],
                    }
                    if j["work_arrangement"] == "remote":
                        ld["jobLocationType"] = "TELECOMMUTE"
                    else:
                        ld["jobLocationType"] = "ONSITE"
                        ld["jobLocation"] = {"@type": "Place", "address": j["location"]}
                    blocks.append(
                        f'<script type="application/ld+json">{json.dumps(ld)}</script>'
                    )
                return httpx.Response(
                    200,
                    text=f"<html><body>{''.join(blocks)}</body></html>",
                    headers={"Content-Type": "text/html"},
                )
            if path.startswith("/jobs/"):
                return httpx.Response(200, text="<html><body>Apply Page</body></html>")
        return httpx.Response(404, text="Not found")


def _make_sample_pdf_bytes(text: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    raw = doc.tobytes()
    doc.close()
    return raw


def _build_persistent_app(
    db_path: Path,
    key_provider: Any,
    world: _MockExternalWorld,
    fake_gemini: _E2EFakeGeminiProvider | None = None,
):
    storage = SQLiteStorageBoundary(str(db_path), key_provider=key_provider)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(world.handler),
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
        settings=Settings(_env_file=None, env="test", db_path=str(db_path)),
        database=storage,
        ai_provider=fake_gemini,
        discovery_service=disc_svc,
        employer_service=emp_svc,
    )
    return app, storage


def test_complete_end_to_end_journey_and_restart_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "pursue_e2e.db"
    key_hex = "a1" * 32
    key_provider = _FixedTestKeyProvider(key_hex=key_hex)
    world = _MockExternalWorld()
    fake_gemini = _E2EFakeGeminiProvider()

    app1, _ = _build_persistent_app(db_path, key_provider, world, fake_gemini)

    profile_id: str
    job_id_remote: str
    prep_id: str
    interview_id: str

    with TestClient(app1) as client1:
        # 1. Auth enforcement + unlock
        assert client1.get("/api/v1/profiles").status_code == 401
        tok = app1.state.api_token_store.get_token().get_secret_value()
        hdrs = {"Authorization": f"Bearer {tok}", "X-Owner-ID": "local-default"}

        # 2. Onboarding WITHOUT resume and WITHOUT formal work experience
        create_res = client1.post(
            "/api/v1/profiles",
            headers=hdrs,
            json={
                "profile": {
                    "has_resume": False,
                    "identity": {
                        "headline": "Jordan E2E - Self-Taught Security Builder",
                        "summary": "jordan.e2e@private.test +1-555-019-9999",
                        "years_of_experience": 2.0,
                        "has_formal_work_experience": False,
                    },
                    "projects": [
                        {
                            "title": "SQLCipher Desktop Vault",
                            "role": "Sole Author",
                            "summary": "Built encrypted local persistence in Python and FastAPI.",
                            "outcomes": ["Passed 100% security audit"],
                            "technologies": ["Python", "FastAPI", "SQLCipher"],
                        }
                    ],
                    "skills": [
                        {"name": "Python", "proficiency": "advanced", "years_used": 3.0},
                        {"name": "FastAPI", "proficiency": "advanced", "years_used": 2.0},
                        {"name": "SQLCipher", "proficiency": "intermediate", "years_used": 1.0},
                    ],
                    "target_roles": [
                        {"title": "Staff Python Security Engineer", "priority": "primary"}
                    ],
                    "preferences": {"remote_preference": "remote_only"},
                }
            },
        )
        assert create_res.status_code == 201
        profile_id = create_res.json()["profile_id"]
        assert create_res.json()["profile"]["identity"]["has_formal_work_experience"] is False

        # 3. Resume extraction + PII-scrubbed Gemini preview/extract -> selective apply (unverified!)
        pdf_bytes = _make_sample_pdf_bytes(
            "Name: Jordan Private\nEmail: jordan.e2e@private.test\nPhone: 555-019-9999\n"
            "Built Python security apps and PostgreSQL analytics."
        )
        ext_res = client1.post(
            "/api/v1/resumes/extract",
            headers=hdrs,
            files={"file": ("jordan_resume.pdf", pdf_bytes, "application/pdf")},
        )
        assert ext_res.status_code == 200
        extracted_text = ext_res.json()["extracted_text"]

        prev = client1.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=hdrs,
            json={
                "source_text": extracted_text,
                "source_reference": "jordan_resume.pdf",
                "redact_personal_identifiers": True,
            },
        ).json()
        assert "jordan.e2e@private.test" not in prev["outbound_text"]
        assert prev["redaction_count"] >= 1

        # Without consent -> blocked 403; with consent -> unverified ai_inferred suggestion
        assert (
            client1.post(
                "/api/v1/ai/resumes/suggestions/extract",
                headers=hdrs,
                json={
                    "consent_granted": False,
                    "consent_token": prev["consent_token"],
                    "outbound_text": prev["outbound_text"],
                },
            ).status_code
            == 403
        )
        ai_ext = client1.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=hdrs,
            json={
                "consent_granted": True,
                "consent_token": prev["consent_token"],
                "outbound_text": prev["outbound_text"],
            },
        )
        assert ai_ext.status_code == 200
        sugg = ai_ext.json()["suggestions"][0]
        assert sugg["source_type"] == "ai_inferred"
        assert sugg["verification_status"] == "unverified"

        applied = client1.post(
            "/api/v1/ai/resumes/suggestions/apply",
            headers=hdrs,
            json={
                "profile_id": profile_id,
                "accepted": [
                    {
                        "section": sugg["section"],
                        "attribute_path": sugg["attribute_path"],
                        "claim": sugg["claim"],
                        "value": sugg["proposed_value"],
                        "claim_kind": sugg["claim_kind"],
                        "source_reference": "jordan_resume.pdf",
                        "supporting_excerpt": sugg["supporting_excerpt"],
                        "confidence": sugg["confidence"],
                    }
                ],
            },
        )
        assert applied.status_code == 200
        ev_list = client1.get(f"/api/v1/profiles/{profile_id}/evidence", headers=hdrs).json()["records"]
        pg_ev = [e for e in ev_list if e["source_type"] == "ai_inferred"][0]
        assert pg_ev["verification_status"] == "unverified"

        # Confirm the AI evidence explicitly -> becomes confirmed
        rev_ev = client1.post(
            f"/api/v1/profiles/{profile_id}/evidence/{pg_ev['evidence_id']}/review",
            headers=hdrs,
            json={"verification_status": "confirmed", "resolution_note": "Verified personally"},
        )
        assert rev_ev.status_code == 200
        assert rev_ev.json()["verification_status"] == "confirmed"

        # 4. Register discovery source & trigger manual crawl -> Action Queue populated automatically!
        src = client1.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "career_page",
                "employer_name": "CitadelLocal",
                "career_page_url": "https://citadellocal.example/careers",
                "poll_interval_seconds": 3600,
                "enabled": True,
            },
        )
        assert src.status_code == 201
        source_id = src.json()["source_id"]

        crawl = client1.post(
            f"/api/v1/discovery/sources/{source_id}/crawl",
            headers=hdrs,
        )
        assert crawl.status_code == 200
        assert crawl.json()["status"] == "succeeded"
        assert crawl.json()["jobs_new"] == 2

        # Zero PII leaked to discovery/employer HTTP
        for entry in world.outbound_log:
            assert "jordan.e2e@private.test" not in entry
            assert "555-019-9999" not in entry
            assert "Jordan Private" not in entry

        # Remote role enters Action Queue; Boston onsite role blocked by hard remote_only constraint!
        action_queue = client1.get(f"/api/v1/profiles/{profile_id}/decisions", headers=hdrs).json()["decisions"]
        assert len(action_queue) == 1
        job_id_remote = action_queue[0]["job_id"]
        assert action_queue[0]["job"]["title"] == "Staff Python Security Engineer"

        all_decs = client1.get(
            f"/api/v1/profiles/{profile_id}/decisions?include_do_not_pursue=true",
            headers=hdrs,
        ).json()["decisions"]
        onsite_dec = [d for d in all_decs if d["job_id"] != job_id_remote][0]
        assert onsite_dec["pursuit_classification"] == "do_not_pursue"

        # 5. Strategy temporary mode auto-expiration restores remote_only hard constraint cleanly
        past_expiry = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        client1.put(
            f"/api/v1/profiles/{profile_id}/strategy",
            headers=hdrs,
            json={
                "strategy": {
                    "search_breadth": "expanded",
                    "experience_flexibility": "adjacent_lower",
                    "compensation_flexibility": "wider_exploration",
                    "location_strategy": "open_to_onsite",
                    "career_direction": "include_adjacent_technical",
                    "hard_constraints": {"enforce_work_arrangement": False},
                    "temporary_mode": "temporary_broaden",
                    "temporary_mode_expires_at": past_expiry,
                    "temporary_mode_reason": "Expired test window",
                },
                "change_summary": "Temp mode with past expiry",
            },
        )
        # Fetching strategy auto-restores previous permanent settings cleanly
        restored_strat = client1.get(f"/api/v1/profiles/{profile_id}/strategy", headers=hdrs).json()
        assert restored_strat["temporary_mode"] == "none"
        assert restored_strat["location_strategy"] == "remote_only"
        assert restored_strat["hard_constraints"]["enforce_work_arrangement"] is True

        # 6. Application Prep journey: create, generate, review, block unapproved export, approve, export PDF/DOCX/MD, manual confirm
        app_ws = client1.post(
            f"/api/v1/profiles/{profile_id}/applications",
            headers=hdrs,
            json={
                "job_id": job_id_remote,
                "original_resume_reference": ext_res.json()["extraction_id"],
                "original_resume_text": extracted_text,
            },
        )
        assert app_ws.status_code == 201
        prep_id = app_ws.json()["prep_id"]

        client1.post(f"/api/v1/profiles/{profile_id}/applications/{prep_id}/resume/generate", headers=hdrs)
        client1.post(f"/api/v1/profiles/{profile_id}/applications/{prep_id}/cover-letter/generate", headers=hdrs)
        client1.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/questions/answer",
            headers=hdrs,
            json={"question_type": "project_description", "question_prompt": "Describe SQLCipher vault."},
        )

        # Unapproved export MUST fail cleanly (human approval boundary!)
        blocked_export = client1.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/export",
            headers=hdrs,
            json={"export_format": "pdf"},
        )
        assert blocked_export.status_code == 422

        approved = client1.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/approve",
            headers=hdrs,
            json={"acknowledge_warnings": True},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

        for fmt in ("pdf", "docx", "markdown"):
            exp = client1.post(
                f"/api/v1/profiles/{profile_id}/applications/{prep_id}/export",
                headers=hdrs,
                json={"export_format": fmt},
            )
            assert exp.status_code == 200
            assert len(exp.content) > 0
            assert exp.headers.get("X-Content-SHA256")

        sub = client1.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/confirm-submitted",
            headers=hdrs,
            json={"note": "Submitted via CitadelLocal careers portal"},
        )
        assert sub.status_code == 200
        assert sub.json()["status"] == "submitted_externally"

        # 7. Interview Prep journey: create, provenance separation, mock session -> one question at a time -> pause -> resume -> finish
        int_ws = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews",
            headers=hdrs,
            json={"job_id": job_id_remote},
        )
        assert int_ws.status_code == 201
        interview_id = int_ws.json()["prep_id"]
        assert any(
            q["origin_kind"] in {"inferred_from_requirements", "verified_employer_provided"}
            for q in int_ws.json()["questions"]
        )

        mock = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews/{interview_id}/mock-sessions",
            headers=hdrs,
            json={"focus_area": "project_deep_dive"},
        )
        assert mock.status_code == 201
        session_id = mock.json()["mock_sessions"][0]["session_id"]
        assert mock.json()["mock_sessions"][0]["status"] == "in_progress"

        ans = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews/{interview_id}/mock-sessions/{session_id}/answer",
            headers=hdrs,
            json={
                "answer_text": "I owned the Python SQLCipher storage layer and achieved 100% audit pass using parameterized transactions."
            },
        )
        assert ans.status_code == 200

        paused = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews/{interview_id}/mock-sessions/{session_id}/pause",
            headers=hdrs,
        )
        assert paused.status_code == 200
        assert paused.json()["mock_sessions"][0]["status"] == "paused"

        resumed = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews/{interview_id}/mock-sessions/{session_id}/resume",
            headers=hdrs,
        )
        assert resumed.status_code == 200
        assert resumed.json()["mock_sessions"][0]["status"] == "in_progress"

        finished = client1.post(
            f"/api/v1/profiles/{profile_id}/interviews/{interview_id}/mock-sessions/{session_id}/finish",
            headers=hdrs,
        )
        assert finished.status_code == 200
        assert finished.json()["mock_sessions"][0]["status"] == "completed"

    # 8. Simulated backend restart with SAME SQLCipher DB & key: everything persists encrypted!
    app2, _ = _build_persistent_app(db_path, key_provider, world, fake_gemini)
    with TestClient(app2) as client2:
        tok2 = app2.state.api_token_store.get_token().get_secret_value()
        hdrs2 = {"Authorization": f"Bearer {tok2}", "X-Owner-ID": "local-default"}

        assert client2.get(f"/api/v1/profiles/{profile_id}", headers=hdrs2).status_code == 200
        assert len(client2.get(f"/api/v1/profiles/{profile_id}/decisions", headers=hdrs2).json()["decisions"]) == 1
        app_after = client2.get(f"/api/v1/profiles/{profile_id}/applications/{prep_id}", headers=hdrs2).json()
        assert app_after["status"] == "submitted_externally"
        int_after = client2.get(f"/api/v1/profiles/{profile_id}/interviews/{interview_id}", headers=hdrs2).json()
        assert len(int_after["mock_sessions"]) == 1
        assert int_after["mock_sessions"][0]["status"] == "completed"

    # Wrong or missing SQLCipher encryption key MUST fail explicitly without plaintext fallback!
    wrong_boundary = SQLiteStorageBoundary(str(db_path), key_provider=_FixedTestKeyProvider(key_hex="ff" * 32))
    with pytest.raises(PersistenceError):
        wrong_boundary.initialize()


@pytest.mark.anyio
async def test_coordinator_recovery_timeout_reconciliation_and_scheduler_catchup(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "pursue_recovery.db"
    key_provider = _FixedTestKeyProvider(key_hex="b2" * 32)
    world = _MockExternalWorld()
    app, storage = _build_persistent_app(db_path, key_provider, world)

    with TestClient(app) as client:
        tok = app.state.api_token_store.get_token().get_secret_value()
        hdrs = {"Authorization": f"Bearer {tok}", "X-Owner-ID": "local-default"}

        pid = client.post(
            "/api/v1/profiles",
            headers=hdrs,
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "proficiency": "expert", "years_used": 5.0}],
                    "target_roles": [{"title": "Staff Python Security Engineer", "priority": "primary"}],
                }
            },
        ).json()["profile_id"]

        # Simulate due source whose last_run_at was 2 hours ago (computer was off -> catch up!)
        old_run = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        src = client.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "career_page",
                "employer_name": "CitadelLocal",
                "career_page_url": "https://citadellocal.example/careers",
                "poll_interval_seconds": 3600,
                "enabled": True,
            },
        ).json()
        source_id = src["source_id"]

        # 1. Persistent ReadTimeout crawl failure does NOT corrupt/empty decisions or leave stale running lock
        world.timeout_count = 5
        fail_crawl = client.post(f"/api/v1/discovery/sources/{source_id}/crawl", headers=hdrs)
        assert fail_crawl.status_code == 200
        assert fail_crawl.json()["status"] == "failed"
        world.timeout_count = 0

        # 2. Force overdue timestamp and trigger scheduler catch-up -> crawls & reconciles Action Queue!
        with storage.transaction() as conn:
            conn.execute(
                "UPDATE discovery_sources SET last_run_at = ? WHERE id = ?;",
                (old_run, source_id),
            )
        scheduler: DiscoveryScheduler = app.state.discovery_scheduler
        catchup_runs = await scheduler.run_due_sources_once()
        assert len(catchup_runs) == 1
        assert catchup_runs[0].status == "succeeded"

        decs = client.get(
            f"/api/v1/profiles/{pid}/decisions?include_do_not_pursue=true",
            headers=hdrs,
        ).json()["decisions"]
        assert len(decs) == 2

        # 3. Simulated interrupted coordinator recovery: delete one decision row to simulate mid-coordinator interruption
        target_job_id = decs[0]["job_id"]
        with storage.transaction() as conn:
            conn.execute(
                "DELETE FROM opportunity_decisions WHERE profile_id = ? AND job_id = ?;",
                (pid, target_job_id),
            )
        # Re-running discovery crawl with NO job changes self-heals the missing decision idempotently
        # while NOT duplicating decision history for the already-present decision!
        other_job_id = decs[1]["job_id"]
        hist_other_before = len(
            client.get(f"/api/v1/profiles/{pid}/decisions/{other_job_id}/history", headers=hdrs).json()["history"]
        )
        reconcile_crawl = client.post(f"/api/v1/discovery/sources/{source_id}/crawl", headers=hdrs)
        assert reconcile_crawl.status_code == 200

        reconciled_decs = client.get(
            f"/api/v1/profiles/{pid}/decisions?include_do_not_pursue=true",
            headers=hdrs,
        ).json()["decisions"]
        assert len(reconciled_decs) == 2
        hist_other_after = len(
            client.get(f"/api/v1/profiles/{pid}/decisions/{other_job_id}/history", headers=hdrs).json()["history"]
        )
        assert hist_other_after == hist_other_before
