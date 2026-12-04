"""Resume upload and local text extraction endpoint."""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, File, Request, UploadFile

from pursue_api.api.schemas.resumes import (
    ResumeExtractionResponseSchema,
    ResumeMetadataSchema,
)
from pursue_api.domain.resumes import ResumeIngestionService

router = APIRouter(prefix="/api/v1/resumes", tags=["resumes"])

_UPLOAD_CHUNK_SIZE = 64 * 1024  # 64 KiB


def get_resume_ingestion_service(request: Request) -> ResumeIngestionService:
    """Resolve the ResumeIngestionService wired on application state."""
    return request.app.state.resume_ingestion_service


async def _iter_upload_chunks(upload: UploadFile) -> AsyncIterator[bytes]:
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
    file: UploadFile = File(...),
    service: ResumeIngestionService = Depends(get_resume_ingestion_service),
) -> ResumeExtractionResponseSchema:
    try:
        result = await service.extract_from_stream(
            raw_filename=file.filename,
            content_type=file.content_type,
            chunks=_iter_upload_chunks(file),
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
