"""Repository models, validation guards, Protocol, and SQLCipher implementation for durable workflows."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.persistence.sqlite import SQLiteStorageBoundary

WorkflowKind = Literal[
    "discovery_crawl_pipeline",
    "post_discovery_pipeline",
    "action_queue_refresh",
    "opportunity_refresh",
    "scheduled_discovery_tick",
    "account_deletion",
    "maintenance_cleanup",
]
WorkflowTriggerType = Literal["manual", "scheduled", "cron", "system_recovery"]
WorkflowStatus = Literal[
    "pending",
    "running",
    "retrying",
    "completed",
    "failed",
    "dead_lettered",
    "cancelled",
]
WorkflowStepName = Literal[
    "discovery_crawl",
    "job_observation",
    "employer_resolution_research",
    "vacancy_verification",
    "relevance_evaluation",
    "opportunity_decisions",
    "action_queue_refresh",
    "revoke_sessions",
    "revoke_keys",
    "delete_storage_objects",
    "purge_tenant_records",
    "cleanup_expired_sessions",
    "cleanup_preview_tokens",
    "cleanup_abandoned_uploads",
    "cleanup_ephemeral_objects",
    "cleanup_deletion_retries",
]
WorkflowStepStatus = Literal[
    "pending",
    "running",
    "completed",
    "skipped",
    "failed",
    "cancelled",
]

ACTIVE_WORKFLOW_STATUSES: frozenset[str] = frozenset({"pending", "running", "retrying"})
TERMINAL_WORKFLOW_STATUSES: frozenset[str] = frozenset(
    {"completed", "failed", "dead_lettered", "cancelled"}
)
RETRYABLE_FROM_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"failed", "dead_lettered", "cancelled"}
)

ALLOWED_INPUT_REF_KEYS: frozenset[str] = frozenset(
    {
        "source_id",
        "crawl_run_id",
        "profile_id",
        "job_id",
        "trigger_type",
        "reason",
        "check_vacancy_urls",
        "verify_vacancies",
        "force_refresh",
        "affected_job_ids",
        "require_ai_consent_purpose",
        "require_ai_operation",
        "deletion_id",
        "cleanup_slot",
    }
)

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_KEY_RE = re.compile(r"(AIza[0-9A-Za-z\-_]{10,}|sk-[A-Za-z0-9]{10,})")
_FORBIDDEN_KEY_SUBSTRINGS = (
    "email",
    "phone",
    "resume",
    "cover_letter",
    "prompt",
    "secret",
    "token",
    "password",
    "candidate_name",
    "full_name",
    "raw_text",
    "transcript",
)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_workflow_error_message(message: str | None) -> str | None:
    """Redact URLs, tokens, keys, and stack traces from persisted workflow errors."""
    if not message:
        return None
    first_line = str(message).splitlines()[0].strip()
    redacted = _URL_RE.sub("[redacted-url]", first_line)
    redacted = _BEARER_RE.sub("Bearer [redacted]", redacted)
    redacted = _KEY_RE.sub("[redacted-key]", redacted)
    if len(redacted) > 240:
        redacted = redacted[:237] + "..."
    return redacted or None


def validate_workflow_input_refs(input_refs: dict[str, Any] | None) -> dict[str, Any]:
    """Ensure queue payloads contain strictly bounded opaque identifiers and flags (never candidate PII)."""
    if not input_refs:
        return {}
    cleaned: dict[str, Any] = {}
    for key, val in input_refs.items():
        if key not in ALLOWED_INPUT_REF_KEYS:
            raise DomainValidationError(
                f"Workflow input reference key '{key}' is not permitted."
            )
        lowered = key.lower()
        if any(bad in lowered for bad in _FORBIDDEN_KEY_SUBSTRINGS):
            raise DomainValidationError(
                f"Workflow input reference key '{key}' violates PII isolation policy."
            )
        if val is None:
            continue
        if isinstance(val, (bool, int)):
            cleaned[key] = val
        elif isinstance(val, str):
            trimmed = val.strip()
            if len(trimmed) > 255:
                raise DomainValidationError(
                    f"Workflow input reference '{key}' exceeds maximum scalar length."
                )
            cleaned[key] = trimmed
        elif isinstance(val, list) and key == "affected_job_ids":
            if len(val) > 2000 or not all(
                isinstance(item, str) and len(item) <= 128 for item in val
            ):
                raise DomainValidationError(
                    "Workflow 'affected_job_ids' must contain at most 2000 short ID strings."
                )
            cleaned[key] = [str(item) for item in val]
        else:
            raise DomainValidationError(
                f"Workflow input reference '{key}' must be a scalar ID or flag."
            )
    return cleaned


class WorkflowStepRecord(BaseModel):
    """Persisted checkpoint for a single stage in a durable workflow."""

    model_config = ConfigDict(extra="forbid")

    step_id: str
    workflow_id: str
    owner_id: str
    step_name: WorkflowStepName
    step_order: int
    status: WorkflowStepStatus
    attempt_count: int = 0
    lease_token: str | None = None
    lease_expires_at: str | None = None
    last_error_category: str | None = None
    last_error_message: str | None = None
    output_summary: dict[str, Any] = Field(default_factory=dict)
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str


class WorkflowRunRecord(BaseModel):
    """Persisted durable workflow execution record."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str
    owner_id: str
    profile_id: str | None = None
    workflow_kind: WorkflowKind
    idempotency_key: str
    trigger_type: WorkflowTriggerType
    status: WorkflowStatus
    current_step: str | None = None
    attempt_count: int = 0
    max_attempts: int = 3
    next_retry_at: str | None = None
    lease_owner: str | None = None
    lease_token: str | None = None
    lease_expires_at: str | None = None
    heartbeat_at: str | None = None
    last_error_category: str | None = None
    last_error_message: str | None = None
    input_refs: dict[str, Any] = Field(default_factory=dict)
    result_summary: dict[str, Any] = Field(default_factory=dict)
    cancel_requested: bool = False
    created_at: str
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str
    steps: list[WorkflowStepRecord] = Field(default_factory=list)
    deduplicated: bool = False


