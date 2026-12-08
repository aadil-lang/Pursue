"""Pydantic schemas for Application Preparation, Tailoring, Questions, Approval & Export."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.discovery import DiscoveredJobResponseSchema
from pursue_api.api.schemas.employers import (
    EmployerSummaryResponseSchema,
    VacancyVerificationResponseSchema,
)
from pursue_api.domain.applications import (
    ApplicationPrepStatus,
    ApplicationQuestionType,
    ClaimTraceRecord,
    ExportFormat,
    GenerationMode,
    ProposedResumeChange,
    ReviewDecisionStatus,
)
from pursue_api.domain.decisions import PursuitClassification, RecommendedAction
from pursue_api.integrations.ai.base import ModelTier


class CreateApplicationWorkspaceRequest(BaseModel):
    """Request to create or open an application preparation workspace for a job."""

    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1)
    original_resume_reference: str | None = Field(default=None, max_length=255)
    original_resume_text: str | None = Field(default=None, max_length=50000)
    create_new: bool = False


class TailoredResumeVersionResponseSchema(BaseModel):
    """Versioned tailored resume draft with change diffs and claim provenance."""

    model_config = ConfigDict(extra="forbid")

    version_id: str
    prep_id: str
    version_number: int
    generation_mode: GenerationMode
    summary_text: str | None
    rendered_text: str
    proposed_changes: list[ProposedResumeChange]
    claims: list[ClaimTraceRecord]
    warnings: list[str]
    review_status: ReviewDecisionStatus
    created_at: str


class ReviewResumeVersionRequest(BaseModel):
    """Candidate review/edits for a tailored resume draft."""

    model_config = ConfigDict(extra="forbid")

    edited_rendered_text: str | None = Field(default=None, max_length=60000)
    change_decisions: dict[str, ReviewDecisionStatus] = Field(default_factory=dict)
    overall_decision: ReviewDecisionStatus | None = None


class CoverLetterVersionResponseSchema(BaseModel):
    """Versioned cover letter draft with evidence provenance."""

    model_config = ConfigDict(extra="forbid")

    version_id: str
    prep_id: str
    version_number: int
    generation_mode: GenerationMode
    letter_text: str
    claims: list[ClaimTraceRecord]
    warnings: list[str]
    candidate_edited: bool
    review_status: ReviewDecisionStatus
    created_at: str


class UpdateCoverLetterRequest(BaseModel):
    """Candidate edit/review decision for a cover letter version."""

    model_config = ConfigDict(extra="forbid")

    letter_text: str | None = Field(default=None, max_length=30000)
    review_status: ReviewDecisionStatus | None = None


class AnswerQuestionRequest(BaseModel):
    """Request to draft a grounded application question response."""

    model_config = ConfigDict(extra="forbid")

    question_type: ApplicationQuestionType
    question_prompt: str = Field(min_length=1, max_length=1000)


class UpdateQuestionResponseRequest(BaseModel):
    """Candidate edit/review update for an application question answer."""

    model_config = ConfigDict(extra="forbid")

    answer_text: str | None = Field(default=None, max_length=15000)
    review_status: ReviewDecisionStatus | None = None


class ApplicationQuestionResponseSchema(BaseModel):
    """Persisted application question response with missing-info prompts."""

    model_config = ConfigDict(extra="forbid")

    question_id: str
    prep_id: str
    question_type: ApplicationQuestionType
    question_prompt: str
    answer_text: str
    concise_alternative: str | None
    claims: list[ClaimTraceRecord]
    missing_information: list[str]
    warnings: list[str]
    candidate_edited: bool
    review_status: ReviewDecisionStatus
    generation_mode: GenerationMode
    created_at: str
    updated_at: str


class ApplicationExportResponseSchema(BaseModel):
    """Audit record of a candidate-approved export."""

    model_config = ConfigDict(extra="forbid")

    export_id: str
    prep_id: str
    resume_version_id: str | None
    cover_letter_version_id: str | None
    export_format: ExportFormat
    filename: str
    content_sha256: str
    byte_size: int
    exported_at: str
    document_id: str | None = None


class DecisionBriefSchema(BaseModel):
    """Compact linked pursuit decision summary for workspace context."""

    model_config = ConfigDict(extra="forbid")

    decision_id: str
    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_score: float


class ApplicationPrepWorkspaceResponseSchema(BaseModel):
    """Complete Application Preparation workspace envelope."""

    model_config = ConfigDict(extra="forbid")

    prep_id: str
    owner_id: str
    profile_id: str
    job_id: str
    employer_id: str | None
    decision_id: str | None
    status: ApplicationPrepStatus
    original_resume_reference: str | None
    original_resume_text: str | None
    candidate_approved_at: str | None
    submitted_confirmed_at: str | None
    submission_note: str | None
    created_at: str
    updated_at: str
    job: DiscoveredJobResponseSchema
    employer: EmployerSummaryResponseSchema | None
    verification: VacancyVerificationResponseSchema
    decision: DecisionBriefSchema | None
    resume_versions: list[TailoredResumeVersionResponseSchema]
    cover_letter_versions: list[CoverLetterVersionResponseSchema]
    question_responses: list[ApplicationQuestionResponseSchema]
    exports: list[ApplicationExportResponseSchema]


class ApplicationPrepListResponseSchema(BaseModel):
    """List of application preparation workspaces for a candidate profile."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    applications: list[ApplicationPrepWorkspaceResponseSchema]


class ApplicationAIPreviewRequest(BaseModel):
    """Request to prepare PII-scrubbed outbound payload preview for Gemini tailoring."""

    model_config = ConfigDict(extra="forbid")

    include_original_resume: bool = False
    model_tier: ModelTier = "primary"


class ApplicationAIGenerateRequest(BaseModel):
    """Consented Gemini tailoring request reusing Task 6 token & payload-hash check."""

    model_config = ConfigDict(extra="forbid")

    consent_granted: bool
    consent_token: str | None
    outbound_text: str = Field(min_length=1)
    included_context: dict[str, Any] = Field(default_factory=dict)
    model_tier: ModelTier = "primary"


class ApproveApplicationPackageRequest(BaseModel):
    """Explicit candidate approval payload."""

    model_config = ConfigDict(extra="forbid")

    acknowledge_warnings: bool = True


class ConfirmExternalSubmissionRequest(BaseModel):
    """Explicit candidate confirmation that application was submitted externally."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=400)


class ExportApplicationRequest(BaseModel):
    """Request to export candidate-approved materials in PDF, DOCX, or Markdown."""

    model_config = ConfigDict(extra="forbid")

    export_format: ExportFormat = "pdf"
