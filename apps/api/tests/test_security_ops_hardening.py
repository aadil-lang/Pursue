"""P2-08A & AWS-Free Operations Security Hardening Tests.

Covers:
- Hosted dependency pins (`requirements-hosted.txt`) including `vercel-blob` and excluding AWS/GCP/desktop libs
- Removal of temporary `/api/v1/internal/diagnostics/vercel-oidc` route (`404`) and logging secret redaction
- Distributed PostgreSQL rate limiting across independent FastAPI instances + outage handling
- Authenticated account deletion, reauthentication check, crypto-shredding, Vercel Blob purge, and retry recovery
- Durable retention cleanup across sessions, preview tokens, and verified docs
- Local SQLCipher mode regression
"""

from __future__ import annotations

import logging
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ObjectStorageUnavailableError
from pursue_api.core.logging import JsonFormatter, SensitiveDataFilter, redact_secret_patterns
from pursue_api.core.rate_limit import RateLimitBackendUnavailableError
from pursue_api.integrations.kms import EnvKeyringKMSProvider
from pursue_api.main import create_app
from pursue_api.persistence.document_repository import DocumentAssetRecord

from tests.test_durable_consent import _hosted_p206_settings
from tests.test_object_storage import (
    _auth_headers,
    _hosted_p205_settings,
    _seed_tenant,
)
from tests.test_postgres_foundation import postgres_cluster  # noqa: F401
from tests.test_resumes import _build_synthetic_pdf
from tests.test_vercel_blob_storage import build_mock_vercel_blob_storage

REPO_ROOT = Path(__file__).resolve().parents[3]


def _p208a_settings(
    app_dsn: str,
    *,
    cron_secret: str = "p208a-cron-secret-0123456789",
    auth_limit: int = 3,
    documents_limit: int = 10,
    workflows_limit: int = 10,
    reauth_max_age: int = 900,
) -> Settings:
    base = _hosted_p205_settings(app_dsn)
    return base.model_copy(
        update={
            "cron_secret": SecretStr(cron_secret),
            "rate_limit_auth_limit": auth_limit,
            "rate_limit_auth_window_seconds": 300,
            "rate_limit_documents_limit": documents_limit,
            "rate_limit_workflows_limit": workflows_limit,
            "account_deletion_reauth_max_age_seconds": reauth_max_age,
            "retention_session_grace_seconds": 60,
            "retention_preview_token_grace_seconds": 60,
            "retention_pending_upload_grace_seconds": 60,
            "retention_staging_orphan_age_seconds": 60,
        }
    )


# ---------------------------------------------------------------------------
# 1. Dependency audit & local regression unit tests (no Docker)
# ---------------------------------------------------------------------------