class DueDiscoverySourceRef(BaseModel):
    """Non-PII pointer to a due tenant-subscribed discovery source returned by cron discovery check."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    source_id: str
    poll_interval_seconds: int
    last_run_at: str | None = None


class ClaimableWorkflowRef(BaseModel):
    """Non-PII pointer to a claimable or expired-lease workflow returned by cron dispatch check."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str
    tenant_id: str


@runtime_checkable
class WorkflowRepository(Protocol):
    """Provider-neutral persistence interface for durable workflow runs and steps."""

    def enqueue_workflow(
        self,
        *,
        owner_id: str,
        profile_id: str | None,
        workflow_kind: WorkflowKind,
        idempotency_key: str,
        trigger_type: WorkflowTriggerType,
        step_names: list[WorkflowStepName],
        input_refs: dict[str, Any] | None = None,
        max_attempts: int = 3,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def get_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None: ...

    def list_workflows(
        self,
        *,
        owner_id: str,
        status: WorkflowStatus | None = None,
        workflow_kind: WorkflowKind | None = None,
        source_id: str | None = None,
        profile_id: str | None = None,
        limit: int = 30,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[WorkflowRunRecord]: ...

    def claim_next_workflow(
        self,
        *,
        owner_id: str,
        worker_id: str,
        lease_seconds: int,
        workflow_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None: ...

    def renew_lease(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        lease_seconds: int,
        current_step: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool: ...

    def is_cancel_requested(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool: ...

    def update_input_refs(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        updates: dict[str, Any],
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def mark_step_started(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        lease_seconds: int,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord: ...

    def mark_step_completed(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        output_summary: dict[str, Any] | None = None,
        skipped: bool = False,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord: ...

    def mark_step_failed(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        error_category: str,
        error_message: str | None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord: ...

    def complete_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def yield_at_checkpoint(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def fail_or_schedule_retry(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        error_category: str,
        error_message: str | None,
        retryable: bool,
        retry_delay_seconds: float | None = None,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def complete_cancelled(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def request_cancel(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def retry_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def list_due_discovery_sources(
        self,
        *,
        now: datetime | None = None,
        limit: int = 25,
    ) -> list[DueDiscoverySourceRef]: ...

    def list_claimable_workflow_tenants(
        self,
        *,
        now: datetime | None = None,
        limit: int = 20,
    ) -> list[ClaimableWorkflowRef]: ...


class SQLCipherWorkflowRepository:
    """Local SQLCipher-backed workflow repository preserving durable run/step tracking."""

    def __init__(self, storage: SQLiteStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _row_to_step(row: Any) -> WorkflowStepRecord:
        return WorkflowStepRecord(
            step_id=str(row["id"]),
            workflow_id=str(row["workflow_id"]),
            owner_id=str(row["owner_id"]),
            step_name=row["step_name"],
            step_order=int(row["step_order"]),
            status=row["status"],
            attempt_count=int(row["attempt_count"]),
            lease_token=row["lease_token"],
            lease_expires_at=row["lease_expires_at"],
            last_error_category=row["last_error_category"],
            last_error_message=row["last_error_message"],
            output_summary=json.loads(row["output_summary_json"] or "{}"),
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            updated_at=str(row["updated_at"]),
        )

    def _hydrate_workflow(self, conn: Any, row: Any, *, deduplicated: bool = False) -> WorkflowRunRecord:
        step_rows = conn.execute(
            """
            SELECT * FROM workflow_steps
            WHERE workflow_id = ? AND owner_id = ?
            ORDER BY step_order ASC;
            """,
            (row["id"], row["owner_id"]),
        ).fetchall()
        return WorkflowRunRecord(
            workflow_id=str(row["id"]),
            owner_id=str(row["owner_id"]),
            profile_id=row["profile_id"],
            workflow_kind=row["workflow_kind"],
            idempotency_key=str(row["idempotency_key"]),
            trigger_type=row["trigger_type"],
            status=row["status"],
            current_step=row["current_step"],
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
            next_retry_at=row["next_retry_at"],
            lease_owner=row["lease_owner"],
            lease_token=row["lease_token"],
            lease_expires_at=row["lease_expires_at"],
            heartbeat_at=row["heartbeat_at"],
            last_error_category=row["last_error_category"],
            last_error_message=row["last_error_message"],
            input_refs=json.loads(row["input_refs_json"] or "{}"),
            result_summary=json.loads(row["result_summary_json"] or "{}"),
            cancel_requested=bool(row["cancel_requested"]),
            created_at=str(row["created_at"]),
            started_at=row["started_at"],
            completed_at=row["completed_at"],
            updated_at=str(row["updated_at"]),
            steps=[self._row_to_step(sr) for sr in step_rows],
            deduplicated=deduplicated,
        )

    def enqueue_workflow(
        self,
        *,
        owner_id: str,
        profile_id: str | None,
        workflow_kind: WorkflowKind,
        idempotency_key: str,
        trigger_type: WorkflowTriggerType,
        step_names: list[WorkflowStepName],
        input_refs: dict[str, Any] | None = None,
        max_attempts: int = 3,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        safe_refs = validate_workflow_input_refs(input_refs)
        now_iso = now_utc().isoformat()
        wf_id = str(uuid.uuid4())
        with self._storage.transaction() as conn:
            existing = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE owner_id = ? AND idempotency_key = ?
                  AND status IN ('pending', 'running', 'retrying', 'completed')
                LIMIT 1;
                """,
                (owner_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                return self._hydrate_workflow(conn, existing, deduplicated=True)

            conn.execute(
                """
                INSERT INTO workflow_runs (
                    id, owner_id, profile_id, workflow_kind, idempotency_key,
                    trigger_type, status, current_step, attempt_count, max_attempts,
                    input_refs_json, result_summary_json, cancel_requested,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL, 0, ?, ?, '{}', 0, ?, ?);
                """,
                (
                    wf_id,
                    owner_id,
                    profile_id,
                    workflow_kind,
                    idempotency_key,
                    trigger_type,
                    max_attempts,
                    json.dumps(safe_refs),
                    now_iso,
                    now_iso,
                ),
            )
            for idx, step_name in enumerate(step_names, start=1):
                conn.execute(
                    """
                    INSERT INTO workflow_steps (
                        id, owner_id, workflow_id, step_name, step_order,
                        status, attempt_count, output_summary_json, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'pending', 0, '{}', ?);
                    """,
                    (str(uuid.uuid4()), owner_id, wf_id, step_name, idx, now_iso),
                )
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (wf_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row, deduplicated=False)

    def get_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None:
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row)

    def yield_at_checkpoint(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        del principal
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'retrying',
                    next_retry_at = ?,
                    attempt_count = MAX(0, attempt_count - 1),
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    result_summary_json = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (now_iso, json.dumps(result_summary or {}), now_iso, workflow_id, owner_id, lease_token),
            )
            if cur.rowcount != 1:
                raise DomainValidationError("Workflow lease mismatch when yielding at checkpoint.")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row) if row is not None else None

    def list_workflows(
        self,
        *,
        owner_id: str,
        status: WorkflowStatus | None = None,
        workflow_kind: WorkflowKind | None = None,
        source_id: str | None = None,
        profile_id: str | None = None,
        limit: int = 30,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[WorkflowRunRecord]:
        clauses = ["owner_id = ?"]
        params: list[Any] = [owner_id]
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if workflow_kind is not None:
            clauses.append("workflow_kind = ?")
            params.append(workflow_kind)
        if profile_id is not None:
            clauses.append("profile_id = ?")
            params.append(profile_id)
        where_sql = " AND ".join(clauses)
        bounded = max(1, min(int(limit), 100))
        with self._storage.transaction() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE {where_sql}
                ORDER BY created_at DESC, id DESC
                LIMIT ?;
                """,
                (*params, bounded),
            ).fetchall()
            records = [self._hydrate_workflow(conn, r) for r in rows]
        if source_id is not None:
            records = [r for r in records if r.input_refs.get("source_id") == source_id]
        return records

    def claim_next_workflow(
        self,
        *,
        owner_id: str,
        worker_id: str,
        lease_seconds: int,
        workflow_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None:
        current = now or now_utc()
        now_iso = current.isoformat()
        lease_exp = (current + timedelta(seconds=lease_seconds)).isoformat()
        lease_tok = str(uuid.uuid4())
        with self._storage.transaction() as conn:
            id_filter = "AND id = ?" if workflow_id else ""
            params: list[Any] = [owner_id]
            if workflow_id:
                params.append(workflow_id)
            params.extend([now_iso, now_iso])
            row = conn.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE owner_id = ?
                  {id_filter}
                  AND cancel_requested = 0
                  AND (
                      (status IN ('pending', 'retrying') AND (next_retry_at IS NULL OR next_retry_at <= ?))
                      OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
                  )
                ORDER BY CASE WHEN status = 'running' THEN 0 ELSE 1 END ASC, created_at ASC
                LIMIT 1;
                """,
                tuple(params),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    lease_owner = ?,
                    lease_token = ?,
                    lease_expires_at = ?,
                    heartbeat_at = ?,
                    started_at = COALESCE(started_at, ?),
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (worker_id, lease_tok, lease_exp, now_iso, now_iso, now_iso, row["id"], owner_id),
            )
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (row["id"], owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, updated)

    def renew_lease(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        lease_seconds: int,
        current_step: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        current = now or now_utc()
        now_iso = current.isoformat()
        lease_exp = (current + timedelta(seconds=lease_seconds)).isoformat()
        with self._storage.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET lease_expires_at = ?,
                    heartbeat_at = ?,
                    current_step = COALESCE(?, current_step),
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ? AND status = 'running';
                """,
                (lease_exp, now_iso, current_step, now_iso, workflow_id, owner_id, lease_token),
            )
            return cur.rowcount == 1

    def is_cancel_requested(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT cancel_requested, status FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            if row is None:
                return True
            return bool(row["cancel_requested"]) or row["status"] == "cancelled"

    def update_input_refs(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        updates: dict[str, Any],
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        safe_updates = validate_workflow_input_refs(updates)
        now_iso = now_utc().isoformat()
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ? AND lease_token = ?;",
                (workflow_id, owner_id, lease_token),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease expired or mismatched.")
            merged = json.loads(row["input_refs_json"] or "{}")
            merged.update(safe_updates)
            conn.execute(
                """
                UPDATE workflow_runs
                SET input_refs_json = ?, updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (json.dumps(merged), now_iso, workflow_id, owner_id, lease_token),
            )
            refreshed = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, refreshed)

    def mark_step_started(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        lease_seconds: int,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord:
        current = now or now_utc()
        now_iso = current.isoformat()
        lease_exp = (current + timedelta(seconds=lease_seconds)).isoformat()
        with self._storage.transaction() as conn:
            wf_cur = conn.execute(
                """
                UPDATE workflow_runs
                SET current_step = ?, lease_expires_at = ?, heartbeat_at = ?, updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ? AND status = 'running';
                """,
                (step_name, lease_exp, now_iso, now_iso, workflow_id, owner_id, lease_token),
            )
            if wf_cur.rowcount != 1:
                raise DomainValidationError("Workflow lease is no longer active.")
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    lease_token = ?,
                    lease_expires_at = ?,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    started_at = COALESCE(started_at, ?),
                    updated_at = ?
                WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;
                """,
                (lease_token, lease_exp, now_iso, now_iso, workflow_id, owner_id, step_name),
            )
            row = conn.execute(
                "SELECT * FROM workflow_steps WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;",
                (workflow_id, owner_id, step_name),
            ).fetchone()
            return self._row_to_step(row)

    def mark_step_completed(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        output_summary: dict[str, Any] | None = None,
        skipped: bool = False,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord:
        now_iso = (now or now_utc()).isoformat()
        status_val: WorkflowStepStatus = "skipped" if skipped else "completed"
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM workflow_runs WHERE id = ? AND owner_id = ? AND lease_token = ?;",
                (workflow_id, owner_id, lease_token),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease is no longer active.")
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = ?,
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    output_summary_json = ?,
                    completed_at = ?,
                    updated_at = ?
                WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;
                """,
                (
                    status_val,
                    json.dumps(output_summary or {}),
                    now_iso,
                    now_iso,
                    workflow_id,
                    owner_id,
                    step_name,
                ),
            )
            step_row = conn.execute(
                "SELECT * FROM workflow_steps WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;",
                (workflow_id, owner_id, step_name),
            ).fetchone()
            return self._row_to_step(step_row)

    def mark_step_failed(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        step_name: WorkflowStepName,
        lease_token: str,
        error_category: str,
        error_message: str | None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowStepRecord:
        now_iso = (now or now_utc()).isoformat()
        safe_msg = sanitize_workflow_error_message(error_message)
        with self._storage.transaction() as conn:
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'failed',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    last_error_category = ?,
                    last_error_message = ?,
                    updated_at = ?
                WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;
                """,
                (error_category[:64], safe_msg, now_iso, workflow_id, owner_id, step_name),
            )
            step_row = conn.execute(
                "SELECT * FROM workflow_steps WHERE workflow_id = ? AND owner_id = ? AND step_name = ?;",
                (workflow_id, owner_id, step_name),
            ).fetchone()
            return self._row_to_step(step_row)

    def complete_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'completed',
                    current_step = NULL,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    next_retry_at = NULL,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    result_summary_json = ?,
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (json.dumps(result_summary or {}), now_iso, now_iso, workflow_id, owner_id, lease_token),
            )
            if cur.rowcount != 1:
                raise DomainValidationError("Workflow lease mismatch when completing workflow.")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row)

    def yield_at_checkpoint(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        del principal
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'retrying',
                    next_retry_at = ?,
                    attempt_count = MAX(0, attempt_count - 1),
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    result_summary_json = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (now_iso, json.dumps(result_summary or {}), now_iso, workflow_id, owner_id, lease_token),
            )
            if cur.rowcount != 1:
                raise DomainValidationError("Workflow lease mismatch when yielding at checkpoint.")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row)

    def fail_or_schedule_retry(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        error_category: str,
        error_message: str | None,
        retryable: bool,
        retry_delay_seconds: float | None = None,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        current = now or now_utc()
        now_iso = current.isoformat()
        safe_msg = sanitize_workflow_error_message(error_message)
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ? AND lease_token = ?;",
                (workflow_id, owner_id, lease_token),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease mismatch on failure transition.")
            attempts = int(row["attempt_count"])
            max_attempts = int(row["max_attempts"])
            if retryable and attempts < max_attempts:
                delay = max(1.0, float(retry_delay_seconds or 15.0))
                next_retry_iso = (current + timedelta(seconds=delay)).isoformat()
                next_status: WorkflowStatus = "retrying"
                completed_iso = None
            elif retryable:
                next_retry_iso = None
                next_status = "dead_lettered"
                completed_iso = now_iso
            else:
                next_retry_iso = None
                next_status = "failed"
                completed_iso = now_iso

            conn.execute(
                """
                UPDATE workflow_runs
                SET status = ?,
                    next_retry_at = ?,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    last_error_category = ?,
                    last_error_message = ?,
                    result_summary_json = COALESCE(?, result_summary_json),
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (
                    next_status,
                    next_retry_iso,
                    error_category[:64],
                    safe_msg,
                    json.dumps(result_summary) if result_summary is not None else None,
                    completed_iso,
                    now_iso,
                    workflow_id,
                    owner_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, updated)

    def complete_cancelled(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'cancelled',
                    cancel_requested = 1,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    next_retry_at = NULL,
                    result_summary_json = COALESCE(?, result_summary_json),
                    completed_at = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (
                    json.dumps(result_summary) if result_summary is not None else None,
                    now_iso,
                    now_iso,
                    workflow_id,
                    owner_id,
                    lease_token,
                ),
            )
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'cancelled', lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                WHERE workflow_id = ? AND owner_id = ? AND status IN ('pending', 'running');
                """,
                (now_iso, workflow_id, owner_id),
            )
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row)

    def yield_at_checkpoint(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        lease_token: str,
        result_summary: dict[str, Any] | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        del principal
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'retrying',
                    next_retry_at = ?,
                    attempt_count = MAX(0, attempt_count - 1),
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    result_summary_json = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ? AND lease_token = ?;
                """,
                (now_iso, json.dumps(result_summary or {}), now_iso, workflow_id, owner_id, lease_token),
            )
            if cur.rowcount != 1:
                raise DomainValidationError("Workflow lease mismatch when yielding at checkpoint.")
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, row)

    def request_cancel(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Workflow run")
            status_val = row["status"]
            if status_val == "completed":
                raise DomainValidationError("Completed workflows cannot be cancelled.")
            if status_val in ("failed", "dead_lettered", "cancelled"):
                return self._hydrate_workflow(conn, row)
            lease_expired = row["lease_expires_at"] and str(row["lease_expires_at"]) <= now_iso
            if status_val in ("pending", "retrying") or lease_expired:
                conn.execute(
                    """
                    UPDATE workflow_runs
                    SET status = 'cancelled',
                        cancel_requested = 1,
                        next_retry_at = NULL,
                        lease_token = NULL,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        completed_at = ?,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (now_iso, now_iso, workflow_id, owner_id),
                )
                conn.execute(
                    """
                    UPDATE workflow_steps
                    SET status = 'cancelled', lease_token = NULL, lease_expires_at = NULL, updated_at = ?
                    WHERE workflow_id = ? AND owner_id = ? AND status IN ('pending', 'running');
                    """,
                    (now_iso, workflow_id, owner_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE workflow_runs
                    SET cancel_requested = 1, updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (now_iso, workflow_id, owner_id),
                )
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, updated)

    def retry_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        now_iso = (now or now_utc()).isoformat()
        with self._storage.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Workflow run")
            if row["status"] not in RETRYABLE_FROM_TERMINAL_STATUSES:
                raise DomainValidationError(
                    f"Only failed, dead-lettered, or cancelled workflows can be retried (current status: '{row['status']}')."
                )
            # Ensure no other active/completed run holds the same idempotency key.
            dup = conn.execute(
                """
                SELECT id FROM workflow_runs
                WHERE owner_id = ? AND idempotency_key = ? AND id != ?
                  AND status IN ('pending', 'running', 'retrying', 'completed')
                LIMIT 1;
                """,
                (owner_id, row["idempotency_key"], workflow_id),
            ).fetchone()
            if dup is not None:
                raise DomainValidationError(
                    "Another active or completed workflow already exists for this idempotency key."
                )
            conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'pending',
                    cancel_requested = 0,
                    next_retry_at = NULL,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    completed_at = NULL,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    max_attempts = CASE WHEN attempt_count >= max_attempts THEN attempt_count + 1 ELSE max_attempts END,
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (now_iso, workflow_id, owner_id),
            )
            # Keep completed/skipped steps intact; reset failed/running/cancelled steps so retry resumes cleanly.
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'pending',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    updated_at = ?
                WHERE workflow_id = ? AND owner_id = ? AND status IN ('failed', 'running', 'cancelled');
                """,
                (now_iso, workflow_id, owner_id),
            )
            updated = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = ? AND owner_id = ?;",
                (workflow_id, owner_id),
            ).fetchone()
            return self._hydrate_workflow(conn, updated)

    def list_due_discovery_sources(
        self,
        *,
        now: datetime | None = None,
        limit: int = 25,
    ) -> list[DueDiscoverySourceRef]:
        current = now or now_utc()
        with self._storage.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, owner_id, poll_interval_seconds, last_run_at
                FROM discovery_sources
                WHERE enabled = 1
                ORDER BY last_run_at ASC;
                """
            ).fetchall()
        due: list[DueDiscoverySourceRef] = []
        for r in rows:
            last_raw = r["last_run_at"]
            is_due = False
            if last_raw is None:
                is_due = True
            else:
                parsed = datetime.fromisoformat(str(last_raw).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                if (current - parsed).total_seconds() >= int(r["poll_interval_seconds"]):
                    is_due = True
            if is_due:
                due.append(
                    DueDiscoverySourceRef(
                        tenant_id=str(r["owner_id"]),
                        source_id=str(r["id"]),
                        poll_interval_seconds=int(r["poll_interval_seconds"]),
                        last_run_at=last_raw,
                    )
                )
                if len(due) >= limit:
                    break
        return due

    def list_claimable_workflow_tenants(
        self,
        *,
        now: datetime | None = None,
        limit: int = 20,
    ) -> list[ClaimableWorkflowRef]:
        now_iso = (now or now_utc()).isoformat()
        bounded = max(1, min(int(limit), 100))
        with self._storage.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, owner_id FROM workflow_runs
                WHERE cancel_requested = 0
                  AND (
                      (status IN ('pending', 'retrying') AND (next_retry_at IS NULL OR next_retry_at <= ?))
                      OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?)
                  )
                ORDER BY CASE WHEN status = 'running' THEN 0 ELSE 1 END ASC, created_at ASC
                LIMIT ?;
                """,
                (now_iso, now_iso, bounded),
            ).fetchall()
        return [
            ClaimableWorkflowRef(workflow_id=str(r["id"]), tenant_id=str(r["owner_id"]))
            for r in rows
        ]
