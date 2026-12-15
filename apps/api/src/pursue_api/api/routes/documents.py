"""Authenticated endpoints for private object storage and presigned file workflows."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.routes.resumes import (
    enforce_http_upload_content_length,
    iter_upload_chunks,
)
from pursue_api.api.schemas.documents import (
    CompleteDocumentUploadRequest,
    CompleteDocumentUploadResponseSchema,
    CreateDocumentUploadIntentRequest,
    DocumentAssetResponseSchema,
    DocumentCleanupResponseSchema,
    DocumentDownloadUrlResponseSchema,
    DocumentListResponseSchema,
    DocumentStorageCapabilitiesResponseSchema,
    DocumentUploadIntentResponseSchema,
    PresignedUploadInstructionSchema,
)
from pursue_api.api.schemas.resumes import (
    ResumeExtractionResponseSchema,
    ResumeMetadataSchema,
)
from pursue_api.domain.documents import DocumentStorageService
from pursue_api.domain.resumes import detect_document_type, sanitize_filename
from pursue_api.persistence.document_repository import DocumentAssetRecord, DocumentKind

router = APIRouter(
    prefix="/api/v1/documents",
    tags=["documents"],
)


def get_document_service(request: Request) -> DocumentStorageService:
    return request.app.state.document_service


def _to_document_schema(record: DocumentAssetRecord) -> DocumentAssetResponseSchema:
    return DocumentAssetResponseSchema(
        document_id=record.document_id,
        profile_id=record.profile_id,
        prep_id=record.prep_id,
        document_kind=record.document_kind,
        upload_state=record.upload_state,
        content_type=record.content_type,
        original_filename=record.original_filename,
        expected_size_bytes=record.expected_size_bytes,
        actual_size_bytes=record.actual_size_bytes,
        actual_sha256=record.actual_sha256,
        character_count=record.character_count,
        page_count=record.page_count,
        extraction_status=record.extraction_status,
        warnings=list(record.warnings),
        extraction_metadata=record.extraction_metadata,
        error_code=record.error_code,
        error_message=record.error_message,
        upload_intent_expires_at=record.upload_intent_expires_at,
        verified_at=record.verified_at,
        processed_at=record.processed_at,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_extraction_schema(
    record: DocumentAssetRecord,
) -> ResumeExtractionResponseSchema | None:
    if record.document_kind != "resume_source" or record.upload_state != "processed":
        return None
    if record.extracted_text is None or record.extraction_status is None:
        return None
    doc_type = detect_document_type(record.original_filename, record.content_type)
    raw_meta = record.extraction_metadata
    metadata = ResumeMetadataSchema(**raw_meta) if raw_meta is not None else None
    extraction_status = (
        "OCR_REQUIRED" if record.extraction_status == "OCR_REQUIRED" else "EXTRACTED"
    )
    return ResumeExtractionResponseSchema(
        extraction_id=record.document_id,
        filename=record.original_filename,
        document_type=doc_type,
        extracted_text=record.extracted_text,
        character_count=record.character_count or len(record.extracted_text),
        page_count=record.page_count,
        status=extraction_status,
        warnings=list(record.warnings),
        metadata=metadata,
    )


@router.get(
    "/capabilities",
    response_model=DocumentStorageCapabilitiesResponseSchema,
)
async def get_document_storage_capabilities(
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentStorageCapabilitiesResponseSchema:
    provider = service.storage_provider
    provider_name = provider.provider_name if provider is not None else "none"
    return DocumentStorageCapabilitiesResponseSchema(
        configured=provider is not None,
        presigned_supported=service.presigned_supported,
        provider=provider_name,
        max_upload_size_bytes=service.max_upload_size_bytes,
    )


@router.post(
    "/upload",
    response_model=CompleteDocumentUploadResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Direct authenticated upload, extraction, AES-256-GCM encryption, and private Blob archival",
)
async def upload_document_direct(
    request: Request,
    file: UploadFile = File(...),
    profile_id: str | None = Form(default=None),
    document_kind: DocumentKind = Form(default="resume_source"),
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> CompleteDocumentUploadResponseSchema:
    enforce_http_upload_content_length(request, service.max_upload_size_bytes)
    try:
        record = await service.upload_and_extract_document(
            owner_id=owner_id,
            raw_filename=file.filename,
            content_type=file.content_type,
            chunks=iter_upload_chunks(file),
            profile_id=profile_id,
            document_kind=document_kind,
        )
    finally:
        await file.close()
    return CompleteDocumentUploadResponseSchema(
        document=_to_document_schema(record),
        extraction=_to_extraction_schema(record),
    )


@router.post(
    "/upload-intent",
    response_model=DocumentUploadIntentResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def create_document_upload_intent(
    payload: CreateDocumentUploadIntentRequest,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentUploadIntentResponseSchema:
    result = service.create_upload_intent(
        owner_id=owner_id,
        filename=payload.filename,
        content_type=payload.content_type,
        declared_size_bytes=payload.declared_size_bytes,
        expected_sha256=payload.expected_sha256,
        profile_id=payload.profile_id,
        document_kind=payload.document_kind,
    )
    return DocumentUploadIntentResponseSchema(
        document=_to_document_schema(result.document),
        upload=PresignedUploadInstructionSchema(
            url=result.upload.url,
            method="PUT",
            headers=result.upload.headers,
            expires_in_seconds=service.presign_ttl_seconds,
            max_size_bytes=service.max_upload_size_bytes,
        ),
    )


@router.post(
    "/{document_id}/complete",
    response_model=CompleteDocumentUploadResponseSchema,
)
async def complete_document_upload(
    document_id: str,
    payload: CompleteDocumentUploadRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> CompleteDocumentUploadResponseSchema:
    req = payload or CompleteDocumentUploadRequest()
    record = service.complete_upload(
        document_id=document_id,
        owner_id=owner_id,
        declared_size_bytes=req.declared_size_bytes,
        declared_sha256=req.declared_sha256,
    )
    return CompleteDocumentUploadResponseSchema(
        document=_to_document_schema(record),
        extraction=_to_extraction_schema(record),
    )


@router.get("", response_model=DocumentListResponseSchema)
async def list_documents(
    profile_id: str | None = Query(default=None),
    document_kind: DocumentKind | None = Query(default=None),
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentListResponseSchema:
    docs = service.list_documents(
        owner_id=owner_id,
        profile_id=profile_id,
        document_kind=document_kind,
    )
    return DocumentListResponseSchema(
        documents=[_to_document_schema(doc) for doc in docs]
    )


@router.post("/cleanup", response_model=DocumentCleanupResponseSchema)
async def cleanup_documents(
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentCleanupResponseSchema:
    report = service.cleanup_abandoned_documents(owner_id=owner_id)
    return DocumentCleanupResponseSchema(
        expired_intents=report.expired_intents,
        cleaned_staging_objects=report.cleaned_staging_objects,
        cleaned_ephemeral_downloads=report.cleaned_ephemeral_downloads,
        cleaned_deleted_objects=report.cleaned_deleted_objects,
    )


@router.get("/{document_id}", response_model=DocumentAssetResponseSchema)
async def get_document(
    document_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentAssetResponseSchema:
    record = service.get_document(document_id=document_id, owner_id=owner_id)
    return _to_document_schema(record)


@router.get("/{document_id}/download-url", response_model=DocumentDownloadUrlResponseSchema)
async def get_document_download_url(
    document_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentDownloadUrlResponseSchema:
    result = service.get_download_url(document_id=document_id, owner_id=owner_id)
    return DocumentDownloadUrlResponseSchema(
        document_id=result.document.document_id,
        filename=sanitize_filename(result.document.original_filename),
        content_type=result.document.content_type,
        download_url=result.download.url,
        method="GET",
        headers={},
        expires_in_seconds=result.expires_in_seconds,
    )


def _iter_byte_chunks(raw_bytes: bytes, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
    view = memoryview(raw_bytes)
    for offset in range(0, len(view), chunk_size):
        yield bytes(view[offset : offset + chunk_size])


@router.get("/{document_id}/download")
async def download_document_binary(
    document_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> StreamingResponse:
    record, raw_bytes = service.get_download_bytes(
        document_id=document_id,
        owner_id=owner_id,
    )
    safe_name = sanitize_filename(record.original_filename)
    return StreamingResponse(
        _iter_byte_chunks(raw_bytes),
        media_type=record.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Content-Length": str(len(raw_bytes)),
            "X-Document-ID": record.document_id,
            "X-Content-SHA256": record.actual_sha256 or "",
            "Cache-Control": "no-store",
        },
    )


@router.delete("/{document_id}", response_model=DocumentAssetResponseSchema)
async def delete_document(
    document_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DocumentStorageService = Depends(get_document_service),
) -> DocumentAssetResponseSchema:
    deleted = service.delete_document(document_id=document_id, owner_id=owner_id)
    return _to_document_schema(deleted)
