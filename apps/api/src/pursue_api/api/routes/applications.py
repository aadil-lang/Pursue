"""API routes for Application Preparation, Tailoring, Approval, AI Consent & Export."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import StreamingResponse

from pursue_api.api.routes.discovery import _to_job_schema
from pursue_api.api.routes.documents import _iter_byte_chunks
from pursue_api.api.routes.employers import _to_employer_summary, _to_verification_schema
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.ai import SuggestionPreviewResponseSchema
from pursue_api.api.schemas.documents import DocumentDownloadUrlResponseSchema
from pursue_api.api.schemas.applications import (
    AnswerQuestionRequest,
    ApplicationAIGenerateRequest,
    ApplicationAIPreviewRequest,
    ApplicationExportResponseSchema,
    ApplicationPrepListResponseSchema,
    ApplicationPrepWorkspaceResponseSchema,
    ApplicationQuestionResponseSchema,
    ApproveApplicationPackageRequest,
    ConfirmExternalSubmissionRequest,
    CoverLetterVersionResponseSchema,
    CreateApplicationWorkspaceRequest,
    DecisionBriefSchema,
    ExportApplicationRequest,
    ReviewResumeVersionRequest,
    TailoredResumeVersionResponseSchema,
    UpdateCoverLetterRequest,
    UpdateQuestionResponseRequest,
)
from pursue_api.domain.application_service import (
    ApplicationPreparationService,
    HydratedApplicationPrepView,
)
from pursue_api.domain.resumes import sanitize_filename

router = APIRouter(
    prefix="/api/v1/profiles/{profile_id}/applications", tags=["applications"]
)


def get_application_service(request: Request) -> ApplicationPreparationService:
    return request.app.state.application_service


def _to_prep_schema(
    view: HydratedApplicationPrepView,
) -> ApplicationPrepWorkspaceResponseSchema:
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
    return ApplicationPrepWorkspaceResponseSchema(
        prep_id=ws.prep_id,
        owner_id=ws.owner_id,
        profile_id=ws.profile_id,
        job_id=ws.job_id,
        employer_id=ws.employer_id,
        decision_id=ws.decision_id,
        status=ws.status,
        original_resume_reference=ws.original_resume_reference,
        original_resume_text=ws.original_resume_text,
        candidate_approved_at=ws.candidate_approved_at,
        submitted_confirmed_at=ws.submitted_confirmed_at,
        submission_note=ws.submission_note,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
        job=_to_job_schema(view.job),
        employer=emp,
        verification=_to_verification_schema(view.verification),
        decision=dec_brief,
        resume_versions=[
            TailoredResumeVersionResponseSchema(
                version_id=r.version_id,
                prep_id=r.prep_id,
                version_number=r.version_number,
                generation_mode=r.generation_mode,
                summary_text=r.summary_text,
                rendered_text=r.rendered_text,
                proposed_changes=r.proposed_changes,
                claims=r.claims,
                warnings=r.warnings,
                review_status=r.review_status,
                created_at=r.created_at,
            )
            for r in view.resume_versions
        ],
        cover_letter_versions=[
            CoverLetterVersionResponseSchema(
                version_id=c.version_id,
                prep_id=c.prep_id,
                version_number=c.version_number,
                generation_mode=c.generation_mode,
                letter_text=c.letter_text,
                claims=c.claims,
                warnings=c.warnings,
                candidate_edited=c.candidate_edited,
                review_status=c.review_status,
                created_at=c.created_at,
            )
            for c in view.cover_letter_versions
        ],
        question_responses=[
            ApplicationQuestionResponseSchema(
                question_id=q.question_id,
                prep_id=q.prep_id,
                question_type=q.question_type,
                question_prompt=q.question_prompt,
                answer_text=q.answer_text,
                concise_alternative=q.concise_alternative,
                claims=q.claims,
                missing_information=q.missing_information,
                warnings=q.warnings,
                candidate_edited=q.candidate_edited,
                review_status=q.review_status,
                generation_mode=q.generation_mode,
                created_at=q.created_at,
                updated_at=q.updated_at,
            )
            for q in view.question_responses
        ],
        exports=[
            ApplicationExportResponseSchema(
                export_id=e.export_id,
                prep_id=e.prep_id,
                resume_version_id=e.resume_version_id,
                cover_letter_version_id=e.cover_letter_version_id,
                export_format=e.export_format,
                filename=e.filename,
                content_sha256=e.content_sha256,
                byte_size=e.byte_size,
                exported_at=e.exported_at,
                document_id=e.document_id,
            )
            for e in view.exports
        ],
    )


@router.post(
    "",
    response_model=ApplicationPrepWorkspaceResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
async def create_application_workspace(
    profile_id: str,
    payload: CreateApplicationWorkspaceRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    view = service.create_workspace(
        profile_id=profile_id,
        job_id=payload.job_id,
        owner_id=owner_id,
        original_resume_reference=payload.original_resume_reference,
        original_resume_text=payload.original_resume_text,
        create_new=payload.create_new,
    )
    return _to_prep_schema(view)


@router.get("", response_model=ApplicationPrepListResponseSchema)
async def list_application_workspaces(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepListResponseSchema:
    items = service.list_workspaces(profile_id=profile_id, owner_id=owner_id)
    return ApplicationPrepListResponseSchema(
        profile_id=profile_id,
        applications=[_to_prep_schema(v) for v in items],
    )


@router.get("/{prep_id}", response_model=ApplicationPrepWorkspaceResponseSchema)
async def get_application_workspace(
    profile_id: str,
    prep_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.get_workspace_detail(
            profile_id=profile_id, prep_id=prep_id, owner_id=owner_id
        )
    )


@router.post(
    "/{prep_id}/resume/generate",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def generate_tailored_resume(
    profile_id: str,
    prep_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.generate_tailored_resume(
            profile_id=profile_id, prep_id=prep_id, owner_id=owner_id
        )
    )


@router.patch(
    "/{prep_id}/resume/{version_id}/review",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def review_tailored_resume(
    profile_id: str,
    prep_id: str,
    version_id: str,
    payload: ReviewResumeVersionRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.review_resume_version(
            profile_id=profile_id,
            prep_id=prep_id,
            version_id=version_id,
            owner_id=owner_id,
            edited_rendered_text=payload.edited_rendered_text,
            change_decisions=payload.change_decisions,
            overall_decision=payload.overall_decision,
        )
    )


@router.post(
    "/{prep_id}/cover-letter/generate",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def generate_cover_letter(
    profile_id: str,
    prep_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.generate_cover_letter(
            profile_id=profile_id, prep_id=prep_id, owner_id=owner_id
        )
    )


@router.patch(
    "/{prep_id}/cover-letter/{version_id}",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def update_cover_letter(
    profile_id: str,
    prep_id: str,
    version_id: str,
    payload: UpdateCoverLetterRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.update_cover_letter(
            profile_id=profile_id,
            prep_id=prep_id,
            version_id=version_id,
            owner_id=owner_id,
            letter_text=payload.letter_text,
            review_status=payload.review_status,
        )
    )


@router.post(
    "/{prep_id}/questions/answer",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def answer_application_question(
    profile_id: str,
    prep_id: str,
    payload: AnswerQuestionRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.answer_question(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            question_type=payload.question_type,
            question_prompt=payload.question_prompt,
        )
    )


@router.patch(
    "/{prep_id}/questions/{question_id}",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def update_application_question(
    profile_id: str,
    prep_id: str,
    question_id: str,
    payload: UpdateQuestionResponseRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.update_question_response(
            profile_id=profile_id,
            prep_id=prep_id,
            question_id=question_id,
            owner_id=owner_id,
            answer_text=payload.answer_text,
            review_status=payload.review_status,
        )
    )


@router.post(
    "/{prep_id}/ai/preview",
    response_model=SuggestionPreviewResponseSchema,
)
async def preview_ai_application_draft(
    profile_id: str,
    prep_id: str,
    payload: ApplicationAIPreviewRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> SuggestionPreviewResponseSchema:
    req = payload or ApplicationAIPreviewRequest()
    preview = service.preview_ai_application_payload(
        profile_id=profile_id,
        prep_id=prep_id,
        owner_id=owner_id,
        include_original_resume=req.include_original_resume,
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
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def generate_ai_application_draft(
    profile_id: str,
    prep_id: str,
    payload: ApplicationAIGenerateRequest,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    return _to_prep_schema(
        service.generate_ai_application_drafts(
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


@router.post(
    "/{prep_id}/approve",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def approve_application_package(
    profile_id: str,
    prep_id: str,
    payload: ApproveApplicationPackageRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    req = payload or ApproveApplicationPackageRequest()
    return _to_prep_schema(
        service.approve_package(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            acknowledge_warnings=req.acknowledge_warnings,
        )
    )


@router.post(
    "/{prep_id}/confirm-submitted",
    response_model=ApplicationPrepWorkspaceResponseSchema,
)
async def confirm_external_submission(
    profile_id: str,
    prep_id: str,
    payload: ConfirmExternalSubmissionRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> ApplicationPrepWorkspaceResponseSchema:
    req = payload or ConfirmExternalSubmissionRequest()
    return _to_prep_schema(
        service.confirm_external_submission(
            profile_id=profile_id,
            prep_id=prep_id,
            owner_id=owner_id,
            note=req.note,
        )
    )


@router.post("/{prep_id}/export")
async def export_application_package(
    profile_id: str,
    prep_id: str,
    payload: ExportApplicationRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> Response:
    req = payload or ExportApplicationRequest()
    exp, raw_bytes = service.export_package(
        profile_id=profile_id,
        prep_id=prep_id,
        owner_id=owner_id,
        export_format=req.export_format,
    )
    media_type = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "markdown": "text/markdown; charset=utf-8",
    }[exp.export_format]
    headers = {
        "Content-Disposition": f'attachment; filename="{exp.filename}"',
        "X-Export-ID": exp.export_id,
        "X-Content-SHA256": exp.content_sha256,
    }
    if exp.document_id:
        headers["X-Document-ID"] = exp.document_id
    return Response(
        content=raw_bytes,
        media_type=media_type,
        headers=headers,
    )


@router.get(
    "/{prep_id}/exports/{export_id}/download-url",
    response_model=DocumentDownloadUrlResponseSchema,
)
async def get_export_download_url(
    profile_id: str,
    prep_id: str,
    export_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> DocumentDownloadUrlResponseSchema:
    result = service.get_export_download_url(
        profile_id=profile_id,
        prep_id=prep_id,
        export_id=export_id,
        owner_id=owner_id,
    )
    return DocumentDownloadUrlResponseSchema(
        document_id=result.document.document_id,
        filename=sanitize_filename(result.document.original_filename),
        content_type=result.document.content_type,
        download_url=result.download.url,
        method="GET",
        headers={},
        expires_in_seconds=result.expires_in_seconds,
    )


@router.get("/{prep_id}/exports/{export_id}/download")
async def download_exported_package(
    profile_id: str,
    prep_id: str,
    export_id: str,
    owner_id: str = Depends(get_owner_id),
    service: ApplicationPreparationService = Depends(get_application_service),
) -> StreamingResponse:
    exp, raw_bytes = service.get_export_download_bytes(
        profile_id=profile_id,
        prep_id=prep_id,
        export_id=export_id,
        owner_id=owner_id,
    )
    media_type = {
        "pdf": "application/pdf",
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "markdown": "text/markdown; charset=utf-8",
    }[exp.export_format]
    headers = {
        "Content-Disposition": f'attachment; filename="{exp.filename}"',
        "Content-Length": str(len(raw_bytes)),
        "X-Export-ID": exp.export_id,
        "X-Content-SHA256": exp.content_sha256,
        "Cache-Control": "no-store",
    }
    if exp.document_id:
        headers["X-Document-ID"] = exp.document_id
    return StreamingResponse(
        _iter_byte_chunks(raw_bytes),
        media_type=media_type,
        headers=headers,
    )
