"""API routes for Gemini credential configuration and privacy-controlled suggestions."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from pursue_api.api.routes.profiles import _to_profile_response, get_owner_id
from pursue_api.api.schemas.ai import (
    ApplySuggestionsRequest,
    DeleteGeminiCredentialResponseSchema,
    GeminiModelTiersSchema,
    GeminiStatusResponseSchema,
    GeminiVerifyResponseSchema,
    SetGeminiCredentialRequest,
    SuggestionExtractRequest,
    SuggestionExtractResponseSchema,
    SuggestionPreviewRequest,
    SuggestionPreviewResponseSchema,
    ValidatedSuggestionSchema,
)
from pursue_api.api.schemas.profiles import CandidateProfileResponseSchema
from pursue_api.domain.ai_suggestions import AISuggestionService
from pursue_api.domain.coordinator import CareerCoordinator
from pursue_api.integrations.ai.credentials import AICredentialStore
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


def get_gemini_provider(request: Request) -> GeminiProviderAdapter:
    return request.app.state.gemini_provider


def get_ai_credential_store(request: Request) -> AICredentialStore:
    return request.app.state.ai_credential_store


def get_ai_suggestion_service(request: Request) -> AISuggestionService:
    return request.app.state.ai_suggestion_service


def get_career_coordinator(request: Request) -> CareerCoordinator:
    return request.app.state.career_coordinator


def _build_status_schema(provider: GeminiProviderAdapter) -> GeminiStatusResponseSchema:
    st = provider.status()
    return GeminiStatusResponseSchema(
        provider=st.provider,
        configured=st.configured,
        active=st.active,
        model_tiers=GeminiModelTiersSchema(
            lightweight=provider.resolve_model_id("lightweight"),
            primary=provider.resolve_model_id("primary"),
            stronger=provider.resolve_model_id("stronger"),
        ),
    )


@router.get(
    "/gemini/status",
    response_model=GeminiStatusResponseSchema,
    summary="Inspect Gemini credential and model-tier readiness (never exposes secrets)",
)
def get_gemini_status(
    provider: GeminiProviderAdapter = Depends(get_gemini_provider),
) -> GeminiStatusResponseSchema:
    return _build_status_schema(provider)


@router.put(
    "/gemini/credential",
    response_model=GeminiStatusResponseSchema,
    summary="Store a user-provided Gemini API key in the OS credential manager",
)
def set_gemini_credential(
    body: SetGeminiCredentialRequest,
    store: AICredentialStore = Depends(get_ai_credential_store),
    provider: GeminiProviderAdapter = Depends(get_gemini_provider),
) -> GeminiStatusResponseSchema:
    store.set_api_key(body.api_key)
    return _build_status_schema(provider)


@router.delete(
    "/gemini/credential",
    response_model=DeleteGeminiCredentialResponseSchema,
    summary="Remove the stored Gemini API key from the OS credential manager",
)
def delete_gemini_credential(
    store: AICredentialStore = Depends(get_ai_credential_store),
    provider: GeminiProviderAdapter = Depends(get_gemini_provider),
) -> DeleteGeminiCredentialResponseSchema:
    removed = store.delete_api_key()
    return DeleteGeminiCredentialResponseSchema(
        removed=removed,
        status=_build_status_schema(provider),
    )


@router.post(
    "/gemini/verify",
    response_model=GeminiVerifyResponseSchema,
    summary="Verify stored Gemini API credential with a zero-PII metadata check",
)
def verify_gemini_connection(
    provider: GeminiProviderAdapter = Depends(get_gemini_provider),
) -> GeminiVerifyResponseSchema:
    res = provider.verify_connection()
    return GeminiVerifyResponseSchema(
        provider=res.provider,
        verified=res.verified,
        model_id=res.model_id,
        duration_ms=res.duration_ms,
        message=res.message,
    )


@router.post(
    "/resumes/suggestions/preview",
    response_model=SuggestionPreviewResponseSchema,
    summary="Scrub PII, prepare outbound payload, and issue a consent token without transmitting",
)
def preview_resume_suggestions(
    body: SuggestionPreviewRequest,
    owner_id: str = Depends(get_owner_id),
    service: AISuggestionService = Depends(get_ai_suggestion_service),
) -> SuggestionPreviewResponseSchema:
    preview = service.preview_resume_suggestions(
        owner_id=owner_id,
        source_text=body.source_text,
        source_reference=body.source_reference,
        redact_personal_identifiers=body.redact_personal_identifiers,
        include_candidate_context=body.include_candidate_context,
        profile_id=body.profile_id,
        model_tier=body.model_tier,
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
    "/resumes/suggestions/extract",
    response_model=SuggestionExtractResponseSchema,
    summary="Transmit consented payload to Gemini and return unverified validated suggestions",
)
def extract_resume_suggestions(
    body: SuggestionExtractRequest,
    owner_id: str = Depends(get_owner_id),
    service: AISuggestionService = Depends(get_ai_suggestion_service),
) -> SuggestionExtractResponseSchema:
    batch = service.extract_resume_suggestions(
        owner_id=owner_id,
        consent_granted=body.consent_granted,
        consent_token=body.consent_token,
        outbound_text=body.outbound_text,
        included_context=body.included_context,
        source_reference=body.source_reference,
        model_tier=body.model_tier,
    )
    return SuggestionExtractResponseSchema(
        batch_id=batch.batch_id,
        provider=batch.provider,
        model_tier=batch.model_tier,
        model_id=batch.model_id,
        source_reference=batch.source_reference,
        suggestions=[
            ValidatedSuggestionSchema(
                suggestion_id=item.suggestion_id,
                section=item.section,
                attribute_path=item.attribute_path,
                claim=item.claim,
                proposed_value=item.proposed_value,
                claim_kind=item.claim_kind,
                source_type=item.source_type,
                verification_status=item.verification_status,
                source_reference=item.source_reference,
                supporting_excerpt=item.supporting_excerpt,
                confidence=item.confidence,
                ambiguity_or_missing_info=item.ambiguity_or_missing_info,
            )
            for item in batch.suggestions
        ],
        rejected_invalid_count=batch.rejected_invalid_count,
        warnings=batch.warnings,
    )


@router.post(
    "/resumes/suggestions/apply",
    response_model=CandidateProfileResponseSchema,
    summary="Apply candidate-approved AI suggestions to a profile as unverified ai_inferred evidence",
)
async def apply_resume_suggestions(
    body: ApplySuggestionsRequest,
    owner_id: str = Depends(get_owner_id),
    service: AISuggestionService = Depends(get_ai_suggestion_service),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> CandidateProfileResponseSchema:
    updated = service.apply_accepted_suggestions(
        profile_id=body.profile_id,
        owner_id=owner_id,
        accepted=body.accepted,
    )
    await coordinator.on_profile_or_strategy_updated(
        profile_id=updated.profile_id,
        owner_id=owner_id,
        reason="ai_suggestions_applied",
    )
    return _to_profile_response(updated)
