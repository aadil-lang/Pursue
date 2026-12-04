"""Pydantic schemas for Opportunity Strategy, Relevance Evaluations, and Feedback."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.api.schemas.discovery import DiscoveredJobResponseSchema
from pursue_api.domain.relevance import (
    CareerDirection,
    CompensationFlexibility,
    EvaluationDimensionResult,
    ExperienceFlexibility,
    FeedbackType,
    HardConstraintFlags,
    JobEvaluationResult,
    LocationStrategy,
    OpportunityCategory,
    OpportunityStrategyInput,
    SearchBreadth,
    StrategyCoreSettings,
    TemporarySearchMode,
)


class UpdateStrategyRequest(BaseModel):
    """Request to update a candidate's Opportunity Strategy."""

    model_config = ConfigDict(extra="forbid")

    strategy: OpportunityStrategyInput
    change_summary: str | None = Field(default=None, max_length=300)


class OpportunityStrategyResponseSchema(BaseModel):
    """Persisted candidate Opportunity Strategy response."""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str
    profile_id: str
    owner_id: str
    version: int
    search_breadth: SearchBreadth
    experience_flexibility: ExperienceFlexibility
    compensation_flexibility: CompensationFlexibility
    compensation_min_override: float | None
    compensation_target_override: float | None
    compensation_currency_override: str | None
    location_strategy: LocationStrategy
    allowed_locations: list[str]
    career_direction: CareerDirection
    hard_constraints: HardConstraintFlags
    temporary_mode: TemporarySearchMode
    temporary_mode_expires_at: str | None
    temporary_mode_reason: str | None
    previous_settings_snapshot: StrategyCoreSettings | None
    created_at: str
    updated_at: str


class StrategyVersionResponseSchema(BaseModel):
    """Immutable version snapshot of strategy changes."""

    model_config = ConfigDict(extra="forbid")

    version_id: str
    strategy_id: str
    profile_id: str
    version: int
    strategy_snapshot: dict[str, Any]
    change_summary: str
    created_at: str


class StrategyVersionHistoryResponseSchema(BaseModel):
    """Version history response for an Opportunity Strategy."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    versions: list[StrategyVersionResponseSchema]


class EvaluateBatchRequest(BaseModel):
    """Request to evaluate discovered jobs locally for a candidate."""

    model_config = ConfigDict(extra="forbid")

    stale_only: bool = False
    job_ids: list[str] | None = None


class OpportunityFeedbackResponseSchema(BaseModel):
    """Persisted candidate feedback record on a job opportunity."""

    model_config = ConfigDict(extra="forbid")

    feedback_id: str
    owner_id: str
    profile_id: str
    job_id: str
    feedback_type: FeedbackType
    note: str | None
    job_title_snapshot: str
    employer_name_snapshot: str
    is_active: bool
    reversed_at: str | None
    created_at: str
    updated_at: str


class RecordFeedbackRequest(BaseModel):
    """Request to record local candidate feedback on a job opportunity."""

    model_config = ConfigDict(extra="forbid")

    feedback_type: FeedbackType
    note: str | None = Field(default=None, max_length=500)


class EvaluatedOpportunityResponseSchema(BaseModel):
    """Complete job evaluation joined with source job, staleness flags, and feedback."""

    model_config = ConfigDict(extra="forbid")

    evaluation_id: str
    profile_id: str
    job_id: str
    strategy_id: str
    profile_version: int
    strategy_version: int
    job_content_fingerprint: str
    category: OpportunityCategory
    composite_score: float
    base_score: float
    feedback_adjustment: float
    is_stale: bool
    stale_reasons: list[str]
    evaluated_at: str
    updated_at: str
    result: JobEvaluationResult
    job: DiscoveredJobResponseSchema
    active_feedback: list[OpportunityFeedbackResponseSchema]
    feedback_history: list[OpportunityFeedbackResponseSchema]


class OpportunityListResponseSchema(BaseModel):
    """Opportunity inbox listing categorized jobs with active strategy context."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    strategy: OpportunityStrategyResponseSchema
    category_counts: dict[str, int]
    stale_count: int
    opportunities: list[EvaluatedOpportunityResponseSchema]


class BatchEvaluationResponseSchema(BaseModel):
    """Summary after running local candidate-aware relevance evaluations."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    strategy_version: int
    evaluated_count: int
    skipped_fresh_count: int
    category_counts: dict[str, int]
    opportunities: list[EvaluatedOpportunityResponseSchema]


class FeedbackMutationResponseSchema(BaseModel):
    """Result after recording or reversing feedback with refreshed job ranking."""

    model_config = ConfigDict(extra="forbid")

    feedback: OpportunityFeedbackResponseSchema
    opportunity: EvaluatedOpportunityResponseSchema


class FeedbackListResponseSchema(BaseModel):
    """List of recorded feedback entries for a candidate profile."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    feedback: list[OpportunityFeedbackResponseSchema]


__all__ = [
    "BatchEvaluationResponseSchema",
    "EvaluateBatchRequest",
    "EvaluatedOpportunityResponseSchema",
    "EvaluationDimensionResult",
    "FeedbackListResponseSchema",
    "FeedbackMutationResponseSchema",
    "OpportunityFeedbackResponseSchema",
    "OpportunityListResponseSchema",
    "OpportunityStrategyResponseSchema",
    "RecordFeedbackRequest",
    "StrategyVersionHistoryResponseSchema",
    "StrategyVersionResponseSchema",
    "UpdateStrategyRequest",
]
