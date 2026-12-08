"""Candidate profile, evidence provenance, and versioning API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request, status

from pursue_api.api.schemas.profiles import (
    AddEvidenceRequest,
    AttributeTraceabilitySchema,
    CandidateProfileListResponseSchema,
    CandidateProfileResponseSchema,
    CreateCandidateProfileRequest,
    EvidenceListResponseSchema,
    EvidenceRecordResponseSchema,
    ProfileVersionHistoryResponseSchema,
    ProfileVersionResponseSchema,
    ReviewEvidenceRequest,
    UpdateCandidateProfileRequest,
)
from pursue_api.core.exceptions import InvalidTenantPrincipalError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.candidate import (
    CandidateProfileRecord,
    CandidateProfileService,
    EvidenceRecord,
    ProfileVersionRecord,
    SourceType,
    VerificationStatus,
)
from pursue_api.domain.coordinator import CareerCoordinator

router = APIRouter(prefix="/api/v1/profiles", tags=["profiles"])


def get_candidate_profile_service(request: Request) -> CandidateProfileService:
    """Resolve CandidateProfileService from application state."""
    return request.app.state.candidate_profile_service


def get_career_coordinator(request: Request) -> CareerCoordinator:
    """Resolve CareerCoordinator from application state."""
    return request.app.state.career_coordinator


def get_current_principal(request: Request) -> TrustedTenantPrincipal:
    """Resolve the server-verified TrustedTenantPrincipal populated by hosted auth middleware.

    Never reads client-supplied `X-Owner-ID` or query/body tenant identifiers.
    """
    principal = getattr(request.state, "tenant_principal", None)
    if (
        not isinstance(principal, TrustedTenantPrincipal)
        or not principal.issued_by_trusted_boundary
    ):
        raise InvalidTenantPrincipalError(
            "Valid server-verified hosted tenant principal is required."
        )
    return principal


def get_owner_id(
    request: Request,
    x_owner_id: str | None = Header(default=None, alias="X-Owner-ID", max_length=128),
) -> str:
    """Resolve active tenant/owner identity for the current runtime mode.

    - In `hosted_postgres` mode: ignores `X-Owner-ID` completely and returns the
      verified `TrustedTenantPrincipal.tenant_id`.
    - In Phase 1 `local` / `vercel_staging` modes: preserves local `X-Owner-ID`
      logical partition header behavior.
    """
    settings = getattr(request.app.state, "settings", None)
    if settings is not None and settings.runtime_mode == "hosted_postgres":
        return str(get_current_principal(request).tenant_id)
    cleaned = (x_owner_id or "local-default").strip()
    return cleaned if cleaned else "local-default"


def _to_profile_response(record: CandidateProfileRecord) -> CandidateProfileResponseSchema:
    return CandidateProfileResponseSchema(
        profile_id=record.profile_id,
        owner_id=record.owner_id,
        current_version=record.current_version,
        profile=record.profile,
        traceability=[
            AttributeTraceabilitySchema(
                attribute_path=t.attribute_path,
                evidence_ids=t.evidence_ids,
                has_conflicts=t.has_conflicts,
                verified_count=t.verified_count,
                unverified_count=t.unverified_count,
            )
            for t in record.traceability
        ],
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_evidence_response(record: EvidenceRecord) -> EvidenceRecordResponseSchema:
    return EvidenceRecordResponseSchema(
        evidence_id=record.evidence_id,
        profile_id=record.profile_id,
        owner_id=record.owner_id,
        attribute_path=record.attribute_path,
        claim=record.claim,
        value=record.value,
        source_type=record.source_type,
        source_reference=record.source_reference,
        supporting_excerpt=record.supporting_excerpt,
        confidence=record.confidence,
        verification_status=record.verification_status,
        supersedes_evidence_id=record.supersedes_evidence_id,
        resolution_note=record.resolution_note,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _to_version_response(record: ProfileVersionRecord) -> ProfileVersionResponseSchema:
    return ProfileVersionResponseSchema(
        version_id=record.version_id,
        profile_id=record.profile_id,
        version_number=record.version_number,
        profile=record.profile,
        changed_attributes=record.changed_attributes,
        change_reason=record.change_reason,
        created_by_source=record.created_by_source,
        created_at=record.created_at,
    )


@router.get(
    "",
    response_model=CandidateProfileListResponseSchema,
    summary="List candidate profiles for the active local owner scope",
)
def list_profiles(
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
) -> CandidateProfileListResponseSchema:
    records = service.list_profiles(owner_id=owner_id)
    return CandidateProfileListResponseSchema(
        profiles=[_to_profile_response(rec) for rec in records]
    )


@router.post(
    "",
    response_model=CandidateProfileResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new candidate intelligence profile",
)
async def create_profile(
    body: CreateCandidateProfileRequest,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> CandidateProfileResponseSchema:
    created = service.create_profile(
        owner_id=owner_id,
        profile_data=body.profile,
        initial_evidence=body.evidence,
        change_reason=body.change_reason,
        created_by_source=body.source_type,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=created.profile_id,
        owner_id=owner_id,
        reason="profile_created",
    )
    return _to_profile_response(created)


@router.get(
    "/{profile_id}",
    response_model=CandidateProfileResponseSchema,
    summary="Retrieve the current candidate intelligence profile",
)
def get_profile(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
) -> CandidateProfileResponseSchema:
    record = service.get_profile(profile_id=profile_id, owner_id=owner_id)
    return _to_profile_response(record)


@router.patch(
    "/{profile_id}",
    response_model=CandidateProfileResponseSchema,
    summary="Update candidate profile attributes and create a new profile version",
)
async def update_profile(
    profile_id: str,
    body: UpdateCandidateProfileRequest,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> CandidateProfileResponseSchema:
    updated = service.update_profile(
        profile_id=profile_id,
        owner_id=owner_id,
        patch=body.profile,
        evidence_items=body.evidence,
        change_reason=body.change_reason,
        source_type=body.source_type,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=profile_id,
        owner_id=owner_id,
        reason="profile_updated",
    )
    return _to_profile_response(updated)


@router.get(
    "/{profile_id}/evidence",
    response_model=EvidenceListResponseSchema,
    summary="Review evidence records and conflicts for a candidate profile",
)
def list_profile_evidence(
    profile_id: str,
    attribute_path: str | None = Query(default=None),
    verification_status: VerificationStatus | None = Query(default=None),
    source_type: SourceType | None = Query(default=None),
    conflicts_only: bool = Query(default=False),
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
) -> EvidenceListResponseSchema:
    summary = service.review_evidence_list(
        profile_id=profile_id,
        owner_id=owner_id,
        attribute_path=attribute_path,
        verification_status=verification_status,
        source_type=source_type,
        conflicts_only=conflicts_only,
    )
    return EvidenceListResponseSchema(
        profile_id=summary.profile_id,
        records=[_to_evidence_response(rec) for rec in summary.records],
        conflicting_attribute_paths=summary.conflicting_attribute_paths,
    )


@router.post(
    "/{profile_id}/evidence",
    response_model=EvidenceRecordResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Record an evidence-backed claim on a candidate profile",
)
async def add_profile_evidence(
    profile_id: str,
    body: AddEvidenceRequest,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> EvidenceRecordResponseSchema:
    record = service.add_evidence(
        profile_id=profile_id,
        owner_id=owner_id,
        item=body,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=profile_id,
        owner_id=owner_id,
        reason="evidence_added",
    )
    return _to_evidence_response(record)


@router.post(
    "/{profile_id}/evidence/{evidence_id}/review",
    response_model=EvidenceRecordResponseSchema,
    summary="Confirm, dispute, or reject an evidence claim",
)
async def review_profile_evidence(
    profile_id: str,
    evidence_id: str,
    body: ReviewEvidenceRequest,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> EvidenceRecordResponseSchema:
    updated = service.review_evidence_claim(
        profile_id=profile_id,
        owner_id=owner_id,
        evidence_id=evidence_id,
        decision=body.verification_status,
        resolution_note=body.resolution_note,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=profile_id,
        owner_id=owner_id,
        reason="evidence_reviewed",
    )
    return _to_evidence_response(updated)


@router.get(
    "/{profile_id}/versions",
    response_model=ProfileVersionHistoryResponseSchema,
    summary="Retrieve version history for a candidate profile",
)
def get_profile_versions(
    profile_id: str,
    owner_id: str = Depends(get_owner_id),
    service: CandidateProfileService = Depends(get_candidate_profile_service),
) -> ProfileVersionHistoryResponseSchema:
    versions = service.get_version_history(profile_id=profile_id, owner_id=owner_id)
    return ProfileVersionHistoryResponseSchema(
        profile_id=profile_id,
        versions=[_to_version_response(v) for v in versions],
    )