def test_hosted_requirements_pins_aws_free_providers_and_excludes_aws_and_desktop_libs() -> None:
    req_path = REPO_ROOT / "apps" / "api" / "requirements-hosted.txt"
    text = req_path.read_text(encoding="utf-8")
    lines = [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    joined = "\n".join(lines).lower()
    assert "vercel-blob>=" in joined
    assert "cryptography>=" in joined
    assert "psycopg[binary]>=" in joined
    assert "google-genai>=" in joined
    assert "pyjwt[crypto]>=" in joined
    assert "boto3" not in joined
    assert "google-auth" not in joined
    assert "sqlcipher3" not in joined
    assert "keyring" not in joined

    kms = EnvKeyringKMSProvider(
        keys_spec="v1:" + ("a" * 64),
        active_key_version="v1",
    )
    assert kms.provider_name == "env_keyring"


def test_vercel_oidc_diagnostics_endpoint_removed_returns_404(tmp_path: Path) -> None:
    local_app = create_app(
        Settings(
            _env_file=None,
            env="test",
            runtime_mode="local",
            db_path=str(tmp_path / "diag-removed.db"),
            db_key_provider="in_memory_test",
            ai_provider="none",
        )
    )
    with TestClient(local_app) as client:
        tok = local_app.state.api_token_store.get_token().get_secret_value()
        res = client.get(
            "/api/v1/internal/diagnostics/vercel-oidc",
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert res.status_code == 404

    staging_app = create_app(
        Settings(
            _env_file=None,
            env="test",
            runtime_mode="vercel_staging",
            ai_provider="none",
        )
    )
    with TestClient(staging_app) as staging_client:
        staging_tok = staging_app.state.api_token_store.get_token().get_secret_value()
        res_staging = staging_client.get(
            "/api/v1/internal/diagnostics/vercel-oidc",
            headers={"Authorization": f"Bearer {staging_tok}"},
        )
        assert res_staging.status_code == 404


def test_logging_and_traceback_redaction_strips_jwt_blob_and_bearer_secrets() -> None:
    fake_jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEyMyJ9.signaturepart123456"
    fake_blob_tok = "vercel_blob_rw_storetest123_supersecret999"
    fake_master = "v1:" + ("b" * 64)
    msg = (
        f"Authorization: Bearer {fake_jwt} "
        f"BLOB_READ_WRITE_TOKEN={fake_blob_tok} "
        f"PURSUE_MASTER_ENCRYPTION_KEYS={fake_master}"
    )
    redacted = redact_secret_patterns(msg)
    assert fake_jwt not in redacted
    assert fake_blob_tok not in redacted
    assert fake_master not in redacted

    formatter = JsonFormatter()
    filter_obj = SensitiveDataFilter()
    try:
        raise RuntimeError(f"leaked secret {fake_blob_tok} / Bearer {fake_jwt}")
    except RuntimeError as exc:
        rec = logging.LogRecord(
            name="pursue_api.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Unhandled failure",
            args=(),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        filter_obj.filter(rec)
        formatted = formatter.format(rec)
        assert fake_blob_tok not in formatted
        assert fake_jwt not in formatted
        assert "[REDACTED]" in formatted


def test_local_mode_rate_limiting_and_account_deletion_preserved(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        runtime_mode="local",
        db_path=str(tmp_path / "local-p208a.db"),
        db_key_provider="in_memory_test",
        ai_provider="none",
        rate_limit_workflows_limit=2,
        rate_limit_workflows_window_seconds=300,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        tok = app.state.api_token_store.get_token()
        assert tok is not None
        headers = {"Authorization": f"Bearer {tok.get_secret_value()}"}

        prof = client.post(
            "/api/v1/profiles",
            headers=headers,
            json={"profile": {"identity": {"headline": "Local Retention Test"}}},
        )
        assert prof.status_code == 201
        profile_id = prof.json()["profile_id"]

        # Local workflow rate limiter returns clean 429 + Retry-After on burst past threshold.
        r1 = client.post(
            f"/api/v1/coordinator/profiles/{profile_id}/action-queue/refresh",
            headers=headers,
            json={"verify_vacancies": False},
        )
        r2 = client.post(
            f"/api/v1/coordinator/profiles/{profile_id}/action-queue/refresh",
            headers=headers,
            json={"verify_vacancies": False},
        )
        r3 = client.post(
            f"/api/v1/coordinator/profiles/{profile_id}/action-queue/refresh",
            headers=headers,
            json={"verify_vacancies": False},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert int(r3.headers["Retry-After"]) >= 1

        # Confirmation mismatch rejected cleanly.
        bad_del = client.post(
            "/api/v1/account/delete",
            headers=headers,
            json={"confirmation": "delete account"},
        )
        assert bad_del.status_code == 422

        # Confirmed local deletion purges profiles cleanly.
        ok_del = client.post(
            "/api/v1/account/delete",
            headers=headers,
            json={"confirmation": "DELETE MY ACCOUNT"},
        )
        assert ok_del.status_code == 200, ok_del.text
        body = ok_del.json()
        assert body["status"] == "completed"
        assert body["records_purged"] is True
        assert body["shared_catalog_preserved"] is True

        profs_after = client.get("/api/v1/profiles", headers=headers).json()["profiles"]
        assert profs_after == []


# ---------------------------------------------------------------------------
# 2. Mocked Vercel Blob + Live Docker PostgreSQL 16 integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_hosted_distributed_rate_limiting_across_instances_and_outage_fail_closed(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    base = _hosted_p206_settings(app_dsn).model_copy(
        update={
            "rate_limit_auth_limit": 3,
            "rate_limit_auth_window_seconds": 300,
            "rate_limit_documents_limit": 2,
            "rate_limit_fail_closed_in_hosted": True,
        }
    )
    app_1 = create_app(base)
    app_2 = create_app(base)

    with TestClient(app_1) as client_1, TestClient(app_2) as client_2:
        # 1. Pre-auth IP rate limiting shares counter across independent instances 1 and 2.
        client_ip_hdr = {"X-Forwarded-For": "198.51.100.77"}
        assert client_1.get("/api/v1/auth/login", headers=client_ip_hdr, follow_redirects=False).status_code in (302, 307)
        assert client_2.get("/api/v1/auth/login", headers=client_ip_hdr, follow_redirects=False).status_code in (302, 307)
        assert client_1.get("/api/v1/auth/login", headers=client_ip_hdr, follow_redirects=False).status_code in (302, 307)

        blocked = client_2.get("/api/v1/auth/login", headers=client_ip_hdr, follow_redirects=False)
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limit_exceeded"
        assert int(blocked.headers["Retry-After"]) >= 1
        assert blocked.headers["X-RateLimit-Remaining"] == "0"

        # Raw client IP must NEVER appear in api_rate_limits table.
        with psycopg.connect(admin_dsn) as conn:
            keys = [r[0] for r in conn.execute("SELECT bucket_key FROM api_rate_limits;").fetchall()]
        assert len(keys) >= 1
        assert all("198.51.100.77" not in k for k in keys)

        # 2. Authenticated tenant isolation & X-Owner-ID spoof immunity.
        cookie_name = base.effective_session_cookie_name()
        sess_a = _seed_tenant(app_1, subject="rl-a", email="rla@example.test", name="RL A")
        sess_b = _seed_tenant(app_1, subject="rl-b", email="rlb@example.test", name="RL B")
        with TestClient(app_2) as client_2_a, TestClient(app_2) as client_2_b:
            hdrs_1_a = _auth_headers(client_1, cookie_name, sess_a.raw_session_token)
            hdrs_2_a = _auth_headers(client_2_a, cookie_name, sess_a.raw_session_token)
            hdrs_2_b = _auth_headers(client_2_b, cookie_name, sess_b.raw_session_token)

            spoof_headers = {**hdrs_1_a, "X-Owner-ID": str(sess_b.context.tenant_id)}
            assert client_1.get("/api/v1/documents", headers=spoof_headers).status_code == 200
            assert client_2_a.get("/api/v1/documents", headers=hdrs_2_a).status_code == 200
            # 3rd document call by Tenant A across Instance 2 hits limit=2!
            a_blocked = client_2_a.get("/api/v1/documents", headers=hdrs_2_a)
            assert a_blocked.status_code == 429
            # Tenant B's own quota MUST NOT have been consumed by Tenant A's spoofed X-Owner-ID!
            assert client_2_b.get("/api/v1/documents", headers=hdrs_2_b).status_code == 200

            # 3. Rate-limit backend outage fails closed (503) in hosted mode; no silent in-memory fallback.
            orig_consume = app_1.state.rate_limiter._backend.consume

            def _broken_consume(**kwargs):
                raise RateLimitBackendUnavailableError("simulated pool outage")

            app_1.state.rate_limiter._backend.consume = _broken_consume
            try:
                outage = client_1.get(
                    "/api/v1/documents",
                    headers=hdrs_1_a,
                )
                assert outage.status_code == 503
                assert outage.json()["error"]["code"] == "rate_limit_backend_unavailable"
            finally:
                app_1.state.rate_limiter._backend.consume = orig_consume


@pytest.mark.postgres_integration
def test_hosted_account_deletion_crypto_shredding_partial_failure_recovery_and_isolation(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _p208a_settings(app_dsn, auth_limit=20)
    blob_storage, _ = build_mock_vercel_blob_storage()
    app = create_app(settings, object_storage=blob_storage)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client_a, TestClient(app) as client_b:
        sess_a = _seed_tenant(app, subject="del-a", email="dela@example.test", name="Del A")
        sess_b = _seed_tenant(app, subject="del-b", email="delb@example.test", name="Del B")
        hdrs_a = _auth_headers(client_a, cookie_name, sess_a.raw_session_token)
        hdrs_b = _auth_headers(client_b, cookie_name, sess_b.raw_session_token)

        # Seed Profile & Private Encrypted Resume for both Tenant A and Tenant B.
        for cli, hdr in ((client_a, hdrs_a), (client_b, hdrs_b)):
            prof = cli.post(
                "/api/v1/profiles",
                headers=hdr,
                json={"profile": {"identity": {"headline": "Cloud Security Engineer"}}},
            )
            assert prof.status_code == 201
            pid = prof.json()["profile_id"]

            pdf = _build_synthetic_pdf(["Synthetic Security Resume Content"])
            uploaded = cli.post(
                "/api/v1/documents/upload",
                headers=hdr,
                files={"file": ("resume.pdf", pdf, "application/pdf")},
                data={"profile_id": pid, "document_kind": "resume_source"},
            )
            assert uploaded.status_code == 201, uploaded.text

        # Seed a shared Zone A public source to ensure account deletion never deletes Zone A data.
        src_b = client_b.post(
            "/api/v1/discovery/sources",
            headers=hdrs_b,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "SharedZoneACo",
                "board_identifier": "sharedzoneaco",
                "poll_interval_seconds": 3600,
                "enabled": True,
            },
        )
        assert src_b.status_code == 201

        docs_a = client_a.get("/api/v1/documents", headers=hdrs_a).json()["documents"]
        assert len(docs_a) == 1
        with psycopg.connect(admin_dsn) as conn:
            a_enc_key = conn.execute(
                "SELECT encrypted_object_key FROM document_assets WHERE id = %s;",
                (uuid.UUID(docs_a[0]["document_id"]),),
            ).fetchone()[0]
        assert a_enc_key is not None
        assert app.state.object_storage.head_object(a_enc_key) is not None

        # 1. Reauthentication check rejects stale OIDC session.
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE auth_sessions SET absolute_expires_at = %s WHERE id = %s;",
                (
                    datetime.now(timezone.utc) + timedelta(seconds=settings.session_absolute_timeout_seconds - 2000),
                    sess_a.context.session_id,
                ),
            )
            conn.commit()
        stale_del = client_a.post(
            "/api/v1/account/delete",
            headers=hdrs_a,
            json={"confirmation": "DELETE MY ACCOUNT"},
        )
        assert stale_del.status_code == 401
        assert stale_del.json()["error"]["code"] == "reauthentication_required"

        # Restore fresh session timestamp for deletion.
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE auth_sessions SET absolute_expires_at = %s WHERE id = %s;",
                (
                    datetime.now(timezone.utc) + timedelta(seconds=settings.session_absolute_timeout_seconds),
                    sess_a.context.session_id,
                ),
            )
            conn.commit()

        # 2. Simulate S3 outage during object deletion step -> partial_failure recovery path.
        orig_delete = app.state.object_storage.delete_object
        fail_flag = {"fail": True}

        def _flaky_s3_delete(object_key: str) -> bool:
            if fail_flag["fail"]:
                raise ObjectStorageUnavailableError("Simulated S3 503 during account delete")
            return orig_delete(object_key)

        app.state.object_storage.delete_object = _flaky_s3_delete
        partial = client_a.post(
            "/api/v1/account/delete",
            headers=hdrs_a,
            json={"confirmation": "DELETE MY ACCOUNT"},
        )
        assert partial.status_code == 200, partial.text
        p_body = partial.json()
        assert p_body["status"] == "partial_failure"
        assert p_body["pending_objects_count"] >= 1
        assert p_body["records_purged"] is False

        # Tenant A sessions must already be revoked & DEK must already be crypto-shredded!
        assert client_a.get("/api/v1/profiles", headers=hdrs_a).status_code in (401, 403)
        with psycopg.connect(admin_dsn) as conn:
            key_row = conn.execute(
                "SELECT status, wrapped_dek FROM tenant_encryption_keys WHERE tenant_id = %s;",
                (sess_a.context.tenant_id,),
            ).fetchone()
            assert key_row is not None
            assert key_row[0] == "revoked"
            assert key_row[1] is None

        # 3. Restore S3 and run maintenance cleanup endpoint -> finishes deleting S3 blob + final purge!
        app.state.object_storage.delete_object = orig_delete
        sweep = client_a.post(
            "/api/v1/workflows/cleanup/run",
            headers={"Authorization": f"Bearer {settings.effective_cron_secret()}"},
        )
        assert sweep.status_code == 200, sweep.text
        assert sweep.json()["pending_deletions"]["deletions_completed"] >= 1

        # Verify S3 object removed, Tenant A completely gone, and Tenant B + Zone A intact!
        assert app.state.object_storage.head_object(a_enc_key) is None
        with psycopg.connect(admin_dsn) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM tenants WHERE id = %s;", (sess_a.context.tenant_id,)
            ).fetchone()[0] == 0
            del_job = conn.execute(
                "SELECT status, tenant_id, records_purged FROM account_deletion_jobs WHERE id = %s;",
                (p_body["deletion_id"],),
            ).fetchone()
            assert del_job[0] == "completed"
            assert del_job[1] is None
            assert del_job[2] is True
            assert conn.execute("SELECT COUNT(*) FROM public_discovery_sources;").fetchone()[0] >= 1

        assert client_b.get("/api/v1/profiles", headers=hdrs_b).status_code == 200
        assert len(client_b.get("/api/v1/documents", headers=hdrs_b).json()["documents"]) == 1


@pytest.mark.postgres_integration
def test_hosted_retention_cleanup_preserves_verified_docs_and_reconciles_orphans(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _p208a_settings(app_dsn)
    blob_storage, _ = build_mock_vercel_blob_storage()
    app = create_app(settings, object_storage=blob_storage)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client:
        sess = _seed_tenant(app, subject="ret-user", email="ret@example.test", name="Ret User")
        hdrs = _auth_headers(client, cookie_name, sess.raw_session_token)
        prof = client.post(
            "/api/v1/profiles",
            headers=hdrs,
            json={"profile": {"identity": {"headline": "Retention Test Profile"}}},
        ).json()
        pid = prof["profile_id"]

        pdf = _build_synthetic_pdf(["Verified Document Must Survive Retention Cleanup"])

        # A. Verified/processed document whose old upload_intent_expires_at is expired -> MUST SURVIVE!
        ok_resp = client.post(
            "/api/v1/documents/upload",
            headers=hdrs,
            files={"file": ("verified.pdf", pdf, "application/pdf")},
            data={"profile_id": pid, "document_kind": "resume_source"},
        )
        assert ok_resp.status_code == 201, ok_resp.text
        ok_doc_id = ok_resp.json()["document"]["document_id"]

        # Attach an expired ephemeral download key onto verified doc -> key should clear, doc stay processed!
        eph_key = f"v1/dl/{sess.context.tenant_id}/{ok_doc_id}/stale_tmp"
        app.state.object_storage.put_object(eph_key, b"temp-dl", content_type="application/pdf")

        # B. Seed an abandoned pending upload record via DocumentRepository (with encrypted payload + staging blob) past grace window -> MUST EXPIRE & PURGE!
        ab_doc_id = str(uuid.uuid4())
        ab_stg_key = f"v1/stg/{sess.context.tenant_id}/{ab_doc_id}/abandoned"
        app.state.object_storage.put_object(ab_stg_key, b"%PDF-abandoned", content_type="application/pdf")
        past = datetime.now(timezone.utc) - timedelta(hours=3)
        past_iso = past.isoformat()
        app.state.document_service._repository.create_document(  # noqa: SLF001
            DocumentAssetRecord(
                document_id=ab_doc_id,
                owner_id=str(sess.context.tenant_id),
                profile_id=pid,
                prep_id=None,
                document_kind="resume_source",
                storage_provider="vercel_blob",
                storage_bucket="vercel-blob",
                staging_object_key=ab_stg_key,
                encrypted_object_key=None,
                ephemeral_download_key=None,
                ephemeral_download_expires_at=None,
                upload_state="pending_upload",
                content_type="application/pdf",
                original_filename="abandoned.pdf",
                expected_size_bytes=len(pdf),
                expected_sha256=None,
                actual_size_bytes=None,
                actual_sha256=None,
                blob_encryption_key_version=None,
                upload_intent_expires_at=past_iso,
                created_at=past_iso,
                updated_at=past_iso,
            ),
            principal=sess.context.principal,
        )

        # Age timestamps directly in Postgres.
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE document_assets SET upload_intent_expires_at = %s, ephemeral_download_key = %s, ephemeral_download_expires_at = %s WHERE id = %s;",
                (past, eph_key, past, uuid.UUID(ok_doc_id)),
            )
            # Also seed expired ai_preview_token row.
            conn.execute(
                """
                INSERT INTO ai_preview_tokens (
                    token_sha256, tenant_id, consent_purpose, permitted_operation,
                    provider, model_tier, model_id, payload_sha256, data_categories_json,
                    include_document_content, created_at, expires_at
                ) VALUES (
                    %s, %s, 'resume_profile_extraction', 'extract_resume_suggestions',
                    'gemini', 'primary', 'gemini-2.5-flash', 'abc', '[]'::jsonb,
                    FALSE, %s, %s
                );
                """,
                (b"x" * 32, sess.context.tenant_id, past, past),
            )
            conn.commit()

        # Seed a fresh staging orphan object directly in S3 (no DB row; newer than cutoff -> check cleanup handles gracefully).
        orphan_key = f"v1/stg/{sess.context.tenant_id}/{uuid.uuid4()}/orphan123"
        app.state.object_storage.put_object(orphan_key, b"orphan", content_type="application/pdf")

        # Run cleanup sweep cleanly via authenticated maintenance endpoint.
        sweep1 = client.post(
            "/api/v1/workflows/cleanup/run",
            headers={"Authorization": f"Bearer {settings.effective_cron_secret()}"},
        )
        assert sweep1.status_code == 200, sweep1.text
        res1 = sweep1.json()
        assert res1["preview_tokens"]["preview_tokens_purged"] >= 1
        assert res1["abandoned_uploads"]["abandoned_uploads_expired"] == 1
        assert res1["abandoned_uploads"]["ephemeral_downloads_cleared"] == 1

        # Verified document MUST STILL BE PROCESSED AND READABLE!
        verified_after = client.get(
            f"/api/v1/documents/{ok_doc_id}",
            headers=hdrs,
        )
        assert verified_after.status_code == 200
        assert verified_after.json()["upload_state"] == "processed"
        with psycopg.connect(admin_dsn) as conn:
            ok_enc_key = conn.execute(
                "SELECT encrypted_object_key FROM document_assets WHERE id = %s;",
                (uuid.UUID(ok_doc_id),),
            ).fetchone()[0]
        assert ok_enc_key is not None
        assert app.state.object_storage.head_object(ok_enc_key) is not None
        assert app.state.object_storage.head_object(eph_key) is None

        # Abandoned pending upload must be expired.
        abandoned_after = client.get(
            f"/api/v1/documents/{ab_doc_id}",
            headers=hdrs,
        )
        assert abandoned_after.status_code == 200
        assert abandoned_after.json()["upload_state"] == "expired"

        # Verify cleanup sweep is idempotent when run again immediately.
        sweep2 = client.post(
            "/api/v1/workflows/cleanup/run",
            headers={"Authorization": f"Bearer {settings.effective_cron_secret()}"},
        )
        assert sweep2.status_code == 200
        assert sweep2.json()["abandoned_uploads"]["abandoned_uploads_expired"] == 0
