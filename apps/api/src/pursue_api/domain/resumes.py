"""Local resume validation and text extraction domain service."""

from __future__ import annotations

import logging
import os
import re
import tempfile
import uuid
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import fitz
from docx import Document
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph

from pursue_api.core.exceptions import (
    EmptyFileError,
    FileTooLargeError,
    InvalidFileSignatureError,
    MalformedDocumentError,
    UnsupportedFileTypeError,
)

logger = logging.getLogger("pursue_api.domain.resumes")

ResumeDocumentType = Literal["pdf", "docx"]
ResumeExtractionStatus = Literal["EXTRACTED", "OCR_REQUIRED"]

_PDF_ALLOWED_MIMES: frozenset[str] = frozenset(
    {"application/pdf", "application/x-pdf"}
)
_DOCX_ALLOWED_MIMES: frozenset[str] = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
)

_MAX_DOCX_ARCHIVE_ENTRIES = 1000
_MAX_DOCX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 50 MB zip-bomb safety cap
_PDF_HEADER_SCAN_BYTES = 1024
_ZIP_LOCAL_HEADER_MAGIC = b"PK\x03\x04"
_PDF_HEADER_MAGIC = b"%PDF-"


@dataclass(frozen=True, slots=True)
class ResumeMetadata:
    """Basic document metadata extracted locally when available."""

    title: str | None
    author: str | None
    subject: str | None
    creator: str | None


@dataclass(frozen=True, slots=True)
class ResumeExtractionResult:
    """Domain output for a locally extracted resume."""

    extraction_id: str
    filename: str
    document_type: ResumeDocumentType
    extracted_text: str
    character_count: int
    page_count: int | None
    status: ResumeExtractionStatus
    warnings: list[str]
    metadata: ResumeMetadata | None


def sanitize_filename(raw_filename: str | None) -> str:
    """Extract a safe basename from a client-supplied filename."""
    if not raw_filename:
        raise UnsupportedFileTypeError("Uploaded file must include a filename.")
    # Normalize both Windows and POSIX separators before taking basename.
    basename = Path(raw_filename.replace("\\", "/")).name.strip()
    if not basename or basename in {".", ".."}:
        raise UnsupportedFileTypeError("Uploaded file must include a valid filename.")
    return basename


def detect_document_type(
    filename: str, content_type: str | None
) -> ResumeDocumentType:
    """Validate file extension and client-provided MIME type consistency."""
    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        expected_type: ResumeDocumentType = "pdf"
        allowed_mimes = _PDF_ALLOWED_MIMES
    elif extension == ".docx":
        expected_type = "docx"
        allowed_mimes = _DOCX_ALLOWED_MIMES
    else:
        raise UnsupportedFileTypeError(
            "Unsupported file extension. Only PDF (.pdf) and DOCX (.docx) files are accepted.",
            status_code=400,
            code="unsupported_file_type",
        )

    if content_type is not None:
        normalized_mime = content_type.split(";", 1)[0].strip().lower()
        if normalized_mime and normalized_mime not in allowed_mimes:
            raise UnsupportedFileTypeError(
                f"MIME type '{normalized_mime}' does not match expected {expected_type.upper()} document format.",
                status_code=415,
                code="unsupported_media_type",
                details={"document_type": expected_type},
            )

    return expected_type


def _normalize_optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned else None


