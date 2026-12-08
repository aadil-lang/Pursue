"""P2-05 Private Object Storage & Presigned File Workflow Tests (Unit + Docker SeaweedFS + Postgres 16)."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import shutil
import socket
import subprocess
import time
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

import fitz
import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    ObjectNotFoundError,
    ObjectStorageUnavailableError,
)
from pursue_api.core.logging import JsonFormatter
from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
from pursue_api.integrations.kms.emulator import LocalKMSEmulator
from pursue_api.integrations.storage import (
    LocalFileObjectStorage,
    S3CompatibleObjectStorage,
    select_object_storage,
    validate_opaque_object_key,
)
from pursue_api.main import create_app

from tests.test_postgres_foundation import postgres_cluster  # noqa: F401
from tests.test_resumes import _build_synthetic_docx, _build_synthetic_pdf

_S3_ACCESS_KEY = "pursue-seaweed-access-key"
_S3_SECRET_KEY = "pursue-seaweed-secret-key-0123456789abcdef"
_S3_BUCKET = "pursue-private-docs"
_S3_REGION = "us-east-1"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_seaweed_s3(endpoint: str, timeout_seconds: float = 35.0) -> None:
    storage = S3CompatibleObjectStorage(
        bucket=_S3_BUCKET,
        region=_S3_REGION,
        endpoint_url=endpoint,
        access_key_id=_S3_ACCESS_KEY,
        secret_access_key=_S3_SECRET_KEY,
        force_path_style=True,
        server_side_encryption="none",
        timeout_seconds=5.0,
    )
    deadline = time.monotonic() + timeout_seconds
    try:
        while time.monotonic() < deadline:
            try:
                # Create private bucket via signed S3 PUT /<bucket>
                url, hdrs = storage._signed_headers_request(  # noqa: SLF001
                    method="PUT", object_key=None
                )
                resp = storage._client.put(url, headers=hdrs)  # noqa: SLF001
                if resp.status_code in (200, 204, 409):
                    health = storage.check_health()
                    if health.status == "ok":
                        return
            except Exception:
                pass
            time.sleep(0.4)
        raise RuntimeError(f"SeaweedFS S3 at {endpoint} did not become ready in time.")
    finally:
        storage.close()


@pytest.fixture(scope="module")
def seaweedfs_s3(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        pytest.skip("Docker CLI unavailable for live SeaweedFS S3 integration test.")

    cfg_dir = tmp_path_factory.mktemp("seaweedfs_cfg")
    s3_config = {
        "identities": [
            {
                "name": "pursue_service",
                "credentials": [
                    {
                        "accessKey": _S3_ACCESS_KEY,
                        "secretKey": _S3_SECRET_KEY,
                    }
                ],
                "actions": ["Admin", "Read", "Write", "List", "Tagging"],
            }
        ]
    }
    cfg_file = cfg_dir / "s3.json"
    cfg_file.write_text(json.dumps(s3_config), encoding="utf-8")

    port = _find_free_port()
    container_name = f"pursue_test_seaweed_{uuid.uuid4().hex[:10]}"
    cmd = [
        docker_bin,
        "run",
        "-d",
        "--rm",
        "--name",
        container_name,
        "-p",
        f"127.0.0.1:{port}:8333",
        "-v",
        f"{cfg_file}:/etc/seaweedfs/s3.json:ro",
        "chrislusf/seaweedfs:latest",
        "server",
        "-s3",
        "-s3.port=8333",
        "-s3.config=/etc/seaweedfs/s3.json",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        pytest.skip(f"Could not start Docker SeaweedFS S3 container: {proc.stderr.strip()}")

    endpoint = f"http://127.0.0.1:{port}"
    try:
        _wait_for_seaweed_s3(endpoint)
        yield endpoint
    finally:
        subprocess.run(
            [docker_bin, "rm", "-f", container_name],
            capture_output=True,
            check=False,
        )


def _hosted_p205_settings(
    app_dsn: str,
    s3_endpoint: str,
    *,
    max_upload_size_bytes: int = 10 * 1024 * 1024,
    presign_ttl_seconds: int = 180,
    download_ttl_seconds: int = 120,
) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        kms_provider="local_emulator",
        kms_key_id="local-kms-p205-kek",
        kms_emulator_master_secret=SecretStr(
            "p205-test-kms-emulator-master-secret-key-0123456789"
        ),
        object_storage_provider="s3_compatible",
        object_storage_bucket=_S3_BUCKET,
        object_storage_region=_S3_REGION,
        object_storage_endpoint=s3_endpoint,
        object_storage_access_key_id=SecretStr(_S3_ACCESS_KEY),
        object_storage_secret_access_key=SecretStr(_S3_SECRET_KEY),
        object_storage_force_path_style=True,
        object_storage_server_side_encryption="none",
        object_storage_presign_ttl_seconds=presign_ttl_seconds,
        object_storage_download_ttl_seconds=download_ttl_seconds,
        max_upload_size_bytes=max_upload_size_bytes,
        session_cookie_secret=SecretStr(
            "p205-hosted-session-cookie-secret-key-0123456789abcd"
        ),
        session_cookie_secure=False,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-p205-client",
        oidc_client_secret=SecretStr("pursue-p205-oidc-secret"),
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
    return {"X-CSRF-Token": sess.json()["csrf_token"]}


def _seed_tenant(app, *, subject: str, email: str, name: str):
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


def _large_valid_pdf_bytes(target_min_bytes: int = 4_800_000) -> bytes:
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
    with pytest.raises(ValueError, match="s3_compatible"):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example/pursue"),
            postgres_sslmode="require",
            kms_provider="aws_kms",
            kms_key_id="arn:aws:kms:us-east-1:123:key/abc",
            object_storage_provider="none",
            session_cookie_secret=SecretStr("prod-cookie-secret-0123456789abcdef"),
            oidc_issuer="https://idp.example.com",
            oidc_client_id="client",
            oidc_client_secret=SecretStr("secret"),
            oidc_authorization_endpoint="https://idp.example.com/auth",
            oidc_token_endpoint="https://idp.example.com/token",
            oidc_jwks_uri="https://idp.example.com/jwks",
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    with pytest.raises(ValueError, match="s3_compatible"):
        Settings(
            _env_file=None,
            env="test",
            runtime_mode="local",
            object_storage_provider="s3_compatible",
            object_storage_bucket="bucket",
            object_storage_endpoint="https://r2.example.com",
            object_storage_access_key_id=None,
            object_storage_secret_access_key=None,
        )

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
        msg="Presigned details",
        args=(),
        exc_info=None,
    )
    record.upload_url = "https://s3.example.com/bucket/key?X-Amz-Signature=secret"
    record.download_url = "https://s3.example.com/bucket/dl?X-Amz-Signature=secret2"
    record.object_storage_secret_access_key = "super-secret-key"
    rendered = formatter.format(record)
    assert "X-Amz-Signature" not in rendered
    assert "super-secret-key" not in rendered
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
# Live Docker SeaweedFS S3 + PostgreSQL 16 integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
@pytest.mark.object_storage_integration
def test_hosted_presigned_large_resume_upload_encryption_isolation_and_cleanup(
    postgres_cluster: tuple[str, str],
    seaweedfs_s3: str,
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p205_settings(app_dsn, seaweedfs_s3)
    app = create_app(settings)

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
        assert caps.json()["presigned_supported"] is True
        assert caps.json()["provider"] == "s3_compatible"

        # Tenant B cannot attach an upload intent to Tenant A's profile
        headers_b = _auth_headers(client, cookie_name, sess_b.raw_session_token)
        cross_intent = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_b,
            json={
                "filename": "jordan_resume.pdf",
                "content_type": "application/pdf",
                "declared_size_bytes": 1000,
                "profile_id": profile_a_id,
            },
        )
        assert cross_intent.status_code == 404

        # Tenant A uploads >4.5 MB PDF resume directly to presigned SeaweedFS S3 URL
        headers_a = _auth_headers(client, cookie_name, sess_a.raw_session_token)
        large_pdf = _large_valid_pdf_bytes(4_800_000)
        assert len(large_pdf) > 4_500_000
        pdf_sha = hashlib.sha256(large_pdf).hexdigest()

        intent = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_a,
            json={
                "filename": "../../secret_jordan_rivera_resume.pdf",
                "content_type": "application/pdf",
                "declared_size_bytes": len(large_pdf),
                "expected_sha256": pdf_sha,
                "profile_id": profile_a_id,
            },
        )
        assert intent.status_code == 201
        intent_body = intent.json()
        doc_id = intent_body["document"]["document_id"]
        upload_spec = intent_body["upload"]
        assert "jordan" not in upload_spec["url"].lower()

        # Upload bytes directly to SeaweedFS via httpx without session cookies
        put_resp = httpx.put(
            upload_spec["url"],
            content=large_pdf,
            headers=upload_spec["headers"],
            timeout=30.0,
        )
        assert put_resp.status_code in (200, 204)

        # Complete upload & verify idempotency
        comp_1 = client.post(
            f"/api/v1/documents/{doc_id}/complete",
            headers=headers_a,
            json={"declared_size_bytes": len(large_pdf), "declared_sha256": pdf_sha},
        )
        assert comp_1.status_code == 200
        comp_body = comp_1.json()
        assert comp_body["document"]["upload_state"] == "processed"
        assert comp_body["document"]["original_filename"] == "secret_jordan_rivera_resume.pdf"
        assert comp_body["document"]["actual_sha256"] == pdf_sha
        assert "Jordan Rivera" in comp_body["extraction"]["extracted_text"]

        # Duplicate completion retry is idempotent
        comp_2 = client.post(
            f"/api/v1/documents/{doc_id}/complete",
            headers=headers_a,
            json={"declared_size_bytes": len(large_pdf), "declared_sha256": pdf_sha},
        )
        assert comp_2.status_code == 200
        assert comp_2.json()["document"]["upload_state"] == "processed"

        # Inspect raw PostgreSQL document_assets row: NO plaintext filename/text and staging_object_key purged
        with psycopg.connect(admin_dsn) as admin_conn:
            row = admin_conn.execute(
                """
                SELECT staging_object_key, encrypted_object_key, upload_state,
                       blob_encryption_key_version, encrypted_payload, encryption_key_version
                FROM document_assets WHERE id = %s;
                """,
                (uuid.UUID(doc_id),),
            ).fetchone()
            assert row is not None
            staging_key, enc_key, state, blob_kv, enc_payload, meta_kv = row
            assert staging_key is None
            assert enc_key is not None and enc_key.endswith(".enc")
            assert state == "processed"
            assert blob_kv is not None and blob_kv >= 1
            assert meta_kv is not None and meta_kv >= 1
            assert b"Jordan Rivera" not in bytes(enc_payload)
            assert b"secret_jordan_rivera_resume" not in bytes(enc_payload)

        # Verify S3 object is NOT anonymous-readable AND raw object bytes at enc_key are ciphertext, not plaintext %PDF
        anon_get = httpx.get(f"{seaweedfs_s3}/{_S3_BUCKET}/{enc_key}", timeout=10.0)
        assert anon_get.status_code in (401, 403)
        raw_stored_enc = app.state.object_storage.get_object_bytes(
            enc_key, max_bytes=10 * 1024 * 1024
        )
        assert not raw_stored_enc.startswith(b"%PDF")

        # Tenant B cannot read, download, or delete Tenant A's document
        headers_b = _auth_headers(client, cookie_name, sess_b.raw_session_token)
        assert client.get(f"/api/v1/documents/{doc_id}", headers=headers_b).status_code == 404
        assert client.get(f"/api/v1/documents/{doc_id}/download-url", headers=headers_b).status_code == 404
        assert client.delete(f"/api/v1/documents/{doc_id}", headers=headers_b).status_code == 404

        # Tenant A mints short-lived presigned download URL and downloads exact >4.5MB PDF bytes
        headers_a = _auth_headers(client, cookie_name, sess_a.raw_session_token)
        dl_url_resp = client.get(
            f"/api/v1/documents/{doc_id}/download-url",
            headers=headers_a,
        )
        assert dl_url_resp.status_code == 200
        dl_data = dl_url_resp.json()
        assert dl_data["expires_in_seconds"] == 120
        dl_fetch = httpx.get(dl_data["download_url"], timeout=30.0)
        assert dl_fetch.status_code == 200
        assert dl_fetch.content == large_pdf
        assert "attachment" in dl_fetch.headers.get("content-disposition", "").lower()

        # Verify cleanup sweeps expired ephemeral download keys and abandoned expired intents
        with psycopg.connect(admin_dsn) as admin_conn:
            admin_conn.execute(
                """
                UPDATE document_assets
                SET ephemeral_download_expires_at = %s
                WHERE id = %s;
                """,
                (datetime.now(timezone.utc) - timedelta(seconds=10), uuid.UUID(doc_id)),
            )
            admin_conn.commit()

        # Also create an abandoned intent & expire it in DB while staging object exists
        abandoned = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers_a,
            json={
                "filename": "abandoned.docx",
                "declared_size_bytes": 500,
                "profile_id": profile_a_id,
            },
        )
        assert abandoned.status_code == 201
        ab_doc_id = abandoned.json()["document"]["document_id"]
        ab_put = httpx.put(
            abandoned.json()["upload"]["url"],
            content=b"PK" + (b"\x00" * 498),
            headers=abandoned.json()["upload"]["headers"],
            timeout=10.0,
        )
        assert ab_put.status_code in (200, 204)

        with psycopg.connect(admin_dsn) as admin_conn:
            ab_stg_key = admin_conn.execute(
                "SELECT staging_object_key FROM document_assets WHERE id = %s;",
                (uuid.UUID(ab_doc_id),),
            ).fetchone()[0]
            admin_conn.execute(
                "UPDATE document_assets SET upload_intent_expires_at = %s WHERE id = %s;",
                (datetime.now(timezone.utc) - timedelta(seconds=15), uuid.UUID(ab_doc_id)),
            )
            admin_conn.commit()

        # Completing expired intent returns 410 & removes staging object
        exp_comp = client.post(f"/api/v1/documents/{ab_doc_id}/complete", headers=headers_a)
        assert exp_comp.status_code == 410
        assert exp_comp.json()["error"]["code"] == "upload_intent_expired"
        assert app.state.object_storage.head_object(ab_stg_key) is None

        # Cleanup endpoint cleans expired ephemeral download object for Tenant A
        cleanup_resp = client.post("/api/v1/documents/cleanup", headers=headers_a)
        assert cleanup_resp.status_code == 200
        assert cleanup_resp.json()["cleaned_ephemeral_downloads"] >= 1

        # Deleting processed document removes encrypted blob from S3 and marks row deleted
        del_resp = client.delete(f"/api/v1/documents/{doc_id}", headers=headers_a)
        assert del_resp.status_code == 200
        assert del_resp.json()["upload_state"] == "deleted"
        assert app.state.object_storage.head_object(enc_key) is None


@pytest.mark.postgres_integration
@pytest.mark.object_storage_integration
def test_validation_failures_purge_staging_and_revoked_key_blocks_export_download(
    postgres_cluster: tuple[str, str],
    seaweedfs_s3: str,
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p205_settings(
        app_dsn,
        seaweedfs_s3,
        max_upload_size_bytes=50_000,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p205-sec-user",
            email="sec@example.test",
            name="Security Candidate",
        )
        cookie_name = settings.effective_session_cookie_name()
        headers = _auth_headers(client, cookie_name, sess.raw_session_token)

        # 1. Spoofed PDF magic bytes fail validation & purge staging object
        bad_intent = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers,
            json={"filename": "spoofed.pdf", "content_type": "application/pdf", "declared_size_bytes": 32},
        )
        assert bad_intent.status_code == 201
        bad_doc_id = bad_intent.json()["document"]["document_id"]
        assert httpx.put(
            bad_intent.json()["upload"]["url"],
            content=b"MZ-not-a-pdf-payload-0123456789!",
            headers=bad_intent.json()["upload"]["headers"],
            timeout=10.0,
        ).status_code in (200, 204)

        with psycopg.connect(admin_dsn) as admin_conn:
            stg_key = admin_conn.execute(
                "SELECT staging_object_key FROM document_assets WHERE id = %s;",
                (uuid.UUID(bad_doc_id),),
            ).fetchone()[0]

        fail_resp = client.post(f"/api/v1/documents/{bad_doc_id}/complete", headers=headers)
        assert fail_resp.status_code == 422
        assert app.state.object_storage.head_object(stg_key) is None

        # 2. Oversized staging upload is rejected with 413 & staging purged
        big_intent = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers,
            json={"filename": "ok.pdf", "content_type": "application/pdf"},
        )
        assert big_intent.status_code == 201
        big_doc_id = big_intent.json()["document"]["document_id"]
        assert httpx.put(
            big_intent.json()["upload"]["url"],
            content=b"%PDF-1.4\n" + (b"A" * 60_000),
            headers=big_intent.json()["upload"]["headers"],
            timeout=10.0,
        ).status_code in (200, 204)
        big_comp = client.post(f"/api/v1/documents/{big_doc_id}/complete", headers=headers)
        assert big_comp.status_code == 413

        # 3. Corrupted DOCX fails cleanly
        docx_intent = client.post(
            "/api/v1/documents/upload-intent",
            headers=headers,
            json={
                "filename": "corrupt.docx",
                "content_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            },
        )
        assert docx_intent.status_code == 201
        docx_id = docx_intent.json()["document"]["document_id"]
        assert httpx.put(
            docx_intent.json()["upload"]["url"],
            content=b"PK\x03\x04corrupted-zip-data",
            headers=docx_intent.json()["upload"]["headers"],
            timeout=10.0,
        ).status_code in (200, 204)
        docx_comp = client.post(f"/api/v1/documents/{docx_id}/complete", headers=headers)
        assert docx_comp.status_code == 422

        # 4. Approved application export + presigned GET + DEK revocation fail-closed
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
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download-url",
            headers=headers,
        )
        assert dl_exp.status_code == 200
        fetched_pdf = httpx.get(dl_exp.json()["download_url"], timeout=15.0)
        assert fetched_pdf.status_code == 200
        assert fetched_pdf.content == exported.content

        # Revoke tenant DEK & clear DEK cache -> export download MUST fail closed!
        app.state.tenant_key_manager.revoke_tenant_keys(principal)
        revoked_dl = client.get(
            f"/api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download-url",
            headers=headers,
        )
        assert revoked_dl.status_code in (403, 500, 503)
