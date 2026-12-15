"""Tests for local PDF and DOCX resume ingestion."""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path

import fitz
import pytest
from docx import Document
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.domain.resumes import ResumeIngestionService
from pursue_api.integrations.ai.base import AIProviderStatus
from pursue_api.main import create_app

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _build_synthetic_pdf(
    pages: list[str],
    *,
    title: str | None = None,
    author: str | None = None,
    password: str | None = None,
) -> bytes:
    doc = fitz.open()
    for content in pages:
        page = doc.new_page()
        if content:
            page.insert_text((72, 72), content)
    if title or author:
        doc.set_metadata({"title": title or "", "author": author or ""})

    if password:
        return doc.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256,
            user_pw=password,
            owner_pw=password,
        )
    return doc.tobytes()


def _build_synthetic_docx(
    paragraphs: list[str],
    *,
    table_rows: list[list[str]] | None = None,
    title: str | None = None,
    author: str | None = None,
) -> bytes:
    doc = Document()
    for text in paragraphs:
        doc.add_paragraph(text)
    if table_rows:
        table = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r_idx, row in enumerate(table_rows):
            for c_idx, cell_text in enumerate(row):
                table.cell(r_idx, c_idx).text = cell_text
    if title:
        doc.core_properties.title = title
    if author:
        doc.core_properties.author = author

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class _SpyAIProvider:
    def __init__(self) -> None:
        self.calls = 0

    @property
    def provider_name(self):
        return "gemini"

    def status(self) -> AIProviderStatus:
        self.calls += 1
        return AIProviderStatus(provider="gemini", configured=True, active=False)


def test_extract_valid_pdf_and_cleanup_temp_files(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "db.sqlite"),
    )
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )
    pdf_bytes = _build_synthetic_pdf(
        [
            "SYNTHETIC CANDIDATE\n\nSummary\nDistributed systems engineer.",
            "Experience\nBuilt local ingestion pipelines.",
        ],
        title="Synthetic Resume",
        author="Synthetic Author",
    )

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("folder/../../synthetic_resume.pdf", pdf_bytes, PDF_MIME)},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "synthetic_resume.pdf"
    assert body["document_type"] == "pdf"
    assert body["status"] == "EXTRACTED"
    assert body["page_count"] == 2
    assert "Summary" in body["extracted_text"]
    assert "Built local ingestion pipelines." in body["extracted_text"]
    assert body["character_count"] == len(body["extracted_text"])
    assert body["warnings"] == []
    assert body["metadata"]["title"] == "Synthetic Resume"
    assert body["metadata"]["author"] == "Synthetic Author"
    assert list(temp_dir.iterdir()) == []


def test_extract_valid_docx_preserves_paragraphs_and_tables(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "db.sqlite"),
    )
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )
    docx_bytes = _build_synthetic_docx(
        ["SYNTHETIC ENGINEER", "Core Skills"],
        table_rows=[["Python", "FastAPI"], ["TypeScript", "Next.js"]],
        title="Synthetic DOCX",
    )

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("synthetic_resume.docx", docx_bytes, DOCX_MIME)},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "synthetic_resume.docx"
    assert body["document_type"] == "docx"
    assert body["status"] == "EXTRACTED"
    assert body["page_count"] is None
    assert "SYNTHETIC ENGINEER" in body["extracted_text"]
    assert "Python | FastAPI" in body["extracted_text"]
    assert "TypeScript | Next.js" in body["extracted_text"]
    assert body["character_count"] == len(body["extracted_text"])
    assert body["metadata"]["title"] == "Synthetic DOCX"
    assert list(temp_dir.iterdir()) == []


def test_extract_scanned_pdf_returns_ocr_required(client: TestClient) -> None:
    # Synthetic page containing a vector rectangle only (no selectable text).
    doc = fitz.open()
    page = doc.new_page()
    page.draw_rect(fitz.Rect(50, 50, 200, 200))
    scanned_pdf = doc.tobytes()

    response = client.post(
        "/api/v1/resumes/extract",
        files={"file": ("scanned_synthetic.pdf", scanned_pdf, PDF_MIME)},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "OCR_REQUIRED"
    assert body["extracted_text"] == ""
    assert body["character_count"] == 0
    assert body["page_count"] == 1
    assert len(body["warnings"]) == 1
    assert "OCR" in body["warnings"][0]


@pytest.mark.parametrize(
    "filename,content_type",
    [
        ("resume.txt", "text/plain"),
        ("resume.exe", "application/octet-stream"),
        ("resume", "application/pdf"),
    ],
)
def test_rejects_unsupported_extensions(
    client: TestClient, filename: str, content_type: str
) -> None:
    response = client.post(
        "/api/v1/resumes/extract",
        files={"file": (filename, b"%PDF-1.4\nsynthetic", content_type)},
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_file_type"


def test_rejects_mime_mismatch(client: TestClient) -> None:
    pdf_bytes = _build_synthetic_pdf(["Synthetic"])
    response = client.post(
        "/api/v1/resumes/extract",
        files={"file": ("synthetic.pdf", pdf_bytes, "text/plain")},
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "unsupported_media_type"


def test_rejects_pdf_with_invalid_signature_and_cleans_temp_file(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(_env_file=None, env="test", db_path=str(tmp_path / "db.sqlite"))
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )
    docx_bytes = _build_synthetic_docx(["Actually a DOCX"])

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("spoofed.pdf", docx_bytes, PDF_MIME)},
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_file_signature"
    assert list(temp_dir.iterdir()) == []


def test_rejects_zip_without_docx_structure(client: TestClient) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("hello.txt", "not a docx")

    response = client.post(
        "/api/v1/resumes/extract",
        files={"file": ("fake.docx", buf.getvalue(), DOCX_MIME)},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_file_signature"


def test_rejects_oversized_upload_and_cleans_temp_file(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "db.sqlite"),
        max_upload_size_bytes=1024,
    )
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("large.pdf", b"%PDF-1.4\n" + b"A" * 2048, PDF_MIME)},
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "file_too_large"
    assert list(temp_dir.iterdir()) == []


def test_rejects_empty_file_and_cleans_temp_file(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(_env_file=None, env="test", db_path=str(tmp_path / "db.sqlite"))
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("empty.pdf", b"", PDF_MIME)},
        )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "empty_file"
    assert list(temp_dir.iterdir()) == []