def _normalize_extracted_block(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    collapsed = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", collapsed)


def _validate_magic_bytes(file_path: Path, doc_type: ResumeDocumentType) -> None:
    with file_path.open("rb") as handle:
        header = handle.read(_PDF_HEADER_SCAN_BYTES)

    if doc_type == "pdf":
        if _PDF_HEADER_MAGIC not in header:
            raise InvalidFileSignatureError(
                "File content does not match a valid PDF signature."
            )
    elif doc_type == "docx":
        if not header.startswith(_ZIP_LOCAL_HEADER_MAGIC):
            raise InvalidFileSignatureError(
                "File content does not match a valid DOCX (ZIP) signature."
            )


def _validate_docx_archive(file_path: Path) -> None:
    try:
        with zipfile.ZipFile(file_path, "r") as archive:
            infos = archive.infolist()
            if len(infos) > _MAX_DOCX_ARCHIVE_ENTRIES:
                raise MalformedDocumentError(
                    "DOCX archive exceeds the maximum allowed entry count."
                )

            total_uncompressed = sum(max(0, info.file_size) for info in infos)
            if total_uncompressed > _MAX_DOCX_UNCOMPRESSED_BYTES:
                raise MalformedDocumentError(
                    "DOCX archive exceeds safe uncompressed size limits."
                )

            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise InvalidFileSignatureError(
                    "ZIP archive does not contain required DOCX document parts."
                )
    except (InvalidFileSignatureError, MalformedDocumentError):
        raise
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise MalformedDocumentError(
            "DOCX file is corrupted or unreadable."
        ) from exc


def _extract_pdf_document(file_path: Path) -> tuple[str, int, ResumeExtractionStatus, list[str], ResumeMetadata | None]:
    warnings: list[str] = []
    with file_path.open("rb") as handle:
        pdf_bytes = handle.read()

    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            if doc.is_encrypted or doc.needs_pass:
                raise MalformedDocumentError(
                    "Encrypted or password-protected PDF documents are not supported."
                )

            page_count = int(doc.page_count)
            if page_count <= 0:
                raise MalformedDocumentError("PDF document contains no pages.")

            page_texts: list[str] = []
            for page in doc:
                blocks = page.get_text("blocks", sort=True)
                text_blocks = [
                    _normalize_extracted_block(str(block[4]))
                    for block in blocks
                    if len(block) >= 7 and int(block[6]) == 0 and str(block[4]).strip()
                ]
                if text_blocks:
                    page_texts.append("\n\n".join(text_blocks))

            raw_meta = doc.metadata or {}
            metadata = ResumeMetadata(
                title=_normalize_optional_text(raw_meta.get("title")),
                author=_normalize_optional_text(raw_meta.get("author")),
                subject=_normalize_optional_text(raw_meta.get("subject")),
                creator=_normalize_optional_text(raw_meta.get("creator")),
            )
    except MalformedDocumentError:
        raise
    except (fitz.FileDataError, RuntimeError, ValueError, OSError) as exc:
        raise MalformedDocumentError("PDF file is corrupted or unreadable.") from exc

    extracted_text = "\n\n".join(page_texts).strip()
    if not extracted_text:
        warnings.append(
            "No extractable text was found in this PDF. It appears to be a scanned or image-only document requiring OCR."
        )
        return "", page_count, "OCR_REQUIRED", warnings, metadata

    return extracted_text, page_count, "EXTRACTED", warnings, metadata


def _extract_docx_table_text(table: Table) -> str:
    row_lines: list[str] = []
    for row in table.rows:
        seen_cells: set[int] = set()
        cell_texts: list[str] = []
        for cell in row.cells:
            cell_id = id(cell._tc)
            if cell_id in seen_cells:
                continue
            seen_cells.add(cell_id)
            cleaned = _normalize_extracted_block(cell.text)
            if cleaned:
                cell_texts.append(cleaned.replace("\n", " "))
        if cell_texts:
            row_lines.append(" | ".join(cell_texts))
    return "\n".join(row_lines)


def _extract_docx_document(file_path: Path) -> tuple[str, int | None, ResumeExtractionStatus, list[str], ResumeMetadata | None]:
    _validate_docx_archive(file_path)
    warnings: list[str] = []

    try:
        doc = Document(str(file_path))
        blocks: list[str] = []
        for child in doc.element.body.iterchildren():
            if isinstance(child, CT_P):
                para_text = _normalize_extracted_block(Paragraph(child, doc).text)
                if para_text:
                    blocks.append(para_text)
            elif isinstance(child, CT_Tbl):
                table_text = _extract_docx_table_text(Table(child, doc))
                if table_text:
                    blocks.append(table_text)

        props = doc.core_properties
        metadata = ResumeMetadata(
            title=_normalize_optional_text(props.title),
            author=_normalize_optional_text(props.author),
            subject=_normalize_optional_text(props.subject),
            creator=_normalize_optional_text(props.last_modified_by),
        )
    except (InvalidFileSignatureError, MalformedDocumentError):
        raise
    except Exception as exc:
        raise MalformedDocumentError("DOCX file is corrupted or unreadable.") from exc

    extracted_text = "\n\n".join(blocks).strip()
    if not extracted_text:
        warnings.append("No extractable text was found in this DOCX document.")

    return extracted_text, None, "EXTRACTED", warnings, metadata


class ResumeIngestionService:
    """Validates and extracts text from uploaded resume documents locally."""

    def __init__(
        self,
        *,
        max_upload_size_bytes: int,
        temp_dir: str | Path | None = None,
    ) -> None:
        self._max_upload_size_bytes = max_upload_size_bytes
        self._temp_dir = str(temp_dir) if temp_dir is not None else None

    def extract_from_path(
        self,
        *,
        file_path: Path,
        filename: str,
        doc_type: ResumeDocumentType,
        total_bytes: int,
        extraction_id: str | None = None,
    ) -> ResumeExtractionResult:
        """Validate magic bytes and extract normalized resume text from a bounded local file."""
        if total_bytes == 0:
            raise EmptyFileError()
        if total_bytes > self._max_upload_size_bytes:
            raise FileTooLargeError(self._max_upload_size_bytes)

        resolved_extraction_id = extraction_id or str(uuid.uuid4())
        _validate_magic_bytes(file_path, doc_type)

        if doc_type == "pdf":
            extracted_text, page_count, status, warnings, metadata = (
                _extract_pdf_document(file_path)
            )
        else:
            extracted_text, page_count, status, warnings, metadata = (
                _extract_docx_document(file_path)
            )

        logger.info(
            "Resume extraction completed locally.",
            extra={
                "extraction_id": resolved_extraction_id,
                "document_type": doc_type,
                "status": status,
                "size_bytes": total_bytes,
                "character_count": len(extracted_text),
                "warning_count": len(warnings),
            },
        )

        return ResumeExtractionResult(
            extraction_id=resolved_extraction_id,
            filename=filename,
            document_type=doc_type,
            extracted_text=extracted_text,
            character_count=len(extracted_text),
            page_count=page_count,
            status=status,
            warnings=warnings,
            metadata=metadata,
        )

    async def extract_from_stream(
        self,
        *,
        raw_filename: str | None,
        content_type: str | None,
        chunks: AsyncIterator[bytes],
    ) -> ResumeExtractionResult:
        """Stream an upload to a bounded temp file, extract text locally, and clean up."""
        filename = sanitize_filename(raw_filename)
        doc_type = detect_document_type(filename, content_type)
        extraction_id = str(uuid.uuid4())

        if self._temp_dir is not None:
            Path(self._temp_dir).mkdir(parents=True, exist_ok=True)

        temp_fd, temp_path_str = tempfile.mkstemp(
            prefix="pursue_resume_",
            suffix=f".{doc_type}",
            dir=self._temp_dir,
        )
        temp_path = Path(temp_path_str)
        total_bytes = 0

        try:
            with os.fdopen(temp_fd, "wb") as handle:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > self._max_upload_size_bytes:
                        raise FileTooLargeError(self._max_upload_size_bytes)
                    handle.write(chunk)

            return self.extract_from_path(
                file_path=temp_path,
                filename=filename,
                doc_type=doc_type,
                total_bytes=total_bytes,
                extraction_id=extraction_id,
            )
        finally:
            # Always remove the temporary file on both success and failure.
            try:
                temp_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning(
                    "Failed to remove temporary resume file.",
                    extra={"error_type": type(exc).__name__},
                )
