"""Pydantic schemas for authenticated tenant account deletion and lifecycle status."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class AccountDeleteRequestSchema(BaseModel):
    """Explicit confirmation payload required to delete a tenant account."""

    model_config = ConfigDict(extra="forbid")

    confirmation: str = Field(..., min_length=1, max_length=64)


class AccountDeletionStatusResponseSchema(BaseModel):
    """Minimal non-PII deletion receipt and status tracking response."""

    model_config = ConfigDict(extra="forbid")

    deletion_id: str
    status: str
    workflow_id: str | None = None
    keys_revoked_count: int = 0
    objects_deleted_count: int = 0
    pending_objects_count: int = 0
    records_purged: bool = False
    last_error_category: str | None = None
    last_error_message: str | None = None
    requested_at: str
    completed_at: str | None = None
    updated_at: str
    backup_retention_disclosure: str
    shared_catalog_preserved: bool = True
