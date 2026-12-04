"""Pydantic API schemas for Interview Intelligence, Practice Questions & Mock Sessions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.applications import DecisionBriefSchema
from pursue_api.api.schemas.discovery import DiscoveredJobResponseSchema
from pursue_api.api.schemas.employers import (
    EmployerSummaryResponseSchema,
    VacancyVerificationResponseSchema,
)
from pursue_api.domain.interviews import (
    InsightSourceType,
    InterviewPrepStatus,
    InterviewPreparationPlan,
    InterviewProgressSummary,
    InterviewTopicItem,
    InterviewTopicStatus,
    MockAnswerEvaluation,
    MockFocusArea,
    MockSessionStatus,
    QuestionCategory,
    QuestionOriginKind,
)
from pursue_api.integrations.ai.base import ModelTier


class CreateInterviewWorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: str = Field(min_length=1)
    create_new: bool = False


class AddExternalInsightRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2)
    summary: str | None = None
    source_url: str | None = None
    source_type: InsightSourceType | None = None
    published_or_retrieved_at: str | None = None
    excerpt: str | None = None
    fetch_public_url: bool = False


class UpdateTopicStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: InterviewTopicStatus
    weak_area: bool | None = None


class UpdateQuestionNotesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preparation_notes: str | None = None
    clarification_note: str | None = None
    is_attempted: bool | None = None


class StartMockSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    focus_area: MockFocusArea = "mixed"
    topic_id: str | None = None


class SubmitMockAnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer_text: str = Field(min_length=1)


class InterviewAIPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    include_verified_highlights: bool = False
    model_tier: ModelTier = "primary"


class InterviewAIGenerateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    consent_granted: bool
    consent_token: str | None = None
    outbound_text: str
    included_context: dict[str, Any] = Field(default_factory=dict)
    model_tier: ModelTier = "primary"


class InterviewInsightResponseSchema(BaseModel):
    insight_id: str
    prep_id: str
    employer_id: str | None = None
    title: str
    summary: str
    source_url: str | None = None
    published_or_retrieved_at: str
    source_type: InsightSourceType
    origin_kind: str
    confidence: float
    is_anecdotal: bool
    anecdote_notice: str
    excerpt: str | None = None
    created_at: str


class InterviewQuestionResponseSchema(BaseModel):
    question_id: str
    prep_id: str
    question_category: QuestionCategory
    origin_kind: QuestionOriginKind
    question_text: str
    topic_id: str | None = None
    rationale: str
    evidence_ids: list[str]
    source_attribute_paths: list[str]
    missing_information: list[str]
    follow_up_angles: list[str]
    preparation_notes: str | None = None
    clarification_note: str | None = None
    is_attempted: bool
    confirmation_disclaimer: str
    created_at: str
    updated_at: str


class InterviewMockTurnResponseSchema(BaseModel):
    turn_id: str
    session_id: str
    prep_id: str
    turn_number: int
    question_id: str | None = None
    question_category: QuestionCategory
    origin_kind: QuestionOriginKind
    question_text: str
    is_follow_up: bool
    parent_turn_id: str | None = None
    adaptation_reason: str | None = None
    answer_text: str | None = None
    evaluation: MockAnswerEvaluation | None = None
    answered_at: str | None = None
    created_at: str


class InterviewMockSessionResponseSchema(BaseModel):
    session_id: str
    prep_id: str
    focus_area: MockFocusArea
    topic_id: str | None = None
    status: MockSessionStatus
    current_question_index: int
    started_at: str
    paused_at: str | None = None
    completed_at: str | None = None
    updated_at: str
    turns: list[InterviewMockTurnResponseSchema]


class InterviewPrepWorkspaceResponseSchema(BaseModel):
    prep_id: str
    owner_id: str
    profile_id: str
    job_id: str
    employer_id: str | None = None
    decision_id: str | None = None
    app_prep_id: str | None = None
    status: InterviewPrepStatus
    created_at: str
    updated_at: str
    job: DiscoveredJobResponseSchema
    employer: EmployerSummaryResponseSchema | None = None
    verification: VacancyVerificationResponseSchema
    decision: DecisionBriefSchema | None = None
    plan: InterviewPreparationPlan
    topics: list[InterviewTopicItem]
    insights: list[InterviewInsightResponseSchema]
    questions: list[InterviewQuestionResponseSchema]
    mock_sessions: list[InterviewMockSessionResponseSchema]
    progress: InterviewProgressSummary


class InterviewPrepListResponseSchema(BaseModel):
    profile_id: str
    interviews: list[InterviewPrepWorkspaceResponseSchema]
