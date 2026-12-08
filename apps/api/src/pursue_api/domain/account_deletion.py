"""Tenant-scoped crypto-shredding account deletion orchestration and status tracking."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.core.exceptions import (
    DomainValidationError,
    HostedAuthenticationError,
    InvalidTenantPrincipalError,
    ObjectStorageUnavailableError,
    ResourceNotFoundError,
)
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.integrations.storage.base import ObjectStorageProvider
from pursue_api.persistence.auth_repository import HostedSessionContext
from pursue_api.persistence.document_repository import DocumentRepository
from pursue_api.persistence.encryption import TenantKeyManager
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_repos.base import (
    dt_to_iso,
    optional_dt_to_iso,
    parse_uuid,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary
from pursue_api.persistence.workflow_repository import sanitize_workflow_error_message

logger = logging.getLogger("pursue_api.domain.account_deletion")

ACCOUNT_DELETION_CONFIRMATION_PHRASE = "DELETE MY ACCOUNT"

BACKUP_RETENTION_LIMITATION_DISCLOSURE = (
    "Immediate account deletion revokes active sessions, crypto-shreds tenant encryption keys, "
    "deletes private storage uploads and exports, and removes active database records. "
    "Database point-in-time recovery backups and any logs retained by external AI providers "
    "expire asynchronously on their configured retention schedules rather than synchronously on delete."
)

AccountDeletionStatus = Literal[
    "pending",
    "revoking_keys",
    "deleting_objects",
    "purging_records",
    "completed",
    "partial_failure",
    "failed",
]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def hash_owner_id(owner_id: str) -> bytes:
    return hashlib.sha256(owner_id.strip().encode("utf-8")).digest()


class AccountDeletionJobRecord(BaseModel):
    """Minimal non-PII status tracking record for tenant account deletion."""

    model_config = ConfigDict(extra="forbid")

    deletion_id: str
    owner_id: str | None = None
    tenant_id_sha256_hex: str
    workflow_id: str | None = None
    status: AccountDeletionStatus
    pending_object_keys: list[str] = Field(default_factory=list)
    keys_revoked_count: int = 0
    objects_deleted_count: int = 0
    records_purged: bool = False
    last_error_category: str | None = None
    last_error_message: str | None = None
    requested_at: str
    completed_at: str | None = None
    updated_at: str


class AccountDeletionRepository(Protocol):
    """Persistence contract for minimal non-PII account deletion jobs."""

    def create_or_get_job(
        self,
        *,
        owner_id: str,
        pending_object_keys: list[str],
        workflow_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord: ...

    def get_job_for_owner(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord | None: ...

    def update_job_state(
        self,
        *,
        deletion_id: str,
        owner_id: str,
        status: AccountDeletionStatus,
        pending_object_keys: list[str] | None = None,
        keys_revoked_count: int | None = None,
        objects_deleted_count: int | None = None,
        workflow_id: str | None = None,
        error_category: str | None = None,
        error_message: str | None = None,
        clear_error: bool = False,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord: ...

    def mark_tenant_deleting(
        self,
        *,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> int: ...

    def finalize_tenant_purge(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool: ...


class PostgresAccountDeletionRepository:
    """Hosted PostgreSQL account deletion repository with FORCE RLS and SECURITY DEFINER purge."""

    def __init__(self, storage: PostgresStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _row_to_record(row: dict[str, Any]) -> AccountDeletionJobRecord:
        return AccountDeletionJobRecord(
            deletion_id=str(row["id"]),
            owner_id=str(row["tenant_id"]) if row.get("tenant_id") is not None else None,
            tenant_id_sha256_hex=bytes(row["tenant_id_sha256"]).hex(),
            workflow_id=str(row["workflow_id"]) if row.get("workflow_id") is not None else None,
            status=row["status"],
            pending_object_keys=list(row.get("pending_object_keys_json") or []),
            keys_revoked_count=int(row["keys_revoked_count"]),
            objects_deleted_count=int(row["objects_deleted_count"]),
            records_purged=bool(row["records_purged"]),
            last_error_category=row.get("last_error_category"),
            last_error_message=row.get("last_error_message"),
            requested_at=dt_to_iso(row["requested_at"]),
            completed_at=optional_dt_to_iso(row.get("completed_at")),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    @staticmethod
    def _resolve_principal(
        owner_id: str, principal: TrustedTenantPrincipal | None
    ) -> TrustedTenantPrincipal:
        if principal is None or not principal.issued_by_trusted_boundary:
            raise InvalidTenantPrincipalError("TrustedTenantPrincipal required for account deletion.")
        if str(principal.tenant_id) != owner_id:
            raise InvalidTenantPrincipalError("Tenant principal mismatch.")
        return principal

    def create_or_get_job(
        self,
        *,
        owner_id: str,
        pending_object_keys: list[str],
        workflow_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord:
        resolved = self._resolve_principal(owner_id, principal)
        current = now or _now_utc()
        owner_hash = hash_owner_id(owner_id)
        del_id = uuid.uuid4()
        wf_uuid = uuid.UUID(workflow_id) if workflow_id else None

        with self._storage.tenant_transaction(resolved) as conn:
            existing = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE tenant_id = %s;",
                (resolved.tenant_id,),
            ).fetchone()
            if existing is not None:
                return self._row_to_record(existing)

            row = conn.execute(
                """
                INSERT INTO account_deletion_jobs (
                    id, tenant_id, tenant_id_sha256, workflow_id, status,
                    pending_object_keys_json, keys_revoked_count, objects_deleted_count,
                    records_purged, requested_at, updated_at
                )
                VALUES (
                    %s, %s, %s, %s, 'pending',
                    %s::jsonb, 0, 0,
                    FALSE, %s, %s
                )
                RETURNING *;
                """,
                (
                    del_id,
                    resolved.tenant_id,
                    owner_hash,
                    wf_uuid,
                    json.dumps(pending_object_keys),
                    current,
                    current,
                ),
            ).fetchone()
            return self._row_to_record(row)

    def get_job_for_owner(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord | None:
        resolved = self._resolve_principal(owner_id, principal)
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE tenant_id = %s;",
                (resolved.tenant_id,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def update_job_state(
        self,
        *,
        deletion_id: str,
        owner_id: str,
        status: AccountDeletionStatus,
        pending_object_keys: list[str] | None = None,
        keys_revoked_count: int | None = None,
        objects_deleted_count: int | None = None,
        workflow_id: str | None = None,
        error_category: str | None = None,
        error_message: str | None = None,
        clear_error: bool = False,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord:
        resolved = self._resolve_principal(owner_id, principal)
        current = now or _now_utc()
        del_uuid = parse_uuid(deletion_id, resource="Deletion job")
        wf_uuid = uuid.UUID(workflow_id) if workflow_id else None
        safe_msg = sanitize_workflow_error_message(error_message) if error_message else None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE account_deletion_jobs
                SET status = %s,
                    pending_object_keys_json = COALESCE(%s::jsonb, pending_object_keys_json),
                    keys_revoked_count = COALESCE(%s, keys_revoked_count),
                    objects_deleted_count = COALESCE(%s, objects_deleted_count),
                    workflow_id = COALESCE(%s, workflow_id),
                    last_error_category = CASE WHEN %s THEN NULL ELSE COALESCE(%s, last_error_category) END,
                    last_error_message = CASE WHEN %s THEN NULL ELSE COALESCE(%s, last_error_message) END,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s
                RETURNING *;
                """,
                (
                    status,
                    json.dumps(pending_object_keys) if pending_object_keys is not None else None,
                    keys_revoked_count,
                    objects_deleted_count,
                    wf_uuid,
                    clear_error,
                    error_category[:64] if error_category else None,
                    clear_error,
                    safe_msg,
                    current,
                    del_uuid,
                    resolved.tenant_id,
                ),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Account deletion job")
            return self._row_to_record(row)

    def mark_tenant_deleting(
        self,
        *,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> int:
        resolved = self._resolve_principal(owner_id, principal)
        current = now or _now_utc()
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT auth_mark_tenant_deleting(%s, %s) AS revoked_count;",
                (resolved.tenant_id, current),
            ).fetchone()
            return int(row["revoked_count"]) if row is not None else 0

    def finalize_tenant_purge(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        resolved = self._resolve_principal(owner_id, principal)
        current = now or _now_utc()
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT auth_finalize_tenant_deletion(%s, %s) AS purged;",
                (resolved.tenant_id, current),
            ).fetchone()
            return bool(row["purged"]) if row is not None else False


