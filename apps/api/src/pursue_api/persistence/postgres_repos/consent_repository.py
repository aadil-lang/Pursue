"""Hosted PostgreSQL repository for durable AI consent grants, immutable audit events, and preview tokens."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal, require_trusted_principal
from pursue_api.persistence.consent_repository import (
    AIConsentEventRecord,
    AIConsentGrantRecord,
    AIProviderName,
    AIPreviewTokenRecord,
    ConsentGrantStatus,
    ConsentPurpose,
    hash_preview_token,
)
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_repos.base import (
    dt_to_iso,
    iso_to_dt,
    optional_dt_to_iso,
    optional_iso_to_dt,
    parse_optional_uuid,
    parse_uuid,
)


class PostgresConsentRepository:
    """Tenant-isolated PostgreSQL repository with FORCE RLS and immutable event log."""

    def __init__(self, storage: PostgresStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _resolve_principal(
        *,
        principal: TrustedTenantPrincipal | None = None,
        expected_owner_id: str | None = None,
    ) -> TrustedTenantPrincipal:
        return require_trusted_principal(
            principal=principal,
            expected_owner_id=expected_owner_id,
        )

    def grant_consent_atomic(
        self,
        new_grant: AIConsentGrantRecord,
        *,
        grant_event: AIConsentEventRecord,
        superseded_event_factory: Any | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[AIConsentGrantRecord, AIConsentGrantRecord | None]:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=new_grant.owner_id
        )
        grant_uuid = parse_uuid(new_grant.grant_id, resource="Consent grant")
        superseded_record: AIConsentGrantRecord | None = None

        with self._storage.tenant_transaction(resolved) as conn:
            prior_row = conn.execute(
                """
                SELECT * FROM ai_consent_grants
                WHERE tenant_id = %s AND provider = %s AND consent_purpose = %s AND status = 'active'
                FOR UPDATE;
                """,
                (resolved.tenant_id, new_grant.provider, new_grant.consent_purpose),
            ).fetchone()

            if prior_row is not None:
                prior = self._row_to_grant(prior_row)
                prior_uuid = parse_uuid(prior.grant_id, resource="Consent grant")
                updated_prior_row = conn.execute(
                    """
                    UPDATE ai_consent_grants
                    SET status = 'superseded',
                        superseded_by_grant_id = %s,
                        superseded_at = %s,
                        updated_at = %s
                    WHERE id = %s
                    RETURNING *;
                    """,
                    (
                        grant_uuid,
                        iso_to_dt(new_grant.effective_at),
                        iso_to_dt(new_grant.effective_at),
                        prior_uuid,
                    ),
                ).fetchone()
                superseded_record = (
                    self._row_to_grant(updated_prior_row)
                    if updated_prior_row is not None
                    else None
                )
                if superseded_event_factory is not None:
                    self._insert_event_in_conn(
                        resolved, conn, superseded_event_factory(prior)
                    )

            conn.execute(
                """
                INSERT INTO ai_consent_grants (
                    id, tenant_id, consent_purpose, permitted_operation, provider,
                    model_tiers_json, allowed_model_ids_json, data_categories_json,
                    include_document_content, status, policy_version, disclosure_text,
                    disclosure_sha256, grant_note, revocation_reason,
                    superseded_by_grant_id, granted_by_actor_id, revoked_by_actor_id,
                    created_at, effective_at, expires_at, revoked_at, superseded_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, %s::jsonb,
                    %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s, %s, %s, %s
                );
                """,
                (
                    grant_uuid,
                    resolved.tenant_id,
                    new_grant.consent_purpose,
                    new_grant.permitted_operation,
                    new_grant.provider,
                    json.dumps(new_grant.model_tiers),
                    json.dumps(new_grant.allowed_model_ids),
                    json.dumps(new_grant.data_categories),
                    bool(new_grant.include_document_content),
                    new_grant.status,
                    new_grant.policy_version,
                    new_grant.disclosure_text,
                    new_grant.disclosure_sha256,
                    new_grant.grant_note,
                    new_grant.revocation_reason,
                    parse_optional_uuid(
                        new_grant.superseded_by_grant_id, resource="Consent grant"
                    ),
                    new_grant.granted_by_actor_id,
                    new_grant.revoked_by_actor_id,
                    iso_to_dt(new_grant.created_at),
                    iso_to_dt(new_grant.effective_at),
                    optional_iso_to_dt(new_grant.expires_at),
                    optional_iso_to_dt(new_grant.revoked_at),
                    optional_iso_to_dt(new_grant.superseded_at),
                    iso_to_dt(new_grant.updated_at),
                ),
            )
            self._insert_event_in_conn(resolved, conn, grant_event)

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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        grant_uuid = parse_uuid(grant_id, resource="Consent grant")
        revoked_dt = iso_to_dt(revoked_at)

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT status FROM ai_consent_grants WHERE id = %s FOR UPDATE;",
                (grant_uuid,),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Consent grant")
            if str(row["status"]) != "active":
                raise DomainValidationError(
                    f"Only active consent grants can be revoked (current status: {row['status']}).",
                    code="consent_not_active",
                )
            updated_row = conn.execute(
                """
                UPDATE ai_consent_grants
                SET status = 'revoked',
                    revoked_at = %s,
                    revoked_by_actor_id = %s,
                    revocation_reason = %s,
                    updated_at = %s
                WHERE id = %s
                RETURNING *;
                """,
                (
                    revoked_dt,
                    revoked_by_actor_id,
                    revocation_reason,
                    revoked_dt,
                    grant_uuid,
                ),
            ).fetchone()
            self._insert_event_in_conn(resolved, conn, revoke_event)
            return self._row_to_grant(updated_row)

    def expire_due_grants(
        self,
        *,
        owner_id: str,
        now_iso: str,
        event_factory: Any,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentGrantRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        now_dt = iso_to_dt(now_iso)
        expired_list: list[AIConsentGrantRecord] = []

        with self._storage.tenant_transaction(resolved) as conn:
            due_rows = conn.execute(
                """
                UPDATE ai_consent_grants
                SET status = 'expired',
                    updated_at = %s
                WHERE status = 'active'
                  AND expires_at IS NOT NULL
                  AND expires_at <= %s
                RETURNING *;
                """,
                (now_dt, now_dt),
            ).fetchall()
            for row in due_rows:
                rec = self._row_to_grant(row)
                expired_list.append(rec)
                self._insert_event_in_conn(resolved, conn, event_factory(rec))
        return expired_list

    def get_grant(
        self,
        *,
        grant_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AIConsentGrantRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            grant_uuid = parse_uuid(grant_id, resource="Consent grant")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM ai_consent_grants WHERE id = %s;",
                (grant_uuid,),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT * FROM ai_consent_grants
                WHERE provider = %s AND consent_purpose = %s
                ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, created_at DESC, id DESC
                LIMIT 1;
                """,
                (provider, consent_purpose),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        clauses: list[str] = ["1=1"]
        params: list[Any] = []
        if consent_purpose is not None:
            clauses.append("consent_purpose = %s")
            params.append(consent_purpose)
        if status is not None:
            clauses.append("status = %s")
            params.append(status)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM ai_consent_grants
                WHERE {' AND '.join(clauses)}
                ORDER BY created_at DESC, id DESC;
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
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=event.owner_id
        )
        with self._storage.tenant_transaction(resolved) as conn:
            self._insert_event_in_conn(resolved, conn, event)
        return event

    def list_events(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[AIConsentEventRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        bounded_limit = max(1, min(limit, 200))
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM ai_consent_events
                ORDER BY created_at DESC, id DESC
                LIMIT %s;
                """,
                (bounded_limit,),
            ).fetchall()
            return [
                AIConsentEventRecord(
                    event_id=str(row["id"]),
                    owner_id=str(row["tenant_id"]),
                    grant_id=(
                        str(row["grant_id"]) if row["grant_id"] is not None else None
                    ),
                    consent_purpose=row["consent_purpose"],
                    permitted_operation=str(row["permitted_operation"]),
                    event_type=row["event_type"],
                    provider=str(row["provider"]),
                    model_tier=(
                        str(row["model_tier"]) if row["model_tier"] is not None else None
                    ),
                    model_id=(
                        str(row["model_id"]) if row["model_id"] is not None else None
                    ),
                    data_categories=list(row["data_categories_json"]),
                    include_document_content=bool(row["include_document_content"]),
                    decision=row["decision"],
                    reason_code=(
                        str(row["reason_code"])
                        if row["reason_code"] is not None
                        else None
                    ),
                    actor_id=(
                        str(row["actor_id"]) if row["actor_id"] is not None else None
                    ),
                    request_id=(
                        str(row["request_id"]) if row["request_id"] is not None else None
                    ),
                    policy_version=(
                        str(row["policy_version"])
                        if row["policy_version"] is not None
                        else None
                    ),
                    created_at=dt_to_iso(row["created_at"]),
                )
                for row in rows
            ]

    def create_preview_token(
        self,
        *,
        raw_token: str,
        record: AIPreviewTokenRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=record.owner_id
        )
        token_digest = hash_preview_token(raw_token)
        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                INSERT INTO ai_preview_tokens (
                    token_sha256, tenant_id, consent_purpose, permitted_operation,
                    provider, model_tier, model_id, payload_sha256,
                    data_categories_json, include_document_content, source_reference,
                    created_at, expires_at, consumed_at
                ) VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s::jsonb, %s, %s,
                    %s, %s, NULL
                );
                """,
                (
                    token_digest,
                    resolved.tenant_id,
                    record.consent_purpose,
                    record.permitted_operation,
                    record.provider,
                    record.model_tier,
                    record.model_id,
                    record.payload_sha256,
                    json.dumps(record.data_categories),
                    bool(record.include_document_content),
                    record.source_reference,
                    iso_to_dt(record.created_at),
                    iso_to_dt(record.expires_at),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        token_digest = hash_preview_token(raw_token)
        now_dt = iso_to_dt(now_iso)
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE ai_preview_tokens
                SET consumed_at = %s
                WHERE token_sha256 = %s
                  AND consent_purpose = %s
                  AND consumed_at IS NULL
                  AND expires_at > %s
                RETURNING *;
                """,
                (now_dt, token_digest, consent_purpose, now_dt),
            ).fetchone()
            if row is None:
                return None
            return AIPreviewTokenRecord(
                owner_id=str(row["tenant_id"]),
                consent_purpose=row["consent_purpose"],
                permitted_operation=row["permitted_operation"],
                provider=str(row["provider"]),
                model_tier=row["model_tier"],
                model_id=str(row["model_id"]),
                payload_sha256=str(row["payload_sha256"]),
                data_categories=list(row["data_categories_json"]),
                include_document_content=bool(row["include_document_content"]),
                source_reference=(
                    str(row["source_reference"])
                    if row["source_reference"] is not None
                    else None
                ),
                created_at=dt_to_iso(row["created_at"]),
                expires_at=dt_to_iso(row["expires_at"]),
                consumed_at=optional_dt_to_iso(row["consumed_at"]),
            )

    @staticmethod
    def _insert_event_in_conn(
        resolved: TrustedTenantPrincipal,
        conn: Any,
        event: AIConsentEventRecord,
    ) -> None:
        conn.execute(
            """
            INSERT INTO ai_consent_events (
                id, tenant_id, grant_id, consent_purpose, permitted_operation,
                event_type, provider, model_tier, model_id,
                data_categories_json, include_document_content,
                decision, reason_code, actor_id, request_id, policy_version, created_at
            ) VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s,
                %s::jsonb, %s,
                %s, %s, %s, %s, %s, %s
            );
            """,
            (
                parse_uuid(event.event_id, resource="Consent audit event"),
                resolved.tenant_id,
                parse_optional_uuid(event.grant_id, resource="Consent grant"),
                event.consent_purpose,
                event.permitted_operation,
                event.event_type,
                event.provider,
                event.model_tier,
                event.model_id,
                json.dumps(event.data_categories),
                bool(event.include_document_content),
                event.decision,
                event.reason_code,
                event.actor_id,
                event.request_id,
                event.policy_version,
                iso_to_dt(event.created_at),
            ),
        )

    @staticmethod
    def _row_to_grant(row: dict[str, Any]) -> AIConsentGrantRecord:
        return AIConsentGrantRecord(
            grant_id=str(row["id"]),
            owner_id=str(row["tenant_id"]),
            consent_purpose=row["consent_purpose"],
            permitted_operation=row["permitted_operation"],
            provider=row["provider"],
            model_tiers=list(row["model_tiers_json"]),
            allowed_model_ids=list(row["allowed_model_ids_json"]),
            data_categories=list(row["data_categories_json"]),
            include_document_content=bool(row["include_document_content"]),
            status=row["status"],
            policy_version=str(row["policy_version"]),
            disclosure_text=str(row["disclosure_text"]),
            disclosure_sha256=str(row["disclosure_sha256"]),
            grant_note=str(row["grant_note"]) if row["grant_note"] is not None else None,
            revocation_reason=(
                str(row["revocation_reason"])
                if row["revocation_reason"] is not None
                else None
            ),
            superseded_by_grant_id=(
                str(row["superseded_by_grant_id"])
                if row["superseded_by_grant_id"] is not None
                else None
            ),
            granted_by_actor_id=(
                str(row["granted_by_actor_id"])
                if row["granted_by_actor_id"] is not None
                else None
            ),
            revoked_by_actor_id=(
                str(row["revoked_by_actor_id"])
                if row["revoked_by_actor_id"] is not None
                else None
            ),
            created_at=dt_to_iso(row["created_at"]),
            effective_at=dt_to_iso(row["effective_at"]),
            expires_at=optional_dt_to_iso(row["expires_at"]),
            revoked_at=optional_dt_to_iso(row["revoked_at"]),
            superseded_at=optional_dt_to_iso(row["superseded_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )
