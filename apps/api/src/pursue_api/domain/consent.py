"""Centralized durable consent lifecycle management and external AI enforcement boundary."""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from pursue_api.core.exceptions import (
    ConsentRequiredError,
    DomainValidationError,
    PersistenceError,
)
from pursue_api.core.logging import request_id_ctx
from pursue_api.core.principal import (
    TrustedTenantPrincipal,
    get_current_trusted_principal,
    require_trusted_principal,
)
from pursue_api.integrations.ai.base import ModelTier
from pursue_api.persistence.consent_repository import (
    AIConsentEventRecord,
    AIConsentGrantRecord,
    AIProviderName,
    AIPreviewTokenRecord,
    ConsentDataCategory,
    ConsentGrantStatus,
    ConsentPurpose,
    ConsentRepository,
    PermittedAIOperation,
)

logger = logging.getLogger("pursue_api.domain.consent")

CURRENT_CONSENT_POLICY_VERSION = "2026-12-06.v1"

DATA_CATEGORY_LABELS: dict[ConsentDataCategory, str] = {
    "sanitized_resume_text": "PII-scrubbed resume document text",
    "target_role_titles": "Selected target job titles",
    "verified_profile_highlights": "Verified skills, work experience, and project highlights",
    "experience_and_project_summaries": "Sanitized experience and project bullet summaries",
    "job_posting_context": "Target job posting description and requirements",
    "employer_public_summary": "Verified public employer overview",
}


@dataclass(frozen=True, slots=True)
class ConsentPurposeSpec:
    """Narrow, non-overlapping external AI consent scope definition."""

    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    title: str
    summary: str
    allowed_categories: tuple[ConsentDataCategory, ...]
    default_categories: tuple[ConsentDataCategory, ...]
    supports_document_content: bool
    requires_document_content: bool
    destination: str = "Google Gemini API (generativelanguage.googleapis.com)"


CONSENT_PURPOSE_SPECS: dict[ConsentPurpose, ConsentPurposeSpec] = {
    "resume_profile_extraction": ConsentPurposeSpec(
        consent_purpose="resume_profile_extraction",
        permitted_operation="extract_resume_suggestions",
        title="Resume Suggestion Extraction",
        summary=(
            "Send PII-scrubbed resume text (and optional target role titles) to Google Gemini "
            "exclusively to propose unverified profile suggestions."
        ),
        allowed_categories=("sanitized_resume_text", "target_role_titles"),
        default_categories=("sanitized_resume_text", "target_role_titles"),
        supports_document_content=True,
        requires_document_content=True,
    ),
    "application_tailoring": ConsentPurposeSpec(
        consent_purpose="application_tailoring",
        permitted_operation="generate_application_drafts",
        title="Application Package Tailoring",
        summary=(
            "Send sanitized experience summaries, target job posting details, public employer context, "
            "and optionally PII-scrubbed resume text to Google Gemini to draft application materials."
        ),
        allowed_categories=(
            "experience_and_project_summaries",
            "job_posting_context",
            "employer_public_summary",
            "sanitized_resume_text",
        ),
        default_categories=(
            "experience_and_project_summaries",
            "job_posting_context",
            "employer_public_summary",
        ),
        supports_document_content=True,
        requires_document_content=False,
    ),
    "interview_preparation": ConsentPurposeSpec(
        consent_purpose="interview_preparation",
        permitted_operation="generate_interview_practice",
        title="Interview Practice Generation",
        summary=(
            "Send job requirements, public employer summary, target role titles, and optionally "
            "verified highlights to Google Gemini to generate practice interview prompts."
        ),
        allowed_categories=(
            "job_posting_context",
            "employer_public_summary",
            "target_role_titles",
            "verified_profile_highlights",
        ),
        default_categories=(
            "job_posting_context",
            "employer_public_summary",
            "target_role_titles",
        ),
        supports_document_content=False,
        requires_document_content=False,
    ),
}

OPERATION_TO_PURPOSE: dict[PermittedAIOperation, ConsentPurpose] = {
    spec.permitted_operation: spec.consent_purpose
    for spec in CONSENT_PURPOSE_SPECS.values()
}


