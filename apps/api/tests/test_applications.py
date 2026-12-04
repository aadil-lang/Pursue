"""Deterministic tests for Task 10: Application Intelligence & Preparation."""

from __future__ import annotations

import io
import ipaddress
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

import fitz
import httpx
from docx import Document
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.integrations.ai.credentials import InMemoryTestAICredentialStore
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
from pursue_api.domain.applications import ClaimTraceRecord, validate_material_claims
from pursue_api.domain.application_service import ApplicationPreparationService
from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfileService,
    CareerGoalEntry,
    EvidenceCreateInput,
    ProfessionalIdentity,
    ProjectEntry,
    SkillEntry,
    TargetRoleEntry,
    WorkExperienceEntry,
)
from pursue_api.domain.decision_service import OpportunityDecisionService
from pursue_api.domain.discovery import CrawlRunRecord, ExtractedJobListing, RegisteredSource
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_intelligence import EmployerEvidenceRecord
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.integrations.ai.base import ModelTier, StructuredGenerationResult
from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.main import create_app
from pursue_api.persistence.application_repository import SQLCipherApplicationRepository
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.decision_repository import SQLCipherDecisionRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _StubAppGenAIModels:
    """Stub Google GenAI client models returning JSON with one grounded and one hallucinated claim."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def get(self, *, model: str) -> dict[str, str]:
        return {"name": model}

    def generate_content(self, *, model: str, contents: str, config) -> object:
        self.calls.append({"model": model, "contents": contents})
        payload = {
            "tailored_summary": "Senior Python Engineer experienced in FastAPI and SQLite.",
            "tailored_resume_markdown": "# Resume\n- Built Python FastAPI APIs\n- Managed 500 Kubernetes clusters (hallucinated 500)",
            "cover_letter_text": "Dear PrivacyCo, I built Python FastAPI services matching your documented backend focus.",
            "material_claims": [
                "Built Python FastAPI APIs",
                "Managed 500 Kubernetes clusters saving 85%",
            ],
        }
        return type("Resp", (), {"text": json.dumps(payload)})()


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


def _seed_discovery_job(disc_repo: SQLCipherDiscoveryRepository, *, owner_id: str = "local-default") -> str:
    now = datetime.now(timezone.utc).isoformat()
    src_id = str(uuid.uuid4())
    src = RegisteredSource(
        source_id=src_id,
        owner_id=owner_id,
        adapter_type="greenhouse",
        employer_name="PrivacyCo",
        board_identifier="privacyco",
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
                external_listing_id="app-j1",
                employer_name="PrivacyCo",
                title="Senior Python Backend Engineer",
                description="Design FastAPI endpoints and encrypted SQLite data pipelines.",
                responsibilities=["Build Python FastAPI services and encrypted persistence"],
                qualifications=["Required: Python, FastAPI, SQLite"],
                location="Remote",
                work_arrangement="remote",
                application_url="https://boards.greenhouse.io/privacyco/jobs/1",
            )
        ],
        page_structure_fingerprint="fp-app",
        now=now,
    )
    return disc_repo.list_jobs(owner_id=owner_id, source_id=src_id)[0].job_id


def test_claim_validator_detects_hallucinations_altered_metrics_and_ai_unverified() -> None:
    profile = CandidateProfileData(
        identity=ProfessionalIdentity(headline="Backend Engineer", years_of_experience=5.0),
        skills=[
            SkillEntry(name="Python", years_used=5.0),
            SkillEntry(name="Kubernetes", years_used=1.0),  # Only unverified AI evidence below!
        ],
        work_experience=[
            WorkExperienceEntry(
                title="Backend Engineer",
                organization="DataVault",
                start_date="2021-01",
                end_date="2026-01",
                achievements=["Built Python APIs reducing latency by 25%"],
            )
        ],
    )
    ev_verified = EvidenceCreateInput(
        attribute_path="work_experience[0]",
        claim="Built Python APIs reducing latency by 25%",
        value="25%",
        source_type="user_provided",
        verification_status="confirmed",
    )
    from pursue_api.domain.candidate import EvidenceRecord

    ev_records = [
        EvidenceRecord(
            evidence_id="ev-ok",
            profile_id="p1",
            owner_id="local-default",
            attribute_path=ev_verified.attribute_path,
            claim=ev_verified.claim,
            value=ev_verified.value,
            source_type="user_provided",
            source_reference=None,
            supporting_excerpt=None,
            confidence=0.95,
            verification_status="confirmed",
            supersedes_evidence_id=None,
            resolution_note=None,
            created_at="2026-12-04T00:00:00Z",
            updated_at="2026-12-04T00:00:00Z",
        ),
        EvidenceRecord(
            evidence_id="ev-ai",
            profile_id="p1",
            owner_id="local-default",
            attribute_path="skills[1]",
            claim="Kubernetes orchestration",
            value="Kubernetes",
            source_type="ai_inferred",
            source_reference="batch-1",
            supporting_excerpt="container",
            confidence=0.45,
            verification_status="unverified",
            supersedes_evidence_id=None,
            resolution_note=None,
            created_at="2026-12-04T00:00:00Z",
            updated_at="2026-12-04T00:00:00Z",
        ),
    ]

    claims, warnings = validate_material_claims(
        claims_to_check=[
            ClaimTraceRecord(
                claim_text="Built Python APIs reducing latency by 25%",
                source_attribute_path="work_experience[0]",
                source_evidence_id="ev-ok",
            ),
            ClaimTraceRecord(
                claim_text="Single-handedly scaled Kubernetes clusters reducing latency by 99% in 2019",
            ),
        ],
        profile=profile,
        evidence_records=ev_records,
    )
    assert claims[0].validation_flags == []
    assert "modified_date_title_or_metric" in claims[1].validation_flags
    assert "materially_exceeds_source" in claims[1].validation_flags
    assert "unverified_ai_inferred" in claims[1].validation_flags
    assert warnings


def test_local_prep_approval_gate_export_integrity_and_gemini_consent(tmp_path: Path) -> None:
    stub_models = _StubAppGenAIModels()
    cred_store = InMemoryTestAICredentialStore(
        env="test",
        initial_key=SecretStr("AIzaFakeUnitTestKey123"),
    )
    mock_gemini = GeminiProviderAdapter(
        credential_store=cred_store,
        client_factory=lambda key, timeout: type("Client", (), {"models": stub_models})(),
        sleep_fn=lambda _: None,
    )

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jobs": []})

    storage = SQLiteStorageBoundary(
        str(tmp_path / "app_prep.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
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
        ai_provider=mock_gemini,
        ai_credential_store=cred_store,
        discovery_service=disc_svc,
    )

    with TestClient(
        app,
        headers={
            "Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"
        },
    ) as client:
        # 1. Create candidate profile with PII, verified experience, project, and unverified AI skill
        prof_res = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": True,
                    "identity": {
                        "headline": "Senior Python Engineer",
                        "summary": "Builds encrypted local software.",
                    },
                    "skills": [
                        {"name": "Python", "years_used": 6.0},
                        {"name": "FastAPI", "years_used": 4.0},
                        {"name": "Rust", "years_used": 1.0},
                    ],
                    "work_experience": [
                        {
                            "title": "Senior Backend Engineer",
                            "organization": "LocalVault",
                            "start_date": "2020-01",
                            "end_date": "2026-01",
                            "achievements": ["Built Python FastAPI endpoints and encrypted persistence"],
                        }
                    ],
                    "projects": [
                        {
                            "title": "CipherStore",
                            "summary": "Local-first encrypted persistence layer",
                            "technologies": ["Python", "SQLite"],
                        }
                    ],
                    "target_roles": [{"title": "Senior Python Backend Engineer", "priority": "primary"}],
                    "career_goals": [{"description": "Lead privacy-preserving engineering systems"}],
                },
                "evidence": [
                    {
                        "attribute_path": "work_experience[0]",
                        "claim": "Built Python FastAPI endpoints and encrypted persistence",
                        "value": "Senior Backend Engineer",
                        "source_type": "user_provided",
                        "verification_status": "confirmed",
                    },
                    {
                        "attribute_path": "skills[2]",
                        "claim": "Rust programming",
                        "value": "Rust",
                        "source_type": "ai_inferred",
                        "verification_status": "unverified",
                    },
                ],
            },
        )
        assert prof_res.status_code == 201
        pid = prof_res.json()["profile_id"]

        job_id = _seed_discovery_job(disc_repo)
        original_resume = "Jane Doe\njane@example.com\n+1 555-010-9999\nSenior Backend Engineer at LocalVault (2020-01 - 2026-01)"

        # Add documented official employer evidence for PrivacyCo cover letter grounding
        client.post("/api/v1/employers/resolve")
        emp_id = client.get("/api/v1/employers").json()["employers"][0]["employer_id"]
        emp_repo = SQLCipherEmployerRepository(storage)
        emp_repo.add_evidence(
            [
                EmployerEvidenceRecord(
                    evidence_id=str(uuid.uuid4()),
                    employer_id=emp_id,
                    owner_id="local-default",
                    field_name="overview",
                    claim="Official site overview: PrivacyCo builds local-first security software.",
                    value_text="PrivacyCo builds local-first security software.",
                    source_url="https://privacyco.example/",
                    source_type="official_website",
                    retrieved_at=datetime.now(timezone.utc).isoformat(),
                    excerpt="PrivacyCo builds local-first security software.",
                    confidence=0.95,
                    verification_status="verified_official",
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
            ]
        )

        # 2. Open Application Workspace with immutable original resume reference
        ws_res = client.post(
            f"/api/v1/profiles/{pid}/applications",
            json={
                "job_id": job_id,
                "original_resume_reference": "ext-resume-1",
                "original_resume_text": original_resume,
            },
        )
        assert ws_res.status_code == 201
        prep_id = ws_res.json()["prep_id"]
        assert ws_res.json()["status"] == "draft"

        # 3. Generate local tailored resume + cover letter -> starts unapproved, preserves dates/titles
        r1 = client.post(f"/api/v1/profiles/{pid}/applications/{prep_id}/resume/generate")
        assert r1.status_code == 200
        rv = r1.json()["resume_versions"][0]
        assert rv["review_status"] == "pending"
        assert "2020-01 - 2026-01" in rv["rendered_text"]
        assert "Senior Backend Engineer | LocalVault" in rv["rendered_text"]
        assert any("unverified AI-inferred" in w for w in rv["warnings"])
        # Original resume remained untouched!
        assert r1.json()["original_resume_text"] == original_resume

        # Candidate edits resume text with an unsupported number -> flagged automatically!
        edit_r = client.patch(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/resume/{rv['version_id']}/review",
            json={
                "edited_rendered_text": "Built Python FastAPI endpoints boosting throughput by 420%",
                "change_decisions": {rv["proposed_changes"][0]["change_id"]: "accepted"},
            },
        )
        assert edit_r.status_code == 200
        assert any("420%" in w for w in edit_r.json()["resume_versions"][0]["warnings"])

        # Restore verified tailored resume draft as v2 cleanly before approval
        r2 = client.post(f"/api/v1/profiles/{pid}/applications/{prep_id}/resume/generate")
        assert r2.status_code == 200
        assert len(r2.json()["resume_versions"]) == 2

        cov = client.post(f"/api/v1/profiles/{pid}/applications/{prep_id}/cover-letter/generate")
        assert cov.status_code == 200
        assert "LocalVault" in cov.json()["cover_letter_versions"][0]["letter_text"]

        # 4. Compensation & Availability question detects missing fields instead of guessing
        q_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/questions/answer",
            json={
                "question_type": "compensation_and_availability",
                "question_prompt": "What is your expected salary and earliest start date?",
            },
        )
        assert q_res.status_code == 200
        q_item = q_res.json()["question_responses"][0]
        assert len(q_item["missing_information"]) == 2
        assert "MISSING PROFILE DETAILS" in q_item["answer_text"]

        # 5. Export BLOCKED until candidate explicitly approves
        blocked_exp = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/export",
            json={"export_format": "pdf"},
        )
        assert blocked_exp.status_code == 422
        assert blocked_exp.json()["error"]["code"] == "approval_required"

        # 6. Consented Gemini generation reuses Task 6 PII scrub + single-use token + claim validator
        prev_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/ai/preview",
            json={"include_original_resume": True},
        )
        assert prev_res.status_code == 200
        prev = prev_res.json()
        assert "jane@example.com" not in prev["outbound_text"]
        assert "555-010-9999" not in prev["outbound_text"]
        assert "[REDACTED_EMAIL]" in prev["outbound_text"]

        # Unconsented or tampered hash fails cleanly!
        bad_ai = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/ai/generate",
            json={
                "consent_granted": True,
                "consent_token": prev["consent_token"],
                "outbound_text": prev["outbound_text"] + " tampered",
                "included_context": prev["included_context"],
            },
        )
        assert bad_ai.status_code == 403

        # Re-preview and execute valid consented generation -> hallucinated '500'/'85%' flagged!
        prev_2 = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/ai/preview",
            json={"include_original_resume": False},
        ).json()
        good_ai = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/ai/generate",
            json={
                "consent_granted": True,
                "consent_token": prev_2["consent_token"],
                "outbound_text": prev_2["outbound_text"],
                "included_context": prev_2["included_context"],
                "model_tier": prev_2["model_tier"],
            },
        )
        assert good_ai.status_code == 200
        ai_resume = good_ai.json()["resume_versions"][0]
        assert ai_resume["generation_mode"] == "gemini_consented"
        assert ai_resume["review_status"] == "pending"
        assert any("500" in w or "85%" in w for w in ai_resume["warnings"])

        # 7. Explicit approval unlocks PDF & DOCX exports and confirms submission manually
        app_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/approve",
            json={"acknowledge_warnings": True},
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "approved"

        pdf_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/export",
            json={"export_format": "pdf"},
        )
        assert pdf_res.status_code == 200
        assert pdf_res.headers["content-type"].startswith("application/pdf")
        parsed_pdf = fitz.open(stream=pdf_res.content, filetype="pdf")
        assert parsed_pdf.page_count >= 1
        assert "PrivacyCo" in parsed_pdf[0].get_text()
        parsed_pdf.close()

        docx_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/export",
            json={"export_format": "docx"},
        )
        assert docx_res.status_code == 200
        parsed_docx = Document(io.BytesIO(docx_res.content))
        assert any("PrivacyCo" in p.text for p in parsed_docx.paragraphs)

        sub_res = client.post(
            f"/api/v1/profiles/{pid}/applications/{prep_id}/confirm-submitted",
            json={"note": "Submitted on company Greenhouse portal"},
        )
        assert sub_res.status_code == 200
        assert sub_res.json()["status"] == "submitted_externally"
        assert sub_res.json()["original_resume_text"] == original_resume

        # 8. Owner isolation blocks other owner headers
        iso_res = client.get(
            f"/api/v1/profiles/{pid}/applications/{prep_id}",
            headers={"X-Owner-ID": "other-owner"},
        )
        assert iso_res.status_code == 404


def test_pdf_export_wraps_long_lines_tokens_and_spans_multiple_pages() -> None:
    from pursue_api.domain.applications import render_approved_export_bytes

    long_paragraph = (
        "Architected and delivered an end-to-end encrypted persistence subsystem utilizing SQLCipher, "
        "OS keyring key provisioning, forward-only deterministic schema migrations, strict validation guards, "
        "and reproducible contract schemas that eliminated plaintext exposure across every application boundary END_OF_PARAGRAPH_MARKER."
    )
    long_token = "VERY_LONG_UNBROKEN_TOKEN_" + ("ABC123_" * 22) + "FINAL_TOKEN_TAIL"
    many_qa = [
        (f"Question {i}: Describe reliability trade-off #{i}", f"Answer {i}: {long_paragraph}")
        for i in range(1, 22)
    ]

    pdf_bytes = render_approved_export_bytes(
        export_format="pdf",
        job_title="Principal Distributed Systems Engineer",
        employer_name="WrapCo",
        resume_text=f"Summary line\n\n{long_paragraph}\n\nReference: {long_token}",
        cover_letter_text=long_paragraph,
        question_answers=many_qa,
    )

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        assert doc.page_count >= 2
        extracted_all = "\n".join(page.get_text() for page in doc)
        normalized = "".join(extracted_all.split())
        assert "END_OF_PARAGRAPH_MARKER" in extracted_all
        assert "eliminatedplaintextexposureacrosseveryapplicationboundary" in normalized
        assert long_token in normalized
    finally:
        doc.close()
