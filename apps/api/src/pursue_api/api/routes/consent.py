"""Authenticated endpoints for durable external AI consent management."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.consent import (
    AIConsentEventResponseSchema,
    AIConsentGrantResponseSchema,
    CheckConsentReadinessRequest,
    ConsentCategoryOptionSchema,
    ConsentCheckResponseSchema,
    ConsentEventListResponseSchema,
    ConsentGrantListResponseSchema,
    ConsentPolicyCatalogResponseSchema,
    ConsentPurposeCatalogItemSchema,
    GrantConsentRequest,
    GrantConsentResponseSchema,
    RevokeConsentRequest,
)
from pursue_api.domain.consent import (
    CONSENT_PURPOSE_SPECS,
    CURRENT_CONSENT_POLICY_VERSION,
    AIConsentService,
)
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
from pursue_api.persistence.consent_repository import (
    AIConsentEventRecord,
    AIConsentGrantRecord,
    ConsentGrantStatus,
    ConsentPurpose,
)

router = APIRouter(prefix="/api/v1/consent", tags=["consent"])


def get_consent_service(request: Request) -> AIConsentService:
    return request.app.state.consent_service


def get_gemini_provider(request: Request) -> GeminiProviderAdapter:
    return request.app.state.gemini_provider


def _to_grant_schema(rec: AIConsentGrantRecord) -> AIConsentGrantResponseSchema:
    return AIConsentGrantResponseSchema(
        grant_id=rec.grant_id,
        consent_purpose=rec.consent_purpose,
        permitted_operation=rec.permitted_operation,
        provider=rec.provider,
        model_tiers=list(rec.model_tiers),
        allowed_model_ids=list(rec.allowed_model_ids),
        data_categories=list(rec.data_categories),
        include_document_content=rec.include_document_content,
        status=rec.status,
        policy_version=rec.policy_version,
        disclosure_text=rec.disclosure_text,
        disclosure_sha256=rec.disclosure_sha256,
        grant_note=rec.grant_note,
        revocation_reason=rec.revocation_reason,
        superseded_by_grant_id=rec.superseded_by_grant_id,
        granted_by_actor_id=rec.granted_by_actor_id,
        revoked_by_actor_id=rec.revoked_by_actor_id,
        created_at=rec.created_at,
        effective_at=rec.effective_at,
        expires_at=rec.expires_at,
        revoked_at=rec.revoked_at,
        superseded_at=rec.superseded_at,
        updated_at=rec.updated_at,
    )


def _to_event_schema(ev: AIConsentEventRecord) -> AIConsentEventResponseSchema:
    return AIConsentEventResponseSchema(
        event_id=ev.event_id,
        grant_id=ev.grant_id,
        consent_purpose=ev.consent_purpose,
        permitted_operation=ev.permitted_operation,
        event_type=ev.event_type,
        provider=ev.provider,
        model_tier=ev.model_tier,
        model_id=ev.model_id,
        data_categories=list(ev.data_categories),
        include_document_content=ev.include_document_content,
        decision=ev.decision,
        reason_code=ev.reason_code,
        actor_id=ev.actor_id,
        request_id=ev.request_id,
        policy_version=ev.policy_version,
        created_at=ev.created_at,
    )


@router.get("/policy", response_model=ConsentPolicyCatalogResponseSchema)
def read_consent_policy_catalog(
    service: AIConsentService = Depends(get_consent_service),
) -> ConsentPolicyCatalogResponseSchema:
    raw_items = service.get_policy_catalog()
    return ConsentPolicyCatalogResponseSchema(
        durable_enforcement_enabled=service.durable_enforcement_enabled,
        policy_version=CURRENT_CONSENT_POLICY_VERSION,
        purposes=[
            ConsentPurposeCatalogItemSchema(
                consent_purpose=item["consent_purpose"],  # type: ignore[arg-type]
                permitted_operation=item["permitted_operation"],  # type: ignore[arg-type]
                title=str(item["title"]),
                summary=str(item["summary"]),
                destination=str(item["destination"]),
                allowed_categories=[
                    ConsentCategoryOptionSchema(**cat)
                    for cat in item["allowed_categories"]  # type: ignore[attr-defined]
                ],
                supports_document_content=bool(item["supports_document_content"]),
                requires_document_content=bool(item["requires_document_content"]),
                policy_version=str(item["policy_version"]),
                sample_disclosure_text=str(item["sample_disclosure_text"]),
            )
            for item in raw_items
        ],
    )


@router.get("/grants", response_model=ConsentGrantListResponseSchema)
def list_consent_grants(
    consent_purpose: ConsentPurpose | None = Query(default=None),
    status_filter: ConsentGrantStatus | None = Query(default=None, alias="status"),
    owner_id: str = Depends(get_owner_id),
    service: AIConsentService = Depends(get_consent_service),
) -> ConsentGrantListResponseSchema:
    grants = service.list_grants(
        owner_id=owner_id,
        consent_purpose=consent_purpose,
        status=status_filter,
    )
    return ConsentGrantListResponseSchema(
        durable_enforcement_enabled=service.durable_enforcement_enabled,
        grants=[_to_grant_schema(g) for g in grants],
    )


@router.post(
    "/grants",
    response_model=GrantConsentResponseSchema,
    status_code=status.HTTP_201_CREATED,
)
def grant_external_ai_consent(
    body: GrantConsentRequest,
    owner_id: str = Depends(get_owner_id),
    service: AIConsentService = Depends(get_consent_service),
) -> GrantConsentResponseSchema:
    grant, superseded = service.grant_consent(
        owner_id=owner_id,
        consent_purpose=body.consent_purpose,
        provider=body.provider,
        model_tiers=body.model_tiers,
        allowed_model_ids=body.allowed_model_ids,
        data_categories=body.data_categories,
        include_document_content=body.include_document_content,
        expires_in_days=body.expires_in_days,
        acknowledge_disclosure=body.acknowledge_disclosure,
        grant_note=body.grant_note,
    )
    return GrantConsentResponseSchema(
        grant=_to_grant_schema(grant),
        superseded_grant=_to_grant_schema(superseded) if superseded else None,
    )


@router.post("/grants/{grant_id}/revoke", response_model=AIConsentGrantResponseSchema)
def revoke_external_ai_consent(
    grant_id: str,
    body: RevokeConsentRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    service: AIConsentService = Depends(get_consent_service),
) -> AIConsentGrantResponseSchema:
    req = body or RevokeConsentRequest()
    revoked = service.revoke_consent(
        grant_id=grant_id,
        owner_id=owner_id,
        reason=req.reason,
    )
    return _to_grant_schema(revoked)


@router.get("/events", response_model=ConsentEventListResponseSchema)
def list_consent_audit_events(
    limit: int = Query(default=50, ge=1, le=200),
    owner_id: str = Depends(get_owner_id),
    service: AIConsentService = Depends(get_consent_service),
) -> ConsentEventListResponseSchema:
    events = service.list_events(owner_id=owner_id, limit=limit)
    return ConsentEventListResponseSchema(
        events=[_to_event_schema(ev) for ev in events]
    )


@router.post("/check", response_model=ConsentCheckResponseSchema)
def check_consent_readiness(
    body: CheckConsentReadinessRequest,
    owner_id: str = Depends(get_owner_id),
    service: AIConsentService = Depends(get_consent_service),
    provider: GeminiProviderAdapter = Depends(get_gemini_provider),
) -> ConsentCheckResponseSchema:
    spec = CONSENT_PURPOSE_SPECS[body.consent_purpose]
    categories = list(body.required_categories or spec.default_categories)
    model_id = provider.resolve_model_id(body.model_tier)
    check = service.evaluate_operation_consent(
        owner_id=owner_id,
        consent_purpose=body.consent_purpose,
        provider=body.provider,
        model_tier=body.model_tier,
        model_id=model_id,
        required_categories=categories,
        requires_document_content=body.include_document_content,
    )
    return ConsentCheckResponseSchema(
        satisfied=check.satisfied,
        mode_enforced=check.mode_enforced,
        durable_enforcement_enabled=service.durable_enforcement_enabled,
        consent_purpose=check.consent_purpose,
        permitted_operation=check.permitted_operation,
        provider=check.provider,
        reason_code=check.reason_code,
        reason_message=check.reason_message,
        missing_categories=list(check.missing_categories),
        active_grant=_to_grant_schema(check.active_grant) if check.active_grant else None,
    )
