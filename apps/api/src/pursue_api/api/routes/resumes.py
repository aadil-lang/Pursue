"""Resume upload and local text extraction endpoint."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, File, Request, UploadFile

from pursue_api.api.schemas.resumes import (
    ResumeExtractionResponseSchema,
    ResumeMetadataSchema,
)
from pursue_api.core.exceptions import FileTooLargeError
from pursue_api.domain.resumes import ResumeIngestionService

router = APIRouter(prefix="/api/v1/resumes", tags=["resumes"])

_UPLOAD_CHUNK_SIZE = 64 * 1024  # 64 KiB
_HTTP_REQUEST_BODY_HARD_LIMIT = 4_500_000


def get_resume_ingestion_service(request: Request) -> ResumeIngestionService:
    """Resolve the ResumeIngestionService wired on application state."""
    return request.app.state.resume_ingestion_service


def enforce_http_upload_content_length(request: Request, max_binary_bytes: int) -> None:
    """Reject oversized HTTP requests cleanly before buffering multipart bodies."""
    raw_len = request.headers.get("content-length")
    if not raw_len:
        return
    try:
        content_len = int(raw_len.strip())
    except ValueError:
        return
    max_http_bytes = max(max_binary_bytes, _HTTP_REQUEST_BODY_HARD_LIMIT)
    if max_binary_bytes <= _HTTP_REQUEST_BODY_HARD_LIMIT:
        max_http_bytes = _HTTP_REQUEST_BODY_HARD_LIMIT
    if content_len > max_http_bytes:
        raise FileTooLargeError(max_binary_bytes)


async def iter_upload_chunks(upload: UploadFile) -> AsyncIterator[bytes]:
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        yield chunk


@router.post(
    "/extract",
    response_model=ResumeExtractionResponseSchema,
    summary="Validate and extract text locally from an uploaded PDF or DOCX resume",
)
async def extract_resume(
    request: Request,
    file: UploadFile = File(...),
    service: ResumeIngestionService = Depends(get_resume_ingestion_service),
) -> ResumeExtractionResponseSchema:
    max_bytes = getattr(request.app.state.settings, "max_upload_size_bytes", 4_250_000)
    enforce_http_upload_content_length(request, max_bytes)
    try:
        result = await service.extract_from_stream(
            raw_filename=file.filename,
            content_type=file.content_type,
            chunks=iter_upload_chunks(file),
        )
    finally:
        await file.close()

    metadata_schema = (
        ResumeMetadataSchema(
            title=result.metadata.title,
            author=result.metadata.author,
            subject=result.metadata.subject,
            creator=result.metadata.creator,
        )
        if result.metadata is not None
        else None
    )

    return ResumeExtractionResponseSchema(
        extraction_id=result.extraction_id,
        filename=result.filename,
        document_type=result.document_type,
        extracted_text=result.extracted_text,
        character_count=result.character_count,
        page_count=result.page_count,
        status=result.status,
        warnings=result.warnings,
        metadata=metadata_schema,
    )