class SQLCipherAccountDeletionRepository:
    """Local SQLCipher account deletion repository purging owner-scoped local tables."""

    _LOCAL_OWNER_TABLES: tuple[str, ...] = (
        "interview_mock_turns",
        "interview_mock_sessions",
        "interview_questions",
        "interview_insights",
        "interview_preparations",
        "application_exports",
        "application_question_responses",
        "application_cover_letter_versions",
        "application_resume_versions",
        "application_preparations",
        "decision_feedback",
        "opportunity_decision_history",
        "opportunity_decisions",
        "opportunity_feedback",
        "job_evaluations",
        "opportunity_strategy_versions",
        "opportunity_strategies",
        "document_assets",
        "ai_preview_tokens",
        "ai_consent_events",
        "ai_consent_grants",
        "evidence_records",
        "candidate_profiles",
        "workflow_steps",
        "workflow_runs",
    )

    def __init__(self, storage: SQLiteStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _row_to_record(row: Any) -> AccountDeletionJobRecord:
        return AccountDeletionJobRecord(
            deletion_id=str(row["id"]),
            owner_id=row["owner_id"],
            tenant_id_sha256_hex=str(row["owner_id_sha256"]),
            workflow_id=row["workflow_id"],
            status=row["status"],
            pending_object_keys=json.loads(row["pending_object_keys_json"] or "[]"),
            keys_revoked_count=int(row["keys_revoked_count"]),
            objects_deleted_count=int(row["objects_deleted_count"]),
            records_purged=bool(row["records_purged"]),
            last_error_category=row["last_error_category"],
            last_error_message=row["last_error_message"],
            requested_at=str(row["requested_at"]),
            completed_at=row["completed_at"],
            updated_at=str(row["updated_at"]),
        )

    def create_or_get_job(
        self,
        *,
        owner_id: str,
        pending_object_keys: list[str],
        workflow_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord:
        now_iso = (now or _now_utc()).isoformat()
        owner_hash = hash_owner_id(owner_id).hex()
        del_id = str(uuid.uuid4())
        with self._storage.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE owner_id_sha256 = ?;",
                (owner_hash,),
            ).fetchone()
            if existing is not None and existing["status"] != "completed":
                return self._row_to_record(existing)
            conn.execute(
                """
                INSERT OR REPLACE INTO account_deletion_jobs (
                    id, owner_id, owner_id_sha256, workflow_id, status,
                    pending_object_keys_json, keys_revoked_count, objects_deleted_count,
                    records_purged, requested_at, completed_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'pending', ?, 0, 0, 0, ?, NULL, ?);
                """,
                (del_id, owner_id, owner_hash, workflow_id, json.dumps(pending_object_keys), now_iso, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE id = ?;",
                (del_id,),
            ).fetchone()
            return self._row_to_record(row)

    def get_job_for_owner(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord | None:
        owner_hash = hash_owner_id(owner_id).hex()
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE owner_id_sha256 = ?;",
                (owner_hash,),
            ).fetchone()
            return self._row_to_record(row) if row is not None else None

    def update_job_state(
        self,
        *,
        deletion_id: str,
        owner_id: str,
        status: AccountDeletionStatus,
        pending_object_keys: list[str] | None = None,
        keys_revoked_count: int | None = None,
        objects_deleted_count: int | None = None,
        workflow_id: str | None = None,
        error_category: str | None = None,
        error_message: str | None = None,
        clear_error: bool = False,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> AccountDeletionJobRecord:
        now_iso = (now or _now_utc()).isoformat()
        safe_msg = sanitize_workflow_error_message(error_message) if error_message else None
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE id = ?;",
                (deletion_id,),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Account deletion job")
            next_keys = json.dumps(pending_object_keys) if pending_object_keys is not None else row["pending_object_keys_json"]
            next_err_cat = None if clear_error else (error_category[:64] if error_category else row["last_error_category"])
            next_err_msg = None if clear_error else (safe_msg if safe_msg else row["last_error_message"])
            conn.execute(
                """
                UPDATE account_deletion_jobs
                SET status = ?,
                    pending_object_keys_json = ?,
                    keys_revoked_count = COALESCE(?, keys_revoked_count),
                    objects_deleted_count = COALESCE(?, objects_deleted_count),
                    workflow_id = COALESCE(?, workflow_id),
                    last_error_category = ?,
                    last_error_message = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (
                    status,
                    next_keys,
                    keys_revoked_count,
                    objects_deleted_count,
                    workflow_id,
                    next_err_cat,
                    next_err_msg,
                    now_iso,
                    deletion_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM account_deletion_jobs WHERE id = ?;",
                (deletion_id,),
            ).fetchone()
            return self._row_to_record(updated)

    def mark_tenant_deleting(
        self,
        *,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> int:
        return 0

    def finalize_tenant_purge(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        now_iso = (now or _now_utc()).isoformat()
        with self._storage.transaction() as conn:
            for tbl in self._LOCAL_OWNER_TABLES:
                conn.execute(f"DELETE FROM {tbl} WHERE owner_id = ?;", (owner_id,))
            conn.execute(
                """
                UPDATE account_deletion_jobs
                SET owner_id = NULL,
                    status = 'completed',
                    pending_object_keys_json = '[]',
                    records_purged = 1,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    completed_at = COALESCE(completed_at, ?),
                    updated_at = ?
                WHERE id = ?;
                """,
                (now_iso, now_iso, deletion_id),
            )
        return True


class AccountDeletionService:
    """Executes verifiable, recoverable tenant deletion without deleting shared Zone A intelligence."""

    def __init__(
        self,
        *,
        repository: AccountDeletionRepository,
        document_repository: DocumentRepository,
        object_storage: ObjectStorageProvider | None = None,
        key_manager: TenantKeyManager | None = None,
        postgres_storage: PostgresStorageBoundary | None = None,
        reauth_max_age_seconds: int = 900,
        session_absolute_timeout_seconds: int = 43200,
        is_postgres_mode: bool = False,
    ) -> None:
        self._repository = repository
        self._document_repository = document_repository
        self._storage = object_storage
        self._key_manager = key_manager
        self._postgres_storage = postgres_storage
        self._reauth_max_age_seconds = reauth_max_age_seconds
        self._session_absolute_timeout_seconds = session_absolute_timeout_seconds
        self._is_postgres_mode = is_postgres_mode

    def verify_reauthentication_and_confirmation(
        self,
        *,
        confirmation: str,
        session_ctx: HostedSessionContext | None,
        now: datetime | None = None,
    ) -> None:
        if confirmation.strip() != ACCOUNT_DELETION_CONFIRMATION_PHRASE:
            raise DomainValidationError(
                f"Account deletion requires typing the exact confirmation phrase '{ACCOUNT_DELETION_CONFIRMATION_PHRASE}'.",
                code="invalid_deletion_confirmation",
            )
        if not self._is_postgres_mode:
            return
        if session_ctx is None:
            raise HostedAuthenticationError(
                "Active hosted OIDC session is required for account deletion.",
                code="authentication_required",
                status_code=401,
            )
        current = now or _now_utc()
        created_at = session_ctx.absolute_expires_at - _timedelta(
            seconds=self._session_absolute_timeout_seconds
        )
        age_seconds = max(0.0, (current - created_at).total_seconds())
        if age_seconds > float(self._reauth_max_age_seconds):
            raise HostedAuthenticationError(
                "Please re-authenticate via OIDC before permanently deleting your account.",
                code="reauthentication_required",
                status_code=401,
            )

    def collect_tenant_object_keys(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> list[str]:
        keys: set[str] = set()
        docs = self._document_repository.list_documents(
            owner_id=owner_id,
            include_deleted=True,
            principal=principal,
        )
        for doc in docs:
            for candidate in (
                doc.staging_object_key,
                doc.encrypted_object_key,
                doc.ephemeral_download_key,
            ):
                if candidate:
                    keys.add(candidate)

        if self._storage is not None:
            for prefix in (
                f"v1/stg/{owner_id}/",
                f"v1/enc/{owner_id}/",
                f"v1/dl/{owner_id}/",
            ):
                try:
                    listed = self._storage.list_objects(prefix, max_keys=1000)
                    for item in listed:
                        keys.add(item.object_key)
                except Exception as exc:
                    logger.warning(
                        "Failed listing tenant prefix during deletion inventory.",
                        extra={"error_type": type(exc).__name__},
                    )
        return sorted(keys)

    def get_status(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> AccountDeletionJobRecord | None:
        return self._repository.get_job_for_owner(owner_id=owner_id, principal=principal)

    def execute_revoke_sessions(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> dict[str, Any]:
        revoked = self._repository.mark_tenant_deleting(owner_id=owner_id, principal=principal)
        self._repository.update_job_state(
            deletion_id=deletion_id,
            owner_id=owner_id,
            status="revoking_keys",
            principal=principal,
        )
        return {"sessions_revoked": revoked}

    def execute_revoke_keys(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> dict[str, Any]:
        revoked_count = 0
        if self._is_postgres_mode and self._key_manager is not None and principal is not None:
            revoked_count = self._key_manager.revoke_tenant_keys(
                principal, destroy_wrapped_material=True
            )
        self._repository.update_job_state(
            deletion_id=deletion_id,
            owner_id=owner_id,
            status="deleting_objects",
            keys_revoked_count=revoked_count,
            principal=principal,
        )
        return {"keys_revoked_count": revoked_count}

    def execute_delete_storage_objects(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> dict[str, Any]:
        job = self._repository.get_job_for_owner(owner_id=owner_id, principal=principal)
        if job is None:
            return {"objects_deleted_count": 0, "remaining_count": 0}
        pending = list(job.pending_object_keys)
        if not pending or self._storage is None:
            self._repository.update_job_state(
                deletion_id=deletion_id,
                owner_id=owner_id,
                status="purging_records",
                pending_object_keys=[],
                clear_error=True,
                principal=principal,
            )
            return {"objects_deleted_count": job.objects_deleted_count, "remaining_count": 0}

        remaining: list[str] = []
        deleted_now = 0
        last_err: Exception | None = None
        for key in pending:
            try:
                self._storage.delete_object(key)
                deleted_now += 1
            except Exception as exc:
                last_err = exc
                remaining.append(key)

        total_deleted = job.objects_deleted_count + deleted_now
        if remaining:
            self._repository.update_job_state(
                deletion_id=deletion_id,
                owner_id=owner_id,
                status="partial_failure",
                pending_object_keys=remaining,
                objects_deleted_count=total_deleted,
                error_category="object_storage_cleanup_partial",
                error_message=(
                    f"{len(remaining)} object(s) failed deletion ({type(last_err).__name__ if last_err else 'Error'})."
                ),
                principal=principal,
            )
            raise ObjectStorageUnavailableError(
                f"Object storage deletion partially failed ({len(remaining)} key(s) remaining)."
            )

        self._repository.update_job_state(
            deletion_id=deletion_id,
            owner_id=owner_id,
            status="purging_records",
            pending_object_keys=[],
            objects_deleted_count=total_deleted,
            clear_error=True,
            principal=principal,
        )
        return {"objects_deleted_count": total_deleted, "remaining_count": 0}

    def execute_purge_tenant_records(
        self,
        *,
        owner_id: str,
        deletion_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> dict[str, Any]:
        job = self._repository.get_job_for_owner(owner_id=owner_id, principal=principal)
        if job is not None and job.pending_object_keys:
            raise ObjectStorageUnavailableError(
                "Refusing tenant record purge while storage objects remain pending."
            )
        purged = self._repository.finalize_tenant_purge(
            owner_id=owner_id,
            deletion_id=deletion_id,
            principal=principal,
        )
        return {"records_purged": purged}


def _timedelta(*, seconds: int):
    from datetime import timedelta

    return timedelta(seconds=seconds)