def build_disclosure_text(
    *,
    consent_purpose: ConsentPurpose,
    provider: AIProviderName,
    model_tiers: list[ModelTier],
    allowed_model_ids: list[str],
    data_categories: list[ConsentDataCategory],
    include_document_content: bool,
    expires_at: str | None,
    policy_version: str = CURRENT_CONSENT_POLICY_VERSION,
) -> tuple[str, str]:
    """Build exact deterministic plain-English disclosure presented before consent grant."""
    spec = CONSENT_PURPOSE_SPECS[consent_purpose]
    category_descriptions = ", ".join(
        DATA_CATEGORY_LABELS.get(cat, cat) for cat in data_categories
    )
    model_scope = (
        f"specific models ({', '.join(allowed_model_ids)})"
        if allowed_model_ids
        else f"model tiers ({', '.join(model_tiers)})"
    )
    doc_clause = (
        "Document text content MAY be included after PII scrubbing."
        if include_document_content
        else "Full resume/document text content will NOT be shared."
    )
    expiry_clause = (
        f"Expires automatically at {expires_at}."
        if expires_at
        else "Remains active until revoked or superseded."
    )
    text = (
        f"[Policy {policy_version}] External AI Disclosure for {spec.title} "
        f"(operation={spec.permitted_operation}): You authorize sending ONLY {category_descriptions} "
        f"to external provider '{provider}' ({spec.destination}) using {model_scope}. "
        f"{doc_clause} Personal contact identifiers, raw credentials, compensation targets, and "
        "unrelated tenant records remain excluded. Every individual AI request still requires inspecting "
        "and confirming the exact scrubbed outbound payload preview. "
        f"{expiry_clause}"
    )
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return text, digest


@dataclass(frozen=True, slots=True)
class ConsentCheckResult:
    """Outcome of checking persisted consent readiness for a requested AI operation."""

    satisfied: bool
    mode_enforced: bool
    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    provider: AIProviderName
    reason_code: str | None = None
    reason_message: str | None = None
    active_grant: AIConsentGrantRecord | None = None
    missing_categories: tuple[ConsentDataCategory, ...] = ()
    requires_document_content: bool = False


