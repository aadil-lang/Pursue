"""Automated verification smoke script for Phase 2 Step P2-00 (Vercel Staging Spike).

Usage:
  1. Local ASGI verification (default, runs without network):
       apps/api/.venv/Scripts/python.exe scripts/verify_p2_00_vercel_staging.py --local-asgi
  2. Live Vercel Preview verification (requires deployed preview URL):
       apps/api/.venv/Scripts/python.exe scripts/verify_p2_00_vercel_staging.py --base-url https://<preview>.vercel.app [--token <staging-bearer-token>]
"""

from __future__ import annotations

import argparse
import importlib
import io
import os
import secrets
import sys
from pathlib import Path

import fitz
import httpx
from docx import Document

REPO_ROOT = Path(__file__).resolve().parent.parent
API_SRC = REPO_ROOT / "apps" / "api" / "src"
if str(API_SRC) not in sys.path:
    sys.path.insert(0, str(API_SRC))


def _build_sample_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "PURSUE P2-00 Staging Smoke PDF")
    return doc.tobytes()


def _build_sample_docx() -> bytes:
    doc = Document()
    doc.add_paragraph("PURSUE P2-00 Staging Smoke DOCX")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def verify_hosted_imports() -> None:
    """Confirm critical Phase 2 hosted Python libraries import cleanly."""
    for mod in ("cryptography", "docx", "fastapi", "fitz", "google.genai", "pymupdf"):
        importlib.import_module(mod)


def run_local_asgi_checks() -> None:
    from fastapi.testclient import TestClient

    verify_hosted_imports()
    token = secrets.token_urlsafe(32)
    os.environ["PURSUE_RUNTIME_MODE"] = "vercel_staging"
    os.environ["PURSUE_ENV"] = "production"
    os.environ["PURSUE_API_SESSION_TOKEN"] = token

    sys.modules.pop("pursue_api.vercel_app", None)
    vercel_app_module = importlib.import_module("pursue_api.vercel_app")

    with TestClient(vercel_app_module.app) as client:
        for path in ("/health", "/api/v1/health"):
            res = client.get(path)
            assert res.status_code == 200, f"{path} returned {res.status_code}: {res.text}"
            body = res.json()
            assert body["database"]["backend"] == "vercel_staging", body
            assert body["database"]["encrypted"] is False, body

        unauth = client.post("/api/v1/resumes/extract")
        assert unauth.status_code == 401, f"Expected 401, got {unauth.status_code}"

        headers = {"Authorization": f"Bearer {token}"}
        pdf_res = client.post(
            "/api/v1/resumes/extract",
            headers=headers,
            files={"file": ("smoke.pdf", _build_sample_pdf(), "application/pdf")},
        )
        assert pdf_res.status_code == 200, pdf_res.text
        assert "PURSUE P2-00 Staging Smoke PDF" in pdf_res.json()["extracted_text"]

        docx_res = client.post(
            "/api/v1/resumes/extract",
            headers=headers,
            files={
                "file": (
                    "smoke.docx",
                    _build_sample_docx(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert docx_res.status_code == 200, docx_res.text
        assert "PURSUE P2-00 Staging Smoke DOCX" in docx_res.json()["extracted_text"]

    print("PASS: P2-00 local ASGI vercel_staging smoke checks passed.")


def run_remote_checks(base_url: str, token: str | None) -> None:
    normalized = base_url.rstrip("/")
    with httpx.Client(base_url=normalized, timeout=30.0) as client:
        home_res = client.get("/")
        assert home_res.status_code == 200, f"GET / returned {home_res.status_code}"

        for path in ("/health", "/api/v1/health"):
            res = client.get(path)
            assert res.status_code == 200, f"GET {path} returned {res.status_code}: {res.text}"
            body = res.json()
            assert body["status"] == "ok", body
            assert body["database"]["backend"] == "vercel_staging", body

        unauth = client.post("/api/v1/resumes/extract")
        assert unauth.status_code == 401, f"Expected 401, got {unauth.status_code}"

        if token:
            pdf_res = client.post(
                "/api/v1/resumes/extract",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": ("smoke.pdf", _build_sample_pdf(), "application/pdf")},
            )
            assert pdf_res.status_code == 200, pdf_res.text
            assert "PURSUE P2-00 Staging Smoke PDF" in pdf_res.json()["extracted_text"]

    print(f"PASS: P2-00 live preview checks passed against {normalized}.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Phase 2 P2-00 Vercel staging.")
    parser.add_argument(
        "--local-asgi",
        action="store_true",
        help="Run smoke checks in-process against pursue_api.vercel_app:app.",
    )
    parser.add_argument(
        "--base-url",
        type=str,
        default="",
        help="Live Vercel Preview URL (e.g. https://pursue-git-foo.vercel.app).",
    )
    parser.add_argument(
        "--token",
        type=str,
        default="",
        help="Optional PURSUE_API_SESSION_TOKEN for authenticated live /api/v1/resumes/extract smoke check.",
    )
    args = parser.parse_args()

    if args.base_url:
        run_remote_checks(args.base_url, args.token.strip() or None)
    else:
        run_local_asgi_checks()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
