"""Pydantic schemas for Opportunity Decisions, Prioritization, History, and Feedback."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.discovery import DiscoveredJobResponseSchema
from pursue_api.api.schemas.employers import (
    EmployerSummaryResponseSchema,
    VacancyVerificationResponseSchema,
)
from pursue_api.domain.decisions import (
    DecisionFeedbackType,
    OpportunityDecisionResult,
    PursuitClassification,
    RecommendedAction,
)


class DecisionFeedbackResponseSchema(BaseModel):
    """Persisted reversible feedback on an opportunity pursuit decision."""

    model_config = ConfigDict(extra="forbid")

    feedback_id: str
    owner_id: str
    profile_id: str
    job_id: str
    decision_id: str | None
    feedback_type: DecisionFeedbackType
    corrected_classification: PursuitClassification | None
    corrected_action: RecommendedAction | None
    note: str | None
    is_active: bool
    reversed_at: str | None
    created_at: str
    updated_at: str


class OpportunityDecisionHistoryResponseSchema(BaseModel):
    """Immutable historical snapshot of a pursuit decision."""

    model_config = ConfigDict(extra="forbid")

    history_id: str
    decision_id: str
    job_id: str
    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_score: float
    change_reason: str
    input_versions: dict[str, Any]
    result: OpportunityDecisionResult
    created_at: str


class OpportunityDecisionSummarySchema(BaseModel):
    """Hydrated prioritized opportunity decision joined with source job and verification."""

    model_config = ConfigDict(extra="forbid")

    decision_id: str
    profile_id: str
    job_id: str
    employer_id: str | None
    profile_version: int
    strategy_version: int
    job_content_fingerprint: str
    relevance_evaluation_id: str
    relevance_updated_at: str
    vacancy_verification_id: str
    employer_snapshot_id: str | None
    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_score: float
    is_stale: bool
    stale_reasons: list[str]
    evaluated_at: str
    updated_at: str
    result: OpportunityDecisionResult
    job: DiscoveredJobResponseSchema
    employer: EmployerSummaryResponseSchema | None
    verification: VacancyVerificationResponseSchema
    active_feedback: list[DecisionFeedbackResponseSchema]
    feedback_history: list[DecisionFeedbackResponseSchema]


class DecisionListResponseSchema(BaseModel):
    """Prioritized opportunity decisions feed with classification & action counts."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    classification_counts: dict[str, int]
    action_counts: dict[str, int]
    stale_count: int
    decisions: list[OpportunityDecisionSummarySchema]


class DecisionDetailResponseSchema(BaseModel):
    """Detailed pursuit decision with full decision change history."""

    model_config = ConfigDict(extra="forbid")

    decision: OpportunityDecisionSummarySchema
    history: list[OpportunityDecisionHistoryResponseSchema]


class DecisionHistoryListResponseSchema(BaseModel):
    """Historical progression of decisions for one job."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    job_id: str
    history: list[OpportunityDecisionHistoryResponseSchema]


class EvaluateDecisionsRequest(BaseModel):
    """Request to evaluate or refresh stale opportunity decisions locally."""

    model_config = ConfigDict(extra="forbid")

    stale_only: bool = True
    force_refresh: bool = False
    job_ids: list[str] | None = None


class DecisionBatchResponseSchema(BaseModel):
    """Summary returned after batch decision synthesis."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    evaluated_count: int
    skipped_fresh_count: int
    classification_counts: dict[str, int]
    action_counts: dict[str, int]
    decisions: list[OpportunityDecisionSummarySchema]


class RefreshSingleDecisionRequest(BaseModel):
    """Request to refresh a single opportunity decision."""

    model_config = ConfigDict(extra="forbid")

    force_refresh: bool = False


class SubmitDecisionFeedbackRequest(BaseModel):
    """Request to submit reversible prioritization or next-action feedback."""

    model_config = ConfigDict(extra="forbid")

    feedback_type: DecisionFeedbackType
    corrected_classification: PursuitClassification | None = None
    corrected_action: RecommendedAction | None = None
    note: str | None = Field(default=None, max_length=500)


class DecisionFeedbackMutationResponseSchema(BaseModel):
    """Result after recording or reversing decision feedback."""

    model_config = ConfigDict(extra="forbid")

    feedback: DecisionFeedbackResponseSchema
    decision: OpportunityDecisionSummarySchema
