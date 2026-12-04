"""API routes for Interview Preparation Plans, Insights, Questions, Mock Sessions & AI Consent."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status

from pursue_api.api.routes.discovery import _to_job_schema
from pursue_api.api.routes.employers import _to_employer_summary, _to_verification_schema
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.ai import SuggestionPreviewResponseSchema
from pursue_api.api.schemas.applications import DecisionBriefSchema
from pursue_api.api.schemas.interviews import (
    AddExternalInsightRequest,
    CreateInterviewWorkspaceRequest,
    InterviewAIGenerateRequest,
    InterviewAIPreviewRequest,
    InterviewInsightResponseSchema,
    InterviewMockSessionResponseSchema,
    InterviewMockTurnResponseSchema,
    InterviewPrepListResponseSchema,
    InterviewPrepWorkspaceResponseSchema,
    InterviewQuestionResponseSchema,
    StartMockSessionRequest,
    SubmitMockAnswerRequest,
    UpdateQuestionNotesRequest,
    UpdateTopicStatusRequest,
)
from pursue_api.domain.interview_service import (
    HydratedInterviewPrepView,
    InterviewPreparationService,
)

router = APIRouter(
    prefix="/api/v1/profiles/{profile_id}/interviews", tags=["interviews"]
)


def get_interview_service(request: Request) -> InterviewPreparationService:
    return request.app.state.interview_service


def _to_interview_schema(
    view: HydratedInterviewPrepView,
) -> InterviewPrepWorkspaceResponseSchema:
    ws = view.workspace
    emp = (
        _to_employer_summary(
            view.employer, is_stale=(view.employer.last_researched_at is None)
        )
        if view.employer is not None
        else None
    )
    dec_brief = (
        DecisionBriefSchema(
            decision_id=view.decision.decision_id,
            pursuit_classification=view.decision.pursuit_classification,
            recommended_action=view.decision.recommended_action,
            priority_score=view.decision.priority_score,
        )
        if view.decision is not None
        else None
    )
    return InterviewPrepWorkspaceResponseSchema(
        prep_id=ws.prep_id,
        owner_id=ws.owner_id,
        profile_id=ws.profile_id,
        job_id=ws.job_id,
        employer_id=ws.employer_id,
        decision_id=ws.decision_id,
        app_prep_id=ws.app_prep_id,
        status=ws.status,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
        job=_to_job_schema(view.job),
        employer=emp,
        verification=_to_verification_schema(view.verification),
        decision=dec_brief,
        plan=ws.plan,
        topics=ws.topics,
        insights=[
            InterviewInsightResponseSchema(
                insight_id=ins.insight_id,
                prep_id=ins.prep_id,
                employer_id=ins.employer_id,
                title=ins.title,
                summary=ins.summary,
                source_url=ins.source_url,
                published_or_retrieved_at=ins.published_or_retrieved_at,
                source_type=ins.source_type,
                origin_kind=ins.origin_kind,
                confidence=ins.confidence,
                is_anecdotal=ins.is_anecdotal,
                anecdote_notice=ins.anecdote_notice,
                excerpt=ins.excerpt,
                created_at=ins.created_at,
            )
            for ins in view.insights
        ],
        questions=[
            InterviewQuestionResponseSchema(
                question_id=q.question_id,
                prep_id=q.prep_id,
                question_category=q.question_category,
                origin_kind=q.origin_kind,
                question_text=q.question_text,
                topic_id=q.topic_id,
                rationale=q.rationale,
                evidence_ids=q.evidence_ids,
                source_attribute_paths=q.source_attribute_paths,
                missing_information=q.missing_information,
                follow_up_angles=q.follow_up_angles,
                preparation_notes=q.preparation_notes,
                clarification_note=q.clarification_note,
                is_attempted=q.is_attempted,
                confirmation_disclaimer=q.confirmation_disclaimer,
                created_at=q.created_at,
                updated_at=q.updated_at,
            )
            for q in view.questions
        ],
        mock_sessions=[
            InterviewMockSessionResponseSchema(
                session_id=s.session_id,
                prep_id=s.prep_id,
                focus_area=s.focus_area,
                topic_id=s.topic_id,
                status=s.status,
                current_question_index=s.current_question_index,
                started_at=s.started_at,
                paused_at=s.paused_at,
                completed_at=s.completed_at,
                updated_at=s.updated_at,
                turns=[
                    InterviewMockTurnResponseSchema(
                        turn_id=t.turn_id,
                        session_id=t.session_id,
                        prep_id=t.prep_id,
                        turn_number=t.turn_number,
                        question_id=t.question_id,
                        question_category=t.question_category,
                        origin_kind=t.origin_kind,
                        question_text=t.question_text,
                        is_follow_up=t.is_follow_up,
                        parent_turn_id=t.parent_turn_id,
                        adaptation_reason=t.adaptation_reason,
                        answer_text=t.answer_text,
                        evaluation=t.evaluation,
                        answered_at=t.answered_at,
                        created_at=t.created_at,
                    )
                    for t in view.session_turns.get(s.session_id, [])
                ],
            )
            for s in view.mock_sessions
        ],
        progress=view.progress,
    )


@router.post(
    "",
    response_model=InterviewPrepWorkspaceResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def create_interview_workspace(
    profile_id: str,
    payload: CreateInterviewWorkspaceRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.create_workspace(
            profile_id=profile_id,
            job_id=payload.job_id,
            owner_id=owner_id,
            create_new=payload.create_new,
        )
    )


@router.get("", response_model=InterviewPrepListResponseSchema)
async def list_interview_workspaces(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepListResponseSchema:
    items = service.list_workspaces(profile_id=profile_id, owner_id=owner_id)
    return InterviewPrepListResponseSchema(
        profile_id=profile_id,
        interviews=[_to_interview_schema(v) for v in items],
    )


@router.get("/{prep_id}", response_model=InterviewPrepWorkspaceResponseSchema)
async def get_interview_workspace(
    profile_id: str,
    prep_id: str,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.get_workspace_detail(
            profile_id=profile_id, prep_id=prep_id, owner_id=owner_id
        )
    )


@router.post("/{prep_id}/insights", response_model=InterviewPrepWorkspaceResponseSchema)
async def add_external_interview_insight(
    profile_id: str,
    prep_id: str,
    payload: AddExternalInsightRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        await service.add_external_insight(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            title=payload.title,
            summary=payload.summary,
            source_url=payload.source_url,
            source_type=payload.source_type,
            published_or_retrieved_at=payload.published_or_retrieved_at,
            excerpt=payload.excerpt,
            fetch_public_url=payload.fetch_public_url,
        )
    )


@router.patch(
    "/{prep_id}/topics/{topic_id}",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def update_interview_topic_status(
    profile_id: str,
    prep_id: str,
    topic_id: str,
    payload: UpdateTopicStatusRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.update_topic_status(
            profile_id=profile_id,
            prep_id=prep_id,
            topic_id=topic_id,
            owner_id=owner_id,
            status=payload.status,
            weak_area=payload.weak_area,
        )
    )


@router.patch(
    "/{prep_id}/questions/{question_id}",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def update_interview_question_notes(
    profile_id: str,
    prep_id: str,
    question_id: str,
    payload: UpdateQuestionNotesRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.update_question_notes(
            profile_id=profile_id,
            prep_id=prep_id,
            question_id=question_id,
            owner_id=owner_id,
            preparation_notes=payload.preparation_notes,
            clarification_note=payload.clarification_note,
            is_attempted=payload.is_attempted,
        )
    )


@router.post(
    "/{prep_id}/mock-sessions",
    response_model=InterviewPrepWorkspaceResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def start_mock_interview_session(
    profile_id: str,
    prep_id: str,
    payload: StartMockSessionRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    req = payload or StartMockSessionRequest()
    return _to_interview_schema(
        service.start_mock_session(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            focus_area=req.focus_area,
            topic_id=req.topic_id,
        )
    )


@router.post(
    "/{prep_id}/mock-sessions/{session_id}/answer",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def submit_mock_interview_answer(
    profile_id: str,
    prep_id: str,
    session_id: str,
    payload: SubmitMockAnswerRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.submit_mock_answer(
            profile_id=profile_id,
            prep_id=prep_id,
            session_id=session_id,
            owner_id=owner_id,
            answer_text=payload.answer_text,
        )
    )


@router.post(
    "/{prep_id}/mock-sessions/{session_id}/pause",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def pause_mock_interview_session(
    profile_id: str,
    prep_id: str,
    session_id: str,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.pause_mock_session(
            profile_id=profile_id,
            prep_id=prep_id,
            session_id=session_id,
            owner_id=owner_id,
        )
    )


@router.post(
    "/{prep_id}/mock-sessions/{session_id}/resume",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def resume_mock_interview_session(
    profile_id: str,
    prep_id: str,
    session_id: str,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.resume_mock_session(
            profile_id=profile_id,
            prep_id=prep_id,
            session_id=session_id,
            owner_id=owner_id,
        )
    )


@router.post(
    "/{prep_id}/mock-sessions/{session_id}/finish",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def finish_mock_interview_session(
    profile_id: str,
    prep_id: str,
    session_id: str,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.finish_mock_session(
            profile_id=profile_id,
            prep_id=prep_id,
            session_id=session_id,
            owner_id=owner_id,
        )
    )


@router.post(
    "/{prep_id}/ai/preview",
    response_model=SuggestionPreviewResponseSchema,
)
async def preview_ai_interview_practice(
    profile_id: str,
    prep_id: str,
    payload: InterviewAIPreviewRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> SuggestionPreviewResponseSchema:
    req = payload or InterviewAIPreviewRequest()
    preview = service.preview_ai_practice_payload(
        profile_id=profile_id,
        prep_id=prep_id,
        owner_id=owner_id,
        include_verified_highlights=req.include_verified_highlights,
        model_tier=req.model_tier,
    )
    return SuggestionPreviewResponseSchema(
        consent_token=preview.consent_token,
        destination=preview.destination,
        provider=preview.provider,
        model_tier=preview.model_tier,
        model_id=preview.model_id,
        outbound_text=preview.outbound_text,
        included_context=preview.included_context,
        redacted_categories=preview.redacted_categories,
        redaction_count=preview.redaction_count,
        truncated=preview.truncated,
        character_count=preview.character_count,
        payload_sha256=preview.payload_sha256,
        expires_at=preview.expires_at,
    )


@router.post(
    "/{prep_id}/ai/generate",
    response_model=InterviewPrepWorkspaceResponseSchema,
)
async def generate_ai_interview_practice(
    profile_id: str,
    prep_id: str,
    payload: InterviewAIGenerateRequest,
    owner_id: str = Depends(get_owner_id),
    service: InterviewPreparationService = Depends(get_interview_service),
) -> InterviewPrepWorkspaceResponseSchema:
    return _to_interview_schema(
        service.generate_ai_practice_questions(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            consent_granted=payload.consent_granted,
            consent_token=payload.consent_token,
            outbound_text=payload.outbound_text,
            included_context=payload.included_context,
            model_tier=payload.model_tier,
        )
    )
