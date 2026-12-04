"""Deterministic tests for Task 9: Opportunity Intelligence & Career Strategy."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfilePatch,
    CandidateProfileService,
    CareerGoalEntry,
    DomainCapabilityEntry,
    EmploymentPreferences,
    EvidenceCreateInput,
    ProfessionalIdentity,
    SkillEntry,
    TargetRoleEntry,
    WorkExperienceEntry,
)
from pursue_api.domain.decision_service import OpportunityDecisionService
from pursue_api.domain.discovery import (
    CrawlRunRecord,
    DiscoveredJobRecord,
    ExtractedJobListing,
    RegisteredSource,
)
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_intelligence import EmployerEvidenceRecord
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.relevance import (
    HardConstraintFlags,
    OpportunityStrategyInput,
)
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.main import create_app
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.decision_repository import SQLCipherDecisionRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _BlockedGeminiProvider:
    provider_name = "gemini"

    def __getattr__(self, name: str):
        raise AssertionError(f"Decision engine must never touch Gemini '{name}'")


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


def _seed_job(
    disc_repo: SQLCipherDiscoveryRepository,
    *,
    owner_id: str = "local-default",
    employer_name: str,
    adapter_type: str = "greenhouse",
    board_identifier: str | None = None,
    career_page_url: str | None = None,
    external_id: str,
    title: str,
    description: str,
    qualifications: list[str] | None = None,
    responsibilities: list[str] | None = None,
    location: str | None = "Remote",
    work_arrangement: str = "remote",
    application_url: str,
    status: str = "active",
    stale_days_ago: int = 0,
    health_status: str = "healthy",
) -> DiscoveredJobRecord:
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    src_id = str(uuid.uuid4())
    src = RegisteredSource(
        source_id=src_id,
        owner_id=owner_id,
        adapter_type=adapter_type,  # type: ignore[arg-type]
        employer_name=employer_name,
        board_identifier=board_identifier,
        career_page_url=career_page_url,
        poll_interval_seconds=3600,
        enabled=True,
        health_status=health_status,  # type: ignore[arg-type]
        consecutive_failures=0,
        last_run_at=now,
        last_success_at=now,
        last_error_code=None,
        last_error_message=None,
        page_structure_fingerprint=None,
        created_at=now,
        updated_at=now,
    )
    disc_repo.create_source(src)
    run = CrawlRunRecord(
        run_id=str(uuid.uuid4()),
        source_id=src_id,
        owner_id=owner_id,
        trigger_type="manual",
        status="running",
        started_at=now,
        finished_at=None,
        jobs_seen=0,
        jobs_new=0,
        jobs_updated=0,
        jobs_reposted=0,
        jobs_expired=0,
        duplicates_detected=0,
        warnings=[],
        error_code=None,
        error_message=None,
    )
    disc_repo.create_crawl_run(run)
    disc_repo.complete_crawl_success(
        source=src,
        run=run,
        listings=[
            ExtractedJobListing(
                external_listing_id=external_id,
                employer_name=employer_name,
                title=title,
                description=description,
                responsibilities=responsibilities or [],
                qualifications=qualifications or [],
                location=location,
                work_arrangement=work_arrangement,  # type: ignore[arg-type]
                application_url=application_url,
            )
        ],
        page_structure_fingerprint="fp-1",
        now=now,
    )
    jobs = disc_repo.list_jobs(owner_id=owner_id, source_id=src_id)
    job = jobs[0]
    if stale_days_ago > 0 or status == "expired" or health_status != "healthy":
        verified_ts = (now_dt - timedelta(days=stale_days_ago)).isoformat()
        with disc_repo._storage.transaction() as conn:
            conn.execute(
                "UPDATE discovered_jobs SET last_verified_at = ?, status = ? WHERE id = ?;",
                (verified_ts, status, job.job_id),
            )
            if health_status != "healthy":
                conn.execute(
                    "UPDATE discovery_sources SET health_status = ? WHERE id = ?;",
                    (health_status, src_id),
                )
        refreshed, _ = disc_repo.get_job(job_id=job.job_id, owner_id=owner_id)  # type: ignore[misc]
        return refreshed
    return job


def _build_stack(tmp_path: Path):
    storage = SQLiteStorageBoundary(
        str(tmp_path / "decisions.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    storage.initialize()
    cand_svc = CandidateProfileService(SQLCipherCandidateRepository(storage))
    disc_repo = SQLCipherDiscoveryRepository(storage)
    disc_svc = DiscoveryService(repository=disc_repo, adapters={})
    rel_svc = RelevanceService(
        repository=SQLCipherRelevanceRepository(storage),
        candidate_service=cand_svc,
        discovery_service=disc_svc,
    )
    emp_repo = SQLCipherEmployerRepository(storage)
    emp_svc = EmployerIntelligenceService(
        repository=emp_repo,
        discovery_service=disc_svc,
    )
    dec_svc = OpportunityDecisionService(
        repository=SQLCipherDecisionRepository(storage),
        candidate_service=cand_svc,
        discovery_service=disc_svc,
        relevance_service=rel_svc,
        employer_service=emp_svc,
    )
    return storage, cand_svc, disc_repo, rel_svc, emp_repo, emp_svc, dec_svc


def test_pursuit_rules_hard_constraints_verification_and_disclaimer(tmp_path: Path) -> None:
    storage, cand_svc, disc_repo, rel_svc, emp_repo, emp_svc, dec_svc = _build_stack(tmp_path)
    try:
        profile = cand_svc.create_profile(
            owner_id="local-default",
            profile_data=CandidateProfileData(
                has_resume=True,
                identity=ProfessionalIdentity(
                    headline="Senior Python Security Engineer",
                    seniority_level="senior",
                    years_of_experience=6.0,
                ),
                skills=[
                    SkillEntry(name="Python", proficiency="expert", years_used=6.0),
                    SkillEntry(name="FastAPI", proficiency="expert", years_used=4.0),
                    SkillEntry(name="SQLite", proficiency="advanced", years_used=5.0),
                ],
                domain_capabilities=[DomainCapabilityEntry(name="Security & Privacy SaaS")],
                work_experience=[
                    WorkExperienceEntry(
                        title="Senior Backend Engineer",
                        organization="LocalVault",
                        achievements=["Built FastAPI REST services and SQLite encrypted storage"],
                    )
                ],
                target_roles=[TargetRoleEntry(title="Senior Backend Engineer", priority="primary")],
                career_goals=[CareerGoalEntry(description="Lead security-first local software systems")],
                preferences=EmploymentPreferences(remote_preference="remote_only", employment_types=["full-time"]),
            ),
            initial_evidence=[
                EvidenceCreateInput(
                    attribute_path="skills[0]",
                    claim="Python 6 years",
                    value="Python",
                    source_type="user_provided",
                    verification_status="confirmed",
                ),
                EvidenceCreateInput(
                    attribute_path="work_experience[0]",
                    claim="Built FastAPI REST services",
                    value="Senior Backend Engineer",
                    source_type="user_provided",
                    verification_status="confirmed",
                ),
            ],
        )
        rel_svc.update_strategy(
            profile_id=profile.profile_id,
            owner_id="local-default",
            payload=OpportunityStrategyInput(
                location_strategy="remote_only",
                career_direction="include_adjacent_technical",
                experience_flexibility="adjacent_lower",
                hard_constraints=HardConstraintFlags(enforce_work_arrangement=True),
            ),
        )

        # 1. Strong match + verified official direct employer -> high_priority + prepare_application/apply
        job_high = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            board_identifier="trustlabs",
            external_id="d-high",
            title="Senior Backend Engineer",
            description="Build local-first Python FastAPI APIs and encrypted SQLite stores.",
            responsibilities=["Build FastAPI REST services and encrypted persistence"],
            qualifications=["Required: Python, FastAPI, SQLite"],
            application_url="https://boards.greenhouse.io/trustlabs/jobs/1",
        )
        # 2. Strong match BUT unverified/failing source -> NEVER high_priority, recommends verify_vacancy!
        job_unverified = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            adapter_type="career_page",
            career_page_url="https://trustlabs.example/careers",
            external_id="d-unver",
            title="Senior Backend Engineer",
            description="Build Python FastAPI APIs and SQLite stores.",
            qualifications=["Required: Python, FastAPI, SQLite"],
            application_url="https://trustlabs.example/jobs/2",
            health_status="failing",
        )
        # 3. Strong match BUT stale timestamp (> 10 days) -> worth_exploring + verify_vacancy!
        job_stale = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            board_identifier="trustlabs-2",
            external_id="d-stale",
            title="Senior Backend Engineer",
            description="Build Python FastAPI APIs and SQLite stores.",
            qualifications=["Required: Python, FastAPI, SQLite"],
            application_url="https://boards.greenhouse.io/trustlabs-2/jobs/3",
            stale_days_ago=12,
        )
        # 4. Strong match BUT intermediary staffing agency -> investigate_employer!
        job_intermediary = _seed_job(
            disc_repo,
            employer_name="Apex Recruiting Partners",
            board_identifier="apex",
            external_id="d-agency",
            title="Senior Backend Engineer",
            description="Hiring on behalf of our client for Python FastAPI and SQLite work.",
            qualifications=["Required: Python, FastAPI"],
            application_url="https://boards.greenhouse.io/apex/jobs/4",
        )
        # 5. Adjacent strategic opportunity
        job_strategic = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            board_identifier="trustlabs-3",
            external_id="d-strat",
            title="Security Platform Architect",
            description="Architect Python and Django privacy microservices for enterprise SaaS.",
            responsibilities=["Architect Python security APIs and SQL stores"],
            qualifications=["Required: Python, Django"],
            application_url="https://boards.greenhouse.io/trustlabs-3/jobs/5",
        )
        # 6. Hard constraint failure (onsite when remote_only) -> do_not_pursue + skip
        job_onsite = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            board_identifier="trustlabs-4",
            external_id="d-onsite",
            title="Senior Backend Engineer",
            description="Python FastAPI onsite in Austin.",
            qualifications=["Required: Python, FastAPI"],
            work_arrangement="onsite",
            location="Austin, TX",
            application_url="https://boards.greenhouse.io/trustlabs-4/jobs/6",
        )
        # 7. Expired vacancy -> do_not_pursue + skip
        job_expired = _seed_job(
            disc_repo,
            employer_name="TrustLabs",
            board_identifier="trustlabs-5",
            external_id="d-expired",
            title="Senior Backend Engineer",
            description="Python FastAPI.",
            qualifications=["Required: Python, FastAPI"],
            status="expired",
            application_url="https://boards.greenhouse.io/trustlabs-5/jobs/7",
        )

        # Add conflicting employer evidence to TrustLabs check
        employers, _ = emp_svc.resolve_employers_from_discovery(owner_id="local-default")
        trustlabs = next(e for e in employers if e.normalized_name == "trustlabs")
        emp_repo.add_evidence(
            [
                EmployerEvidenceRecord(
                    evidence_id=str(uuid.uuid4()),
                    employer_id=trustlabs.employer_id,
                    owner_id="local-default",
                    field_name="industry",
                    claim="Official site says Security Software",
                    value_text="Security Software",
                    source_url="https://trustlabs.example/",
                    source_type="official_website",
                    retrieved_at=datetime.now(timezone.utc).isoformat(),
                    excerpt="Security Software",
                    confidence=0.95,
                    verification_status="verified_official",
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
            ]
        )

        batch = dec_svc.refresh_decisions_batch(
            profile_id=profile.profile_id, owner_id="local-default", stale_only=True
        )
        assert batch.evaluated_count == 7
        assert batch.skipped_fresh_count == 0

        # Idempotent second run skips recomputation when nothing changed
        batch_2 = dec_svc.refresh_decisions_batch(
            profile_id=profile.profile_id, owner_id="local-default", stale_only=True
        )
        assert batch_2.evaluated_count == 0
        assert batch_2.skipped_fresh_count == 7

        by_job = {v.job.job_id: v for v in batch.decisions}

        dec_high = by_job[job_high.job_id].decision
        assert dec_high.pursuit_classification == "high_priority"
        assert dec_high.recommended_action in {"prepare_application", "apply"}
        assert "NOT represent a probability" in dec_high.result.priority_breakdown.disclaimer

        dec_unver = by_job[job_unverified.job_id].decision
        assert dec_unver.pursuit_classification == "insufficient_information"
        assert dec_unver.recommended_action in {"verify_vacancy", "investigate_employer", "monitor"}

        dec_stale = by_job[job_stale.job_id].decision
        assert dec_stale.recommended_action == "verify_vacancy"

        dec_agency = by_job[job_intermediary.job_id].decision
        assert dec_agency.recommended_action == "investigate_employer"

        dec_strat = by_job[job_strategic.job_id].decision
        assert dec_strat.pursuit_classification in {"strategic_opportunity", "worth_exploring"}

        dec_onsite = by_job[job_onsite.job_id].decision
        assert dec_onsite.pursuit_classification == "do_not_pursue"
        assert dec_onsite.recommended_action == "skip"

        dec_exp = by_job[job_expired.job_id].decision
        assert dec_exp.pursuit_classification == "do_not_pursue"
        assert dec_exp.recommended_action == "skip"

        # Default prioritized list excludes do_not_pursue roles
        counts, _, _, focused_list = dec_svc.list_decisions(
            profile_id=profile.profile_id,
            owner_id="local-default",
            include_do_not_pursue=False,
        )
        assert counts["do_not_pursue"] == 2
        assert all(v.decision.pursuit_classification != "do_not_pursue" for v in focused_list)
        assert len(focused_list) == 5
    finally:
        storage.close()


def test_feedback_staleness_history_and_owner_isolation(tmp_path: Path) -> None:
    storage, cand_svc, disc_repo, rel_svc, _, _, dec_svc = _build_stack(tmp_path)
    try:
        profile_a = cand_svc.create_profile(
            owner_id="owner-a",
            profile_data=CandidateProfileData(
                skills=[SkillEntry(name="Python", years_used=4.0)],
                target_roles=[TargetRoleEntry(title="Backend Engineer", priority="primary")],
            ),
        )
        job = _seed_job(
            disc_repo,
            owner_id="owner-a",
            employer_name="PrivacyCo",
            board_identifier="privacyco",
            external_id="j-a1",
            title="Backend Engineer",
            description="Python FastAPI backend engineering.",
            qualifications=["Required: Python"],
            application_url="https://boards.greenhouse.io/privacyco/jobs/1",
        )

        # Initial decision
        v1 = dec_svc.evaluate_single_decision(
            profile_id=profile_a.profile_id, job_id=job.job_id, owner_id="owner-a"
        )
        initial_score = v1.decision.priority_score

        # Submit reversible feedback -> boosts score and appends history
        fb, v2 = dec_svc.record_decision_feedback(
            profile_id=profile_a.profile_id,
            job_id=job.job_id,
            owner_id="owner-a",
            feedback_type="useful_recommendation",
            note="Matches target role well",
        )
        assert v2.decision.priority_score >= initial_score
        assert v2.decision.result.feedback_influence_notes

        # Reverse feedback -> restores score cleanly and records history
        rev_fb, v3 = dec_svc.reverse_decision_feedback(
            profile_id=profile_a.profile_id,
            feedback_id=fb.feedback_id,
            owner_id="owner-a",
        )
        assert rev_fb.is_active is False
        assert v3.decision.result.priority_breakdown.feedback_adjustment == 0.0

        # Mutate candidate profile -> decision becomes stale automatically
        cand_svc.update_profile(
            profile_id=profile_a.profile_id,
            owner_id="owner-a",
            patch=CandidateProfilePatch(
                skills=[SkillEntry(name="Python", years_used=5.0), SkillEntry(name="Rust", years_used=2.0)]
            ),
            change_reason="Added Rust skill",
        )
        stale_detail, hist_before = dec_svc.get_decision_detail(
            profile_id=profile_a.profile_id, job_id=job.job_id, owner_id="owner-a"
        )
        assert stale_detail.is_stale is True
        assert any("profile changed" in r.lower() for r in stale_detail.stale_reasons)

        # Refresh decision clears staleness and preserves full decision history
        refreshed = dec_svc.evaluate_single_decision(
            profile_id=profile_a.profile_id, job_id=job.job_id, owner_id="owner-a"
        )
        assert refreshed.is_stale is False
        hist_after = dec_svc.get_decision_history(
            profile_id=profile_a.profile_id, job_id=job.job_id, owner_id="owner-a"
        )
        assert len(hist_after) == len(hist_before) + 1

        # Owner isolation: owner-b cannot inspect owner-a's decisions
        try:
            dec_svc.list_decisions(profile_id=profile_a.profile_id, owner_id="owner-b")
            raise AssertionError("Expected ResourceNotFoundError for cross-owner decision access")
        except Exception as exc:
            assert "not found" in str(exc).lower()
    finally:
        storage.close()


def test_http_api_decisions_and_no_gemini_usage(tmp_path: Path) -> None:
    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 901,
                        "title": "Python Security Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/localco/jobs/901",
                        "content": "<p>Build encrypted local Python services.</p>",
                        "updated_at": "2026-12-01T00:00:00Z",
                    }
                ]
            },
        )

    storage = SQLiteStorageBoundary(
        str(tmp_path / "dec_api.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    disc_repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=_pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_svc = DiscoveryService(
        repository=disc_repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=_pub_dns,
    )
    app = create_app(
        settings=Settings(_env_file=None, env="test"),
        database=storage,
        ai_provider=_BlockedGeminiProvider(),  # type: ignore[arg-type]
        discovery_service=disc_svc,
    )

    with TestClient(
        app,
        headers={
            "Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"
        },
    ) as client:
        prof = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "years_used": 4.0}],
                    "target_roles": [{"title": "Python Security Engineer", "priority": "primary"}],
                }
            },
        ).json()
        pid = prof["profile_id"]

        src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "LocalCo",
                "board_identifier": "localco",
            },
        ).json()
        client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl")

        # Task 14 coordinator automatically populates the Action Queue on crawl completion.
        list_res = client.get(f"/api/v1/profiles/{pid}/decisions")
        assert list_res.status_code == 200
        assert len(list_res.json()["decisions"]) == 1
        job_id = list_res.json()["decisions"][0]["job_id"]

        # Subsequent batch evaluate without force_refresh skips fresh decisions idempotently.
        batch_res = client.post(f"/api/v1/profiles/{pid}/decisions/evaluate", json={})
        assert batch_res.status_code == 200
        assert batch_res.json()["skipped_fresh_count"] == 1
        assert batch_res.json()["evaluated_count"] == 0

        fb_res = client.post(
            f"/api/v1/profiles/{pid}/decisions/{job_id}/feedback",
            json={"feedback_type": "save_for_later", "note": "Good security mission"},
        )
        assert fb_res.status_code == 201
        assert fb_res.json()["decision"]["recommended_action"] == "save_for_later"
        fb_id = fb_res.json()["feedback"]["feedback_id"]

        rev_res = client.post(f"/api/v1/profiles/{pid}/decisions/feedback/{fb_id}/reverse")
        assert rev_res.status_code == 200
        assert rev_res.json()["feedback"]["is_active"] is False

        hist_res = client.get(f"/api/v1/profiles/{pid}/decisions/{job_id}/history")
        assert hist_res.status_code == 200
        assert len(hist_res.json()["history"]) >= 3
