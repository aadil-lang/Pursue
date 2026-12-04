"""API endpoints for Opportunity Pursuit Decisions, Prioritization, History, and Feedback."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from pursue_api.api.routes.discovery import _to_job_schema
from pursue_api.api.routes.employers import _to_employer_summary, _to_verification_schema
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.decisions import (
    DecisionBatchResponseSchema,
    DecisionDetailResponseSchema,
    DecisionFeedbackMutationResponseSchema,
    DecisionFeedbackResponseSchema,
    DecisionHistoryListResponseSchema,
    DecisionListResponseSchema,
    EvaluateDecisionsRequest,
    OpportunityDecisionHistoryResponseSchema,
    OpportunityDecisionSummarySchema,
    RefreshSingleDecisionRequest,
    SubmitDecisionFeedbackRequest,
)
from pursue_api.domain.decision_service import (
    HydratedDecisionView,
    OpportunityDecisionService,
)
from pursue_api.domain.decisions import (
    DecisionFeedbackRecord,
    OpportunityDecisionHistoryRecord,
    PursuitClassification,
    RecommendedAction,
)

router = APIRouter(prefix="/api/v1/profiles/{profile_id}", tags=["decisions"])


def get_decision_service(request: Request) -> OpportunityDecisionService:
    return request.app.state.decision_service


def _to_feedback_schema(fb: DecisionFeedbackRecord) -> DecisionFeedbackResponseSchema:
    return DecisionFeedbackResponseSchema(
        feedback_id=fb.feedback_id,
        owner_id=fb.owner_id,
        profile_id=fb.profile_id,
        job_id=fb.job_id,
        decision_id=fb.decision_id,
        feedback_type=fb.feedback_type,
        corrected_classification=fb.corrected_classification,
        corrected_action=fb.corrected_action,
        note=fb.note,
        is_active=fb.is_active,
        reversed_at=fb.reversed_at,
        created_at=fb.created_at,
        updated_at=fb.updated_at,
    )


def _to_history_schema(
    h: OpportunityDecisionHistoryRecord,
) -> OpportunityDecisionHistoryResponseSchema:
    return OpportunityDecisionHistoryResponseSchema(
        history_id=h.history_id,
        decision_id=h.decision_id,
        job_id=h.job_id,
        pursuit_classification=h.pursuit_classification,
        recommended_action=h.recommended_action,
        priority_score=h.priority_score,
        change_reason=h.change_reason,
        input_versions=h.input_versions,
        result=h.result,
        created_at=h.created_at,
    )


def _to_decision_schema(view: HydratedDecisionView) -> OpportunityDecisionSummarySchema:
    d = view.decision
    emp_summary = (
        _to_employer_summary(
            view.employer, is_stale=(view.employer.last_researched_at is None)
        )
        if view.employer is not None
        else None
    )
    return OpportunityDecisionSummarySchema(
        decision_id=d.decision_id,
        profile_id=d.profile_id,
        job_id=d.job_id,
        employer_id=d.employer_id,
        profile_version=d.profile_version,
        strategy_version=d.strategy_version,
        job_content_fingerprint=d.job_content_fingerprint,
        relevance_evaluation_id=d.relevance_evaluation_id,
        relevance_updated_at=d.relevance_updated_at,
        vacancy_verification_id=d.vacancy_verification_id,
        employer_snapshot_id=d.employer_snapshot_id,
        pursuit_classification=d.pursuit_classification,
        recommended_action=d.recommended_action,
        priority_score=d.priority_score,
        is_stale=view.is_stale,
        stale_reasons=view.stale_reasons,
        evaluated_at=d.evaluated_at,
        updated_at=d.updated_at,
        result=d.result,
        job=_to_job_schema(view.job),
        employer=emp_summary,
        verification=_to_verification_schema(view.verification),
        active_feedback=[_to_feedback_schema(f) for f in view.active_feedback],
        feedback_history=[_to_feedback_schema(f) for f in view.feedback_history],
    )


@router.post("/decisions/evaluate", response_model=DecisionBatchResponseSchema)
async def evaluate_decisions_batch(
    profile_id: str,
    payload: EvaluateDecisionsRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionBatchResponseSchema:
    req = payload or EvaluateDecisionsRequest()
    summary = service.refresh_decisions_batch(
        profile_id=profile_id,
        owner_id=owner_id,
        stale_only=req.stale_only,
        force_refresh=req.force_refresh,
        job_ids=req.job_ids,
    )
    return DecisionBatchResponseSchema(
        profile_id=summary.profile_id,
        evaluated_count=summary.evaluated_count,
        skipped_fresh_count=summary.skipped_fresh_count,
        classification_counts=summary.classification_counts,
        action_counts=summary.action_counts,
        decisions=[_to_decision_schema(v) for v in summary.decisions],
    )


@router.get("/decisions", response_model=DecisionListResponseSchema)
async def list_prioritized_decisions(
    profile_id: str,
    classification: PursuitClassification | None = Query(default=None),
    action: RecommendedAction | None = Query(default=None),
    exclude_classification: list[PursuitClassification] | None = Query(default=None),
    include_do_not_pursue: bool = Query(default=False),
    stale_only: bool = Query(default=False),
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionListResponseSchema:
    c_counts, a_counts, stale_count, views = service.list_decisions(
        profile_id=profile_id,
        owner_id=owner_id,
        classification=classification,
        action=action,
        exclude_classifications=exclude_classification,
        include_do_not_pursue=include_do_not_pursue,
        stale_only=stale_only,
    )
    return DecisionListResponseSchema(
        profile_id=profile_id,
        classification_counts=c_counts,
        action_counts=a_counts,
        stale_count=stale_count,
        decisions=[_to_decision_schema(v) for v in views],
    )


@router.get("/decisions/{job_id}", response_model=DecisionDetailResponseSchema)
async def get_decision_detail(
    profile_id: str,
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionDetailResponseSchema:
    view, history = service.get_decision_detail(
        profile_id=profile_id, job_id=job_id, owner_id=owner_id
    )
    return DecisionDetailResponseSchema(
        decision=_to_decision_schema(view),
        history=[_to_history_schema(h) for h in history],
    )


@router.post("/decisions/{job_id}/refresh", response_model=OpportunityDecisionSummarySchema)
async def refresh_single_decision(
    profile_id: str,
    job_id: str,
    payload: RefreshSingleDecisionRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> OpportunityDecisionSummarySchema:
    req = payload or RefreshSingleDecisionRequest()
    view = service.evaluate_single_decision(
        profile_id=profile_id,
        job_id=job_id,
        owner_id=owner_id,
        force_refresh=req.force_refresh,
    )
    return _to_decision_schema(view)


@router.get("/decisions/{job_id}/history", response_model=DecisionHistoryListResponseSchema)
async def get_decision_history(
    profile_id: str,
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionHistoryListResponseSchema:
    history = service.get_decision_history(
        profile_id=profile_id, job_id=job_id, owner_id=owner_id
    )
    return DecisionHistoryListResponseSchema(
        profile_id=profile_id,
        job_id=job_id,
        history=[_to_history_schema(h) for h in history],
    )


@router.post(
    "/decisions/{job_id}/feedback",
    response_model=DecisionFeedbackMutationResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def submit_decision_feedback(
    profile_id: str,
    job_id: str,
    payload: SubmitDecisionFeedbackRequest,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionFeedbackMutationResponseSchema:
    fb, view = service.record_decision_feedback(
        profile_id=profile_id,
        job_id=job_id,
        owner_id=owner_id,
        feedback_type=payload.feedback_type,
        corrected_classification=payload.corrected_classification,
        corrected_action=payload.corrected_action,
        note=payload.note,
    )
    return DecisionFeedbackMutationResponseSchema(
        feedback=_to_feedback_schema(fb),
        decision=_to_decision_schema(view),
    )


@router.post(
    "/decisions/feedback/{feedback_id}/reverse",
    response_model=DecisionFeedbackMutationResponseSchema,
)
async def reverse_decision_feedback(
    profile_id: str,
    feedback_id: str,
    owner_id: str = Depends(get_owner_id),
    service: OpportunityDecisionService = Depends(get_decision_service),
) -> DecisionFeedbackMutationResponseSchema:
    fb, view = service.reverse_decision_feedback(
        profile_id=profile_id, feedback_id=feedback_id, owner_id=owner_id
    )
    return DecisionFeedbackMutationResponseSchema(
        feedback=_to_feedback_schema(fb),
        decision=_to_decision_schema(view),
    )