class AIConsentService:
    """Manages durable AI consent lifecycle and serves as the centralized transmission gate."""

    def __init__(
        self,
        *,
        repository: ConsentRepository | None,
        enforce_durable_grant: bool,
    ) -> None:
        self._repository = repository
        self._enforce_durable_grant = enforce_durable_grant

    @staticmethod
    def _now_dt() -> datetime:
        return datetime.now(timezone.utc)

    @property
    def durable_enforcement_enabled(self) -> bool:
        return self._enforce_durable_grant

    def _require_repository(self) -> ConsentRepository:
        if self._repository is None:
            raise ConsentRequiredError(
                "Durable consent storage is unavailable; failing closed without transmitting external AI data."
            )
        return self._repository

    def _resolve_principal(
        self, owner_id: str, principal: TrustedTenantPrincipal | None
    ) -> TrustedTenantPrincipal | None:
        if self._enforce_durable_grant:
            return require_trusted_principal(
                principal=principal,
                expected_owner_id=owner_id,
            )
        resolved = principal or get_current_trusted_principal()
        if resolved is not None and str(resolved.tenant_id) != owner_id:
            raise ConsentRequiredError(
                "Requested tenant identity does not match authenticated principal."
            )
        return resolved

    @staticmethod
    def _event_for_grant(
        grant: AIConsentGrantRecord,
        *,
        event_type: str,
        decision: str,
        reason_code: str | None = None,
        actor_id: str | None = None,
        created_at: str | None = None,
    ) -> AIConsentEventRecord:
        return AIConsentEventRecord(
            event_id=str(uuid.uuid4()),
            owner_id=grant.owner_id,
            grant_id=grant.grant_id,
            consent_purpose=grant.consent_purpose,
            permitted_operation=grant.permitted_operation,
            event_type=event_type,  # type: ignore[arg-type]
            provider=grant.provider,
            model_tier=",".join(grant.model_tiers),
            model_id=",".join(grant.allowed_model_ids) if grant.allowed_model_ids else None,
            data_categories=list(grant.data_categories),
            include_document_content=grant.include_document_content,
            decision=decision,  # type: ignore[arg-type]
            reason_code=reason_code,
            actor_id=actor_id,
            request_id=request_id_ctx.get(),
            policy_version=grant.policy_version,
            created_at=created_at or datetime.now(timezone.utc).isoformat(),
        )

    def get_policy_catalog(self) -> list[dict[str, object]]:
        """Return canonical scope options and disclosure preview templates for Settings UI."""
        items: list[dict[str, object]] = []
        for spec in CONSENT_PURPOSE_SPECS.values():
            sample_disclosure, _ = build_disclosure_text(
                consent_purpose=spec.consent_purpose,
                provider="gemini",
                model_tiers=["lightweight", "primary"],
                allowed_model_ids=[],
                data_categories=list(spec.default_categories),
                include_document_content=spec.requires_document_content,
                expires_at=None,
            )
            items.append(
                {
                    "consent_purpose": spec.consent_purpose,
                    "permitted_operation": spec.permitted_operation,
                    "title": spec.title,
                    "summary": spec.summary,
                    "destination": spec.destination,
                    "allowed_categories": [
                        {
                            "category": cat,
                            "label": DATA_CATEGORY_LABELS[cat],
                            "is_default": cat in spec.default_categories,
                        }
                        for cat in spec.allowed_categories
                    ],
                    "supports_document_content": spec.supports_document_content,
                    "requires_document_content": spec.requires_document_content,
                    "policy_version": CURRENT_CONSENT_POLICY_VERSION,
                    "sample_disclosure_text": sample_disclosure,
                }
            )
        return items

    def grant_consent(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        provider: AIProviderName = "gemini",
        model_tiers: list[ModelTier] | None = None,
        allowed_model_ids: list[str] | None = None,
        data_categories: list[ConsentDataCategory] | None = None,
        include_document_content: bool = False,
        expires_in_days: int | None = None,
        acknowledge_disclosure: bool = True,
        grant_note: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[AIConsentGrantRecord, AIConsentGrantRecord | None]:
        """Validate narrow scope and atomically persist a new active consent grant."""
        if not acknowledge_disclosure:
            raise DomainValidationError(
                "You must acknowledge the exact external AI disclosure before granting consent.",
                code="disclosure_acknowledgement_required",
            )
        repo = self._require_repository()
        resolved_principal = self._resolve_principal(owner_id, principal)
        spec = CONSENT_PURPOSE_SPECS.get(consent_purpose)
        if spec is None:
            raise DomainValidationError(
                f"Unsupported consent purpose: {consent_purpose!r}",
                code="invalid_consent_purpose",
            )
        if provider != "gemini":
            raise DomainValidationError(
                f"Unsupported external AI provider: {provider!r}",
                code="unsupported_ai_provider",
            )

        selected_tiers: list[ModelTier] = list(
            dict.fromkeys(model_tiers or ["lightweight", "primary"])
        )
        if not selected_tiers:
            raise DomainValidationError(
                "At least one model_tier must be included in a consent grant.",
                code="invalid_model_scope",
            )
        cleaned_model_ids = [
            m.strip() for m in (allowed_model_ids or []) if m and m.strip()
        ]
        selected_categories: list[ConsentDataCategory] = list(
            dict.fromkeys(data_categories or list(spec.default_categories))
        )
        if not selected_categories:
            raise DomainValidationError(
                "At least one permitted data category is required.",
                code="invalid_data_categories",
            )
        disallowed = [
            c for c in selected_categories if c not in spec.allowed_categories
        ]
        if disallowed:
            raise DomainValidationError(
                f"Categories {disallowed} are not valid for '{consent_purpose}'.",
                code="out_of_scope_data_category",
            )

        resolved_doc_flag = bool(include_document_content)
        if spec.requires_document_content and not resolved_doc_flag:
            raise DomainValidationError(
                f"'{consent_purpose}' requires explicit permission for scrubbed document text.",
                code="document_permission_required",
            )
        if "sanitized_resume_text" in selected_categories and not resolved_doc_flag:
            raise DomainValidationError(
                "Including 'sanitized_resume_text' requires include_document_content=True.",
                code="document_permission_required",
            )
        if not spec.supports_document_content and resolved_doc_flag:
            raise DomainValidationError(
                f"'{consent_purpose}' does not support document content sharing.",
                code="document_sharing_not_supported",
            )

        now = self._now_dt()
        now_iso = now.isoformat()
        expires_at: str | None = None
        if expires_in_days is not None:
            if expires_in_days < 1 or expires_in_days > 365:
                raise DomainValidationError(
                    "expires_in_days must be between 1 and 365 days.",
                    code="invalid_expiry_window",
                )
            expires_at = (now + timedelta(days=expires_in_days)).isoformat()

        disclosure_text, disclosure_sha256 = build_disclosure_text(
            consent_purpose=consent_purpose,
            provider=provider,
            model_tiers=selected_tiers,
            allowed_model_ids=cleaned_model_ids,
            data_categories=selected_categories,
            include_document_content=resolved_doc_flag,
            expires_at=expires_at,
        )
        actor_id = resolved_principal.actor_id if resolved_principal else owner_id
        grant_id = str(uuid.uuid4())
        new_grant = AIConsentGrantRecord(
            grant_id=grant_id,
            owner_id=owner_id,
            consent_purpose=consent_purpose,
            permitted_operation=spec.permitted_operation,
            provider=provider,
            model_tiers=selected_tiers,
            allowed_model_ids=cleaned_model_ids,
            data_categories=selected_categories,
            include_document_content=resolved_doc_flag,
            status="active",
            policy_version=CURRENT_CONSENT_POLICY_VERSION,
            disclosure_text=disclosure_text,
            disclosure_sha256=disclosure_sha256,
            grant_note=grant_note.strip()[:300] if grant_note and grant_note.strip() else None,
            revocation_reason=None,
            superseded_by_grant_id=None,
            granted_by_actor_id=actor_id,
            revoked_by_actor_id=None,
            created_at=now_iso,
            effective_at=now_iso,
            expires_at=expires_at,
            revoked_at=None,
            superseded_at=None,
            updated_at=now_iso,
        )
        grant_event = self._event_for_grant(
            new_grant,
            event_type="granted",
            decision="lifecycle_change",
            reason_code="consent_granted",
            actor_id=actor_id,
            created_at=now_iso,
        )

        def _superseded_event(prior: AIConsentGrantRecord) -> AIConsentEventRecord:
            return self._event_for_grant(
                prior,
                event_type="superseded",
                decision="lifecycle_change",
                reason_code="consent_superseded",
                actor_id=actor_id,
                created_at=now_iso,
            )

        return repo.grant_consent_atomic(
            new_grant,
            grant_event=grant_event,
            superseded_event_factory=_superseded_event,
            principal=resolved_principal,
        )

    def revoke_consent(
        self,
        *,
        grant_id: str,
        owner_id: str,
        reason: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord:
        repo = self._require_repository()
        resolved_principal = self._resolve_principal(owner_id, principal)
        existing = repo.get_grant(
            grant_id=grant_id, owner_id=owner_id, principal=resolved_principal
        )
        if existing is None:
            from pursue_api.core.exceptions import ResourceNotFoundError

            raise ResourceNotFoundError("Consent grant")

        now_iso = self._now_dt().isoformat()
        actor_id = resolved_principal.actor_id if resolved_principal else owner_id
        cleaned_reason = reason.strip()[:300] if reason and reason.strip() else None
        revoke_event = self._event_for_grant(
            existing,
            event_type="revoked",
            decision="lifecycle_change",
            reason_code="consent_revoked",
            actor_id=actor_id,
            created_at=now_iso,
        )
        return repo.revoke_consent(
            grant_id=grant_id,
            owner_id=owner_id,
            revoked_at=now_iso,
            revoked_by_actor_id=actor_id,
            revocation_reason=cleaned_reason,
            revoke_event=revoke_event,
            principal=resolved_principal,
        )

    def _sweep_expired(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> None:
        if self._repository is None:
            return
        now_iso = self._now_dt().isoformat()
        actor_id = principal.actor_id if principal else owner_id

        def _exp_event(rec: AIConsentGrantRecord) -> AIConsentEventRecord:
            return self._event_for_grant(
                rec,
                event_type="expired",
                decision="lifecycle_change",
                reason_code="consent_expired",
                actor_id=actor_id,
                created_at=now_iso,
            )

        self._repository.expire_due_grants(
            owner_id=owner_id,
            now_iso=now_iso,
            event_factory=_exp_event,
            principal=principal,
        )

    def list_grants(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose | None = None,
        status: ConsentGrantStatus | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        repo = self._require_repository()
        resolved = self._resolve_principal(owner_id, principal)
        self._sweep_expired(owner_id=owner_id, principal=resolved)
        return repo.list_grants(
            owner_id=owner_id,
            consent_purpose=consent_purpose,
            status=status,
            principal=resolved,
        )

    def list_events(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentEventRecord]:
        repo = self._require_repository()
        resolved = self._resolve_principal(owner_id, principal)
        self._sweep_expired(owner_id=owner_id, principal=resolved)
        return repo.list_events(
            owner_id=owner_id,
            limit=limit,
            principal=resolved,
        )

    def evaluate_operation_consent(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        provider: AIProviderName,
        model_tier: ModelTier,
        model_id: str,
        required_categories: list[ConsentDataCategory],
        requires_document_content: bool,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ConsentCheckResult:
        """Evaluate whether persisted durable consent permits the requested AI operation."""
        spec = CONSENT_PURPOSE_SPECS[consent_purpose]
        resolved_principal = self._resolve_principal(owner_id, principal)

        if self._repository is None:
            if self._enforce_durable_grant:
                return ConsentCheckResult(
                    satisfied=False,
                    mode_enforced=True,
                    consent_purpose=consent_purpose,
                    permitted_operation=spec.permitted_operation,
                    provider=provider,
                    reason_code="consent_storage_unavailable",
                    reason_message=(
                        "Durable consent repository is unavailable; refusing external AI transmission."
                    ),
                    missing_categories=tuple(required_categories),
                    requires_document_content=requires_document_content,
                )
            return ConsentCheckResult(
                satisfied=True,
                mode_enforced=False,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                requires_document_content=requires_document_content,
            )

        self._sweep_expired(owner_id=owner_id, principal=resolved_principal)
        grant = self._repository.get_latest_grant_for_purpose(
            owner_id=owner_id,
            provider=provider,
            consent_purpose=consent_purpose,
            principal=resolved_principal,
        )

        # In hosted mode, standing consent is ALWAYS mandatory.
        # In local SQLite mode, if no durable grant has ever been created for this purpose,
        # explicit per-operation preview confirmation governs; once any grant lifecycle record
        # exists (active, revoked, or expired), it is strictly enforced!
        if grant is None:
            if self._enforce_durable_grant:
                return ConsentCheckResult(
                    satisfied=False,
                    mode_enforced=True,
                    consent_purpose=consent_purpose,
                    permitted_operation=spec.permitted_operation,
                    provider=provider,
                    reason_code="consent_grant_missing",
                    reason_message=(
                        f"No active external AI consent grant exists for '{spec.title}'. "
                        "Open Settings -> External AI Consent to review disclosures and grant permission."
                    ),
                    missing_categories=tuple(required_categories),
                    requires_document_content=requires_document_content,
                )
            return ConsentCheckResult(
                satisfied=True,
                mode_enforced=False,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                requires_document_content=requires_document_content,
            )

        if grant.status == "revoked":
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="consent_grant_revoked",
                reason_message=(
                    f"External AI consent for '{spec.title}' was revoked. "
                    "Grant a new consent in Settings -> External AI Consent to proceed."
                ),
                active_grant=grant,
                requires_document_content=requires_document_content,
            )

        if grant.status == "expired":
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="consent_grant_expired",
                reason_message=(
                    f"External AI consent for '{spec.title}' has expired. "
                    "Renew consent in Settings -> External AI Consent to proceed."
                ),
                active_grant=grant,
                requires_document_content=requires_document_content,
            )

        if grant.status != "active":
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="consent_grant_inactive",
                reason_message=f"Consent grant is not active (status: {grant.status}).",
                active_grant=grant,
                requires_document_content=requires_document_content,
            )

        if model_tier not in grant.model_tiers:
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="model_tier_out_of_scope",
                reason_message=(
                    f"Consent grant for '{spec.title}' allows model tiers {grant.model_tiers}, "
                    f"not requested tier '{model_tier}'."
                ),
                active_grant=grant,
                requires_document_content=requires_document_content,
            )

        if grant.allowed_model_ids and model_id not in grant.allowed_model_ids:
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="model_id_out_of_scope",
                reason_message=(
                    f"Model '{model_id}' is not included in the authorized consent grant scope."
                ),
                active_grant=grant,
                requires_document_content=requires_document_content,
            )

        if requires_document_content and not grant.include_document_content:
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="document_content_out_of_scope",
                reason_message=(
                    "Active consent grant prohibits including resume or document content. "
                    "Uncheck document inclusion or update your consent scope in Settings."
                ),
                active_grant=grant,
                missing_categories=("sanitized_resume_text",),
                requires_document_content=True,
            )

        missing = tuple(c for c in required_categories if c not in grant.data_categories)
        if missing:
            return ConsentCheckResult(
                satisfied=False,
                mode_enforced=True,
                consent_purpose=consent_purpose,
                permitted_operation=spec.permitted_operation,
                provider=provider,
                reason_code="data_category_out_of_scope",
                reason_message=(
                    f"Active consent grant omits required data categories: {', '.join(missing)}."
                ),
                active_grant=grant,
                missing_categories=missing,
                requires_document_content=requires_document_content,
            )

        return ConsentCheckResult(
            satisfied=True,
            mode_enforced=True,
            consent_purpose=consent_purpose,
            permitted_operation=spec.permitted_operation,
            provider=provider,
            active_grant=grant,
            requires_document_content=requires_document_content,
        )

    def issue_preview_token(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        permitted_operation: PermittedAIOperation,
        provider: AIProviderName,
        model_tier: ModelTier,
        model_id: str,
        payload_sha256: str,
        data_categories: list[ConsentDataCategory],
        include_document_content: bool,
        source_reference: str | None,
        ttl_minutes: int = 15,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[str, str]:
        """Persist a single-use preview confirmation token (hashed) and return (raw_token, expires_at)."""
        resolved = self._resolve_principal(owner_id, principal)
        now = self._now_dt()
        now_iso = now.isoformat()
        expires_at = (now + timedelta(minutes=ttl_minutes)).isoformat()
        raw_token = str(uuid.uuid4())
        repo = self._require_repository()
        repo.create_preview_token(
            raw_token=raw_token,
            record=AIPreviewTokenRecord(
                owner_id=owner_id,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                payload_sha256=payload_sha256,
                data_categories=list(data_categories),
                include_document_content=include_document_content,
                source_reference=source_reference,
                created_at=now_iso,
                expires_at=expires_at,
                consumed_at=None,
            ),
            principal=resolved,
        )
        return raw_token, expires_at

    def _record_enforcement_event(
        self,
        *,
        owner_id: str,
        grant_id: str | None,
        consent_purpose: ConsentPurpose,
        permitted_operation: PermittedAIOperation,
        event_type: str,
        provider: AIProviderName,
        model_tier: ModelTier,
        model_id: str,
        data_categories: list[ConsentDataCategory],
        include_document_content: bool,
        decision: str,
        reason_code: str,
        policy_version: str | None,
        principal: TrustedTenantPrincipal | None,
    ) -> None:
        if self._repository is None:
            return
        try:
            self._repository.record_event(
                AIConsentEventRecord(
                    event_id=str(uuid.uuid4()),
                    owner_id=owner_id,
                    grant_id=grant_id,
                    consent_purpose=consent_purpose,
                    permitted_operation=permitted_operation,
                    event_type=event_type,  # type: ignore[arg-type]
                    provider=provider,
                    model_tier=model_tier,
                    model_id=model_id,
                    data_categories=[str(c) for c in data_categories],
                    include_document_content=include_document_content,
                    decision=decision,  # type: ignore[arg-type]
                    reason_code=reason_code,
                    actor_id=principal.actor_id if principal else owner_id,
                    request_id=request_id_ctx.get(),
                    policy_version=policy_version,
                    created_at=self._now_dt().isoformat(),
                ),
                principal=principal,
            )
        except Exception as exc:
            logger.error(
                "Failed to record external AI consent enforcement event.",
                extra={"error_type": type(exc).__name__},
            )
            if self._enforce_durable_grant:
                raise ConsentRequiredError(
                    "Unable to record mandatory consent audit trail; refusing external AI transmission."
                ) from exc

    def enforce_and_consume_operation(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        permitted_operation: PermittedAIOperation,
        provider: AIProviderName,
        model_tier: ModelTier,
        model_id: str,
        required_categories: list[ConsentDataCategory],
        requires_document_content: bool,
        consent_granted: bool,
        consent_token: str | None,
        expected_payload_sha256: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIPreviewTokenRecord:
        """Central gate verified immediately before every external AI provider call."""
        resolved = self._resolve_principal(owner_id, principal)
        repo = self._require_repository()

        try:
            check = self.evaluate_operation_consent(
                owner_id=owner_id,
                consent_purpose=consent_purpose,
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                required_categories=required_categories,
                requires_document_content=requires_document_content,
                principal=resolved,
            )
        except ConsentRequiredError:
            raise
        except PersistenceError as exc:
            logger.error(
                "Consent evaluation failed due to persistence error; failing closed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ConsentRequiredError(
                "Durable consent storage is temporarily unavailable; refusing external AI transmission."
            ) from exc

        grant = check.active_grant
        if not check.satisfied:
            self._record_enforcement_event(
                owner_id=owner_id,
                grant_id=grant.grant_id if grant else None,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                event_type="transmission_blocked",
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                data_categories=required_categories,
                include_document_content=requires_document_content,
                decision="denied",
                reason_code=check.reason_code or "consent_required",
                policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
                principal=resolved,
            )
            raise ConsentRequiredError(
                check.reason_message
                or "Valid durable external AI consent is required before transmission."
            )

        if not consent_granted or not consent_token:
            self._record_enforcement_event(
                owner_id=owner_id,
                grant_id=grant.grant_id if grant else None,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                event_type="transmission_blocked",
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                data_categories=required_categories,
                include_document_content=requires_document_content,
                decision="denied",
                reason_code="preview_confirmation_missing",
                policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
                principal=resolved,
            )
            raise ConsentRequiredError(
                "Explicit user confirmation and a valid single-use preview consent_token are required before sending data externally."
            )

        now_iso = self._now_dt().isoformat()
        token_record = repo.consume_preview_token_atomic(
            raw_token=consent_token,
            owner_id=owner_id,
            consent_purpose=consent_purpose,
            now_iso=now_iso,
            principal=resolved,
        )
        if token_record is None:
            self._record_enforcement_event(
                owner_id=owner_id,
                grant_id=grant.grant_id if grant else None,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                event_type="transmission_blocked",
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                data_categories=required_categories,
                include_document_content=requires_document_content,
                decision="denied",
                reason_code="preview_token_invalid_or_expired",
                policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
                principal=resolved,
            )
            raise ConsentRequiredError(
                "Consent token is missing, expired, out of scope, or already used. Please preview the outbound payload again."
            )

        if token_record.payload_sha256 != expected_payload_sha256:
            self._record_enforcement_event(
                owner_id=owner_id,
                grant_id=grant.grant_id if grant else None,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                event_type="transmission_blocked",
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                data_categories=required_categories,
                include_document_content=requires_document_content,
                decision="denied",
                reason_code="preview_payload_tampered",
                policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
                principal=resolved,
            )
            raise ConsentRequiredError(
                "Outbound payload changed after preview. Refresh the preview and re-confirm consent before transmitting."
            )

        if token_record.permitted_operation != permitted_operation:
            self._record_enforcement_event(
                owner_id=owner_id,
                grant_id=grant.grant_id if grant else None,
                consent_purpose=consent_purpose,
                permitted_operation=permitted_operation,
                event_type="transmission_blocked",
                provider=provider,
                model_tier=model_tier,
                model_id=model_id,
                data_categories=required_categories,
                include_document_content=requires_document_content,
                decision="denied",
                reason_code="preview_operation_mismatch",
                policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
                principal=resolved,
            )
            raise ConsentRequiredError(
                "Preview token was issued for a different operation scope."
            )

        self._record_enforcement_event(
            owner_id=owner_id,
            grant_id=grant.grant_id if grant else None,
            consent_purpose=consent_purpose,
            permitted_operation=permitted_operation,
            event_type="transmission_authorized",
            provider=provider,
            model_tier=model_tier,
            model_id=model_id,
            data_categories=list(token_record.data_categories),
            include_document_content=token_record.include_document_content,
            decision="allowed",
            reason_code="authorized",
            policy_version=grant.policy_version if grant else CURRENT_CONSENT_POLICY_VERSION,
            principal=resolved,
        )
        return token_record
