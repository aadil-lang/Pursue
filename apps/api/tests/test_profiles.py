"""Tests for Candidate Intelligence Profile, evidence provenance, versioning, and isolation."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import DomainValidationError
from pursue_api.domain.candidate import (
    CandidateProfilePatch,
    CandidateProfileService,
    EvidenceCreateInput,
    ProfessionalIdentity,
)
from pursue_api.main import create_app
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


def test_create_partial_profile_without_resume_or_work_experience(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/v1/profiles",
        json={
            "profile": {
                "has_resume": False,
                "identity": {
                    "headline": "Aspiring Data Engineer",
                    "has_formal_work_experience": False,
                },
                "projects": [
                    {
                        "title": "Synthetic ETL Sandbox",
                        "role": "Solo Builder",
                        "summary": "Built a local CSV-to-SQLite pipeline.",
                        "outcomes": ["Processed 50k synthetic rows locally"],
                        "technologies": ["Python", "SQLite"],
                    }
                ],
                "target_roles": [{"title": "Junior Data Engineer", "priority": "primary"}],
                "preferences": {"remote_preference": "hybrid"},
            },
            "change_reason": "Conversational intake without resume",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body["current_version"] == 1
    assert body["profile"]["has_resume"] is False
    assert body["profile"]["work_experience"] == []
    assert body["profile"]["identity"]["has_formal_work_experience"] is False
    assert body["profile"]["projects"][0]["title"] == "Synthetic ETL Sandbox"
    assert body["profile"]["compensation"]["period"] == "unknown"

    fetched = client.get(f"/api/v1/profiles/{body['profile_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["profile_id"] == body["profile_id"]


def test_partial_updates_preserve_unrelated_fields_and_version_history(
    client: TestClient,
) -> None:
    create_res = client.post(
        "/api/v1/profiles",
        json={
            "profile": {
                "identity": {
                    "headline": "Backend Developer",
                    "summary": "Builds resilient Python APIs.",
                    "years_of_experience": 4.0,
                },
                "skills": [
                    {"name": "Python", "category": "language", "proficiency": "advanced"}
                ],
            },
            "evidence": [
                {
                    "attribute_path": "skills[python]",
                    "claim": "Advanced Python capability",
                    "value": "advanced",
                    "source_type": "user_provided",
                    "confidence": 0.95,
                }
            ],
        },
    )
    assert create_res.status_code == 201
    profile_id = create_res.json()["profile_id"]

    # Update only identity.headline -> identity.summary and skills must remain intact.
    patch_res = client.patch(
        f"/api/v1/profiles/{profile_id}",
        json={
            "profile": {
                "identity": {"headline": "Senior Backend Engineer"},
            },
            "change_reason": "Refined headline",
        },
    )
    assert patch_res.status_code == 200
    patched = patch_res.json()
    assert patched["current_version"] == 2
    assert patched["profile"]["identity"]["headline"] == "Senior Backend Engineer"
    assert patched["profile"]["identity"]["summary"] == "Builds resilient Python APIs."
    assert patched["profile"]["identity"]["years_of_experience"] == 4.0
    assert len(patched["profile"]["skills"]) == 1
    assert patched["profile"]["skills"][0]["name"] == "Python"
    assert patched["traceability"][0]["attribute_path"] == "skills[python]"

    versions_res = client.get(f"/api/v1/profiles/{profile_id}/versions")
    assert versions_res.status_code == 200
    versions = versions_res.json()["versions"]
    assert len(versions) == 2
    assert versions[0]["version_number"] == 1
    assert versions[0]["profile"]["identity"]["headline"] == "Backend Developer"
    assert versions[1]["version_number"] == 2
    assert versions[1]["profile"]["identity"]["headline"] == "Senior Backend Engineer"
    assert versions[1]["changed_attributes"] == ["identity.headline"]


def test_ai_inferred_cannot_start_confirmed_and_requires_explicit_review(
    client: TestClient,
) -> None:
    create_res = client.post("/api/v1/profiles", json={})
    profile_id = create_res.json()["profile_id"]

    # Attempting to record AI-inferred claim directly as confirmed must fail.
    invalid_ai_res = client.post(
        f"/api/v1/profiles/{profile_id}/evidence",
        json={
            "attribute_path": "skills[kubernetes]",
            "claim": "Inferred Kubernetes experience",
            "value": "intermediate",
            "source_type": "ai_inferred",
            "verification_status": "confirmed",
            "confidence": 0.72,
        },
    )
    assert invalid_ai_res.status_code == 422
    assert invalid_ai_res.json()["error"]["code"] == "ai_inference_cannot_auto_confirm"

    # Valid AI-inferred claim enters as unverified.
    ai_res = client.post(
        f"/api/v1/profiles/{profile_id}/evidence",
        json={
            "attribute_path": "skills[kubernetes]",
            "claim": "Inferred Kubernetes experience",
            "value": "intermediate",
            "source_type": "ai_inferred",
            "source_reference": "synthetic-inference-01",
            "supporting_excerpt": "Mentioned container orchestration.",
            "confidence": 0.72,
        },
    )
    assert ai_res.status_code == 201
    ev = ai_res.json()
    assert ev["source_type"] == "ai_inferred"
    assert ev["verification_status"] == "unverified"

    # Explicit user confirmation transitions verification_status while preserving origin.
    confirm_res = client.post(
        f"/api/v1/profiles/{profile_id}/evidence/{ev['evidence_id']}/review",
        json={
            "verification_status": "confirmed",
            "resolution_note": "Candidate confirmed production cluster usage.",
        },
    )
    assert confirm_res.status_code == 200
    confirmed = confirm_res.json()
    assert confirmed["source_type"] == "ai_inferred"
    assert confirmed["verification_status"] == "confirmed"
    assert (
        confirmed["resolution_note"]
        == "Candidate confirmed production cluster usage."
    )


def test_conflicting_evidence_is_preserved_and_reviewable(client: TestClient) -> None:
    create_res = client.post("/api/v1/profiles", json={})
    profile_id = create_res.json()["profile_id"]

    ev1 = client.post(
        f"/api/v1/profiles/{profile_id}/evidence",
        json={
            "attribute_path": "preferences.remote_preference",
            "claim": "Prefers remote work",
            "value": "remote_only",
            "source_type": "resume",
            "source_reference": "resume-extract-1",
            "supporting_excerpt": "Seeking remote roles",
            "confidence": 0.8,
        },
    )
    ev2 = client.post(
        f"/api/v1/profiles/{profile_id}/evidence",
        json={
            "attribute_path": "preferences.remote_preference",
            "claim": "Open to hybrid roles",
            "value": "hybrid",
            "source_type": "user_provided",
            "confidence": 0.95,
        },
    )
    assert ev1.status_code == 201
    assert ev2.status_code == 201

    evidence_list = client.get(
        f"/api/v1/profiles/{profile_id}/evidence",
        params={"conflicts_only": "true"},
    )
    assert evidence_list.status_code == 200
    payload = evidence_list.json()
    assert payload["conflicting_attribute_paths"] == ["preferences.remote_preference"]
    assert len(payload["records"]) == 2

    # Reject outdated resume claim; both records stay in history, conflict resolves.
    reject_res = client.post(
        f"/api/v1/profiles/{profile_id}/evidence/{ev1.json()['evidence_id']}/review",
        json={
            "verification_status": "rejected",
            "resolution_note": "Outdated resume line.",
        },
    )
    assert reject_res.status_code == 200

    after_reject = client.get(f"/api/v1/profiles/{profile_id}/evidence")
    assert after_reject.status_code == 200
    assert len(after_reject.json()["records"]) == 2
    assert after_reject.json()["conflicting_attribute_paths"] == []


def test_transaction_rollback_on_update_failure(tmp_path: Path) -> None:
    db_file = tmp_path / "rollback.db"
    storage = SQLiteStorageBoundary(
        str(db_file), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    repo = SQLCipherCandidateRepository(storage)
    service = CandidateProfileService(repo)

    created = service.create_profile(
        owner_id="owner-1",
        profile_data=None,
    )

    # Attempt update referencing a non-existent supersedes_evidence_id mid-transaction.
    with pytest.raises(DomainValidationError):
        service.update_profile(
            profile_id=created.profile_id,
            owner_id="owner-1",
            patch=CandidateProfilePatch(
                identity=ProfessionalIdentity(headline="Should Roll Back")
            ),
            evidence_items=[
                EvidenceCreateInput(
                    attribute_path="identity.headline",
                    claim="Rollback test claim",
                    value="Should Roll Back",
                    source_type="user_provided",
                    supersedes_evidence_id="nonexistent-evidence-id",
                )
            ],
        )

    # Profile version and headline must remain untouched at version 1.
    reloaded = service.get_profile(profile_id=created.profile_id, owner_id="owner-1")
    assert reloaded.current_version == 1
    assert reloaded.profile.identity.headline is None
    assert len(service.get_version_history(profile_id=created.profile_id, owner_id="owner-1")) == 1
    storage.close()


def test_encrypted_persistence_across_restarts(tmp_path: Path) -> None:
    db_file = tmp_path / "restart.db"
    shared_key_provider = InMemoryTestKeyProvider(env="test")
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(db_file),
    )

    app1 = create_app(settings=settings, key_provider=shared_key_provider)
    with TestClient(app1, headers={"Authorization": f"Bearer {app1.state.api_token_store.get_token().get_secret_value()}"}) as client1:
        res = client1.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "identity": {"headline": "Persistent Synthetic Profile"},
                },
                "evidence": [
                    {
                        "attribute_path": "identity.headline",
                        "claim": "Synthetic headline",
                        "value": "Persistent Synthetic Profile",
                        "source_type": "user_provided",
                    }
                ],
            },
        )
        assert res.status_code == 201
        profile_id = res.json()["profile_id"]

    # Confirm the persisted DB file cannot be opened by unencrypted sqlite3.
    plain = sqlite3.connect(str(db_file))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plain.execute("SELECT * FROM candidate_profiles;").fetchall()
    finally:
        plain.close()

    # Restart app with same encrypted database and key provider.
    app2 = create_app(settings=settings, key_provider=shared_key_provider)
    with TestClient(app2, headers={"Authorization": f"Bearer {app2.state.api_token_store.get_token().get_secret_value()}"}) as client2:
        fetched = client2.get(f"/api/v1/profiles/{profile_id}")
        assert fetched.status_code == 200
        assert (
            fetched.json()["profile"]["identity"]["headline"]
            == "Persistent Synthetic Profile"
        )
        ev = client2.get(f"/api/v1/profiles/{profile_id}/evidence")
        assert ev.status_code == 200
        assert len(ev.json()["records"]) == 1


def test_owner_isolation_blocks_cross_tenant_access(client: TestClient) -> None:
    create_res = client.post(
        "/api/v1/profiles",
        headers={"X-Owner-ID": "owner-alpha"},
        json={"profile": {"identity": {"headline": "Owner Alpha"}}},
    )
    assert create_res.status_code == 201
    profile_id = create_res.json()["profile_id"]

    # Different owner cannot read, update, review evidence, or view versions.
    other_headers = {"X-Owner-ID": "owner-beta"}
    assert client.get(f"/api/v1/profiles/{profile_id}", headers=other_headers).status_code == 404
    assert (
        client.patch(
            f"/api/v1/profiles/{profile_id}",
            headers=other_headers,
            json={"profile": {"identity": {"headline": "Hijack"}}},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/profiles/{profile_id}/evidence", headers=other_headers
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/profiles/{profile_id}/versions", headers=other_headers
        ).status_code
        == 404
    )


def test_profile_operations_do_not_log_sensitive_candidate_data(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "logging.db"),
    )
    app = create_app(settings=settings)

    with caplog.at_level(logging.INFO, logger="pursue_api"):
        with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
            res = client.post(
                "/api/v1/profiles",
                json={
                    "profile": {
                        "identity": {
                            "headline": "SYNTHETIC_HEADLINE_SECRET_999",
                            "summary": "SYNTHETIC_SUMMARY_SECRET_888",
                        },
                        "compensation": {
                            "currency": "USD",
                            "min_amount": 185000,
                            "period": "annual",
                        },
                    },
                    "evidence": [
                        {
                            "attribute_path": "identity.summary",
                            "claim": "SYNTHETIC_CLAIM_SECRET_777",
                            "value": "SYNTHETIC_SUMMARY_SECRET_888",
                            "source_type": "user_provided",
                            "supporting_excerpt": "SYNTHETIC_EXCERPT_SECRET_666",
                        }
                    ],
                },
            )
            assert res.status_code == 201

    combined_logs = "\n".join(
        f"{rec.getMessage()} {vars(rec)}" for rec in caplog.records
    )
    assert "SYNTHETIC_HEADLINE_SECRET_999" not in combined_logs
    assert "SYNTHETIC_SUMMARY_SECRET_888" not in combined_logs
    assert "SYNTHETIC_CLAIM_SECRET_777" not in combined_logs
    assert "SYNTHETIC_EXCERPT_SECRET_666" not in combined_logs
    assert "185000" not in combined_logs


def test_list_profiles_and_list_entry_add_edit_remove_preserve_versions(
    client: TestClient,
) -> None:
    empty_list = client.get("/api/v1/profiles")
    assert empty_list.status_code == 200
    assert empty_list.json() == {"profiles": []}

    created = client.post(
        "/api/v1/profiles",
        json={
            "profile": {
                "identity": {"headline": "Platform Engineer"},
                "skills": [
                    {"id": "skill-1", "name": "Python", "proficiency": "intermediate"}
                ],
            }
        },
    )
    assert created.status_code == 201
    profile_id = created.json()["profile_id"]

    listed = client.get("/api/v1/profiles")
    assert listed.status_code == 200
    assert len(listed.json()["profiles"]) == 1
    assert listed.json()["profiles"][0]["profile_id"] == profile_id

    # Add a second skill and update the first skill.
    updated = client.patch(
        f"/api/v1/profiles/{profile_id}",
        json={
            "profile": {
                "skills": [
                    {"id": "skill-1", "name": "Python", "proficiency": "advanced"},
                    {"id": "skill-2", "name": "TypeScript", "proficiency": "intermediate"},
                ]
            },
            "change_reason": "Updated and added skills",
        },
    )
    assert updated.status_code == 200
    assert len(updated.json()["profile"]["skills"]) == 2
    assert updated.json()["profile"]["identity"]["headline"] == "Platform Engineer"

    # Remove the first skill; identity and remaining skill remain intact.
    removed = client.patch(
        f"/api/v1/profiles/{profile_id}",
        json={
            "profile": {
                "skills": [
                    {"id": "skill-2", "name": "TypeScript", "proficiency": "intermediate"},
                ]
            },
            "change_reason": "Removed skill-1",
        },
    )
    assert removed.status_code == 200
    assert len(removed.json()["profile"]["skills"]) == 1
    assert removed.json()["profile"]["skills"][0]["id"] == "skill-2"
    assert removed.json()["current_version"] == 3


def test_resume_extraction_can_be_linked_without_overwriting_profile_fields(
    client: TestClient,
) -> None:
    import fitz

    created = client.post(
        "/api/v1/profiles",
        json={"profile": {"identity": {"headline": "Existing Headline"}}},
    )
    assert created.status_code == 201
    profile_id = created.json()["profile_id"]

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Synthetic Resume Content For Manual Review")
    pdf_bytes = doc.tobytes()

    extract_res = client.post(
        "/api/v1/resumes/extract",
        files={"file": ("synthetic.pdf", pdf_bytes, "application/pdf")},
    )
    assert extract_res.status_code == 200
    extraction_id = extract_res.json()["extraction_id"]

    link_res = client.patch(
        f"/api/v1/profiles/{profile_id}",
        json={
            "profile": {"has_resume": True},
            "evidence": [
                {
                    "attribute_path": "has_resume",
                    "claim": "Candidate uploaded and reviewed a local resume document",
                    "value": "synthetic.pdf",
                    "source_type": "resume",
                    "source_reference": extraction_id,
                    "verification_status": "unverified",
                }
            ],
            "change_reason": "Linked local resume extraction",
            "source_type": "resume",
        },
    )
    assert link_res.status_code == 200
    linked = link_res.json()
    assert linked["profile"]["has_resume"] is True
    assert linked["profile"]["identity"]["headline"] == "Existing Headline"

    ev_res = client.get(f"/api/v1/profiles/{profile_id}/evidence")
    assert ev_res.status_code == 200
    assert ev_res.json()["records"][0]["source_reference"] == extraction_id
    assert ev_res.json()["records"][0]["verification_status"] == "unverified"
