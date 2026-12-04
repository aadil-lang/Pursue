"""Pydantic request and response schemas for candidate profiles, evidence, and versions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfilePatch,
    EvidenceCreateInput,
    ReviewDecision,
    SourceType,
    VerificationStatus,
)


class CreateCandidateProfileRequest(BaseModel):
    """Request payload for creating a candidate profile."""

    model_config = ConfigDict(extra="forbid")

    profile: CandidateProfileData = Field(default_factory=CandidateProfileData)
    evidence: list[EvidenceCreateInput] = Field(default_factory=list)
    change_reason: str | None = None
    source_type: SourceType = "user_provided"


class UpdateCandidateProfileRequest(BaseModel):
    """Partial update request for a candidate profile."""

    model_config = ConfigDict(extra="forbid")

    profile: CandidateProfilePatch = Field(default_factory=CandidateProfilePatch)
    evidence: list[EvidenceCreateInput] = Field(default_factory=list)
    change_reason: str | None = None
    source_type: SourceType = "user_provided"


class AddEvidenceRequest(EvidenceCreateInput):
    """Request payload for adding an evidence record to a profile."""


class ReviewEvidenceRequest(BaseModel):
    """Request payload for confirming, disputing, or rejecting a claim."""

    model_config = ConfigDict(extra="forbid")

    verification_status: ReviewDecision
    resolution_note: str | None = None


class AttributeTraceabilitySchema(BaseModel):
    """Traceability from a profile attribute path to evidence records."""

    model_config = ConfigDict(extra="forbid")

    attribute_path: str
    evidence_ids: list[str]
    has_conflicts: bool
    verified_count: int
    unverified_count: int


class CandidateProfileResponseSchema(BaseModel):
    """Response payload representing the current candidate profile."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    owner_id: str
    current_version: int
    profile: CandidateProfileData
    traceability: list[AttributeTraceabilitySchema]
    created_at: str
    updated_at: str


class CandidateProfileListResponseSchema(BaseModel):
    """Response payload listing candidate profiles for an owner scope."""

    model_config = ConfigDict(extra="forbid")

    profiles: list[CandidateProfileResponseSchema]


class EvidenceRecordResponseSchema(BaseModel):
    """Response payload for a single evidence record."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    profile_id: str
    owner_id: str
    attribute_path: str
    claim: str
    value: Any
    source_type: SourceType
    source_reference: str | None
    supporting_excerpt: str | None
    confidence: float
    verification_status: VerificationStatus
    supersedes_evidence_id: str | None
    resolution_note: str | None
    created_at: str
    updated_at: str


class EvidenceListResponseSchema(BaseModel):
    """Response payload for reviewing evidence and conflict metadata."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    records: list[EvidenceRecordResponseSchema]
    conflicting_attribute_paths: list[str]


class ProfileVersionResponseSchema(BaseModel):
    """Immutable snapshot of a single profile version."""

    model_config = ConfigDict(extra="forbid")

    version_id: str
    profile_id: str
    version_number: int
    profile: CandidateProfileData
    changed_attributes: list[str]
    change_reason: str | None
    created_by_source: str
    created_at: str


class ProfileVersionHistoryResponseSchema(BaseModel):
    """Response payload listing a profile's full version history."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    versions: list[ProfileVersionResponseSchema]
