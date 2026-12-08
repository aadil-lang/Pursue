"""Durable consent grant, audit event, and preview token repositories (SQLCipher + Protocol)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.integrations.ai.base import ModelTier
from pursue_api.persistence.database import DatabaseBoundary

ConsentPurpose = Literal[
    "resume_profile_extraction",
    "application_tailoring",
    "interview_preparation",
]

PermittedAIOperation = Literal[
    "extract_resume_suggestions",
    "generate_application_drafts",
    "generate_interview_practice",
]

AIProviderName = Literal["gemini"]

ConsentDataCategory = Literal[
    "sanitized_resume_text",
    "target_role_titles",
    "verified_profile_highlights",
    "experience_and_project_summaries",
    "job_posting_context",
    "employer_public_summary",
]

ConsentGrantStatus = Literal["active", "revoked", "expired", "superseded"]

ConsentAuditEventType = Literal[
    "granted",
    "revoked",
    "superseded",
    "expired",
    "transmission_authorized",
    "transmission_blocked",
]

ConsentAuditDecision = Literal["allowed", "denied", "lifecycle_change"]


def hash_preview_token(raw_token: str) -> bytes:
    """Return 32-byte SHA-256 digest of a single-use preview confirmation token."""
    return hashlib.sha256(raw_token.encode("utf-8")).digest()


@dataclass(frozen=True, slots=True)
class AIConsentGrantRecord:
    """Persistent, tenant-scoped external AI data sharing consent grant."""

    grant_id: str
    owner_id: str
    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    provider: AIProviderName
    model_tiers: list[ModelTier]
    allowed_model_ids: list[str]
    data_categories: list[ConsentDataCategory]
    include_document_content: bool
    status: ConsentGrantStatus
    policy_version: str
    disclosure_text: str
    disclosure_sha256: str
    grant_note: str | None
    revocation_reason: str | None
    superseded_by_grant_id: str | None
    granted_by_actor_id: str | None
    revoked_by_actor_id: str | None
    created_at: str
    effective_at: str
    expires_at: str | None
    revoked_at: str | None
    superseded_at: str | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class AIConsentEventRecord:
    """Append-only audit trail entry recording consent lifecycle or enforcement outcomes."""

    event_id: str
    owner_id: str
    grant_id: str | None
    consent_purpose: ConsentPurpose
    permitted_operation: str
    event_type: ConsentAuditEventType
    provider: str
    model_tier: str | None
    model_id: str | None
    data_categories: list[str]
    include_document_content: bool
    decision: ConsentAuditDecision
    reason_code: str | None
    actor_id: str | None
    request_id: str | None
    policy_version: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class AIPreviewTokenRecord:
    """Persisted single-use operation-level preview confirmation bound to SHA-256."""

    owner_id: str
    consent_purpose: ConsentPurpose
    permitted_operation: PermittedAIOperation
    provider: str
    model_tier: ModelTier
    model_id: str
    payload_sha256: str
    data_categories: list[ConsentDataCategory]
    include_document_content: bool
    source_reference: str | None
    created_at: str
    expires_at: str
    consumed_at: str | None


class ConsentRepository(Protocol):
    """Persistence contract for durable AI consent grants, immutable events, and preview tokens."""

    def grant_consent_atomic(
        self,
        new_grant: AIConsentGrantRecord,
        *,
        grant_event: AIConsentEventRecord,
        superseded_event_factory: Any | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[AIConsentGrantRecord, AIConsentGrantRecord | None]:
        ...

    def revoke_consent(
        self,
        *,
        grant_id: str,
        owner_id: str,
        revoked_at: str,
        revoked_by_actor_id: str | None,
        revocation_reason: str | None,
        revoke_event: AIConsentEventRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord:
        ...

    def expire_due_grants(
        self,
        *,
        owner_id: str,
        now_iso: str,
        event_factory: Any,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        ...

    def get_grant(
        self,
        *,
        grant_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord | None:
        ...

    def get_latest_grant_for_purpose(
        self,
        *,
        owner_id: str,
        provider: AIProviderName,
        consent_purpose: ConsentPurpose,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord | None:
        ...

    def list_grants(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose | None = None,
        status: ConsentGrantStatus | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        ...

    def record_event(
        self,
        event: AIConsentEventRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentEventRecord:
        ...

    def list_events(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentEventRecord]:
        ...

    def create_preview_token(
        self,
        *,
        raw_token: str,
        record: AIPreviewTokenRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        ...

    def consume_preview_token_atomic(
        self,
        *,
        raw_token: str,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        now_iso: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIPreviewTokenRecord | None:
        ...


class SQLCipherConsentRepository:
    """SQLCipher-backed consent repository for local desktop mode."""

    def __init__(self, boundary: DatabaseBoundary) -> None:
        self._boundary = boundary

    def grant_consent_atomic(
        self,
        new_grant: AIConsentGrantRecord,
        *,
        grant_event: AIConsentEventRecord,
        superseded_event_factory: Any | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[AIConsentGrantRecord, AIConsentGrantRecord | None]:
        del principal
        superseded_record: AIConsentGrantRecord | None = None
        with self._boundary.transaction() as conn:
            active_row = conn.execute(
                """
                SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                       model_tiers_json, allowed_model_ids_json, data_categories_json,
                       include_document_content, status, policy_version, disclosure_text,
                       disclosure_sha256, grant_note, revocation_reason,
                       superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                       created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                FROM ai_consent_grants
                WHERE owner_id = ? AND provider = ? AND consent_purpose = ? AND status = 'active';
                """,
                (new_grant.owner_id, new_grant.provider, new_grant.consent_purpose),
            ).fetchone()

            if active_row is not None:
                prior = self._row_to_grant(active_row)
                conn.execute(
                    """
                    UPDATE ai_consent_grants
                    SET status = 'superseded',
                        superseded_by_grant_id = ?,
                        superseded_at = ?,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        new_grant.grant_id,
                        new_grant.effective_at,
                        new_grant.effective_at,
                        prior.grant_id,
                        new_grant.owner_id,
                    ),
                )
                superseded_record = self._row_to_grant(
                    conn.execute(
                        """
                        SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                               model_tiers_json, allowed_model_ids_json, data_categories_json,
                               include_document_content, status, policy_version, disclosure_text,
                               disclosure_sha256, grant_note, revocation_reason,
                               superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                               created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                        FROM ai_consent_grants WHERE id = ? AND owner_id = ?;
                        """,
                        (prior.grant_id, new_grant.owner_id),
                    ).fetchone()
                )
                if superseded_event_factory is not None:
                    self._insert_event_in_conn(conn, superseded_event_factory(prior))

            conn.execute(
                """
                INSERT INTO ai_consent_grants (
                    id, owner_id, consent_purpose, permitted_operation, provider,
                    model_tiers_json, allowed_model_ids_json, data_categories_json,
                    include_document_content, status, policy_version, disclosure_text,
                    disclosure_sha256, grant_note, revocation_reason,
                    superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                    created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?, ?, ?
                );
                """,
                (
                    new_grant.grant_id,
                    new_grant.owner_id,
                    new_grant.consent_purpose,
                    new_grant.permitted_operation,
                    new_grant.provider,
                    json.dumps(new_grant.model_tiers),
                    json.dumps(new_grant.allowed_model_ids),
                    json.dumps(new_grant.data_categories),
                    1 if new_grant.include_document_content else 0,
                    new_grant.status,
                    new_grant.policy_version,
                    new_grant.disclosure_text,
                    new_grant.disclosure_sha256,
                    new_grant.grant_note,
                    new_grant.revocation_reason,
                    new_grant.superseded_by_grant_id,
                    new_grant.granted_by_actor_id,
                    new_grant.revoked_by_actor_id,
                    new_grant.created_at,
                    new_grant.effective_at,
                    new_grant.expires_at,
                    new_grant.revoked_at,
                    new_grant.superseded_at,
                    new_grant.updated_at,
                ),
            )
            self._insert_event_in_conn(conn, grant_event)

        return new_grant, superseded_record

    def revoke_consent(
        self,
        *,
        grant_id: str,
        owner_id: str,
        revoked_at: str,
        revoked_by_actor_id: str | None,
        revocation_reason: str | None,
        revoke_event: AIConsentEventRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord:
        del principal
        with self._boundary.transaction() as conn:
            row = conn.execute(
                "SELECT status FROM ai_consent_grants WHERE id = ? AND owner_id = ?;",
                (grant_id, owner_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Consent grant")
            if str(row[0]) != "active":
                raise DomainValidationError(
                    f"Only active consent grants can be revoked (current status: {row[0]}).",
                    code="consent_not_active",
                )
            conn.execute(
                """
                UPDATE ai_consent_grants
                SET status = 'revoked',
                    revoked_at = ?,
                    revoked_by_actor_id = ?,
                    revocation_reason = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (
                    revoked_at,
                    revoked_by_actor_id,
                    revocation_reason,
                    revoked_at,
                    grant_id,
                    owner_id,
                ),
            )
            self._insert_event_in_conn(conn, revoke_event)
            updated_row = conn.execute(
                """
                SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                       model_tiers_json, allowed_model_ids_json, data_categories_json,
                       include_document_content, status, policy_version, disclosure_text,
                       disclosure_sha256, grant_note, revocation_reason,
                       superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                       created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                FROM ai_consent_grants WHERE id = ? AND owner_id = ?;
                """,
                (grant_id, owner_id),
            ).fetchone()
            return self._row_to_grant(updated_row)

    def expire_due_grants(
        self,
        *,
        owner_id: str,
        now_iso: str,
        event_factory: Any,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        del principal
        expired_list: list[AIConsentGrantRecord] = []
        rows = self._boundary.get_connection().execute(
            """
            SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                   model_tiers_json, allowed_model_ids_json, data_categories_json,
                   include_document_content, status, policy_version, disclosure_text,
                   disclosure_sha256, grant_note, revocation_reason,
                   superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                   created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
            FROM ai_consent_grants
            WHERE owner_id = ? AND status = 'active' AND expires_at IS NOT NULL;
            """,
            (owner_id,),
        ).fetchall()
        from datetime import datetime, timezone

        now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        due = []
        for r in rows:
            g = self._row_to_grant(r)
            if g.expires_at is not None:
                exp_dt = datetime.fromisoformat(g.expires_at.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if exp_dt <= now_dt:
                    due.append(g)
        if not due:
            return []
        with self._boundary.transaction() as conn:
            for prior in due:
                cur = conn.execute(
                    """
                    UPDATE ai_consent_grants
                    SET status = 'expired',
                        updated_at = ?
                    WHERE id = ? AND owner_id = ? AND status = 'active';
                    """,
                    (now_iso, prior.grant_id, owner_id),
                )
                if cur.rowcount > 0:
                    updated_row = conn.execute(
                        """
                        SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                               model_tiers_json, allowed_model_ids_json, data_categories_json,
                               include_document_content, status, policy_version, disclosure_text,
                               disclosure_sha256, grant_note, revocation_reason,
                               superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                               created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                        FROM ai_consent_grants WHERE id = ? AND owner_id = ?;
                        """,
                        (prior.grant_id, owner_id),
                    ).fetchone()
                    updated = self._row_to_grant(updated_row)
                    expired_list.append(updated)
                    self._insert_event_in_conn(conn, event_factory(updated))
        return expired_list

    def get_grant(
        self,
        *,
        grant_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord | None:
        del principal
        row = self._boundary.get_connection().execute(
            """
            SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                   model_tiers_json, allowed_model_ids_json, data_categories_json,
                   include_document_content, status, policy_version, disclosure_text,
                   disclosure_sha256, grant_note, revocation_reason,
                   superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                   created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
            FROM ai_consent_grants
            WHERE id = ? AND owner_id = ?;
            """,
            (grant_id, owner_id),
        ).fetchone()
        return self._row_to_grant(row) if row is not None else None

    def get_latest_grant_for_purpose(
        self,
        *,
        owner_id: str,
        provider: AIProviderName,
        consent_purpose: ConsentPurpose,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord | None:
        del principal
        row = self._boundary.get_connection().execute(
            """
            SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                   model_tiers_json, allowed_model_ids_json, data_categories_json,
                   include_document_content, status, policy_version, disclosure_text,
                   disclosure_sha256, grant_note, revocation_reason,
                   superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                   created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
            FROM ai_consent_grants
            WHERE owner_id = ? AND provider = ? AND consent_purpose = ?
            ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, created_at DESC, rowid DESC
            LIMIT 1;
            """,
            (owner_id, provider, consent_purpose),
        ).fetchone()
        return self._row_to_grant(row) if row is not None else None

    def list_grants(
        self,
        *,
        owner_id: str,
        consent_purpose: ConsentPurpose | None = None,
        status: ConsentGrantStatus | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        del principal
        clauses = ["owner_id = ?"]
        params: list[Any] = [owner_id]
        if consent_purpose is not None:
            clauses.append("consent_purpose = ?")
            params.append(consent_purpose)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        rows = self._boundary.get_connection().execute(
            f"""
            SELECT id, owner_id, consent_purpose, permitted_operation, provider,
                   model_tiers_json, allowed_model_ids_json, data_categories_json,
                   include_document_content, status, policy_version, disclosure_text,
                   disclosure_sha256, grant_note, revocation_reason,
                   superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                   created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
            FROM ai_consent_grants
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC, rowid DESC;
            """,
            tuple(params),
        ).fetchall()
        return [self._row_to_grant(row) for row in rows]

    def record_event(
        self,
        event: AIConsentEventRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentEventRecord:
        del principal
        with self._boundary.transaction() as conn:
            self._insert_event_in_conn(conn, event)
        return event

    def list_events(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentEventRecord]:
        del principal
        bounded_limit = max(1, min(limit, 200))
        rows = self._boundary.get_connection().execute(
            """
            SELECT id, owner_id, grant_id, consent_purpose, permitted_operation,
                   event_type, provider, model_tier, model_id,
                   data_categories_json, include_document_content,
                   decision, reason_code, actor_id, request_id, policy_version, created_at
            FROM ai_consent_events
            WHERE owner_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT ?;
            """,
            (owner_id, bounded_limit),
        ).fetchall()
        return [
            AIConsentEventRecord(
                event_id=str(r[0]),
                owner_id=str(r[1]),
                grant_id=str(r[2]) if r[2] is not None else None,
                consent_purpose=str(r[3]),  # type: ignore[arg-type]
                permitted_operation=str(r[4]),
                event_type=str(r[5]),  # type: ignore[arg-type]
                provider=str(r[6]),
                model_tier=str(r[7]) if r[7] is not None else None,
                model_id=str(r[8]) if r[8] is not None else None,
                data_categories=list(json.loads(str(r[9]))),
                include_document_content=bool(r[10]),
                decision=str(r[11]),  # type: ignore[arg-type]
                reason_code=str(r[12]) if r[12] is not None else None,
                actor_id=str(r[13]) if r[13] is not None else None,
                request_id=str(r[14]) if r[14] is not None else None,
                policy_version=str(r[15]) if r[15] is not None else None,
                created_at=str(r[16]),
            )
            for r in rows
        ]

    def create_preview_token(
        self,
        *,
        raw_token: str,
        record: AIPreviewTokenRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        del principal
        token_hex = hash_preview_token(raw_token).hex()
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO ai_preview_tokens (
                    token_sha256, owner_id, consent_purpose, permitted_operation,
                    provider, model_tier, model_id, payload_sha256,
                    data_categories_json, include_document_content, source_reference,
                    created_at, expires_at, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL);
                """,
                (
                    token_hex,
                    record.owner_id,
                    record.consent_purpose,
                    record.permitted_operation,
                    record.provider,
                    record.model_tier,
                    record.model_id,
                    record.payload_sha256,
                    json.dumps(record.data_categories),
                    1 if record.include_document_content else 0,
                    record.source_reference,
                    record.created_at,
                    record.expires_at,
                ),
            )

    def consume_preview_token_atomic(
        self,
        *,
        raw_token: str,
        owner_id: str,
        consent_purpose: ConsentPurpose,
        now_iso: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIPreviewTokenRecord | None:
        del principal
        token_hex = hash_preview_token(raw_token).hex()
        from datetime import datetime, timezone

        now_dt = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)

        with self._boundary.transaction() as conn:
            row = conn.execute(
                """
                SELECT owner_id, consent_purpose, permitted_operation, provider,
                       model_tier, model_id, payload_sha256, data_categories_json,
                       include_document_content, source_reference, created_at, expires_at, consumed_at
                FROM ai_preview_tokens
                WHERE token_sha256 = ? AND owner_id = ?;
                """,
                (token_hex, owner_id),
            ).fetchone()
            if row is None or str(row[1]) != consent_purpose or row[12] is not None:
                return None
            exp_dt = datetime.fromisoformat(str(row[11]).replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if exp_dt <= now_dt:
                return None

            cur = conn.execute(
                """
                UPDATE ai_preview_tokens
                SET consumed_at = ?
                WHERE token_sha256 = ? AND owner_id = ? AND consumed_at IS NULL;
                """,
                (now_iso, token_hex, owner_id),
            )
            if cur.rowcount == 0:
                return None
            return AIPreviewTokenRecord(
                owner_id=str(row[0]),
                consent_purpose=str(row[1]),  # type: ignore[arg-type]
                permitted_operation=str(row[2]),  # type: ignore[arg-type]
                provider=str(row[3]),
                model_tier=str(row[4]),  # type: ignore[arg-type]
                model_id=str(row[5]),
                payload_sha256=str(row[6]),
                data_categories=list(json.loads(str(row[7]))),
                include_document_content=bool(row[8]),
                source_reference=str(row[9]) if row[9] is not None else None,
                created_at=str(row[10]),
                expires_at=str(row[11]),
                consumed_at=now_iso,
            )

    @staticmethod
    def _insert_event_in_conn(conn: Any, event: AIConsentEventRecord) -> None:
        conn.execute(
            """
            INSERT INTO ai_consent_events (
                id, owner_id, grant_id, consent_purpose, permitted_operation,
                event_type, provider, model_tier, model_id,
                data_categories_json, include_document_content,
                decision, reason_code, actor_id, request_id, policy_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                event.event_id,
                event.owner_id,
                event.grant_id,
                event.consent_purpose,
                event.permitted_operation,
                event.event_type,
                event.provider,
                event.model_tier,
                event.model_id,
                json.dumps(event.data_categories),
                1 if event.include_document_content else 0,
                event.decision,
                event.reason_code,
                event.actor_id,
                event.request_id,
                event.policy_version,
                event.created_at,
            ),
        )

    @staticmethod
    def _row_to_grant(r: Any) -> AIConsentGrantRecord:
        return AIConsentGrantRecord(
            grant_id=str(r[0]),
            owner_id=str(r[1]),
            consent_purpose=str(r[2]),  # type: ignore[arg-type]
            permitted_operation=str(r[3]),  # type: ignore[arg-type]
            provider=str(r[4]),  # type: ignore[arg-type]
            model_tiers=list(json.loads(str(r[5]))),
            allowed_model_ids=list(json.loads(str(r[6]))),
            data_categories=list(json.loads(str(r[7]))),
            include_document_content=bool(r[8]),
            status=str(r[9]),  # type: ignore[arg-type]
            policy_version=str(r[10]),
            disclosure_text=str(r[11]),
            disclosure_sha256=str(r[12]),
            grant_note=str(r[13]) if r[13] is not None else None,
            revocation_reason=str(r[14]) if r[14] is not None else None,
            superseded_by_grant_id=str(r[15]) if r[15] is not None else None,
            granted_by_actor_id=str(r[16]) if r[16] is not None else None,
            revoked_by_actor_id=str(r[17]) if r[17] is not None else None,
            created_at=str(r[18]),
            effective_at=str(r[19]),
            expires_at=str(r[20]) if r[20] is not None else None,
            revoked_at=str(r[21]) if r[21] is not None else None,
            superseded_at=str(r[22]) if r[22] is not None else None,
            updated_at=str(r[23]),
        )
