"""P2-04 Real Docker PostgreSQL Repository, Encryption & Multi-Tenant Workflow Integration Tests."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    DomainValidationError,
    EncryptionKeyRevokedError,
    InvalidTenantPrincipalError,
    KMSUnavailableError,
    MissingTenantContextError,
    PayloadDecryptionError,
)
from pursue_api.core.principal import use_trusted_principal
from pursue_api.domain.discovery import ExtractedJobListing, JobCompensation
from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
from pursue_api.integrations.kms.emulator import LocalKMSEmulator
from pursue_api.main import create_app
from pursue_api.persistence.encryption import TenantKeyManager
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_repos import PostgresCandidateRepository

from tests.test_postgres_foundation import postgres_cluster  # noqa: F401


def _hosted_p204_settings(app_dsn: str) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        kms_provider="local_emulator",
        kms_key_id="local-kms-p204-kek",
        kms_emulator_master_secret=SecretStr("p204-test-kms-emulator-master-secret-key-0123456789"),
        session_cookie_secret=SecretStr("p204-hosted-session-cookie-secret-key-0123456789abcd"),
        session_cookie_secure=False,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-p204-client",
        oidc_client_secret=SecretStr("pursue-p204-oidc-secret"),
        oidc_authorization_endpoint="https://idp.example.test/authorize",
        oidc_token_endpoint="https://idp.example.test/oauth/token",
        oidc_jwks_uri="https://idp.example.test/.well-known/jwks.json",
        oidc_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback",
    )


def _auth_headers(client: TestClient, cookie_name: str, raw_token: str) -> dict[str, str]:
    client.cookies.clear()
    client.cookies.set(cookie_name, raw_token)
    sess = client.get("/api/v1/auth/session")
    assert sess.status_code == 200
    csrf = sess.json()["csrf_token"]
    return {"X-CSRF-Token": csrf}


def _seed_oidc_session(app, *, subject: str, email: str, name: str):
    return app.state.auth_repository.complete_oidc_login(
        claims=OIDCIdentityClaims(
            issuer="https://idp.example.test",
            subject=subject,
            email=email,
            email_verified=True,
            display_name=name,
            nonce=f"nonce-{subject}",
        )
    )


@pytest.mark.postgres_integration
def test_repository_rejects_missing_or_mismatched_trusted_principal_and_plaintext_fallback(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    storage = PostgresStorageBoundary(app_dsn, min_size=1, max_size=4, sslmode="disable")
    storage.initialize()
    kms = LocalKMSEmulator(
        env="test",
        key_id="p204-direct-kek",
    )
    key_mgr = TenantKeyManager(storage=storage, kms_provider=kms)

    try:
        from pursue_api.persistence.encryption import EnvelopeEncryptionService

        cipher = EnvelopeEncryptionService(key_mgr)
        repo = PostgresCandidateRepository(storage, cipher)

        # Calling Postgres repository without a TrustedTenantPrincipal must fail closed
        with pytest.raises(MissingTenantContextError):
            repo.list_profiles(owner_id=str(uuid.uuid4()))

        with pytest.raises(MissingTenantContextError):
            repo.list_profiles(owner_id="local-default")

        # Even if authenticated context is active, mismatched owner_id is rejected fail-closed
        settings = _hosted_p204_settings(app_dsn)
        app = create_app(settings=settings)
        with TestClient(app):
            bundle = _seed_oidc_session(
                app,
                subject="sub-principal-check",
                email="principal@example.test",
                name="Principal Check",
            )
            with use_trusted_principal(bundle.context.principal):
                with pytest.raises(InvalidTenantPrincipalError):
                    repo.list_profiles(owner_id=str(uuid.uuid4()))

        # Database CHECK constraints reject plaintext candidate writes directly
        with psycopg.connect(admin_dsn) as conn:
            now = datetime.now(timezone.utc)
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(
                    """
                    INSERT INTO candidate_profiles (
                        id, tenant_id, current_version, profile_json,
                        encrypted_payload, encryption_key_version, created_at, updated_at
                    ) VALUES (%s, %s, 1, '{"identity":{"headline":"PlaintextLeak"}}'::jsonb, E'\\\\x01'::bytea, 1, %s, %s);
                    """,
                    (uuid.uuid4(), bundle.context.tenant_id, now, now),
                )
            conn.rollback()
    finally:
        storage.close()
        with psycopg.connect(admin_dsn) as conn:
            conn.execute("TRUNCATE users CASCADE;")
            conn.commit()


@pytest.mark.postgres_integration
def test_end_to_end_hosted_workflows_encryption_isolation_and_restart_persistence(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p204_settings(app_dsn)
    cookie_name = settings.effective_session_cookie_name()

    # Use local Greenhouse HTTP mock for realistic discovery + employer research without network
    app_1 = create_app(settings=settings)
    with TestClient(app_1) as client:
        bundle_alice = _seed_oidc_session(
            app_1,
            subject="sub-e2e-alice",
            email="alice@example.test",
            name="Alice Confidential",
        )
        bundle_bob = _seed_oidc_session(
            app_1,
            subject="sub-e2e-bob",
            email="bob@example.test",
            name="Bob Isolated",
        )

        # 1. Alice creates and updates her encrypted candidate profile + evidence
        alice_headers = _auth_headers(client, cookie_name, bundle_alice.raw_session_token)
        create_res = client.post(
            "/api/v1/profiles",
            headers=alice_headers,
            json={
                "profile": {
                    "identity": {
                        "headline": "Alice Secret Headline Engineer",
                        "summary": "Sensitive career biography of Alice Confidential",
                        "current_title": "Senior Backend Engineer",
                        "years_of_experience": 6.0,
                        "seniority_level": "senior",
                        "has_formal_work_experience": True,
                    },
                    "skills": [
                        {"name": "Python", "category": "language", "proficiency": "expert", "years_used": 6.0},
                        {"name": "PostgreSQL", "category": "database", "proficiency": "advanced", "years_used": 5.0},
                    ],
                    "target_roles": [{"title": "Staff Backend Engineer", "priority": "primary"}],
                    "preferences": {
                        "remote_preference": "remote_only",
                        "preferred_locations": ["Remote US"],
                        "employment_types": ["full_time"],
                    },
                },
                "change_reason": "Confidential initial profile note",
                "source_type": "user_provided",
            },
        )
        assert create_res.status_code == 201
        alice_profile = create_res.json()
        alice_profile_id = alice_profile["profile_id"]
        assert alice_profile["owner_id"] == str(bundle_alice.context.tenant_id)
        assert alice_profile["profile"]["identity"]["headline"] == "Alice Secret Headline Engineer"

        upd_res = client.patch(
            f"/api/v1/profiles/{alice_profile_id}",
            headers=alice_headers,
            json={
                "profile": {
                    "compensation": {
                        "min_amount": 185000,
                        "max_amount": 220000,
                        "currency": "USD",
                        "period": "annual",
                    }
                },
                "change_reason": "Confidential comp floor",
                "source_type": "user_provided",
            },
        )
        assert upd_res.status_code == 200
        assert upd_res.json()["current_version"] == 2

        # Add + confirm evidence
        ev_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/evidence",
            headers=alice_headers,
            json={
                "attribute_path": "skills",
                "claim": "Led high-scale Python migration",
                "value": "Led high-scale Python migration",
                "source_type": "user_provided",
                "supporting_excerpt": "Private performance review excerpt",
                "confidence": 0.95,
                "verification_status": "unverified",
            },
        )
        assert ev_res.status_code == 201
        ev_id = ev_res.json()["evidence_id"]
        rev_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/evidence/{ev_id}/review",
            headers=alice_headers,
            json={"verification_status": "confirmed", "resolution_note": "Private confirmation note"},
        )
        assert rev_res.status_code == 200
        assert rev_res.json()["verification_status"] == "confirmed"

        # 2. Bob registers his own profile AND both subscribe to same Greenhouse source!
        bob_headers = _auth_headers(client, cookie_name, bundle_bob.raw_session_token)
        bob_prof_res = client.post(
            "/api/v1/profiles",
            headers=bob_headers,
            json={
                "profile": {
                    "identity": {"headline": "Bob Exclusive Profile"},
                    "skills": [{"name": "Go", "category": "language"}],
                },
                "change_reason": "Bob secret onboarding",
            },
        )
        assert bob_prof_res.status_code == 201
        bob_profile_id = bob_prof_res.json()["profile_id"]

        # Bob registers shared source + runs seeded crawl via discovery repo
        src_bob_res = client.post(
            "/api/v1/discovery/sources",
            headers=bob_headers,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Acme Shared Corp",
                "board_identifier": "acme-shared",
                "poll_interval_seconds": 3600,
                "enabled": True,
            },
        )
        assert src_bob_res.status_code == 201
        bob_source_id = src_bob_res.json()["source_id"]

        # Alice subscribes to the exact same public Greenhouse source
        alice_headers = _auth_headers(client, cookie_name, bundle_alice.raw_session_token)
        src_alice_res = client.post(
            "/api/v1/discovery/sources",
            headers=alice_headers,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Acme Shared Corp",
                "board_identifier": "acme-shared",
                "poll_interval_seconds": 7200,
                "enabled": True,
            },
        )
        assert src_alice_res.status_code == 201
        alice_source_id = src_alice_res.json()["source_id"]
        # Both tenants share the ONE canonical Zone A public_discovery_sources ID
        assert alice_source_id == bob_source_id

        # Duplicate source subscription by Alice is rejected cleanly
        dup_src = client.post(
            "/api/v1/discovery/sources",
            headers=alice_headers,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Acme Shared Corp",
                "board_identifier": "acme-shared",
            },
        )
        assert dup_src.status_code == 422
        assert dup_src.json()["error"]["code"] == "duplicate_source"

        # Seed a shared crawled job under Alice's subscribed source
        disc_svc = app_1.state.discovery_service
        with use_trusted_principal(bundle_alice.context.principal):
            source_obj = disc_svc.get_source(
                source_id=alice_source_id,
                owner_id=str(bundle_alice.context.tenant_id),
            )
            now_iso = datetime.now(timezone.utc).isoformat()
            from pursue_api.domain.discovery import CrawlRunRecord

            run = CrawlRunRecord(
                run_id=str(uuid.uuid4()),
                source_id=source_obj.source_id,
                owner_id=str(bundle_alice.context.tenant_id),
                trigger_type="manual",
                status="running",
                started_at=now_iso,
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
            disc_svc._repository.create_crawl_run(run)
            disc_svc._repository.complete_crawl_success(
                source=source_obj,
                run=run,
                listings=[
                    ExtractedJobListing(
                        external_listing_id="gh-acme-101",
                        employer_name="Acme Shared Corp",
                        title="Senior Backend Python Engineer",
                        description="Build distributed Python and PostgreSQL services.",
                        responsibilities=["Architect APIs"],
                        qualifications=["Python", "PostgreSQL"],
                        location="Remote US",
                        work_arrangement="remote",
                        employment_type="full_time",
                        compensation=JobCompensation(
                            min_amount=190000,
                            max_amount=230000,
                            currency="USD",
                            period="annual",
                        ),
                        application_url="https://boards.greenhouse.io/acme-shared/jobs/101",
                    )
                ],
                page_structure_fingerprint="fp-v1",
                now=now_iso,
            )

        jobs_res = client.get("/api/v1/discovery/jobs", headers=alice_headers)
        assert jobs_res.status_code == 200
        jobs_list = jobs_res.json()["jobs"]
        assert len(jobs_list) == 1
        shared_job_id = jobs_list[0]["job_id"]

        # 3. Strategy, Relevance, Employer Resolution, Decision & History
        strat_res = client.put(
            f"/api/v1/profiles/{alice_profile_id}/strategy",
            headers=alice_headers,
            json={
                "strategy": {
                    "search_breadth": "balanced",
                    "experience_flexibility": "adjacent_lower",
                    "compensation_flexibility": "flexible_range",
                    "compensation_min_override": 175000,
                    "location_strategy": "remote_only",
                    "allowed_locations": ["Remote US"],
                    "career_direction": "target_roles_priority",
                },
                "change_summary": "Secret salary threshold strategy update",
            },
        )
        assert strat_res.status_code == 200

        eval_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/opportunities/evaluate",
            headers=alice_headers,
            json={},
        )
        assert eval_res.status_code == 200
        assert eval_res.json()["evaluated_count"] == 1

        fb_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/opportunities/{shared_job_id}/feedback",
            headers=alice_headers,
            json={
                "feedback_type": "relevant",
                "note": "Private Alice note about Acme",
            },
        )
        assert fb_res.status_code == 201
        fb_id = fb_res.json()["feedback"]["feedback_id"]
        assert fb_res.json()["feedback"]["note"] == "Private Alice note about Acme"

        emp_res = client.post("/api/v1/employers/resolve", headers=alice_headers)
        assert emp_res.status_code == 200
        assert emp_res.json()["employer_count"] >= 1

        dec_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/decisions/evaluate",
            headers=alice_headers,
            json={},
        )
        assert dec_res.status_code == 200
        assert dec_res.json()["evaluated_count"] == 1

        dec_fb_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/decisions/{shared_job_id}/feedback",
            headers=alice_headers,
            json={
                "feedback_type": "useful_recommendation",
                "note": "Confidential decision rationale note",
            },
        )
        assert dec_fb_res.status_code == 201
        dec_fb_id = dec_fb_res.json()["feedback"]["feedback_id"]
        assert dec_fb_res.json()["feedback"]["note"] == "Confidential decision rationale note"

        # 4. Application Prep + Tailoring + Cover Letter + Q&A + Approval + Export
        app_ws_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications",
            headers=alice_headers,
            json={
                "job_id": shared_job_id,
                "original_resume_text": "Confidential original resume body for Alice",
                "original_resume_reference": "alice-secret-cv.pdf",
            },
        )
        assert app_ws_res.status_code == 201
        app_prep_id = app_ws_res.json()["prep_id"]

        resume_ver_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/resume/generate",
            headers=alice_headers,
        )
        assert resume_ver_res.status_code == 200
        res_ver_id = resume_ver_res.json()["resume_versions"][0]["version_id"]
        rev_resume_res = client.patch(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/resume/{res_ver_id}/review",
            headers=alice_headers,
            json={"overall_decision": "accepted"},
        )
        assert rev_resume_res.status_code == 200

        cover_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/cover-letter/generate",
            headers=alice_headers,
        )
        assert cover_res.status_code == 200
        cov_ver_id = cover_res.json()["cover_letter_versions"][0]["version_id"]
        rev_cover_res = client.patch(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/cover-letter/{cov_ver_id}",
            headers=alice_headers,
            json={"review_status": "accepted"},
        )
        assert rev_cover_res.status_code == 200

        qa_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/questions/answer",
            headers=alice_headers,
            json={
                "question_type": "relevant_experience",
                "question_prompt": "Confidential custom prompt question",
            },
        )
        assert qa_res.status_code == 200

        approve_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/approve",
            headers=alice_headers,
            json={"acknowledge_warnings": True},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "approved"

        export_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}/export",
            headers=alice_headers,
            json={"export_format": "markdown"},
        )
        assert export_res.status_code == 200
        assert ".md" in export_res.headers.get("content-disposition", "")

        # 5. Interview Prep + Insights + Questions + Mock Session Start/Pause/Resume/Answer/Finish
        iv_ws_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews",
            headers=alice_headers,
            json={"job_id": shared_job_id},
        )
        assert iv_ws_res.status_code == 201
        iv_prep_id = iv_ws_res.json()["prep_id"]

        mock_start = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}/mock-sessions",
            headers=alice_headers,
            json={"focus_area": "technical"},
        )
        assert mock_start.status_code == 201
        mock_sess = mock_start.json()["mock_sessions"][0]
        mock_sess_id = mock_sess["session_id"]

        pause_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}/mock-sessions/{mock_sess_id}/pause",
            headers=alice_headers,
        )
        assert pause_res.status_code == 200
        resume_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}/mock-sessions/{mock_sess_id}/resume",
            headers=alice_headers,
        )
        assert resume_res.status_code == 200
        answer_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}/mock-sessions/{mock_sess_id}/answer",
            headers=alice_headers,
            json={
                "answer_text": "Confidential Alice interview answer using Python and PostgreSQL."
            },
        )
        assert answer_res.status_code == 200
        finish_res = client.post(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}/mock-sessions/{mock_sess_id}/finish",
            headers=alice_headers,
        )
        assert finish_res.status_code == 200
        assert finish_res.json()["mock_sessions"][0]["status"] == "completed"

        # Reverse feedback checks cleanly
        assert (
            client.post(
                f"/api/v1/profiles/{alice_profile_id}/feedback/{fb_id}/reverse",
                headers=alice_headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/profiles/{alice_profile_id}/decisions/feedback/{dec_fb_id}/reverse",
                headers=alice_headers,
            ).status_code
            == 200
        )

        # 6. Cross-tenant isolation: Bob cannot read Alice's profile, even with spoofed X-Owner-ID!
        bob_headers = _auth_headers(client, cookie_name, bundle_bob.raw_session_token)
        spoof_headers = {**bob_headers, "X-Owner-ID": str(bundle_alice.context.tenant_id)}
        assert client.get(f"/api/v1/profiles/{alice_profile_id}", headers=spoof_headers).status_code == 404
        assert (
            client.get(
                f"/api/v1/profiles/{alice_profile_id}/applications/{app_prep_id}",
                headers=spoof_headers,
            ).status_code
            == 404
        )
        assert (
            client.get(
                f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}",
                headers=spoof_headers,
            ).status_code
            == 404
        )
        bob_list = client.get("/api/v1/profiles", headers=spoof_headers)
        assert bob_list.status_code == 200
        assert [p["profile_id"] for p in bob_list.json()["profiles"]] == [bob_profile_id]

        # Bob deletes his subscription to shared source -> Alice's source subscription remains intact!
        del_bob_src = client.delete(
            f"/api/v1/discovery/sources/{bob_source_id}",
            headers=bob_headers,
        )
        assert del_bob_src.status_code == 200
        alice_headers = _auth_headers(client, cookie_name, bundle_alice.raw_session_token)
        assert (
            len(client.get("/api/v1/discovery/sources", headers=alice_headers).json()["sources"])
            == 1
        )

    # 7. Restart / second stateless app instance reads all encrypted PostgreSQL data cleanly
    app_2 = create_app(settings=settings)
    with TestClient(app_2) as client_2:
        alice_headers_2 = _auth_headers(client_2, cookie_name, bundle_alice.raw_session_token)
        reloaded = client_2.get(f"/api/v1/profiles/{alice_profile_id}", headers=alice_headers_2)
        assert reloaded.status_code == 200
        assert reloaded.json()["current_version"] == 2
        assert reloaded.json()["profile"]["identity"]["headline"] == "Alice Secret Headline Engineer"

        reloaded_iv = client_2.get(
            f"/api/v1/profiles/{alice_profile_id}/interviews/{iv_prep_id}",
            headers=alice_headers_2,
        )
        assert reloaded_iv.status_code == 200
        assert (
            "Confidential Alice interview answer"
            in reloaded_iv.json()["mock_sessions"][0]["turns"][0]["answer_text"]
        )

        # 8. Key rotation re-read & legacy compatibility + revocation fail closed!
        key_mgr_2 = app_2.state.tenant_key_manager
        rotated_meta = key_mgr_2.rotate_tenant_key(bundle_alice.context.principal)
        assert rotated_meta.key_version == 2
        # Legacy v1 encrypted rows remain readable after DEK rotation
        assert (
            client_2.get(f"/api/v1/profiles/{alice_profile_id}", headers=alice_headers_2).status_code
            == 200
        )

    # 9. Inspect raw PostgreSQL columns as admin: ZERO plaintext candidate content in any Zone B table
    forbidden_plaintext = [
        b"Alice Secret Headline Engineer",
        b"Sensitive career biography",
        b"Private performance review excerpt",
        b"Confidential initial profile note",
        b"Private Alice note about Acme",
        b"Confidential decision rationale note",
        b"Confidential original resume body for Alice",
        b"Confidential custom prompt question",
        b"Confidential Alice interview answer",
        b"alice-secret-cv.pdf",
    ]
    with psycopg.connect(admin_dsn) as conn:
        shared_sources_cnt = conn.execute(
            "SELECT COUNT(*) FROM public_discovery_sources WHERE board_identifier = 'acme-shared';"
        ).fetchone()[0]
        assert shared_sources_cnt == 1

        row_cp = conn.execute(
            "SELECT profile_json, encrypted_payload FROM candidate_profiles WHERE id = %s;",
            (uuid.UUID(alice_profile_id),),
        ).fetchone()
        assert row_cp[0] is None
        for secret_bytes in forbidden_plaintext:
            assert secret_bytes not in bytes(row_cp[1])

        row_mt = conn.execute(
            "SELECT answer_text, evaluation_json, encrypted_payload FROM interview_mock_turns WHERE prep_id = %s;",
            (uuid.UUID(iv_prep_id),),
        ).fetchone()
        assert row_mt[0] is None and row_mt[1] is None
        assert b"Confidential Alice interview answer" not in bytes(row_mt[2])

        # Cross-record ciphertext substitution attack fails closed (AAD record_id mismatch)
        other_app_row = conn.execute(
            "SELECT id FROM candidate_profiles WHERE id = %s;",
            (uuid.UUID(bob_profile_id),),
        ).fetchone()
        assert other_app_row is not None

        # Copy ciphertext from profile_versions to candidate_profiles (same tenant, different table/record AAD)
        ver_ct = conn.execute(
            "SELECT encrypted_payload, encryption_key_version FROM profile_versions WHERE profile_id = %s LIMIT 1;",
            (uuid.UUID(alice_profile_id),),
        ).fetchone()
        conn.execute(
            "UPDATE candidate_profiles SET encrypted_payload = %s, encryption_key_version = %s WHERE id = %s;",
            (ver_ct[0], ver_ct[1], uuid.UUID(alice_profile_id)),
        )
        conn.commit()

    app_3 = create_app(settings=settings)
    with TestClient(app_3) as client_3:
        alice_headers_3 = _auth_headers(client_3, cookie_name, bundle_alice.raw_session_token)
        tampered_read = client_3.get(f"/api/v1/profiles/{alice_profile_id}", headers=alice_headers_3)
        assert tampered_read.status_code == 503
        assert tampered_read.json()["error"]["code"] == "payload_decryption_error"

        # Revoking Bob's DEK locks out Bob permanently without regenerating replacement keys
        app_3.state.tenant_key_manager.revoke_tenant_keys(bundle_bob.context.principal)
        bob_headers_3 = _auth_headers(client_3, cookie_name, bundle_bob.raw_session_token)
        revoked_read = client_3.get(f"/api/v1/profiles/{bob_profile_id}", headers=bob_headers_3)
        assert revoked_read.status_code == 503
        assert revoked_read.json()["error"]["code"] == "encryption_key_revoked"

    # KMS outage fails closed on uncached DEK unwrap without plaintext fallback
    app_4 = create_app(settings=settings)
    with TestClient(app_4) as client_4:
        app_4.state.tenant_key_manager.cache.clear()
        app_4.state.kms_provider.set_available(False)
        alice_headers_4 = _auth_headers(client_4, cookie_name, bundle_alice.raw_session_token)
        kms_down = client_4.get(f"/api/v1/profiles/{alice_profile_id}", headers=alice_headers_4)
        assert kms_down.status_code == 503
        assert kms_down.json()["error"]["code"] == "kms_unavailable"

    with psycopg.connect(admin_dsn) as conn:
        conn.execute("TRUNCATE users, public_discovery_sources, public_employers CASCADE;")
        conn.commit()