def test_rejects_corrupt_pdf_and_corrupt_docx_and_cleans_temp_files(tmp_path: Path) -> None:
    temp_dir = tmp_path / "ingest_tmp"
    settings = Settings(_env_file=None, env="test", db_path=str(tmp_path / "db.sqlite"))
    service = ResumeIngestionService(
        max_upload_size_bytes=settings.max_upload_size_bytes,
        temp_dir=temp_dir,
    )

    app = create_app(settings=settings, resume_service=service)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        pdf_res = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("corrupt.pdf", b"%PDF-1.4\n%%%corrupt-data%%%", PDF_MIME)},
        )
        docx_res = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("corrupt.docx", b"PK\x03\x04corrupt-zip-data", DOCX_MIME)},
        )

    assert pdf_res.status_code == 422
    assert pdf_res.json()["error"]["code"] == "malformed_document"
    assert docx_res.status_code == 422
    assert docx_res.json()["error"]["code"] == "malformed_document"
    assert list(temp_dir.iterdir()) == []


def test_rejects_password_protected_pdf(client: TestClient) -> None:
    encrypted_pdf = _build_synthetic_pdf(["Secret"], password="pass")
    response = client.post(
        "/api/v1/resumes/extract",
        files={"file": ("locked.pdf", encrypted_pdf, PDF_MIME)},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "malformed_document"


def test_extraction_does_not_invoke_ai_provider_or_log_sensitive_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    spy_ai = _SpyAIProvider()
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "db.sqlite"),
        ai_provider="gemini",
    )
    pdf_bytes = _build_synthetic_pdf(
        ["CONFIDENTIAL_SYNTHETIC_BODY_TOKEN"],
        author="Synthetic Person Name",
    )

    app = create_app(settings=settings, ai_provider=spy_ai)
    with caplog.at_level(logging.INFO, logger="pursue_api"):
        with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
            response = client.post(
                "/api/v1/resumes/extract",
                files={"file": ("John_Doe_Secret_Filename.pdf", pdf_bytes, PDF_MIME)},
            )

    assert response.status_code == 200
    assert spy_ai.calls == 0

    combined_logs = "\n".join(
        f"{rec.getMessage()} {vars(rec)}" for rec in caplog.records
    )
    assert "CONFIDENTIAL_SYNTHETIC_BODY_TOKEN" not in combined_logs
    assert "John_Doe_Secret_Filename.pdf" not in combined_logs
    assert "Synthetic Person Name" not in combined_logs


def test_rejects_oversized_http_content_length_and_binary_upload_cap(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "db.sqlite"),
        db_key_provider="in_memory_test",
        ai_provider="none",
        max_upload_size_bytes=4_250_000,
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        tok = app.state.api_token_store.get_token().get_secret_value()
        headers = {"Authorization": f"Bearer {tok}"}

        # Pre-check HTTP request size guard above 4,500,000 bytes returns 413
        too_big_http = client.post(
            "/api/v1/resumes/extract",
            headers={**headers, "Content-Length": "4600000"},
            files={"file": ("small.pdf", _build_synthetic_pdf(["ok"]), PDF_MIME)},
        )
        assert too_big_http.status_code == 413

        # Binary payload > max_upload_size_bytes returns 413 on /api/v1/documents/upload
        app_small = create_app(
            settings=settings.model_copy(
                update={
                    "db_path": str(tmp_path / "db-small.sqlite"),
                    "max_upload_size_bytes": 512,
                    "object_storage_provider": "local",
                    "local_storage_dir": str(tmp_path / "obj"),
                }
            )
        )
        with TestClient(app_small) as small_client:
            small_tok = app_small.state.api_token_store.get_token().get_secret_value()
            oversized = _build_synthetic_pdf(["A" * 500])
            assert len(oversized) > 512
            res = small_client.post(
                "/api/v1/documents/upload",
                headers={"Authorization": f"Bearer {small_tok}"},
                files={"file": ("over.pdf", oversized, PDF_MIME)},
            )
            assert res.status_code == 413
