"""API endpoints for Opportunity Strategy, local relevance evaluation, and feedback."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from pursue_api.api.routes.discovery import _to_job_schema
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.relevance import (
    BatchEvaluationResponseSchema,
    EvaluateBatchRequest,
    EvaluatedOpportunityResponseSchema,
    FeedbackListResponseSchema,
    FeedbackMutationResponseSchema,
    OpportunityFeedbackResponseSchema,
    OpportunityListResponseSchema,
    OpportunityStrategyResponseSchema,
    RecordFeedbackRequest,
    StrategyVersionHistoryResponseSchema,
    StrategyVersionResponseSchema,
    UpdateStrategyRequest,
)
from pursue_api.domain.coordinator import CareerCoordinator
from pursue_api.domain.relevance import (
    OpportunityCategory,
    OpportunityFeedbackRecord,
    OpportunityStrategyRecord,
)
from pursue_api.domain.relevance_service import (
    EvaluatedOpportunityView,
    RelevanceService,
)

router = APIRouter(prefix="/api/v1/profiles/{profile_id}", tags=["relevance"])


def get_relevance_service(request: Request) -> RelevanceService:
    return request.app.state.relevance_service


def get_career_coordinator(request: Request) -> CareerCoordinator:
    return request.app.state.career_coordinator


def _to_strategy_schema(
    s: OpportunityStrategyRecord,
) -> OpportunityStrategyResponseSchema:
    return OpportunityStrategyResponseSchema(
        strategy_id=s.strategy_id,
        profile_id=s.profile_id,
        owner_id=s.owner_id,
        version=s.version,
        search_breadth=s.search_breadth,
        experience_flexibility=s.experience_flexibility,
        compensation_flexibility=s.compensation_flexibility,
        compensation_min_override=s.compensation_min_override,
        compensation_target_override=s.compensation_target_override,
        compensation_currency_override=s.compensation_currency_override,
        location_strategy=s.location_strategy,
        allowed_locations=s.allowed_locations,
        career_direction=s.career_direction,
        hard_constraints=s.hard_constraints,
        temporary_mode=s.temporary_mode,
        temporary_mode_expires_at=s.temporary_mode_expires_at,
        temporary_mode_reason=s.temporary_mode_reason,
        previous_settings_snapshot=s.previous_settings_snapshot,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


def _to_feedback_schema(
    fb: OpportunityFeedbackRecord,
) -> OpportunityFeedbackResponseSchema:
    return OpportunityFeedbackResponseSchema(
        feedback_id=fb.feedback_id,
        owner_id=fb.owner_id,
        profile_id=fb.profile_id,
        job_id=fb.job_id,
        feedback_type=fb.feedback_type,
        note=fb.note,
        job_title_snapshot=fb.job_title_snapshot,
        employer_name_snapshot=fb.employer_name_snapshot,
        is_active=fb.is_active,
        reversed_at=fb.reversed_at,
        created_at=fb.created_at,
        updated_at=fb.updated_at,
    )


def _to_opportunity_schema(
    view: EvaluatedOpportunityView,
) -> EvaluatedOpportunityResponseSchema:
    ev = view.evaluation
    return EvaluatedOpportunityResponseSchema(
        evaluation_id=ev.evaluation_id,
        profile_id=ev.profile_id,
        job_id=ev.job_id,
        strategy_id=ev.strategy_id,
        profile_version=ev.profile_version,
        strategy_version=ev.strategy_version,
        job_content_fingerprint=ev.job_content_fingerprint,
        category=ev.category,
        composite_score=ev.composite_score,
        base_score=ev.base_score,
        feedback_adjustment=ev.feedback_adjustment,
        is_stale=view.is_stale,
        stale_reasons=view.stale_reasons,
        evaluated_at=ev.evaluated_at,
        updated_at=ev.updated_at,
        result=ev.result,
        job=_to_job_schema(view.job),
        active_feedback=[_to_feedback_schema(f) for f in view.active_feedback],
        feedback_history=[_to_feedback_schema(f) for f in view.feedback_history],
    )


@router.get("/strategy", response_model=OpportunityStrategyResponseSchema)
async def get_opportunity_strategy(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> OpportunityStrategyResponseSchema:
    strategy = service.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
    return _to_strategy_schema(strategy)


@router.put("/strategy", response_model=OpportunityStrategyResponseSchema)
async def update_opportunity_strategy(
    profile_id: str,
    payload: UpdateStrategyRequest,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> OpportunityStrategyResponseSchema:
    strategy = service.update_strategy(
        profile_id=profile_id,
        owner_id=owner_id,
        payload=payload.strategy,
        change_summary=payload.change_summary,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=profile_id,
        owner_id=owner_id,
        reason="strategy_updated",
    )
    return _to_strategy_schema(strategy)


@router.post(
    "/strategy/revert-temporary",
    response_model=OpportunityStrategyResponseSchema,
)
async def revert_temporary_strategy_mode(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> OpportunityStrategyResponseSchema:
    strategy = service.revert_temporary_mode(profile_id=profile_id, owner_id=owner_id)
    await coordinator.on_profile_or_strategy_updated(
        profile_id=profile_id,
        owner_id=owner_id,
        reason="temporary_strategy_reverted",
    )
    return _to_strategy_schema(strategy)


@router.get(
    "/strategy/history",
    response_model=StrategyVersionHistoryResponseSchema,
)
async def get_strategy_history(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> StrategyVersionHistoryResponseSchema:
    versions = service.list_strategy_history(profile_id=profile_id, owner_id=owner_id)
    return StrategyVersionHistoryResponseSchema(
        profile_id=profile_id,
        versions=[
            StrategyVersionResponseSchema(
                version_id=v.version_id,
                strategy_id=v.strategy_id,
                profile_id=v.profile_id,
                version=v.version,
                strategy_snapshot=v.strategy_snapshot,
                change_summary=v.change_summary,
                created_at=v.created_at,
            )
            for v in versions
        ],
    )


@router.post(
    "/opportunities/evaluate",
    response_model=BatchEvaluationResponseSchema,
)
async def evaluate_opportunities_batch(
    profile_id: str,
    payload: EvaluateBatchRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> BatchEvaluationResponseSchema:
    req = payload or EvaluateBatchRequest()
    summary = service.evaluate_jobs_batch(
        profile_id=profile_id,
        owner_id=owner_id,
        stale_only=req.stale_only,
        job_ids=req.job_ids,
    )
    return BatchEvaluationResponseSchema(
        profile_id=summary.profile_id,
        strategy_version=summary.strategy_version,
        evaluated_count=summary.evaluated_count,
        skipped_fresh_count=summary.skipped_fresh_count,
        category_counts=summary.category_counts,
        opportunities=[_to_opportunity_schema(v) for v in summary.opportunities],
    )


@router.post(
    "/opportunities/{job_id}/evaluate",
    response_model=EvaluatedOpportunityResponseSchema,
)
async def evaluate_single_opportunity(
    profile_id: str,
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> EvaluatedOpportunityResponseSchema:
    view = service.evaluate_single_job(
        profile_id=profile_id, job_id=job_id, owner_id=owner_id
    )
    return _to_opportunity_schema(view)


@router.get(
    "/opportunities",
    response_model=OpportunityListResponseSchema,
)
async def list_opportunities(
    profile_id: str,
    category: OpportunityCategory | None = Query(default=None),
    include_unsuitable: bool = Query(default=False),
    stale_only: bool = Query(default=False),
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> OpportunityListResponseSchema:
    strategy, counts, stale_count, views = service.list_opportunities(
        profile_id=profile_id,
        owner_id=owner_id,
        category=category,
        include_unsuitable=include_unsuitable,
        stale_only=stale_only,
    )
    return OpportunityListResponseSchema(
        profile_id=profile_id,
        strategy=_to_strategy_schema(strategy),
        category_counts=counts,
        stale_count=stale_count,
        opportunities=[_to_opportunity_schema(v) for v in views],
    )


@router.get(
    "/opportunities/{job_id}",
    response_model=EvaluatedOpportunityResponseSchema,
)
async def get_opportunity_detail(
    profile_id: str,
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> EvaluatedOpportunityResponseSchema:
    view = service.get_opportunity_detail(
        profile_id=profile_id, job_id=job_id, owner_id=owner_id
    )
    return _to_opportunity_schema(view)


@router.post(
    "/opportunities/{job_id}/feedback",
    response_model=FeedbackMutationResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def record_opportunity_feedback(
    profile_id: str,
    job_id: str,
    payload: RecordFeedbackRequest,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> FeedbackMutationResponseSchema:
    feedback, updated_view = service.record_feedback(
        profile_id=profile_id,
        job_id=job_id,
        owner_id=owner_id,
        feedback_type=payload.feedback_type,
        note=payload.note,
    )
    return FeedbackMutationResponseSchema(
        feedback=_to_feedback_schema(feedback),
        opportunity=_to_opportunity_schema(updated_view),
    )


@router.get(
    "/feedback",
    response_model=FeedbackListResponseSchema,
)
async def list_opportunity_feedback(
    profile_id: str,
    active_only: bool = Query(default=False),
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> FeedbackListResponseSchema:
    items = service.list_profile_feedback(
        profile_id=profile_id, owner_id=owner_id, active_only=active_only
    )
    return FeedbackListResponseSchema(
        profile_id=profile_id,
        feedback=[_to_feedback_schema(fb) for fb in items],
    )


@router.post(
    "/feedback/{feedback_id}/reverse",
    response_model=FeedbackMutationResponseSchema,
)
async def reverse_opportunity_feedback(
    profile_id: str,
    feedback_id: str,
    owner_id: str = Depends(get_owner_id),
    service: RelevanceService = Depends(get_relevance_service),
) -> FeedbackMutationResponseSchema:
    feedback, updated_view = service.reverse_feedback(
        profile_id=profile_id, feedback_id=feedback_id, owner_id=owner_id
    )
    return FeedbackMutationResponseSchema(
        feedback=_to_feedback_schema(feedback),
        opportunity=_to_opportunity_schema(updated_view),
    )
