"""Hosted PostgreSQL repository for durable workflow runs, steps, leases, and cron dispatch."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

import psycopg

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    optional_dt_to_iso,
    parse_optional_uuid,
    parse_uuid,
)
from pursue_api.persistence.workflow_repository import (
    RETRYABLE_FROM_TERMINAL_STATUSES,
    ClaimableWorkflowRef,
    DueDiscoverySourceRef,
    WorkflowKind,
    WorkflowRunRecord,
    WorkflowStatus,
    WorkflowStepName,
    WorkflowStepRecord,
    WorkflowStepStatus,
    WorkflowTriggerType,
    now_utc,
    sanitize_workflow_error_message,
    validate_workflow_input_refs,
)


class PostgresWorkflowRepository(PostgresTenantRepositoryBase):
    """PostgreSQL-backed queue using FORCE RLS, FOR UPDATE SKIP LOCKED, and short lease transactions."""

    @staticmethod
    def _row_to_step(row: dict[str, Any]) -> WorkflowStepRecord:
        return WorkflowStepRecord(
            step_id=str(row["id"]),
            workflow_id=str(row["workflow_id"]),
            owner_id=str(row["tenant_id"]),
            step_name=row["step_name"],
            step_order=int(row["step_order"]),
            status=row["status"],
            attempt_count=int(row["attempt_count"]),
            lease_token=str(row["lease_token"]) if row.get("lease_token") is not None else None,
            lease_expires_at=optional_dt_to_iso(row.get("lease_expires_at")),
            last_error_category=row.get("last_error_category"),
            last_error_message=row.get("last_error_message"),
            output_summary=dict(row.get("output_summary_json") or {}),
            started_at=optional_dt_to_iso(row.get("started_at")),
            completed_at=optional_dt_to_iso(row.get("completed_at")),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _hydrate_workflow(
        self, conn: Any, row: dict[str, Any], *, deduplicated: bool = False
    ) -> WorkflowRunRecord:
        step_rows = conn.execute(
            """
            SELECT * FROM workflow_steps
            WHERE workflow_id = %s AND tenant_id = %s
            ORDER BY step_order ASC;
            """,
            (row["id"], row["tenant_id"]),
        ).fetchall()
        return WorkflowRunRecord(
            workflow_id=str(row["id"]),
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]) if row.get("profile_id") is not None else None,
            workflow_kind=row["workflow_kind"],
            idempotency_key=str(row["idempotency_key"]),
            trigger_type=row["trigger_type"],
            status=row["status"],
            current_step=row.get("current_step"),
            attempt_count=int(row["attempt_count"]),
            max_attempts=int(row["max_attempts"]),
            next_retry_at=optional_dt_to_iso(row.get("next_retry_at")),
            lease_owner=row.get("lease_owner"),
            lease_token=str(row["lease_token"]) if row.get("lease_token") is not None else None,
            lease_expires_at=optional_dt_to_iso(row.get("lease_expires_at")),
            heartbeat_at=optional_dt_to_iso(row.get("heartbeat_at")),
            last_error_category=row.get("last_error_category"),
            last_error_message=row.get("last_error_message"),
            input_refs=dict(row.get("input_refs_json") or {}),
            result_summary=dict(row.get("result_summary_json") or {}),
            cancel_requested=bool(row["cancel_requested"]),
            created_at=dt_to_iso(row["created_at"]),
            started_at=optional_dt_to_iso(row.get("started_at")),
            completed_at=optional_dt_to_iso(row.get("completed_at")),
            updated_at=dt_to_iso(row["updated_at"]),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        safe_refs = validate_workflow_input_refs(input_refs)
        profile_uuid = parse_optional_uuid(profile_id, resource="Profile")
        current = now_utc()
        wf_uuid = uuid.uuid4()

        with self._storage.tenant_transaction(resolved) as conn:
            existing = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE tenant_id = %s AND idempotency_key = %s
                  AND status IN ('pending', 'running', 'retrying', 'completed')
                LIMIT 1;
                """,
                (resolved.tenant_id, idempotency_key),
            ).fetchone()
            if existing is not None:
                return self._hydrate_workflow(conn, existing, deduplicated=True)

            try:
                with conn.transaction():
                    conn.execute(
                        """
                        INSERT INTO workflow_runs (
                            id, tenant_id, profile_id, workflow_kind, idempotency_key,
                            trigger_type, status, current_step, attempt_count, max_attempts,
                            input_refs_json, result_summary_json, cancel_requested,
                            created_at, updated_at
                        )
                        VALUES (
                            %s, %s, %s, %s, %s,
                            %s, 'pending', NULL, 0, %s,
                            %s::jsonb, '{}'::jsonb, FALSE,
                            %s, %s
                        );
                        """,
                        (
                            wf_uuid,
                            resolved.tenant_id,
                            profile_uuid,
                            workflow_kind,
                            idempotency_key,
                            trigger_type,
                            max_attempts,
                            json.dumps(safe_refs),
                            current,
                            current,
                        ),
                    )
                    for idx, step_name in enumerate(step_names, start=1):
                        conn.execute(
                            """
                            INSERT INTO workflow_steps (
                                id, tenant_id, workflow_id, step_name, step_order,
                                status, attempt_count, output_summary_json, updated_at
                            )
                            VALUES (%s, %s, %s, %s, %s, 'pending', 0, '{}'::jsonb, %s);
                            """,
                            (uuid.uuid4(), resolved.tenant_id, wf_uuid, step_name, idx, current),
                        )
            except psycopg.errors.UniqueViolation:
                existing_race = conn.execute(
                    """
                    SELECT * FROM workflow_runs
                    WHERE tenant_id = %s AND idempotency_key = %s
                      AND status IN ('pending', 'running', 'retrying', 'completed')
                    LIMIT 1;
                    """,
                    (resolved.tenant_id, idempotency_key),
                ).fetchone()
                if existing_race is not None:
                    return self._hydrate_workflow(conn, existing_race, deduplicated=True)
                raise

            inserted = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = %s AND tenant_id = %s;",
                (wf_uuid, resolved.tenant_id),
            ).fetchone()
            return self._hydrate_workflow(conn, inserted, deduplicated=False)

    def get_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = %s AND tenant_id = %s;",
                (wf_uuid, resolved.tenant_id),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        clauses = ["tenant_id = %s"]
        params: list[Any] = [resolved.tenant_id]
        if status is not None:
            clauses.append("status = %s")
            params.append(status)
        if workflow_kind is not None:
            clauses.append("workflow_kind = %s")
            params.append(workflow_kind)
        if profile_id is not None:
            clauses.append("profile_id = %s")
            params.append(parse_uuid(profile_id, resource="Profile"))
        if source_id is not None:
            clauses.append("input_refs_json->>'source_id' = %s")
            params.append(source_id)
        bounded = max(1, min(int(limit), 100))
        where_sql = " AND ".join(clauses)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE {where_sql}
                ORDER BY created_at DESC, id DESC
                LIMIT %s;
                """,
                (*params, bounded),
            ).fetchall()
            return [self._hydrate_workflow(conn, r) for r in rows]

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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        current = now or now_utc()
        lease_exp = current + timedelta(seconds=lease_seconds)
        lease_tok = uuid.uuid4()
        wf_uuid = parse_optional_uuid(workflow_id, resource="Workflow run")

        with self._storage.tenant_transaction(resolved) as conn:
            id_filter = "AND id = %s" if wf_uuid is not None else ""
            params: list[Any] = [resolved.tenant_id]
            if wf_uuid is not None:
                params.append(wf_uuid)
            params.extend([current, current])
            row = conn.execute(
                f"""
                SELECT * FROM workflow_runs
                WHERE tenant_id = %s
                  {id_filter}
                  AND cancel_requested = FALSE
                  AND (
                      (status IN ('pending', 'retrying') AND (next_retry_at IS NULL OR next_retry_at <= %s))
                      OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at <= %s)
                  )
                ORDER BY CASE WHEN status = 'running' THEN 0 ELSE 1 END ASC, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1;
                """,
                tuple(params),
            ).fetchone()
            if row is None:
                return None

            updated = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    lease_owner = %s,
                    lease_token = %s,
                    lease_expires_at = %s,
                    heartbeat_at = %s,
                    started_at = COALESCE(started_at, %s),
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s
                RETURNING *;
                """,
                (
                    worker_id,
                    lease_tok,
                    lease_exp,
                    current,
                    current,
                    current,
                    row["id"],
                    resolved.tenant_id,
                ),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        lease_exp = current + timedelta(seconds=lease_seconds)

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE workflow_runs
                SET lease_expires_at = %s,
                    heartbeat_at = %s,
                    current_step = COALESCE(%s, current_step),
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s AND status = 'running'
                RETURNING id;
                """,
                (
                    lease_exp,
                    current,
                    current_step,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    tok_uuid,
                ),
            ).fetchone()
            return row is not None

    def is_cancel_requested(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT cancel_requested, status FROM workflow_runs WHERE id = %s AND tenant_id = %s;",
                (wf_uuid, resolved.tenant_id),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        safe_updates = validate_workflow_input_refs(updates)
        current = now_utc()

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE workflow_runs
                SET input_refs_json = input_refs_json || %s::jsonb,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s
                RETURNING *;
                """,
                (json.dumps(safe_updates), current, wf_uuid, resolved.tenant_id, tok_uuid),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease expired or mismatched.")
            return self._hydrate_workflow(conn, row)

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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        lease_exp = current + timedelta(seconds=lease_seconds)

        with self._storage.tenant_transaction(resolved) as conn:
            wf_row = conn.execute(
                """
                UPDATE workflow_runs
                SET current_step = %s,
                    lease_expires_at = %s,
                    heartbeat_at = %s,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s AND status = 'running'
                RETURNING id;
                """,
                (step_name, lease_exp, current, current, wf_uuid, resolved.tenant_id, tok_uuid),
            ).fetchone()
            if wf_row is None:
                raise DomainValidationError("Workflow lease is no longer active.")

            step_row = conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'running',
                    attempt_count = attempt_count + 1,
                    lease_token = %s,
                    lease_expires_at = %s,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    started_at = COALESCE(started_at, %s),
                    updated_at = %s
                WHERE workflow_id = %s AND tenant_id = %s AND step_name = %s
                RETURNING *;
                """,
                (tok_uuid, lease_exp, current, current, wf_uuid, resolved.tenant_id, step_name),
            ).fetchone()
            return self._row_to_step(step_row)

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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        status_val: WorkflowStepStatus = "skipped" if skipped else "completed"

        with self._storage.tenant_transaction(resolved) as conn:
            wf_row = conn.execute(
                "SELECT id FROM workflow_runs WHERE id = %s AND tenant_id = %s AND lease_token = %s;",
                (wf_uuid, resolved.tenant_id, tok_uuid),
            ).fetchone()
            if wf_row is None:
                raise DomainValidationError("Workflow lease is no longer active.")

            step_row = conn.execute(
                """
                UPDATE workflow_steps
                SET status = %s,
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    output_summary_json = %s::jsonb,
                    completed_at = %s,
                    updated_at = %s
                WHERE workflow_id = %s AND tenant_id = %s AND step_name = %s
                RETURNING *;
                """,
                (
                    status_val,
                    json.dumps(output_summary or {}),
                    current,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    step_name,
                ),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        safe_msg = sanitize_workflow_error_message(error_message)

        with self._storage.tenant_transaction(resolved) as conn:
            step_row = conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'failed',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    last_error_category = %s,
                    last_error_message = %s,
                    updated_at = %s
                WHERE workflow_id = %s AND tenant_id = %s AND step_name = %s
                RETURNING *;
                """,
                (
                    error_category[:64],
                    safe_msg,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    step_name,
                ),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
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
                    result_summary_json = %s::jsonb,
                    completed_at = %s,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s
                RETURNING *;
                """,
                (
                    json.dumps(result_summary or {}),
                    current,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    tok_uuid,
                ),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease mismatch when completing workflow.")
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'retrying',
                    next_retry_at = %s,
                    attempt_count = GREATEST(0, attempt_count - 1),
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    result_summary_json = COALESCE(%s::jsonb, result_summary_json),
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s
                RETURNING *;
                """,
                (
                    current,
                    json.dumps(result_summary) if result_summary is not None else None,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    tok_uuid,
                ),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease mismatch when yielding at checkpoint.")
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()
        safe_msg = sanitize_workflow_error_message(error_message)

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT * FROM workflow_runs
                WHERE id = %s AND tenant_id = %s AND lease_token = %s
                FOR UPDATE;
                """,
                (wf_uuid, resolved.tenant_id, tok_uuid),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease mismatch on failure transition.")

            attempts = int(row["attempt_count"])
            max_attempts = int(row["max_attempts"])
            if retryable and attempts < max_attempts:
                delay = max(1.0, float(retry_delay_seconds or 15.0))
                next_retry_dt: datetime | None = current + timedelta(seconds=delay)
                next_status: WorkflowStatus = "retrying"
                completed_dt: datetime | None = None
            elif retryable:
                next_retry_dt = None
                next_status = "dead_lettered"
                completed_dt = current
            else:
                next_retry_dt = None
                next_status = "failed"
                completed_dt = current

            updated = conn.execute(
                """
                UPDATE workflow_runs
                SET status = %s,
                    next_retry_at = %s,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    last_error_category = %s,
                    last_error_message = %s,
                    result_summary_json = COALESCE(%s::jsonb, result_summary_json),
                    completed_at = %s,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s
                RETURNING *;
                """,
                (
                    next_status,
                    next_retry_dt,
                    error_category[:64],
                    safe_msg,
                    json.dumps(result_summary) if result_summary is not None else None,
                    completed_dt,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                ),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        tok_uuid = parse_uuid(lease_token, resource="Workflow lease")
        current = now or now_utc()

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'cancelled',
                    cancel_requested = TRUE,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    next_retry_at = NULL,
                    result_summary_json = COALESCE(%s::jsonb, result_summary_json),
                    completed_at = %s,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s AND lease_token = %s
                RETURNING *;
                """,
                (
                    json.dumps(result_summary) if result_summary is not None else None,
                    current,
                    current,
                    wf_uuid,
                    resolved.tenant_id,
                    tok_uuid,
                ),
            ).fetchone()
            if row is None:
                raise DomainValidationError("Workflow lease mismatch on cancel transition.")
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'cancelled', lease_token = NULL, lease_expires_at = NULL, updated_at = %s
                WHERE workflow_id = %s AND tenant_id = %s AND status IN ('pending', 'running');
                """,
                (current, wf_uuid, resolved.tenant_id),
            )
            return self._hydrate_workflow(conn, row)

    def request_cancel(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        current = now or now_utc()

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = %s AND tenant_id = %s FOR UPDATE;",
                (wf_uuid, resolved.tenant_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Workflow run")
            status_val = row["status"]
            if status_val == "completed":
                raise DomainValidationError("Completed workflows cannot be cancelled.")
            if status_val in ("failed", "dead_lettered", "cancelled"):
                return self._hydrate_workflow(conn, row)
            lease_exp = row.get("lease_expires_at")
            lease_expired = lease_exp is not None and lease_exp <= current
            if status_val in ("pending", "retrying") or lease_expired:
                updated = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET status = 'cancelled',
                        cancel_requested = TRUE,
                        next_retry_at = NULL,
                        lease_token = NULL,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        completed_at = %s,
                        updated_at = %s
                    WHERE id = %s AND tenant_id = %s
                    RETURNING *;
                    """,
                    (current, current, wf_uuid, resolved.tenant_id),
                ).fetchone()
                conn.execute(
                    """
                    UPDATE workflow_steps
                    SET status = 'cancelled', lease_token = NULL, lease_expires_at = NULL, updated_at = %s
                    WHERE workflow_id = %s AND tenant_id = %s AND status IN ('pending', 'running');
                    """,
                    (current, wf_uuid, resolved.tenant_id),
                )
            else:
                updated = conn.execute(
                    """
                    UPDATE workflow_runs
                    SET cancel_requested = TRUE, updated_at = %s
                    WHERE id = %s AND tenant_id = %s
                    RETURNING *;
                    """,
                    (current, wf_uuid, resolved.tenant_id),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        wf_uuid = parse_uuid(workflow_id, resource="Workflow run")
        current = now or now_utc()

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM workflow_runs WHERE id = %s AND tenant_id = %s FOR UPDATE;",
                (wf_uuid, resolved.tenant_id),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Workflow run")
            if row["status"] not in RETRYABLE_FROM_TERMINAL_STATUSES:
                raise DomainValidationError(
                    f"Only failed, dead-lettered, or cancelled workflows can be retried (current status: '{row['status']}')."
                )
            dup = conn.execute(
                """
                SELECT id FROM workflow_runs
                WHERE tenant_id = %s AND idempotency_key = %s AND id != %s
                  AND status IN ('pending', 'running', 'retrying', 'completed')
                LIMIT 1;
                """,
                (resolved.tenant_id, row["idempotency_key"], wf_uuid),
            ).fetchone()
            if dup is not None:
                raise DomainValidationError(
                    "Another active or completed workflow already exists for this idempotency key."
                )

            updated = conn.execute(
                """
                UPDATE workflow_runs
                SET status = 'pending',
                    cancel_requested = FALSE,
                    next_retry_at = NULL,
                    lease_token = NULL,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    completed_at = NULL,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    max_attempts = CASE WHEN attempt_count >= max_attempts THEN attempt_count + 1 ELSE max_attempts END,
                    updated_at = %s
                WHERE id = %s AND tenant_id = %s
                RETURNING *;
                """,
                (current, wf_uuid, resolved.tenant_id),
            ).fetchone()
            conn.execute(
                """
                UPDATE workflow_steps
                SET status = 'pending',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    last_error_category = NULL,
                    last_error_message = NULL,
                    updated_at = %s
                WHERE workflow_id = %s AND tenant_id = %s AND status IN ('failed', 'running', 'cancelled');
                """,
                (current, wf_uuid, resolved.tenant_id),
            )
            return self._hydrate_workflow(conn, updated)

    def list_due_discovery_sources(
        self,
        *,
        now: datetime | None = None,
        limit: int = 25,
    ) -> list[DueDiscoverySourceRef]:
        current = now or now_utc()
        bounded = max(1, min(int(limit), 100))
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM pub_list_due_discovery_sources(%s, %s);",
                (current, bounded),
            ).fetchall()
        return [
            DueDiscoverySourceRef(
                tenant_id=str(r["tenant_id"]),
                source_id=str(r["source_id"]),
                poll_interval_seconds=int(r["poll_interval_seconds"]),
                last_run_at=optional_dt_to_iso(r.get("last_run_at")),
            )
            for r in rows
        ]

    def list_claimable_workflow_tenants(
        self,
        *,
        now: datetime | None = None,
        limit: int = 20,
    ) -> list[ClaimableWorkflowRef]:
        current = now or now_utc()
        bounded = max(1, min(int(limit), 100))
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                "SELECT * FROM pub_list_claimable_workflow_tenants(%s, %s);",
                (current, bounded),
            ).fetchall()
        return [
            ClaimableWorkflowRef(
                workflow_id=str(r["workflow_id"]),
                tenant_id=str(r["tenant_id"]),
            )
            for r in rows
        ]
