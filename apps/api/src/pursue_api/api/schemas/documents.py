"""Pydantic schemas for private object storage and presigned document workflows."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.resumes import ResumeExtractionResponseSchema
from pursue_api.persistence.document_repository import (
    DocumentKind,
    DocumentUploadState,
)


class DocumentStorageCapabilitiesResponseSchema(BaseModel):
    """Non-sensitive runtime capabilities for private document upload/download."""

    model_config = ConfigDict(extra="forbid")

    configured: bool
    presigned_supported: bool
    provider: Literal["none", "local_filesystem", "s3_compatible"]
    max_upload_size_bytes: int


class CreateDocumentUploadIntentRequest(BaseModel):
    """Request to initiate a direct presigned upload into private staging storage."""

    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=200)
    declared_size_bytes: int | None = Field(default=None, ge=1)
    expected_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    profile_id: str | None = Field(default=None, min_length=1, max_length=128)
    document_kind: DocumentKind = "resume_source"


class PresignedUploadInstructionSchema(BaseModel):
    """Direct browser upload instructions targeting a temporary staging object key."""

    model_config = ConfigDict(extra="forbid")

    url: str
    method: Literal["PUT"]
    headers: dict[str, str]
    expires_in_seconds: int
    max_size_bytes: int


class DocumentAssetResponseSchema(BaseModel):
    """Tenant-scoped document metadata without leaking bucket paths or internal storage keys."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    profile_id: str | None
    prep_id: str | None
    document_kind: DocumentKind
    upload_state: DocumentUploadState
    content_type: str
    original_filename: str
    expected_size_bytes: int | None
    actual_size_bytes: int | None
    actual_sha256: str | None
    character_count: int | None
    page_count: int | None
    extraction_status: str | None
    warnings: list[str]
    extraction_metadata: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    upload_intent_expires_at: str | None
    verified_at: str | None
    processed_at: str | None
    created_at: str
    updated_at: str


class DocumentUploadIntentResponseSchema(BaseModel):
    """Upload intent payload returning the created document record and presigned target."""

    model_config = ConfigDict(extra="forbid")

    document: DocumentAssetResponseSchema
    upload: PresignedUploadInstructionSchema


class CompleteDocumentUploadRequest(BaseModel):
    """Completion verification payload after the client uploads directly to staging."""

    model_config = ConfigDict(extra="forbid")

    declared_size_bytes: int | None = Field(default=None, ge=1)
    declared_sha256: str | None = Field(default=None, min_length=64, max_length=64)


class CompleteDocumentUploadResponseSchema(BaseModel):
    """Verified, encrypted document summary plus local resume extraction result when applicable."""

    model_config = ConfigDict(extra="forbid")

    document: DocumentAssetResponseSchema
    extraction: ResumeExtractionResponseSchema | None = None


class DocumentListResponseSchema(BaseModel):
    """List of tenant-owned document assets."""

    model_config = ConfigDict(extra="forbid")

    documents: list[DocumentAssetResponseSchema]


class DocumentDownloadUrlResponseSchema(BaseModel):
    """Short-lived authorized download instruction for an encrypted private document."""

    model_config = ConfigDict(extra="forbid")

    document_id: str
    filename: str
    content_type: str
    download_url: str
    method: Literal["GET"]
    headers: dict[str, str]
    expires_in_seconds: int


class DocumentCleanupResponseSchema(BaseModel):
    """Reconciliation summary for expired intents and orphaned temporary keys."""

    model_config = ConfigDict(extra="forbid")

    expired_intents: int
    cleaned_staging_objects: int
    cleaned_ephemeral_downloads: int
    cleaned_deleted_objects: int
