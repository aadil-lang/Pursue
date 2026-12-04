"""Pydantic schemas for Employer Intelligence, Vacancy Verification, and Duplicate Detection."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.discovery import DiscoveredJobResponseSchema
from pursue_api.domain.employer_intelligence import (
    AliasResolutionStatus,
    DuplicateRelationshipType,
    EmployerKind,
    EmployerSourceType,
    EvidenceTrustStatus,
    IdentityResolutionStatus,
    ResearchRunStatus,
    VacancyVerificationStatus,
)


class EmployerSummaryResponseSchema(BaseModel):
    """Resolved employer identity and intelligence overview."""

    model_config = ConfigDict(extra="forbid")

    employer_id: str
    owner_id: str
    canonical_name: str
    normalized_name: str
    employer_kind: EmployerKind
    official_website: str | None
    official_domain: str | None
    careers_page_url: str | None
    identity_status: IdentityResolutionStatus
    identity_confidence: float
    industry: str | None
    summary: str | None
    products_services: list[str]
    engineering_focus: list[str]
    locations: list[str]
    public_hiring_notes: str | None
    last_researched_at: str | None
    stale_after_hours: int
    is_stale: bool
    ambiguous_alias_count: int
    linked_job_count: int
    created_at: str
    updated_at: str


class EmployerAliasResponseSchema(BaseModel):
    """Source alias or subsidiary linked to an employer."""

    model_config = ConfigDict(extra="forbid")

    alias_id: str
    employer_id: str
    alias_name: str
    normalized_alias: str
    alias_kind: str
    source_id: str | None
    board_identifier: str | None
    domain: str | None
    confidence: float
    resolution_status: AliasResolutionStatus
    rationale: str
    created_at: str
    updated_at: str


class EmployerEvidenceResponseSchema(BaseModel):
    """Source-attributed employer claim with trust status and retrieval timestamp."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    employer_id: str
    field_name: str
    claim: str
    value_text: str | None
    source_url: str
    source_type: EmployerSourceType
    retrieved_at: str
    excerpt: str | None
    confidence: float
    verification_status: EvidenceTrustStatus
    created_at: str


class EmployerSnapshotResponseSchema(BaseModel):
    """Compiled employer intelligence snapshot."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    employer_id: str
    overview: str | None
    official_website: str | None
    industry: str | None
    products_and_services: list[str]
    engineering_and_tech: list[str]
    documented_locations: list[str]
    careers_page_url: str | None
    public_hiring_info: str | None
    conflicting_fields: list[str]
    source_urls: list[str]
    retrieved_at: str


class EmployerResearchRunResponseSchema(BaseModel):
    """Audit record of a public employer research execution."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    employer_id: str
    status: ResearchRunStatus
    providers_queried: list[str]
    evidence_added: int
    warnings: list[str]
    error_code: str | None
    error_message: str | None
    started_at: str
    finished_at: str | None


class VacancyVerificationResponseSchema(BaseModel):
    """Transparent vacancy credibility check outcome."""

    model_config = ConfigDict(extra="forbid")

    verification_id: str
    job_id: str
    employer_id: str | None
    status: VacancyVerificationStatus
    confidence: float
    originates_from_official_source: bool
    application_url_valid: bool | None
    application_url_belongs_to_employer: bool | None
    recently_verified: bool
    multi_source_confirmed: bool
    source_conflict_detected: bool
    employer_identity_established: bool
    original_published_at: str | None
    first_seen_at: str
    last_verified_at: str
    checks_performed: list[str]
    conflicting_or_missing_notes: list[str]
    rationale: str
    verified_at: str


class DuplicateRepostRelationResponseSchema(BaseModel):
    """Detected cross-platform duplicate, repost, update, or ambiguous similar job."""

    model_config = ConfigDict(extra="forbid")

    relation_id: str
    job_id: str
    related_job_id: str
    employer_id: str | None
    relationship_type: DuplicateRelationshipType
    confidence: float
    auto_merged: bool
    rationale: str
    detected_at: str


class EmployerListResponseSchema(BaseModel):
    """Response listing resolved employers."""

    model_config = ConfigDict(extra="forbid")

    employers: list[EmployerSummaryResponseSchema]


class ResolveEmployersResponseSchema(BaseModel):
    """Response returned after resolving employers and duplicate relationships."""

    model_config = ConfigDict(extra="forbid")

    employer_count: int
    duplicate_relations_detected: int
    employers: list[EmployerSummaryResponseSchema]


class EmployerDetailResponseSchema(BaseModel):
    """Full employer intelligence view with aliases, evidence, snapshot, runs, and jobs."""

    model_config = ConfigDict(extra="forbid")

    employer: EmployerSummaryResponseSchema
    aliases: list[EmployerAliasResponseSchema]
    evidence: list[EmployerEvidenceResponseSchema]
    latest_snapshot: EmployerSnapshotResponseSchema | None
    research_runs: list[EmployerResearchRunResponseSchema]
    linked_jobs: list[DiscoveredJobResponseSchema]


class ResearchEmployerRequest(BaseModel):
    """Optional parameters for triggering permitted public employer research."""

    model_config = ConfigDict(extra="forbid")

    force_refresh: bool = False
    website_url: str | None = Field(default=None, max_length=500)


class ReviewAliasRequest(BaseModel):
    """Decision confirming or rejecting an ambiguous employer alias match."""

    model_config = ConfigDict(extra="forbid")

    decision: Literal["confirmed", "rejected"]
    note: str | None = Field(default=None, max_length=300)


class VerifyVacancyRequest(BaseModel):
    """Optional controls when verifying a single discovered job listing."""

    model_config = ConfigDict(extra="forbid")

    check_url: bool = True


class JobCredibilityResponseSchema(BaseModel):
    """Complete employer profile, vacancy credibility, history, and duplicate intelligence for a job."""

    model_config = ConfigDict(extra="forbid")

    job: DiscoveredJobResponseSchema
    employer: EmployerSummaryResponseSchema | None
    employer_evidence: list[EmployerEvidenceResponseSchema]
    latest_verification: VacancyVerificationResponseSchema
    verification_history: list[VacancyVerificationResponseSchema]
    duplicate_relations: list[DuplicateRepostRelationResponseSchema]
