"""Pydantic schemas for durable external AI consent management and readiness checks."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.integrations.ai.base import ModelTier
from pursue_api.persistence.consent_repository import (
    AIProviderName,
    ConsentAuditDecision,
    ConsentAuditEventType,
    ConsentDataCategory,
    ConsentGrantStatus,
    ConsentPurpose,
    PermittedAIOperation,
)


class ConsentCategoryOptionSchema(BaseModel):
    """Describes an eligible candidate/external data category for a consent purpose."""

    model_config = ConfigDict(extra="forbid")

    category: ConsentDataCategory
    label: str
    is_default: bool


class ConsentPurposeCatalogItemSchema(BaseModel):
    """Disclosure and scope specification for a single AI purpose."""

    model_config = ConfigDict(extra="forbid")

    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    title: str
    summary: str
    destination: str
    allowed_categories: list[ConsentCategoryOptionSchema]
    supports_document_content: bool
    requires_document_content: bool
    policy_version: str
    sample_disclosure_text: str


class ConsentPolicyCatalogResponseSchema(BaseModel):
    """Supported external AI consent scopes and current policy metadata."""

    model_config = ConfigDict(extra="forbid")

    durable_enforcement_enabled: bool
    policy_version: str
    purposes: list[ConsentPurposeCatalogItemSchema]


class AIConsentGrantResponseSchema(BaseModel):
    """Persisted tenant-scoped AI consent grant record."""

    model_config = ConfigDict(extra="forbid")

    grant_id: str
    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    provider: AIProviderName
    model_tiers: list[ModelTier]
    allowed_model_ids: list[str]
    data_categories: list[ConsentDataCategory]
    include_document_content: bool
    status: ConsentGrantStatus
    policy_version: str
    disclosure_text: str
    disclosure_sha256: str
    grant_note: str | None
    revocation_reason: str | None
    superseded_by_grant_id: str | None
    granted_by_actor_id: str | None
    revoked_by_actor_id: str | None
    created_at: str
    effective_at: str
    expires_at: str | None
    revoked_at: str | None
    superseded_at: str | None
    updated_at: str


class ConsentGrantListResponseSchema(BaseModel):
    """List of tenant consent grants with active enforcement indicator."""

    model_config = ConfigDict(extra="forbid")

    durable_enforcement_enabled: bool
    grants: list[AIConsentGrantResponseSchema]


class GrantConsentRequest(BaseModel):
    """Request to grant narrow, auditable consent for a specific external AI purpose."""

    model_config = ConfigDict(extra="forbid")

    consent_purpose: ConsentPurpose
    provider: AIProviderName = "gemini"
    model_tiers: list[ModelTier] = Field(default_factory=lambda: ["lightweight", "primary"])
    allowed_model_ids: list[str] = Field(default_factory=list)
    data_categories: list[ConsentDataCategory] | None = None
    include_document_content: bool = False
    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    acknowledge_disclosure: bool = False
    grant_note: str | None = Field(default=None, max_length=300)


class GrantConsentResponseSchema(BaseModel):
    """Newly created consent grant alongside any prior active grant it superseded."""

    model_config = ConfigDict(extra="forbid")

    grant: AIConsentGrantResponseSchema
    superseded_grant: AIConsentGrantResponseSchema | None = None


class RevokeConsentRequest(BaseModel):
    """Optional non-PII reason recorded when revoking an active consent grant."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=300)


class AIConsentEventResponseSchema(BaseModel):
    """Append-only consent audit trail item (never contains candidate payloads)."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    grant_id: str | None
    consent_purpose: ConsentPurpose
    permitted_operation: str
    event_type: ConsentAuditEventType
    provider: str
    model_tier: str | None
    model_id: str | None
    data_categories: list[str]
    include_document_content: bool
    decision: ConsentAuditDecision
    reason_code: str | None
    actor_id: str | None
    request_id: str | None
    policy_version: str | None
    created_at: str


class ConsentEventListResponseSchema(BaseModel):
    """Audit event history for the caller's tenant."""

    model_config = ConfigDict(extra="forbid")

    events: list[AIConsentEventResponseSchema]


class CheckConsentReadinessRequest(BaseModel):
    """Pre-flight consent scope check before preparing or submitting an external AI request."""

    model_config = ConfigDict(extra="forbid")

    consent_purpose: ConsentPurpose
    provider: AIProviderName = "gemini"
    model_tier: ModelTier = "primary"
    required_categories: list[ConsentDataCategory] | None = None
    include_document_content: bool = False


class ConsentCheckResponseSchema(BaseModel):
    """Server-authoritative readiness assessment for an AI workflow."""

    model_config = ConfigDict(extra="forbid")

    satisfied: bool
    mode_enforced: bool
    durable_enforcement_enabled: bool
    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    provider: AIProviderName
    reason_code: str | None
    reason_message: str | None
    missing_categories: list[ConsentDataCategory]
    active_grant: AIConsentGrantResponseSchema | None
