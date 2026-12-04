"""Verification tests for Phase 2 Step P2-00 Vercel staging compatibility mode."""

from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path

import fitz
import jsonschema
import pytest
from docx import Document
from fastapi.testclient import TestClient
from pydantic import SecretStr

import pursue_api.persistence.sqlite as sqlite_module
from pursue_api.core.config import Settings
from pursue_api.core.exceptions import CredentialStoreError, PersistenceError
from pursue_api.integrations.ai.credentials import EnvOnlyAICredentialStore
from pursue_api.main import create_app
from pursue_api.persistence.keys import InMemoryTestKeyProvider

REPO_ROOT = Path(__file__).resolve().parents[3]
HEALTH_SCHEMA_PATH = (
    REPO_ROOT / "packages" / "contracts" / "schemas" / "health-response.schema.json"
)


def _sample_pdf_bytes() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Synthetic P2-00 Staging Resume PDF")
    return doc.tobytes()


def _sample_docx_bytes() -> bytes:
    doc = Document()
    doc.add_paragraph("Synthetic P2-00 Staging Resume DOCX")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_vercel_staging_health_auth_and_resume_extraction_without_sqlite(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VERCEL_URL", "pursue-staging-abc.vercel.app")
    settings = Settings(
        _env_file=None,
        env="production",
        runtime_mode="vercel_staging",
        api_session_token=SecretStr("staging-token-for-p2-00-verification-012345"),
        discovery_scheduler_enabled=True,  # Must stay disabled in vercel_staging
    )
    app = create_app(settings=settings)
    schema = json.loads(HEALTH_SCHEMA_PATH.read_text(encoding="utf-8"))

    with TestClient(app) as client:
        for health_path in ("/health", "/api/v1/health"):
            res = client.get(health_path)
            assert res.status_code == 200
            payload = res.json()
            jsonschema.validate(instance=payload, schema=schema)
            assert payload["database"] == {
                "status": "ok",
                "backend": "vercel_staging",
                "encrypted": False,
            }

        # Unauthenticated calls remain fail-closed (401)
        unauth_extract = client.post("/api/v1/resumes/extract")
        assert unauth_extract.status_code == 401

        # Untrusted cross-origin requests remain blocked (403)
        bad_origin = client.get(
            "/health",
            headers={"Origin": "https://evil.example.com"},
        )
        assert bad_origin.status_code == 403

        # Trusted Vercel deployment origin is permitted automatically in vercel_staging
        ok_origin_headers = {
            "Authorization": "Bearer staging-token-for-p2-00-verification-012345",
            "Origin": "https://pursue-staging-abc.vercel.app",
        }

        pdf_res = client.post(
            "/api/v1/resumes/extract",
            headers=ok_origin_headers,
            files={"file": ("resume.pdf", _sample_pdf_bytes(), "application/pdf")},
        )
        assert pdf_res.status_code == 200
        assert "Synthetic P2-00 Staging Resume PDF" in pdf_res.json()["extracted_text"]

        docx_res = client.post(
            "/api/v1/resumes/extract",
            headers=ok_origin_headers,
            files={
                "file": (
                    "resume.docx",
                    _sample_docx_bytes(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert docx_res.status_code == 200
        assert "Synthetic P2-00 Staging Resume DOCX" in docx_res.json()["extracted_text"]

        # Persistence routes fail closed with 503 staging_persistence_unconfigured
        profiles_res = client.get("/api/v1/profiles", headers=ok_origin_headers)
        assert profiles_res.status_code == 503
        assert profiles_res.json()["error"]["code"] == "staging_persistence_unconfigured"

        # AI credential mutation stays blocked in vercel_staging
        assert isinstance(app.state.ai_credential_store, EnvOnlyAICredentialStore)
        with pytest.raises(CredentialStoreError):
            app.state.ai_credential_store.set_api_key(SecretStr("AIzaFake"))

    assert app.state.discovery_scheduler.is_running is False


def test_vercel_app_entrypoint_exports_fastapi_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PURSUE_RUNTIME_MODE", "vercel_staging")
    monkeypatch.setenv("PURSUE_ENV", "production")
    monkeypatch.setenv(
        "PURSUE_API_SESSION_TOKEN",
        "staging-entrypoint-token-0123456789abcdef",
    )
    sys.modules.pop("pursue_api.vercel_app", None)
    vercel_app_module = importlib.import_module("pursue_api.vercel_app")

    assert hasattr(vercel_app_module, "app")
    with TestClient(vercel_app_module.app) as client:
        res = client.get("/api/v1/health")
        assert res.status_code == 200
        assert res.json()["database"]["backend"] == "vercel_staging"
        assert res.json()["database"]["encrypted"] is False


def test_sqlite_boundary_fails_closed_if_sqlcipher_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sqlite_module, "sqlcipher", None)
    with pytest.raises(PersistenceError, match="sqlcipher3"):
        sqlite_module.SQLiteStorageBoundary(
            ":memory:",
            key_provider=InMemoryTestKeyProvider(env="test"),
        )
