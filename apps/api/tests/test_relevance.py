"""Deterministic tests for Task 7B: Candidate-Aware Relevance Engine."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.core.logging import JsonFormatter
from pursue_api.domain.candidate import (
    AvailabilityConstraints,
    CandidateProfileData,
    CandidateProfilePatch,
    CandidateProfileService,
    CompensationExpectations,
    DomainCapabilityEntry,
    EducationEntry,
    EmploymentPreferences,
    EvidenceCreateInput,
    ProfessionalIdentity,
    ProjectEntry,
    SkillEntry,
    TargetRoleEntry,
    WorkExperienceEntry,
)
from pursue_api.domain.discovery import (
    AdapterType,
    DiscoveredJobRecord,
    ExtractedJobListing,
    JobCompensation,
    compute_canonical_dedup_key,
    compute_content_fingerprint,
)
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.relevance import (
    HardConstraintFlags,
    OpportunityStrategyInput,
    RelevanceEngine,
    build_candidate_search_context,
)
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.main import create_app
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _BlockedGeminiProvider:
    """Stub verifying relevance engine never touches Gemini."""

    provider_name = "gemini"

    def __getattr__(self, name: str):
        raise AssertionError(f"Relevance engine must never access AI provider attribute '{name}'")


def _seed_job(
    discovery_repo: SQLCipherDiscoveryRepository,
    *,
    owner_id: str = "local-default",
    source_id: str | None = None,
    external_id: str,
    employer_name: str,
    title: str,
    description: str,
    responsibilities: list[str] | None = None,
    qualifications: list[str] | None = None,
    location: str | None = "Remote",
    work_arrangement: str = "remote",
    employment_type: str | None = "full-time",
    experience_requirements: str | None = None,
    compensation: JobCompensation | None = None,
) -> DiscoveredJobRecord:
    from pursue_api.domain.discovery import CrawlRunRecord, RegisteredSource

    now = datetime.now(timezone.utc).isoformat()
    resolved_source_id = source_id or str(uuid.uuid4())
    source = discovery_repo.get_source(source_id=resolved_source_id, owner_id=owner_id)
    if source is None:
        source = RegisteredSource(
            source_id=resolved_source_id,
            owner_id=owner_id,
            adapter_type="greenhouse",
            employer_name=employer_name,
            board_identifier=f"{employer_name.lower().replace(' ', '-')}-{external_id}",
            career_page_url=None,
            poll_interval_seconds=3600,
            enabled=True,
            health_status="healthy",
            consecutive_failures=0,
            last_run_at=now,
            last_success_at=now,
            last_error_code=None,
            last_error_message=None,
            page_structure_fingerprint=None,
            created_at=now,
            updated_at=now,
        )
        discovery_repo.create_source(source)

    listing = ExtractedJobListing(
        external_listing_id=external_id,
        employer_name=employer_name,
        title=title,
        description=description,
        responsibilities=responsibilities or [],
        qualifications=qualifications or [],
        location=location,
        work_arrangement=work_arrangement,  # type: ignore[arg-type]
        employment_type=employment_type,
        experience_requirements=experience_requirements,
        compensation=compensation,
        application_url=f"https://boards.greenhouse.io/example/jobs/{external_id}",
    )

    run_id = str(uuid.uuid4())
    run = CrawlRunRecord(
        run_id=run_id,
        source_id=resolved_source_id,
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
    discovery_repo.create_crawl_run(run)
    discovery_repo.complete_crawl_success(
        source=source,
        run=run,
        listings=[listing],
        page_structure_fingerprint="test-fp",
        now=now,
    )
    jobs = discovery_repo.list_jobs(owner_id=owner_id, source_id=resolved_source_id)
    matching = [j for j in jobs if j.external_listing_id == external_id]
    assert matching
    return matching[0]


def _build_services(tmp_path: Path):
    storage = SQLiteStorageBoundary(
        str(tmp_path / "relevance.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    storage.initialize()
    candidate_repo = SQLCipherCandidateRepository(storage)
    candidate_service = CandidateProfileService(candidate_repo)
    discovery_repo = SQLCipherDiscoveryRepository(storage)
    discovery_service = DiscoveryService(repository=discovery_repo, adapters={})
    relevance_repo = SQLCipherRelevanceRepository(storage)
    relevance_service = RelevanceService(
        repository=relevance_repo,
        candidate_service=candidate_service,
        discovery_service=discovery_service,
    )
    return storage, candidate_service, discovery_repo, discovery_service, relevance_service


def test_complete_and_incomplete_profiles_and_unverified_ai_handling(tmp_path: Path) -> None:
    storage, candidate_service, discovery_repo, _, relevance_service = _build_services(tmp_path)
    try:
        # 1. Incomplete non-traditional profile without resume or formal work history
        nontrad = candidate_service.create_profile(
            owner_id="local-default",
            profile_data=CandidateProfileData(
                has_resume=False,
                identity=ProfessionalIdentity(headline="Self-taught Python builder"),
                skills=[SkillEntry(name="Python", proficiency="intermediate", years_used=2.0)],
                projects=[
                    ProjectEntry(
                        title="Local CLI & REST API Toolkit",
                        summary="Built local REST APIs using FastAPI and SQLite with automated pytest tests.",
                        technologies=["Python", "FastAPI", "SQLite", "pytest"],
                        outcomes=["Designed REST endpoints and schema migrations"],
                    )
                ],
                target_roles=[TargetRoleEntry(title="Junior Backend Engineer", priority="primary")],
            ),
            initial_evidence=[
                EvidenceCreateInput(
                    attribute_path="skills[0]",
                    claim="Python programming",
                    value="Python",
                    source_type="user_provided",
                    verification_status="confirmed",
                ),
                EvidenceCreateInput(
                    attribute_path="projects[0]",
                    claim="Built FastAPI REST APIs with pytest",
                    value="Local CLI & REST API Toolkit",
                    source_type="user_provided",
                    verification_status="confirmed",
                ),
                EvidenceCreateInput(
                    attribute_path="skills[1]",
                    claim="Kubernetes",
                    value="Kubernetes",
                    source_type="ai_inferred",
                    verification_status="unverified",
                    source_reference="ai-batch-1",
                    supporting_excerpt="Mentioned container orchestration briefly",
                    confidence=0.45,
                ),
            ],
        )

        # Ensure PII like full_name is excluded from search context
        context = build_candidate_search_context(
            profile_record=nontrad,
            evidence_records=candidate_service.review_evidence_list(
                profile_id=nontrad.profile_id, owner_id="local-default"
            ).records,
        )
        assert not hasattr(context, "full_name")
        assert [s.name for s in context.verified_and_user_skills] == ["Python"]
        assert [s.name for s in context.unverified_ai_skills] == ["Kubernetes"]

        # Job matching verified skills & project -> strong/adjacent (not rejected just for no resume)
        entry_job = _seed_job(
            discovery_repo,
            external_id="j-entry",
            employer_name="Acme Dev",
            title="Junior Backend Engineer",
            description="Build local Python FastAPI endpoints and write pytest integration tests.",
            responsibilities=["Implement REST API endpoints and SQLite persistence"],
            qualifications=["Required: Python and FastAPI experience", "SQL familiarity"],
            work_arrangement="remote",
        )
        # Job requiring ONLY the unverified AI skill -> uncertainty note, never full verified credit
        k8s_job = _seed_job(
            discovery_repo,
            external_id="j-k8s",
            employer_name="CloudOps Corp",
            title="Kubernetes Infrastructure Engineer",
            description="Manage production Kubernetes clusters.",
            qualifications=["Required: Kubernetes production experience"],
            work_arrangement="remote",
        )

        view_entry = relevance_service.evaluate_single_job(
            profile_id=nontrad.profile_id, job_id=entry_job.job_id, owner_id="local-default"
        )
        view_k8s = relevance_service.evaluate_single_job(
            profile_id=nontrad.profile_id, job_id=k8s_job.job_id, owner_id="local-default"
        )

        assert view_entry.evaluation.category == "strong_match"
        assert view_entry.evaluation.result.supporting_evidence
        assert view_entry.evaluation.result.matching_responsibilities_and_projects

        assert view_k8s.evaluation.category != "strong_match"
        assert any(
            "unverified AI-suggested claim" in note
            for note in view_k8s.evaluation.result.unverified_or_uncertain_requirements
        )
    finally:
        storage.close()


def test_hard_constraints_unknowns_semantic_and_categories(tmp_path: Path) -> None:
    storage, candidate_service, discovery_repo, _, relevance_service = _build_services(tmp_path)
    try:
        profile = candidate_service.create_profile(
            owner_id="local-default",
            profile_data=CandidateProfileData(
                has_resume=True,
                identity=ProfessionalIdentity(
                    headline="Senior Python Backend Engineer",
                    summary="Local-first security and SaaS API architect.",
                    seniority_level="senior",
                    years_of_experience=6.0,
                ),
                work_experience=[
                    WorkExperienceEntry(
                        title="Senior Backend Engineer",
                        organization="FinSec Labs",
                        start_date="2020-01",
                        end_date="2026-01",
                        achievements=["Architected FastAPI REST APIs and encrypted SQLite/Postgres data pipelines"],
                    )
                ],
                skills=[
                    SkillEntry(name="Python", proficiency="expert", years_used=6.0),
                    SkillEntry(name="FastAPI", proficiency="expert", years_used=4.0),
                    SkillEntry(name="PostgreSQL", proficiency="advanced", years_used=5.0),
                ],
                domain_capabilities=[DomainCapabilityEntry(name="Security & Privacy SaaS")],
                education=[EducationEntry(institution="State Univ", degree="Bachelor of Science")],
                target_roles=[TargetRoleEntry(title="Senior Backend Engineer", priority="primary")],
                preferences=EmploymentPreferences(
                    remote_preference="remote_only",
                    preferred_locations=["US"],
                    employment_types=["full-time"],
                    work_authorizations=["US Citizen"],
                ),
                compensation=CompensationExpectations(
                    currency="USD", min_amount=140000.0, max_amount=170000.0
                ),
                availability=AvailabilityConstraints(constraints=["Eligible to work"]),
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
                    claim="Architected FastAPI REST APIs and PostgreSQL pipelines",
                    value="Senior Backend Engineer",
                    source_type="user_provided",
                    verification_status="confirmed",
                ),
            ],
        )

        # Enforce remote_only & non_negotiable_min comp floor
        relevance_service.update_strategy(
            profile_id=profile.profile_id,
            owner_id="local-default",
            payload=OpportunityStrategyInput(
                search_breadth="balanced",
                experience_flexibility="adjacent_lower",
                compensation_flexibility="flexible_range",
                location_strategy="remote_only",
                allowed_locations=["US"],
                career_direction="include_adjacent_technical",
                hard_constraints=HardConstraintFlags(
                    enforce_work_arrangement=True,
                    enforce_location=True,
                    enforce_compensation_floor=False,
                    enforce_employment_type=True,
                    enforce_mandatory_licenses_or_clearances=True,
                ),
            ),
        )

        # 1) Strong match (missing salary & arrangement details treated as UNKNOWN, not failure)
        strong_job = _seed_job(
            discovery_repo,
            external_id="j-strong",
            employer_name="PrivacyTech",
            title="Senior Backend Engineer",
            description="Design encrypted Python FastAPI APIs and PostgreSQL schemas for enterprise SaaS.",
            responsibilities=["Build FastAPI REST APIs and encrypted persistence"],
            qualifications=["Required: Python and FastAPI", "Required: PostgreSQL"],
            work_arrangement="unknown",
            location=None,
            compensation=None,
        )

        # 2) Adjacent opportunity via semantic/transferable match (Django instead of FastAPI, Data Platform Engineer)
        adjacent_job = _seed_job(
            discovery_repo,
            external_id="j-adjacent",
            employer_name="DataScale",
            title="Data Platform Engineer",
            description="Build Python and Django backend APIs feeding SQL analytical warehouses.",
            responsibilities=["Develop REST services and SQL warehouse connectors"],
            qualifications=["Required: Python, Django, SQL", "Preferred: Airflow"],
            work_arrangement="remote",
            location="Remote US",
            compensation=JobCompensation(min_amount=155000, max_amount=175000, currency="USD"),
        )

        # 3) Flexible opportunity: mid-level step-down + lower compensation within flexible range
        flexible_job = _seed_job(
            discovery_repo,
            external_id="j-flex",
            employer_name="SteadyCo",
            title="Mid-Level Backend Engineer",
            description="Maintain Python FastAPI services and Postgres queries.",
            qualifications=["Required: Python, FastAPI, SQL", "2+ years of experience"],
            work_arrangement="remote",
            location="Remote US",
            compensation=JobCompensation(min_amount=118000, max_amount=125000, currency="USD"),
        )

        # 4) Stretch opportunity: Staff/Principal requiring Go + Kubernetes
        stretch_job = _seed_job(
            discovery_repo,
            external_id="j-stretch",
            employer_name="ScaleInfra",
            title="Staff Infrastructure Backend Engineer",
            description="Scale distributed backend APIs with Python, Go, Docker, and Kubernetes.",
            qualifications=[
                "Required: Python",
                "Required: Go",
                "Required: Kubernetes",
                "8+ years of experience",
            ],
            work_arrangement="remote",
            location="Remote US",
        )

        # 5) Not suitable: onsite hard blocker when remote_only enforced
        onsite_job = _seed_job(
            discovery_repo,
            external_id="j-onsite",
            employer_name="InOffice Inc",
            title="Senior Backend Engineer",
            description="Python FastAPI role in Austin office 5 days/week.",
            qualifications=["Required: Python, FastAPI"],
            work_arrangement="onsite",
            location="Austin, TX",
        )

        batch = relevance_service.evaluate_jobs_batch(
            profile_id=profile.profile_id, owner_id="local-default"
        )
        assert batch.evaluated_count == 5

        by_ext = {v.job.external_listing_id: v for v in batch.opportunities}
        assert by_ext["j-strong"].evaluation.category == "strong_match"
        assert any("unknown" in n.lower() for n in by_ext["j-strong"].evaluation.result.unverified_or_uncertain_requirements)
        assert len(by_ext["j-strong"].evaluation.result.dimensions) == 10

        assert by_ext["j-adjacent"].evaluation.category == "adjacent_opportunity"
        assert "django" in str(by_ext["j-adjacent"].evaluation.result.dimensions[2].matched_items).lower()

        assert by_ext["j-flex"].evaluation.category == "flexible_opportunity"
        assert by_ext["j-flex"].evaluation.result.trade_offs

        assert by_ext["j-stretch"].evaluation.category == "stretch_opportunity"
        assert len(by_ext["j-stretch"].evaluation.result.missing_required_qualifications) >= 2

        assert by_ext["j-onsite"].evaluation.category == "not_suitable"
        assert any("remote_only" in f for f in by_ext["j-onsite"].evaluation.result.hard_constraint_failures)

        # Unsuitable jobs excluded from default inbox listing, included only when requested
        _, counts, _, recommended = relevance_service.list_opportunities(
            profile_id=profile.profile_id, owner_id="local-default", include_unsuitable=False
        )
        assert counts["not_suitable"] == 1
        assert all(v.evaluation.category != "not_suitable" for v in recommended)
        assert len(recommended) == 4
    finally:
        storage.close()


def test_temporary_mode_expiration_restoration_and_revert(tmp_path: Path) -> None:
    storage, candidate_service, _, _, relevance_service = _build_services(tmp_path)
    try:
        profile = candidate_service.create_profile(
            owner_id="local-default",
            profile_data=CandidateProfileData(
                has_resume=False,
                preferences=EmploymentPreferences(remote_preference="remote_only"),
            ),
        )
        base_strat = relevance_service.update_strategy(
            profile_id=profile.profile_id,
            owner_id="local-default",
            payload=OpportunityStrategyInput(
                search_breadth="focused",
                experience_flexibility="exact",
                compensation_flexibility="non_negotiable_min",
                location_strategy="remote_only",
                career_direction="target_roles_priority",
                hard_constraints=HardConstraintFlags(
                    enforce_work_arrangement=True,
                    enforce_location=True,
                    enforce_compensation_floor=True,
                    enforce_employment_type=True,
                    enforce_mandatory_licenses_or_clearances=True,
                ),
            ),
            change_summary="Baseline focused strategy",
        )

        # Activate temporary mode with already-past expiry -> next get auto-restores!
        past_expiry = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        temp_strat = relevance_service.update_strategy(
            profile_id=profile.profile_id,
            owner_id="local-default",
            payload=OpportunityStrategyInput(
                search_breadth="focused",
                experience_flexibility="exact",
                compensation_flexibility="non_negotiable_min",
                location_strategy="remote_only",
                career_direction="target_roles_priority",
                hard_constraints=base_strat.hard_constraints,
                temporary_mode="return_to_employment",
                temporary_mode_expires_at=past_expiry,
                temporary_mode_reason="Short-term urgency",
            ),
        )
        assert temp_strat.temporary_mode == "return_to_employment"
        assert temp_strat.search_breadth == "expanded"
        # Hard constraints were NEVER silently relaxed
        assert temp_strat.hard_constraints.enforce_work_arrangement is True
        assert temp_strat.hard_constraints.enforce_compensation_floor is True
        assert temp_strat.previous_settings_snapshot is not None

        # Reading strategy triggers automatic restoration cleanly
        auto_restored = relevance_service.get_or_init_strategy(
            profile_id=profile.profile_id, owner_id="local-default"
        )
        assert auto_restored.temporary_mode == "none"
        assert auto_restored.search_breadth == "focused"
        assert auto_restored.experience_flexibility == "exact"
        assert auto_restored.compensation_flexibility == "non_negotiable_min"

        # Now activate future temporary mode and manually revert
        future_expiry = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()
        relevance_service.update_strategy(
            profile_id=profile.profile_id,
            owner_id="local-default",
            payload=OpportunityStrategyInput(
                search_breadth="focused",
                experience_flexibility="exact",
                compensation_flexibility="non_negotiable_min",
                location_strategy="remote_only",
                career_direction="target_roles_priority",
                hard_constraints=base_strat.hard_constraints,
                temporary_mode="temporary_broaden",
                temporary_mode_expires_at=future_expiry,
            ),
        )
        manually_reverted = relevance_service.revert_temporary_mode(
            profile_id=profile.profile_id, owner_id="local-default"
        )
        assert manually_reverted.temporary_mode == "none"
        assert manually_reverted.search_breadth == "focused"
        history = relevance_service.list_strategy_history(
            profile_id=profile.profile_id, owner_id="local-default"
        )
        assert len(history) >= 5
    finally:
        storage.close()


def test_api_feedback_staleness_and_reevaluation_flow(tmp_path: Path) -> None:
    storage, candidate_service, discovery_repo, discovery_service, relevance_service = _build_services(tmp_path)
    app = create_app(
        settings=Settings(_env_file=None, env="test"),
        database=storage,
        ai_provider=_BlockedGeminiProvider(),  # type: ignore[arg-type]
        candidate_service=candidate_service,
        discovery_service=discovery_service,
    )
    app.state.relevance_service = relevance_service

    profile = candidate_service.create_profile(
        owner_id="local-default",
        profile_data=CandidateProfileData(
            has_resume=False,
            skills=[SkillEntry(name="Python", years_used=4.0)],
            target_roles=[TargetRoleEntry(title="Backend Engineer", priority="primary")],
        ),
    )
    job = _seed_job(
        discovery_repo,
        external_id="api-j1",
        employer_name="LocalFirst Co",
        title="Backend Engineer",
        description="Python FastAPI backend engineering role.",
        qualifications=["Required: Python"],
        work_arrangement="remote",
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        # 1. Batch evaluate via HTTP API
        eval_res = client.post(f"/api/v1/profiles/{profile.profile_id}/opportunities/evaluate", json={})
        assert eval_res.status_code == 200
        initial_opp = eval_res.json()["opportunities"][0]
        base_score = initial_opp["composite_score"]
        assert initial_opp["is_stale"] is False

        # 2. Record positive feedback & check ranking boost without changing evidence
        fb_res = client.post(
            f"/api/v1/profiles/{profile.profile_id}/opportunities/{job.job_id}/feedback",
            json={"feedback_type": "save_for_later", "note": "Great local-first mission"},
        )
        assert fb_res.status_code == 201
        fb_id = fb_res.json()["feedback"]["feedback_id"]
        assert fb_res.json()["opportunity"]["feedback_adjustment"] > 0
        assert fb_res.json()["opportunity"]["composite_score"] >= base_score

        # 3. Reverse feedback -> restores score cleanly
        rev_res = client.post(f"/api/v1/profiles/{profile.profile_id}/feedback/{fb_id}/reverse")
        assert rev_res.status_code == 200
        assert rev_res.json()["feedback"]["is_active"] is False
        assert rev_res.json()["opportunity"]["feedback_adjustment"] == 0.0

        # 4. Update profile -> coordinator automatically refreshes evaluations to stay fresh
        patch_res = client.patch(
            f"/api/v1/profiles/{profile.profile_id}",
            json={
                "profile": {"skills": [{"name": "Python", "years_used": 5.0}, {"name": "FastAPI", "years_used": 3.0}]},
                "change_reason": "Added FastAPI",
            },
        )
        assert patch_res.status_code == 200

        stale_list = client.get(
            f"/api/v1/profiles/{profile.profile_id}/opportunities?stale_only=true"
        )
        assert stale_list.status_code == 200
        assert stale_list.json()["stale_count"] == 0

        # 5. Re-evaluate stale-only -> skips fresh since coordinator already updated it
        reeval_res = client.post(
            f"/api/v1/profiles/{profile.profile_id}/opportunities/evaluate",
            json={"stale_only": True},
        )
        assert reeval_res.status_code == 200
        assert reeval_res.json()["evaluated_count"] == 0
        assert reeval_res.json()["skipped_fresh_count"] == 1
        fresh_detail = client.get(
            f"/api/v1/profiles/{profile.profile_id}/opportunities/{job.job_id}"
        )
        assert fresh_detail.status_code == 200
        assert fresh_detail.json()["is_stale"] is False


def test_logging_redacts_sensitive_relevance_fields() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="pursue_api.domain.relevance",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Evaluating opportunity",
        args=(),
        exc_info=None,
    )
    record.profile_id = "prof-1"
    record.explanation = "Secret match details"
    record.feedback_note = "Do not leak candidate note"
    formatted = formatter.format(record)
    assert "prof-1" in formatted
    assert "Secret match details" not in formatted
    assert "Do not leak candidate note" not in formatted
