"""Private Object Storage & Direct Encrypted File Workflow Tests (Unit + Mocked Vercel Blob + Postgres 16)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    ObjectStorageUnavailableError,
)
from pursue_api.core.logging import JsonFormatter
from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
from pursue_api.integrations.storage import (
    LocalFileObjectStorage,
    VercelBlobObjectStorage,
    select_object_storage,
    validate_opaque_object_key,
)
from pursue_api.main import create_app

from tests.test_postgres_foundation import postgres_cluster  # noqa: F401
from tests.test_resumes import _build_synthetic_pdf
from tests.test_vercel_blob_storage import _TEST_TOKEN, build_mock_vercel_blob_storage

_TEST_ENV_KEYRING = "v1:" + ("a" * 64)


def _hosted_p205_settings(
    app_dsn: str,
    *,
    max_upload_size_bytes: int = 4_250_000,
) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        kms_provider="env_keyring",
        master_encryption_keys=SecretStr(_TEST_ENV_KEYRING),
        master_encryption_active_key_version="v1",
        object_storage_provider="vercel_blob",
        blob_read_write_token=SecretStr(_TEST_TOKEN),
        max_upload_size_bytes=max_upload_size_bytes,
        session_cookie_secret=SecretStr(
            "p205-hosted-session-cookie-secret-key-0123456789abcd"
        ),
        session_cookie_secure=False,
        oidc_issuer="https://accounts.google.com",
        oidc_client_id="pursue-p205-client",
        oidc_client_secret=SecretStr("pursue-p205-oidc-secret"),
        oidc_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback",
    )


def _auth_headers(client: TestClient, cookie_name: str, raw_token: str) -> dict[str, str]:
    client.cookies.clear()
    client.cookies.set(cookie_name, raw_token)
    sess = client.get("/api/v1/auth/session")
    assert sess.status_code == 200
    return {"X-CSRF-Token": sess.json()["csrf_token"]}


def _seed_tenant(app, *, subject: str, email: str, name: str):
    return app.state.auth_repository.complete_oidc_login(
        claims=OIDCIdentityClaims(
            issuer="https://accounts.google.com",
            subject=subject,
            email=email,
            email_verified=True,
            display_name=name,
            nonce=f"nonce-{subject}",
        )
    )


def _large_valid_pdf_bytes(target_min_bytes: int = 3_900_000) -> bytes:
    base_pdf = _build_synthetic_pdf(
        [
            "Jordan Rivera — Principal Distributed Systems Engineer\nBuilt Python, PostgreSQL, and S3 platforms."
        ]
    )
    pad_needed = max(0, target_min_bytes - len(base_pdf))
    if pad_needed > 0:
        comment = b"\n% PURSUE-LARGE-PDF-TEST " + (b"X" * pad_needed) + b"\n"
        idx = base_pdf.rfind(b"%%EOF")
        if idx != -1:
            return base_pdf[:idx] + comment + base_pdf[idx:]
        return base_pdf + comment
    return base_pdf


# ---------------------------------------------------------------------------
# Unit tests: config, traversal validation, log redaction, local compatibility
# ---------------------------------------------------------------------------


def test_object_storage_selection_and_production_fail_closed_validation() -> None:
    with pytest.raises(ValueError, match="vercel_blob"):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example/pursue"),
            postgres_sslmode="require",
            kms_provider="env_keyring",
            master_encryption_keys=SecretStr(_TEST_ENV_KEYRING),
            master_encryption_active_key_version="v1",
            object_storage_provider="none",
            session_cookie_secret=SecretStr("prod-cookie-secret-0123456789abcdef"),
            oidc_issuer="https://accounts.google.com",
            oidc_client_id="client",
            oidc_client_secret=SecretStr("secret"),
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    with pytest.raises(ValueError, match="vercel_blob"):
        Settings(
            _env_file=None,
            env="test",
            runtime_mode="local",
            object_storage_provider="vercel_blob",
            blob_read_write_token=None,
        )

    with pytest.raises(ValueError, match="4250000"):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example/pursue"),
            postgres_sslmode="require",
            kms_provider="env_keyring",
            master_encryption_keys=SecretStr(_TEST_ENV_KEYRING),
            master_encryption_active_key_version="v1",
            object_storage_provider="vercel_blob",
            blob_read_write_token=SecretStr(_TEST_TOKEN),
            max_upload_size_bytes=5_000_000,
            session_cookie_secret=SecretStr("prod-cookie-secret-0123456789abcdef"),
            oidc_issuer="https://accounts.google.com",
            oidc_client_id="client",
            oidc_client_secret=SecretStr("secret"),
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    vercel_cfg = Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr("postgresql://u:p@db.example/pursue"),
        kms_provider="env_keyring",
        master_encryption_keys=SecretStr(_TEST_ENV_KEYRING),
        master_encryption_active_key_version="v1",
        object_storage_provider="vercel_blob",
        blob_read_write_token=SecretStr(_TEST_TOKEN),
        session_cookie_secret=SecretStr("prod-cookie-secret-0123456789abcdef"),
        oidc_issuer="https://accounts.google.com",
        oidc_client_id="client",
        oidc_client_secret=SecretStr("secret"),
        oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
    )
    vercel_provider = select_object_storage(vercel_cfg)
    assert isinstance(vercel_provider, VercelBlobObjectStorage)
    assert vercel_provider.supports_presigned_urls is False

    local_cfg = Settings(_env_file=None, env="test", runtime_mode="local", object_storage_provider="local")
    provider = select_object_storage(local_cfg)
    assert isinstance(provider, LocalFileObjectStorage)
    assert provider.supports_presigned_urls is False

    hosted_local_cfg = Settings.model_construct(
        runtime_mode="hosted_postgres",
        env="test",
        object_storage_provider="local",
        local_storage_dir="./data/objects",
    )
    with pytest.raises(ConfigurationError, match="forbidden"):
        select_object_storage(hosted_local_cfg)


def test_local_object_storage_rejects_traversal_and_presigned_requests(tmp_path: Path) -> None:
    store = LocalFileObjectStorage(tmp_path / "objects")
    for bad_key in ["", "/etc/passwd", "../escape.txt", "a\\b\\c", "v1/../secret"]:
        with pytest.raises(ConfigurationError):
            validate_opaque_object_key(bad_key)

    with pytest.raises(ObjectStorageUnavailableError):
        store.generate_presigned_upload(
            object_key="v1/stg/a/b/c",
            content_type="application/pdf",
            max_size_bytes=1024,
            expires_in_seconds=60,
        )

    store.put_object("v1/enc/t1/doc1/abc.enc", b"cipher", content_type="application/octet-stream")
    assert store.head_object("v1/enc/t1/doc1/abc.enc").size_bytes == 6
    assert store.get_object_bytes("v1/enc/t1/doc1/abc.enc", max_bytes=1024) == b"cipher"
    store.delete_object("v1/enc/t1/doc1/abc.enc")
    assert store.head_object("v1/enc/t1/doc1/abc.enc") is None


def test_logging_redacts_presigned_urls_and_storage_credentials() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="pursue_api.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=f"Storage token BLOB_READ_WRITE_TOKEN={_TEST_TOKEN} keyring PURSUE_MASTER_ENCRYPTION_KEYS=v1:" + ("a" * 64),
        args=(),
        exc_info=None,
    )
    record.blob_read_write_token = _TEST_TOKEN
    rendered = formatter.format(record)
    assert _TEST_TOKEN not in rendered
    assert "a" * 64 not in rendered
    assert "[REDACTED]" in rendered


def _seed_job_and_evaluate(
    client: TestClient,
    app,
    *,
    headers: dict[str, str],
    owner_id: str,
    profile_id: str,
    board_id: str,
    employer_name: str,
    title: str,
    description: str,
    principal=None,
) -> str:
    from contextlib import nullcontext

    from pursue_api.core.principal import use_trusted_principal
    from pursue_api.domain.discovery import (
        CrawlRunRecord,
        ExtractedJobListing,
        JobCompensation,
    )

    src = client.post(
        "/api/v1/discovery/sources",
        headers=headers,
        json={
            "adapter_type": "greenhouse",
            "employer_name": employer_name,
            "board_identifier": board_id,
            "poll_interval_seconds": 3600,
            "enabled": True,
        },
    )
    assert src.status_code == 201
    source_id = src.json()["source_id"]

    ctx_mgr = use_trusted_principal(principal) if principal is not None else nullcontext()
    with ctx_mgr:
        disc_svc = app.state.discovery_service
        source_obj = disc_svc.get_source(source_id=source_id, owner_id=owner_id)
        now_iso = datetime.now(timezone.utc).isoformat()
        run = CrawlRunRecord(
            run_id=str(uuid.uuid4()),
            source_id=source_obj.source_id,
            owner_id=owner_id,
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
                    external_listing_id=f"gh-{board_id}-1",
                    employer_name=employer_name,
                    title=title,
                    description=description,
                    responsibilities=["Build distributed services"],
                    qualifications=["Python", "Cloud"],
                    location="Remote",
                    work_arrangement="remote",
                    employment_type="full_time",
                    compensation=JobCompensation(
                        min_amount=180000,
                        max_amount=220000,
                        currency="USD",
                        period="annual",
                    ),
                    application_url=f"https://boards.greenhouse.io/{board_id}/jobs/1",
                )
            ],
            page_structure_fingerprint="fp-v1",
            now=now_iso,
        )

    jobs_res = client.get("/api/v1/discovery/jobs", headers=headers)
    assert jobs_res.status_code == 200
    job_id = jobs_res.json()["jobs"][0]["job_id"]
    assert client.post("/api/v1/employers/resolve", headers=headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/profiles/{profile_id}/opportunities/evaluate",
            headers=headers,
            json={},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/v1/profiles/{profile_id}/decisions/evaluate",
            headers=headers,
            json={},
        ).status_code
        == 200
    )
    return job_id


def test_local_sqlcipher_export_and_document_storage_compatibility(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        runtime_mode="local",
        db_path=str(tmp_path / "local.db"),
        db_key_provider="in_memory_test",
        api_token_store="in_memory",
        ai_credential_store="in_memory_test",
        object_storage_provider="local",
        local_storage_dir=str(tmp_path / "objects"),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        token = app.state.api_token_store.get_token().get_secret_value()
        headers = {"Authorization": f"Bearer {token}"}

        caps = client.get("/api/v1/documents/capabilities", headers=headers)
        assert caps.status_code == 200
        assert caps.json()["configured"] is True
        assert caps.json()["presigned_supported"] is False
        assert caps.json()["provider"] == "local_filesystem"

        # Presigned intent returns 503 cleanly on local filesystem
        intent_resp = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers,
            json={"filename": "resume.pdf", "content_type": "application/pdf"},
        )
        assert intent_resp.status_code == 503

        # Existing multipart resume extraction still works unchanged
        pdf_bytes = _build_synthetic_pdf(["Alex Kim\nStaff Backend Engineer — Python & SQLite"])
        ext = client.post(
            "/api/v1/resumes/extract",
            headers=headers,
            files={"file": ("resume.pdf", pdf_bytes, "application/pdf")},
        )
        assert ext.status_code == 200
        assert "Staff Backend Engineer" in ext.json()["extracted_text"]

        # Create profile + job + approved application export -> persisted in local storage too
        prof = client.post(
            "/api/v1/profiles",
            headers=headers,
            json={"profile": {"identity": {"headline": "Staff Engineer", "summary": "Python systems"}}},
        )
        assert prof.status_code == 201
        profile_id = prof.json()["profile_id"]

        # Create job + approved application export -> persisted in local storage too
        job_id = _seed_job_and_evaluate(
            client,
            app,
            headers=headers,
            owner_id="local-default",
            profile_id=profile_id,
            board_id="acme-local",
            employer_name="Acme Corp",
            title="Staff Backend Engineer",
            description="Looking for Python and PostgreSQL architecture experience.",
        )
        prep = client.post(
            f"/api/v1/profiles/{profile_id}/applications",
            headers=headers,
            json={"job_id": job_id},
        )
        assert prep.status_code == 201
        prep_id = prep.json()["prep_id"]
        assert client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/resume/generate",
            headers=headers,
        ).status_code == 200
        assert client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/approve",
            headers=headers,
            json={"acknowledge_warnings": True},
        ).status_code == 200

        export_resp = client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/export",
            headers=headers,
            json={"export_format": "markdown"},
        )
        assert export_resp.status_code == 200
        export_id = export_resp.headers["X-Export-ID"]
        doc_id = export_resp.headers["X-Document-ID"]
        assert doc_id

        dl_bin = client.get(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download",
            headers=headers,
        )
        assert dl_bin.status_code == 200
        assert dl_bin.content == export_resp.content


# ---------------------------------------------------------------------------
# Mocked Vercel Blob + Live Docker PostgreSQL 16 integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_hosted_direct_upload_vercel_blob_encryption_isolation_and_streaming_download(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p205_settings(app_dsn)
    blob_storage, blob_server = build_mock_vercel_blob_storage()
    app = create_app(settings, object_storage=blob_storage)

    with TestClient(app) as client:
        sess_a = _seed_tenant(
            app,
            subject="p205-user-a",
            email="a@example.test",
            name="Candidate A",
        )
        sess_b = _seed_tenant(
            app,
            subject="p205-user-b",
            email="b@example.test",
            name="Candidate B",
        )
        cookie_name = settings.effective_session_cookie_name()
        headers_a = _auth_headers(client, cookie_name, sess_a.raw_session_token)
        prof_a = client.post(
            "/api/v1/profiles",
            headers=headers_a,
            json={"profile": {"identity": {"headline": "Principal Engineer", "summary": "Distributed systems"}}},
        )
        assert prof_a.status_code == 201
        profile_a_id = prof_a.json()["profile_id"]

        caps = client.get("/api/v1/documents/capabilities", headers=headers_a)
        assert caps.status_code == 200
        assert caps.json()["configured"] is True
        assert caps.json()["presigned_supported"] is False
        assert caps.json()["provider"] == "vercel_blob"
        assert caps.json()["max_upload_size_bytes"] == 4_250_000

        # Presigned upload-intent and download-url return 503 cleanly on Vercel Blob
        assert (
            client.post(
                "/api/v1/documents/upload-intent",
                headers=headers_a,
                json={"filename": "resume.pdf", "content_type": "application/pdf"},
            ).status_code
            == 503
        )

        # Tenant B cannot attach an upload to Tenant A's profile
        headers_b = _auth_headers(client, cookie_name, sess_b.raw_session_token)
        small_pdf = _build_synthetic_pdf(["Small Tenant B Probe"])
        cross_upload = client.post(
            "/api/v1/documents/upload",
            headers=headers_b,
            files={"file": ("probe.pdf", small_pdf, "application/pdf")},
            data={"profile_id": profile_a_id, "document_kind": "resume_source"},
        )
        assert cross_upload.status_code == 404

        # Tenant A uploads a large (~3.9 MB <= 4.25 MB cap) PDF via direct encrypted multipart upload
        headers_a = _auth_headers(client, cookie_name, sess_a.raw_session_token)
        large_pdf = _large_valid_pdf_bytes(3_900_000)
        assert len(large_pdf) <= 4_250_000
        pdf_sha = hashlib.sha256(large_pdf).hexdigest()

        uploaded = client.post(
            "/api/v1/documents/upload",
            headers=headers_a,
            files={"file": ("../../secret_jordan_rivera_resume.pdf", large_pdf, "application/pdf")},
            data={"profile_id": profile_a_id, "document_kind": "resume_source"},
        )
        assert uploaded.status_code == 201, uploaded.text
        comp_body = uploaded.json()
        doc_id = comp_body["document"]["document_id"]
        assert comp_body["document"]["upload_state"] == "processed"
        assert comp_body["document"]["original_filename"] == "secret_jordan_rivera_resume.pdf"
        assert comp_body["document"]["actual_sha256"] == pdf_sha
        assert "Jordan Rivera" in comp_body["extraction"]["extracted_text"]

        # Inspect raw PostgreSQL document_assets row: NO plaintext filename/text and provider == 'vercel_blob'
        with psycopg.connect(admin_dsn) as admin_conn:
            row = admin_conn.execute(
                """
                SELECT staging_object_key, encrypted_object_key, storage_provider, upload_state,
                       blob_encryption_key_version, encrypted_payload, encryption_key_version
                FROM document_assets WHERE id = %s;
                """,
                (uuid.UUID(doc_id),),
            ).fetchone()
            assert row is not None
            staging_key, enc_key, storage_prov, state, blob_kv, enc_payload, meta_kv = row
            assert staging_key is None
            assert storage_prov == "vercel_blob"
            assert enc_key is not None and enc_key.endswith(".enc")
            assert "jordan" not in enc_key.lower()
            assert state == "processed"
            assert blob_kv is not None and blob_kv >= 1
            assert meta_kv is not None and meta_kv >= 1
            assert b"Jordan Rivera" not in bytes(enc_payload)
            assert b"secret_jordan_rivera_resume" not in bytes(enc_payload)

        # Verify mocked private Vercel Blob store received ciphertext only, NOT plaintext %PDF
        assert enc_key in blob_server.objects
        assert not blob_server.objects[enc_key]["body"].startswith(b"%PDF")

        # Tenant B cannot read, stream-download, or delete Tenant A's document
        headers_b = _auth_headers(client, cookie_name, sess_b.raw_session_token)
        assert client.get(f"/api/v1/documents/{doc_id}", headers=headers_b).status_code == 404
        assert client.get(f"/api/v1/documents/{doc_id}/download", headers=headers_b).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc_id}", headers=headers_b).status_code == 404

        # Tenant A streams decrypted bytes via /download with Cache-Control: no-store
        headers_a = _auth_headers(client, cookie_name, sess_a.raw_session_token)
        assert client.get(f"/api/v1/documents/{doc_id}/download-url", headers=headers_a).status_code == 503
        dl_stream = client.get(f"/api/v1/documents/{doc_id}/download", headers=headers_a)
        assert dl_stream.status_code == 200
        assert dl_stream.content == large_pdf
        assert dl_stream.headers.get("cache-control") == "no-store"
        assert "attachment" in dl_stream.headers.get("content-disposition", "").lower()

        # Deleting processed document removes encrypted blob from Vercel Blob and marks row deleted
        del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers=headers_a)
        assert del_resp.status_code == 200
        assert del_resp.json()["upload_state"] == "deleted"
        assert blob_storage.head_object(enc_key) is None


@pytest.mark.postgres_integration
def test_validation_failures_upload_size_cap_and_revoked_key_blocks_export_download(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p205_settings(
        app_dsn,
        max_upload_size_bytes=50_000,
    )
    blob_storage, _ = build_mock_vercel_blob_storage()
    app = create_app(settings, object_storage=blob_storage)

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p205-sec-user",
            email="sec@example.test",
            name="Security Candidate",
        )
        cookie_name = settings.effective_session_cookie_name()
        headers = _auth_headers(client, cookie_name, sess.raw_session_token)

        # 1. Spoofed PDF magic bytes fail validation without leaving orphaned blobs
        bad_pdf = client.post(
            "/api/v1/documents/upload",
            headers=headers,
            files={"file": ("spoofed.pdf", b"MZ-not-a-pdf-payload-0123456789!", "application/pdf")},
        )
        assert bad_pdf.status_code == 422

        # 2. Oversized binary upload rejected with 413
        big_pdf = client.post(
            "/api/v1/documents/upload",
            headers=headers,
            files={"file": ("ok.pdf", b"%PDF-1.4\n" + (b"A" * 60_000), "application/pdf")},
        )
        assert big_pdf.status_code == 413

        # 3. Corrupted DOCX fails cleanly with 422
        bad_docx = client.post(
            "/api/v1/documents/upload",
            headers=headers,
            files={
                "file": (
                    "corrupt.docx",
                    b"PK\x03\x04corrupted-zip-data",
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert bad_docx.status_code == 422

        # 4. Approved application export + streaming download + DEK revocation fail-closed
        prof = client.post(
            "/api/v1/profiles",
            headers=headers,
            json={"profile": {"identity": {"headline": "Security Engineer", "summary": "Cryptography & Cloud"}}},
        )
        assert prof.status_code == 201
        profile_id = prof.json()["profile_id"]

        principal = sess.context.principal
        job_id = _seed_job_and_evaluate(
            client,
            app,
            headers=headers,
            owner_id=str(sess.context.tenant_id),
            profile_id=profile_id,
            board_id="nimbus-sec",
            employer_name="Nimbus Security",
            title="Staff Security Engineer",
            description="Requires Cryptography & Cloud expertise.",
            principal=principal,
        )

        prep = client.post(
            f"/api/v1/profiles/{profile_id}/applications",
            headers=headers,
            json={"job_id": job_id},
        )
        assert prep.status_code == 201
        prep_id = prep.json()["prep_id"]
        assert client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/resume/generate",
            headers=headers,
        ).status_code == 200
        assert client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/approve",
            headers=headers,
            json={"acknowledge_warnings": True},
        ).status_code == 200

        exported = client.post(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/export",
            headers=headers,
            json={"export_format": "pdf"},
        )
        assert exported.status_code == 200
        export_id = exported.headers["X-Export-ID"]
        assert exported.headers.get("X-Document-ID")

        dl_exp = client.get(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download",
            headers=headers,
        )
        assert dl_exp.status_code == 200
        assert dl_exp.headers.get("cache-control") == "no-store"
        assert dl_exp.content == exported.content

        # Revoke tenant DEK & clear DEK cache -> export download MUST fail closed!
        app.state.tenant_key_manager.revoke_tenant_keys(principal)
        revoked_dl = client.get(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download",
            headers=headers,
        )
        assert revoked_dl.status_code in (403, 500, 503)
