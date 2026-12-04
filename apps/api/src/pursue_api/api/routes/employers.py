"""API routes for Employer Identity Resolution, Intelligence Research & Vacancy Verification."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from pursue_api.api.routes.discovery import _to_job_schema
from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.employers import (
    DuplicateRepostRelationResponseSchema,
    EmployerAliasResponseSchema,
    EmployerDetailResponseSchema,
    EmployerEvidenceResponseSchema,
    EmployerListResponseSchema,
    EmployerResearchRunResponseSchema,
    EmployerSnapshotResponseSchema,
    EmployerSummaryResponseSchema,
    JobCredibilityResponseSchema,
    ResearchEmployerRequest,
    ResolveEmployersResponseSchema,
    ReviewAliasRequest,
    VacancyVerificationResponseSchema,
    VerifyVacancyRequest,
)
from pursue_api.domain.employer_intelligence import (
    DuplicateRepostRelationRecord,
    EmployerAliasRecord,
    EmployerEvidenceRecord,
    EmployerRecord,
    VacancyVerificationRecord,
)
from pursue_api.domain.employer_service import (
    EmployerDetailView,
    EmployerIntelligenceService,
    JobCredibilityDetailView,
)

router = APIRouter(prefix="/api/v1", tags=["employers"])


def get_employer_service(request: Request) -> EmployerIntelligenceService:
    return request.app.state.employer_service


def _to_employer_summary(
    emp: EmployerRecord,
    *,
    is_stale: bool,
    ambiguous_alias_count: int = 0,
    linked_job_count: int = 0,
) -> EmployerSummaryResponseSchema:
    return EmployerSummaryResponseSchema(
        employer_id=emp.employer_id,
        owner_id=emp.owner_id,
        canonical_name=emp.canonical_name,
        normalized_name=emp.normalized_name,
        employer_kind=emp.employer_kind,
        official_website=emp.official_website,
        official_domain=emp.official_domain,
        careers_page_url=emp.careers_page_url,
        identity_status=emp.identity_status,
        identity_confidence=emp.identity_confidence,
        industry=emp.industry,
        summary=emp.summary,
        products_services=emp.products_services,
        engineering_focus=emp.engineering_focus,
        locations=emp.locations,
        public_hiring_notes=emp.public_hiring_notes,
        last_researched_at=emp.last_researched_at,
        stale_after_hours=emp.stale_after_hours,
        is_stale=is_stale,
        ambiguous_alias_count=ambiguous_alias_count,
        linked_job_count=linked_job_count,
        created_at=emp.created_at,
        updated_at=emp.updated_at,
    )


def _to_alias_schema(a: EmployerAliasRecord) -> EmployerAliasResponseSchema:
    return EmployerAliasResponseSchema(
        alias_id=a.alias_id,
        employer_id=a.employer_id,
        alias_name=a.alias_name,
        normalized_alias=a.normalized_alias,
        alias_kind=a.alias_kind,
        source_id=a.source_id,
        board_identifier=a.board_identifier,
        domain=a.domain,
        confidence=a.confidence,
        resolution_status=a.resolution_status,
        rationale=a.rationale,
        created_at=a.created_at,
        updated_at=a.updated_at,
    )


def _to_evidence_schema(ev: EmployerEvidenceRecord) -> EmployerEvidenceResponseSchema:
    return EmployerEvidenceResponseSchema(
        evidence_id=ev.evidence_id,
        employer_id=ev.employer_id,
        field_name=ev.field_name,
        claim=ev.claim,
        value_text=ev.value_text,
        source_url=ev.source_url,
        source_type=ev.source_type,
        retrieved_at=ev.retrieved_at,
        excerpt=ev.excerpt,
        confidence=ev.confidence,
        verification_status=ev.verification_status,
        created_at=ev.created_at,
    )


def _to_verification_schema(v: VacancyVerificationRecord) -> VacancyVerificationResponseSchema:
    return VacancyVerificationResponseSchema(
        verification_id=v.verification_id,
        job_id=v.job_id,
        employer_id=v.employer_id,
        status=v.status,
        confidence=v.confidence,
        originates_from_official_source=v.originates_from_official_source,
        application_url_valid=v.application_url_valid,
        application_url_belongs_to_employer=v.application_url_belongs_to_employer,
        recently_verified=v.recently_verified,
        multi_source_confirmed=v.multi_source_confirmed,
        source_conflict_detected=v.source_conflict_detected,
        employer_identity_established=v.employer_identity_established,
        original_published_at=v.original_published_at,
        first_seen_at=v.first_seen_at,
        last_verified_at=v.last_verified_at,
        checks_performed=v.checks_performed,
        conflicting_or_missing_notes=v.conflicting_or_missing_notes,
        rationale=v.rationale,
        verified_at=v.verified_at,
    )


def _to_relation_schema(r: DuplicateRepostRelationRecord) -> DuplicateRepostRelationResponseSchema:
    return DuplicateRepostRelationResponseSchema(
        relation_id=r.relation_id,
        job_id=r.job_id,
        related_job_id=r.related_job_id,
        employer_id=r.employer_id,
        relationship_type=r.relationship_type,
        confidence=r.confidence,
        auto_merged=r.auto_merged,
        rationale=r.rationale,
        detected_at=r.detected_at,
    )


def _to_employer_detail_schema(view: EmployerDetailView) -> EmployerDetailResponseSchema:
    amb_count = sum(1 for a in view.aliases if a.resolution_status == "ambiguous")
    snap = view.latest_snapshot
    return EmployerDetailResponseSchema(
        employer=_to_employer_summary(
            view.employer,
            is_stale=view.is_stale,
            ambiguous_alias_count=amb_count,
            linked_job_count=len(view.linked_jobs),
        ),
        aliases=[_to_alias_schema(a) for a in view.aliases],
        evidence=[_to_evidence_schema(ev) for ev in view.evidence],
        latest_snapshot=(
            EmployerSnapshotResponseSchema(
                snapshot_id=snap.snapshot_id,
                employer_id=snap.employer_id,
                overview=snap.overview,
                official_website=snap.official_website,
                industry=snap.industry,
                products_and_services=snap.products_and_services,
                engineering_and_tech=snap.engineering_and_tech,
                documented_locations=snap.documented_locations,
                careers_page_url=snap.careers_page_url,
                public_hiring_info=snap.public_hiring_info,
                conflicting_fields=snap.conflicting_fields,
                source_urls=snap.source_urls,
                retrieved_at=snap.retrieved_at,
            )
            if snap is not None
            else None
        ),
        research_runs=[
            EmployerResearchRunResponseSchema(
                run_id=r.run_id,
                employer_id=r.employer_id,
                status=r.status,
                providers_queried=r.providers_queried,
                evidence_added=r.evidence_added,
                warnings=r.warnings,
                error_code=r.error_code,
                error_message=r.error_message,
                started_at=r.started_at,
                finished_at=r.finished_at,
            )
            for r in view.research_runs
        ],
        linked_jobs=[_to_job_schema(j) for j in view.linked_jobs],
    )


def _to_credibility_schema(view: JobCredibilityDetailView) -> JobCredibilityResponseSchema:
    emp_summary = (
        _to_employer_summary(
            view.employer,
            is_stale=(view.employer.last_researched_at is None),
        )
        if view.employer is not None
        else None
    )
    return JobCredibilityResponseSchema(
        job=_to_job_schema(view.job),
        employer=emp_summary,
        employer_evidence=[_to_evidence_schema(ev) for ev in view.employer_evidence],
        latest_verification=_to_verification_schema(view.latest_verification),
        verification_history=[_to_verification_schema(v) for v in view.verification_history],
        duplicate_relations=[_to_relation_schema(r) for r in view.duplicate_relations],
    )


@router.post("/employers/resolve", response_model=ResolveEmployersResponseSchema)
async def resolve_employers(
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> ResolveEmployersResponseSchema:
    _, relations = service.resolve_employers_from_discovery(owner_id=owner_id)
    views = service.list_employers(owner_id=owner_id)
    return ResolveEmployersResponseSchema(
        employer_count=len(views),
        duplicate_relations_detected=len(relations),
        employers=[
            _to_employer_summary(
                v.employer,
                is_stale=v.is_stale,
                ambiguous_alias_count=sum(
                    1 for a in v.aliases if a.resolution_status == "ambiguous"
                ),
                linked_job_count=len(v.linked_jobs),
            )
            for v in views
        ],
    )


@router.get("/employers", response_model=EmployerListResponseSchema)
async def list_employers(
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> EmployerListResponseSchema:
    views = service.list_employers(owner_id=owner_id)
    return EmployerListResponseSchema(
        employers=[
            _to_employer_summary(
                v.employer,
                is_stale=v.is_stale,
                ambiguous_alias_count=sum(
                    1 for a in v.aliases if a.resolution_status == "ambiguous"
                ),
                linked_job_count=len(v.linked_jobs),
            )
            for v in views
        ]
    )


@router.get("/employers/{employer_id}", response_model=EmployerDetailResponseSchema)
async def get_employer_detail(
    employer_id: str,
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> EmployerDetailResponseSchema:
    view = service.get_employer_detail(employer_id=employer_id, owner_id=owner_id)
    return _to_employer_detail_schema(view)


@router.post("/employers/{employer_id}/research", response_model=EmployerDetailResponseSchema)
async def research_employer(
    employer_id: str,
    payload: ResearchEmployerRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> EmployerDetailResponseSchema:
    req = payload or ResearchEmployerRequest()
    view = await service.research_employer(
        employer_id=employer_id,
        owner_id=owner_id,
        force_refresh=req.force_refresh,
        website_url=req.website_url,
    )
    return _to_employer_detail_schema(view)


@router.post(
    "/employers/{employer_id}/aliases/{alias_id}/review",
    response_model=EmployerAliasResponseSchema,
)
async def review_employer_alias(
    employer_id: str,
    alias_id: str,
    payload: ReviewAliasRequest,
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> EmployerAliasResponseSchema:
    updated = service.review_alias(
        employer_id=employer_id,
        alias_id=alias_id,
        owner_id=owner_id,
        decision=payload.decision,
        note=payload.note,
    )
    return _to_alias_schema(updated)


@router.get("/jobs/{job_id}/credibility", response_model=JobCredibilityResponseSchema)
async def get_job_credibility(
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> JobCredibilityResponseSchema:
    view = service.get_job_credibility(job_id=job_id, owner_id=owner_id)
    return _to_credibility_schema(view)


@router.post("/jobs/{job_id}/verify", response_model=JobCredibilityResponseSchema)
async def verify_job_vacancy(
    job_id: str,
    payload: VerifyVacancyRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: EmployerIntelligenceService = Depends(get_employer_service),
) -> JobCredibilityResponseSchema:
    req = payload or VerifyVacancyRequest()
    view = await service.verify_job_vacancy(
        job_id=job_id,
        owner_id=owner_id,
        check_url=req.check_url,
    )
    return _to_credibility_schema(view)
