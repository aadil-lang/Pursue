"""Pydantic schemas for Gemini credential management and privacy-controlled AI suggestions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from pursue_api.domain.ai_suggestions import (
    AcceptedSuggestionInput,
    ClaimKind,
    SuggestionSection,
)
from pursue_api.integrations.ai.base import ModelTier


class GeminiModelTiersSchema(BaseModel):
    """Configured Gemini model identifiers by tier."""

    model_config = ConfigDict(extra="forbid")

    lightweight: str
    primary: str
    stronger: str


class GeminiStatusResponseSchema(BaseModel):
    """Non-sensitive Gemini provider and credential readiness status."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["none", "gemini"]
    configured: bool
    active: bool
    model_tiers: GeminiModelTiersSchema


class SetGeminiCredentialRequest(BaseModel):
    """Request to store a candidate-provided Gemini API key in OS credential storage."""

    model_config = ConfigDict(extra="forbid")

    api_key: SecretStr = Field(min_length=1)


class DeleteGeminiCredentialResponseSchema(BaseModel):
    """Response confirming credential removal from OS credential storage."""

    model_config = ConfigDict(extra="forbid")

    removed: bool
    status: GeminiStatusResponseSchema


class GeminiVerifyResponseSchema(BaseModel):
    """Response summarizing live connection verification."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["gemini"]
    verified: bool
    model_id: str
    duration_ms: float
    message: str


class SuggestionPreviewRequest(BaseModel):
    """Request to prepare and inspect an outbound Gemini payload before consent."""

    model_config = ConfigDict(extra="forbid")

    source_text: str = Field(min_length=1)
    source_reference: str | None = None
    redact_personal_identifiers: bool = True
    include_candidate_context: bool = False
    profile_id: str | None = None
    model_tier: ModelTier = "primary"


class SuggestionPreviewResponseSchema(BaseModel):
    """Exact outbound payload and single-use consent token for user inspection."""

    model_config = ConfigDict(extra="forbid")

    consent_token: str
    destination: str
    provider: Literal["gemini"]
    model_tier: ModelTier
    model_id: str
    outbound_text: str
    included_context: dict[str, Any]
    redacted_categories: list[str]
    redaction_count: int
    truncated: bool
    character_count: int
    payload_sha256: str
    expires_at: str


class SuggestionExtractRequest(BaseModel):
    """Consent-bound request to invoke Gemini on the previewed outbound payload."""

    model_config = ConfigDict(extra="forbid")

    consent_granted: bool
    consent_token: str | None = None
    outbound_text: str = Field(min_length=1)
    included_context: dict[str, Any] = Field(default_factory=dict)
    source_reference: str | None = None
    model_tier: ModelTier = "primary"


class ValidatedSuggestionSchema(BaseModel):
    """Single validated, unverified AI suggestion awaiting candidate decision."""

    model_config = ConfigDict(extra="forbid")

    suggestion_id: str
    section: SuggestionSection
    attribute_path: str
    claim: str
    proposed_value: Any
    claim_kind: ClaimKind
    source_type: Literal["ai_inferred"]
    verification_status: Literal["unverified"]
    source_reference: str | None
    supporting_excerpt: str
    confidence: float
    ambiguity_or_missing_info: str | None


class SuggestionExtractResponseSchema(BaseModel):
    """Validated batch of AI suggestions returned for manual candidate review."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    provider: Literal["gemini"]
    model_tier: ModelTier
    model_id: str
    source_reference: str | None
    suggestions: list[ValidatedSuggestionSchema]
    rejected_invalid_count: int
    warnings: list[str]


class ApplySuggestionsRequest(BaseModel):
    """Candidate-approved suggestions to apply to a profile."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str = Field(min_length=1)
    accepted: list[AcceptedSuggestionInput] = Field(min_length=1)
