"""Durable workflow orchestration engine, retry/backoff policy, and cron dispatcher."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.core.exceptions import (
    ConsentRequiredError,
    DomainValidationError,
    InvalidTenantPrincipalError,
    ObjectStorageUnavailableError,
    PursueError,
    ResourceNotFoundError,
    SourceFetchError,
    UnsafeSourceURLError,
)
from pursue_api.core.principal import TrustedTenantPrincipal, current_tenant_principal_ctx
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.consent import AIConsentService, ConsentPurpose
from pursue_api.domain.coordinator import CareerCoordinator
from pursue_api.domain.decision_service import OpportunityDecisionService
from pursue_api.domain.discovery import CrawlTriggerType
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.persistence.workflow_repository import (
    ClaimableWorkflowRef,
    DueDiscoverySourceRef,
    WorkflowKind,
    WorkflowRepository,
    WorkflowRunRecord,
    WorkflowStatus,
    WorkflowStepName,
    WorkflowTriggerType,
    now_utc,
)

logger = logging.getLogger("pursue_api.domain.workflows")

WORKFLOW_STEP_PLANS: dict[WorkflowKind, list[WorkflowStepName]] = {
    "discovery_crawl_pipeline": [
        "discovery_crawl",
        "job_observation",
        "employer_resolution_research",
        "vacancy_verification",
        "relevance_evaluation",
        "opportunity_decisions",
    ],
    "scheduled_discovery_tick": [
        "discovery_crawl",
        "job_observation",
        "employer_resolution_research",
        "vacancy_verification",
        "relevance_evaluation",
        "opportunity_decisions",
    ],
    "post_discovery_pipeline": [
        "employer_resolution_research",
        "vacancy_verification",
        "relevance_evaluation",
        "opportunity_decisions",
    ],
    "action_queue_refresh": [
        "vacancy_verification",
        "relevance_evaluation",
        "action_queue_refresh",
    ],
    "opportunity_refresh": [
        "vacancy_verification",
        "relevance_evaluation",
        "opportunity_decisions",
    ],
    "account_deletion": [
        "revoke_sessions",
        "revoke_keys",
        "delete_storage_objects",
        "purge_tenant_records",
    ],
    "maintenance_cleanup": [
        "cleanup_expired_sessions",
        "cleanup_preview_tokens",
        "cleanup_abandoned_uploads",
        "cleanup_ephemeral_objects",
        "cleanup_deletion_retries",
    ],
}

_NON_RETRYABLE_ERROR_CODES = frozenset(
    {
        "domain_validation_error",
        "validation_error",
        "resource_not_found",
        "unsafe_source_url",
        "consent_required",
        "consent_grant_missing",
        "consent_revoked",
        "consent_expired",
        "consent_scope_mismatch",
        "invalid_tenant_principal",
        "missing_tenant_context",
    }
)


def compute_retry_backoff_seconds(
    attempt_count: int,
    *,
    base_seconds: float = 15.0,
    max_seconds: float = 900.0,
    jitter_ratio: float = 0.25,
) -> float:
    """Compute bounded exponential backoff with symmetric jitter."""
    exponent = max(0, int(attempt_count) - 1)
    raw = min(float(max_seconds), float(base_seconds) * (2**exponent))
    if jitter_ratio <= 0:
        return round(raw, 2)
    low = max(1.0, raw * (1.0 - jitter_ratio))
    high = min(float(max_seconds), raw * (1.0 + jitter_ratio))
    return round(random.uniform(low, max(low, high)), 2)


def classify_workflow_error(exc: Exception) -> tuple[str, bool]:
    """Return `(error_category, retryable)` cleanly without leaking internals."""
    if isinstance(exc, ConsentRequiredError):
        return (exc.code or "consent_required", False)
    if isinstance(
        exc,
        (
            DomainValidationError,
            ResourceNotFoundError,
            UnsafeSourceURLError,
            InvalidTenantPrincipalError,
        ),
    ):
        return (getattr(exc, "code", type(exc).__name__.lower()), False)
    if isinstance(
        exc,
        (
            SourceFetchError,
            ObjectStorageUnavailableError,
            TimeoutError,
            asyncio.TimeoutError,
            OSError,
        ),
    ):
        return (getattr(exc, "code", type(exc).__name__.lower()), True)
    if isinstance(exc, PursueError):
        retryable = exc.code not in _NON_RETRYABLE_ERROR_CODES and exc.status_code >= 500
        return (exc.code, retryable)
    return (type(exc).__name__.lower(), True)


class WorkflowExecutionResult(BaseModel):
    """Summary of claiming and executing a workflow slice."""

    model_config = ConfigDict(extra="forbid")

    claimed: bool
    workflow: WorkflowRunRecord | None = None
    executed_steps: list[str] = Field(default_factory=list)
    skipped_completed_steps: list[str] = Field(default_factory=list)
    partial_warnings: list[str] = Field(default_factory=list)


class CronTickResult(BaseModel):
    """Structured non-PII summary of one bounded serverless cron invocation."""

    model_config = ConfigDict(extra="forbid")

    triggered_at: str
    due_sources_found: int = 0
    enqueued_scheduled_runs: int = 0
    deduplicated_scheduled_runs: int = 0
    claimable_found: int = 0
    runs_claimed: int = 0
    runs_completed: int = 0
    runs_retrying: int = 0
    runs_dead_lettered: int = 0
    runs_failed: int = 0
    runs_cancelled: int = 0
    run_ids: list[str] = Field(default_factory=list)


@runtime_checkable
class WorkflowBackend(Protocol):
    """Provider-neutral durable workflow backend contract."""

    def enqueue(
        self,
        *,
        owner_id: str,
        profile_id: str | None,
        workflow_kind: WorkflowKind,
        idempotency_key: str,
        trigger_type: WorkflowTriggerType,
        input_refs: dict[str, Any] | None = None,
        max_attempts: int | None = None,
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

    def retry_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    def cancel_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord: ...

    async def process_workflow_by_id(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        worker_id: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowExecutionResult: ...

    async def run_cron_tick(
        self,
        *,
        worker_id: str | None = None,
        max_runs: int | None = None,
        time_budget_seconds: float | None = None,
        now: datetime | None = None,
    ) -> CronTickResult: ...


class DurableWorkflowEngine:
    """PostgreSQL/SQLCipher durable workflow runner preserving step checkpoints and strict tenant isolation."""

    def __init__(
        self,
        *,
        repository: WorkflowRepository,
        candidate_service: CandidateProfileService,
        discovery_service: DiscoveryService,
        employer_service: EmployerIntelligenceService,
        relevance_service: RelevanceService,
        decision_service: OpportunityDecisionService,
        coordinator: CareerCoordinator,
        consent_service: AIConsentService | None = None,
        account_deletion_service: Any | None = None,
        cleanup_service: Any | None = None,
        is_postgres_mode: bool = False,
        lease_seconds: int = 120,
        max_attempts: int = 3,
        backoff_base_seconds: float = 15.0,
        backoff_max_seconds: float = 900.0,
        cron_batch_size: int = 10,
        step_budget_seconds: float = 45.0,
        invocation_budget_seconds: float = 210.0,
    ) -> None:
        self._repository = repository
        self._candidate_service = candidate_service
        self._discovery_service = discovery_service
        self._employer_service = employer_service
        self._relevance_service = relevance_service
        self._decision_service = decision_service
        self._coordinator = coordinator
        self._consent_service = consent_service
        self._deletion_service = account_deletion_service
        self._cleanup_service = cleanup_service
        self._is_postgres_mode = is_postgres_mode
        self._lease_seconds = lease_seconds
        self._max_attempts = max_attempts
        self._backoff_base_seconds = backoff_base_seconds
        self._backoff_max_seconds = backoff_max_seconds
        self._cron_batch_size = cron_batch_size
        self._step_budget_seconds = step_budget_seconds
        self._invocation_budget_seconds = max(5.0, float(invocation_budget_seconds))

    def set_maintenance_services(
        self,
        *,
        account_deletion_service: Any | None = None,
        cleanup_service: Any | None = None,
    ) -> None:
        self._deletion_service = account_deletion_service
        self._cleanup_service = cleanup_service

    @staticmethod
    def build_post_discovery_idempotency_key(crawl_run_id: str) -> str:
        return f"post_discovery:{crawl_run_id}"

    @staticmethod
    def build_scheduled_crawl_idempotency_key(
        source_id: str,
        *,
        poll_interval_seconds: int,
        now: datetime,
    ) -> str:
        interval = max(60, int(poll_interval_seconds))
        bucket = math.floor(now.timestamp() / interval)
        return f"scheduled_crawl:{source_id}:{bucket}"

    @staticmethod
    def build_opportunity_refresh_idempotency_key(
        profile_id: str, job_id: str, *, nonce: str | None = None
    ) -> str:
        suffix = f":{nonce}" if nonce else ""
        return f"opportunity_refresh:{profile_id}:{job_id}{suffix}"

    def _resolve_principal(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
        actor_id: str = "system:workflow_runner",
        auth_source: str = "worker_job",
    ) -> TrustedTenantPrincipal | None:
        if not self._is_postgres_mode:
            return principal
        if principal is not None:
            if str(principal.tenant_id) != owner_id:
                raise InvalidTenantPrincipalError("Tenant principal owner mismatch.")
            return principal
        return TrustedTenantPrincipal.from_trusted_uuid(
            owner_id, actor_id=actor_id, auth_source=auth_source  # type: ignore[arg-type]
        )

    @contextmanager
    def _scoped_principal(
        self, principal: TrustedTenantPrincipal | None
    ) -> Iterator[None]:
        token = current_tenant_principal_ctx.set(principal)
        try:
            yield
        finally:
            current_tenant_principal_ctx.reset(token)

    def enqueue(
        self,
        *,
        owner_id: str,
        profile_id: str | None,
        workflow_kind: WorkflowKind,
        idempotency_key: str,
        trigger_type: WorkflowTriggerType,
        input_refs: dict[str, Any] | None = None,
        max_attempts: int | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        steps = list(WORKFLOW_STEP_PLANS[workflow_kind])
        with self._scoped_principal(resolved):
            return self._repository.enqueue_workflow(
                owner_id=owner_id,
                profile_id=profile_id,
                workflow_kind=workflow_kind,
                idempotency_key=idempotency_key,
                trigger_type=trigger_type,
                step_names=steps,
                input_refs=input_refs,
                max_attempts=max_attempts or self._max_attempts,
                principal=resolved,
            )

    def get_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord | None:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        with self._scoped_principal(resolved):
            return self._repository.get_workflow(
                workflow_id=workflow_id, owner_id=owner_id, principal=resolved
            )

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
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        with self._scoped_principal(resolved):
            return self._repository.list_workflows(
                owner_id=owner_id,
                status=status,
                workflow_kind=workflow_kind,
                source_id=source_id,
                profile_id=profile_id,
                limit=limit,
                principal=resolved,
            )

    def retry_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        with self._scoped_principal(resolved):
            return self._repository.retry_workflow(
                workflow_id=workflow_id, owner_id=owner_id, principal=resolved
            )

    def cancel_workflow(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowRunRecord:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        with self._scoped_principal(resolved):
            return self._repository.request_cancel(
                workflow_id=workflow_id, owner_id=owner_id, principal=resolved
            )

    def _validate_runtime_ai_consent_if_configured(
        self,
        *,
        workflow: WorkflowRunRecord,
        principal: TrustedTenantPrincipal | None,
    ) -> None:
        purpose_raw = workflow.input_refs.get("require_ai_consent_purpose")
        if not purpose_raw or self._consent_service is None:
            return
        purpose: ConsentPurpose = str(purpose_raw)  # type: ignore[assignment]
        check = self._consent_service.evaluate_operation_consent(
            owner_id=workflow.owner_id,
            consent_purpose=purpose,
            provider="gemini",
            model_tier="primary",
            model_id="gemini-2.5-flash",
            required_categories=[],
            requires_document_content=False,
            principal=principal,
        )
        if not check.satisfied:
            raise ConsentRequiredError(
                check.reason_message
                or f"External AI consent '{check.reason_code or 'revoked'}' denied execution."
            )

    async def process_workflow_by_id(
        self,
        *,
        workflow_id: str,
        owner_id: str,
        worker_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowExecutionResult:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        effective_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        with self._scoped_principal(resolved):
            claimed = self._repository.claim_next_workflow(
                owner_id=owner_id,
                worker_id=effective_worker,
                lease_seconds=self._lease_seconds,
                workflow_id=workflow_id,
                now=now,
                principal=resolved,
            )
            if claimed is None:
                return WorkflowExecutionResult(claimed=False, workflow=None)
            return await self._execute_claimed(claimed=claimed, principal=resolved)

    async def process_next_for_owner(
        self,
        *,
        owner_id: str,
        worker_id: str | None = None,
        now: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> WorkflowExecutionResult:
        resolved = self._resolve_principal(owner_id=owner_id, principal=principal)
        effective_worker = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
        with self._scoped_principal(resolved):
            claimed = self._repository.claim_next_workflow(
                owner_id=owner_id,
                worker_id=effective_worker,
                lease_seconds=self._lease_seconds,
                workflow_id=None,
                now=now,
                principal=resolved,
            )
            if claimed is None:
                return WorkflowExecutionResult(claimed=False, workflow=None)
            return await self._execute_claimed(claimed=claimed, principal=resolved)

    async def _execute_claimed(
        self,
        *,
        claimed: WorkflowRunRecord,
        principal: TrustedTenantPrincipal | None,
    ) -> WorkflowExecutionResult:
        lease_token = claimed.lease_token
        if not lease_token:
            raise DomainValidationError("Claimed workflow is missing an active lease token.")

        executed_steps: list[str] = []
        skipped_completed: list[str] = []
        partial_warnings: list[str] = []
        ctx: dict[str, Any] = dict(claimed.input_refs)
        summary_acc: dict[str, Any] = dict(claimed.result_summary)
        invocation_deadline = time.monotonic() + self._invocation_budget_seconds

        # Hydrate context from any previously completed steps so resume skips duplicate work cleanly.
        for prev_step in claimed.steps:
            if prev_step.status in ("completed", "skipped"):
                skipped_completed.append(prev_step.step_name)
                if prev_step.output_summary:
                    for key in ("crawl_run_id", "crawl_status", "jobs_seen", "jobs_new"):
                        if key in prev_step.output_summary:
                            ctx.setdefault(key, prev_step.output_summary[key])
                    if "affected_job_ids" in prev_step.output_summary:
                        ctx.setdefault(
                            "affected_job_ids",
                            list(prev_step.output_summary["affected_job_ids"]),
                        )
                    if "skip_downstream" in prev_step.output_summary:
                        ctx["skip_downstream"] = bool(
                            prev_step.output_summary["skip_downstream"]
                        )
                    summary_acc[prev_step.step_name] = prev_step.output_summary

        for step in claimed.steps:
            if step.status in ("completed", "skipped"):
                continue

            if executed_steps and time.monotonic() >= invocation_deadline:
                if partial_warnings:
                    summary_acc["warnings"] = partial_warnings[:20]
                yielded = self._repository.yield_at_checkpoint(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    lease_token=lease_token,
                    result_summary=summary_acc,
                    principal=principal,
                )
                return WorkflowExecutionResult(
                    claimed=True,
                    workflow=yielded,
                    executed_steps=executed_steps,
                    skipped_completed_steps=skipped_completed,
                    partial_warnings=partial_warnings,
                )

            if self._repository.is_cancel_requested(
                workflow_id=claimed.workflow_id,
                owner_id=claimed.owner_id,
                principal=principal,
            ):
                cancelled = self._repository.complete_cancelled(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    lease_token=lease_token,
                    result_summary=summary_acc,
                    principal=principal,
                )
                return WorkflowExecutionResult(
                    claimed=True,
                    workflow=cancelled,
                    executed_steps=executed_steps,
                    skipped_completed_steps=skipped_completed,
                    partial_warnings=partial_warnings,
                )

            if ctx.get("skip_downstream") is True and step.step_name in (
                "employer_resolution_research",
                "vacancy_verification",
                "relevance_evaluation",
                "opportunity_decisions",
            ):
                self._repository.mark_step_completed(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    step_name=step.step_name,
                    lease_token=lease_token,
                    output_summary={"skipped_reason": "no_delta_changes_and_fresh"},
                    skipped=True,
                    principal=principal,
                )
                skipped_completed.append(step.step_name)
                continue

            try:
                self._validate_runtime_ai_consent_if_configured(
                    workflow=claimed, principal=principal
                )
                self._repository.mark_step_started(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    step_name=step.step_name,
                    lease_token=lease_token,
                    lease_seconds=self._lease_seconds,
                    principal=principal,
                )
                step_output, step_warnings = await self._run_single_step(
                    workflow=claimed,
                    step_name=step.step_name,
                    ctx=ctx,
                    lease_token=lease_token,
                    principal=principal,
                )
                if step_warnings:
                    partial_warnings.extend(step_warnings)
                summary_acc[step.step_name] = step_output
                executed_steps.append(step.step_name)
                if (
                    claimed.workflow_kind == "account_deletion"
                    and step.step_name == "purge_tenant_records"
                    and bool(step_output.get("records_purged"))
                ):
                    # Tenant cascade purge removes Zone B workflow rows atomically on completion.
                    finalized = claimed.model_copy(
                        update={
                            "status": "completed",
                            "current_step": None,
                            "lease_token": None,
                            "lease_owner": None,
                            "lease_expires_at": None,
                            "result_summary": summary_acc,
                            "completed_at": now_utc().isoformat(),
                            "updated_at": now_utc().isoformat(),
                        }
                    )
                    return WorkflowExecutionResult(
                        claimed=True,
                        workflow=finalized,
                        executed_steps=executed_steps,
                        skipped_completed_steps=skipped_completed,
                        partial_warnings=partial_warnings,
                    )
                self._repository.mark_step_completed(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    step_name=step.step_name,
                    lease_token=lease_token,
                    output_summary=step_output,
                    skipped=False,
                    principal=principal,
                )
                self._repository.renew_lease(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    lease_token=lease_token,
                    lease_seconds=self._lease_seconds,
                    current_step=step.step_name,
                    principal=principal,
                )
            except Exception as exc:
                category, retryable = classify_workflow_error(exc)
                self._repository.mark_step_failed(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    step_name=step.step_name,
                    lease_token=lease_token,
                    error_category=category,
                    error_message=str(exc),
                    principal=principal,
                )
                delay = (
                    compute_retry_backoff_seconds(
                        claimed.attempt_count,
                        base_seconds=self._backoff_base_seconds,
                        max_seconds=self._backoff_max_seconds,
                    )
                    if retryable
                    else None
                )
                if partial_warnings:
                    summary_acc["warnings"] = partial_warnings[:20]
                updated = self._repository.fail_or_schedule_retry(
                    workflow_id=claimed.workflow_id,
                    owner_id=claimed.owner_id,
                    lease_token=lease_token,
                    error_category=category,
                    error_message=str(exc),
                    retryable=retryable,
                    retry_delay_seconds=delay,
                    result_summary=summary_acc,
                    principal=principal,
                )
                return WorkflowExecutionResult(
                    claimed=True,
                    workflow=updated,
                    executed_steps=executed_steps,
                    skipped_completed_steps=skipped_completed,
                    partial_warnings=partial_warnings,
                )

        if partial_warnings:
            summary_acc["warnings"] = partial_warnings[:20]
            summary_acc["partial_failure"] = True
        completed = self._repository.complete_workflow(
            workflow_id=claimed.workflow_id,
            owner_id=claimed.owner_id,
            lease_token=lease_token,
            result_summary=summary_acc,
            principal=principal,
        )
        return WorkflowExecutionResult(
            claimed=True,
            workflow=completed,
            executed_steps=executed_steps,
            skipped_completed_steps=skipped_completed,
            partial_warnings=partial_warnings,
        )

    async def _run_single_step(
        self,
        *,
        workflow: WorkflowRunRecord,
        step_name: WorkflowStepName,
        ctx: dict[str, Any],
        lease_token: str,
        principal: TrustedTenantPrincipal | None,
    ) -> tuple[dict[str, Any], list[str]]:
        owner_id = workflow.owner_id
        warnings: list[str] = []

        if step_name == "discovery_crawl":
            source_id = str(ctx.get("source_id") or "")
            if not source_id:
                raise DomainValidationError("Workflow missing required 'source_id'.")
            raw_trigger = str(ctx.get("trigger_type") or workflow.trigger_type)
            crawl_trigger: CrawlTriggerType = (
                "scheduled" if raw_trigger in ("scheduled", "cron") else "manual"
            )
            crawl_run = await self._discovery_service.crawl_source(
                source_id=source_id,
                owner_id=owner_id,
                trigger_type=crawl_trigger,
                invoke_callback=False,
            )
            ctx["crawl_run_id"] = crawl_run.run_id
            ctx["crawl_status"] = crawl_run.status
            self._repository.update_input_refs(
                workflow_id=workflow.workflow_id,
                owner_id=owner_id,
                lease_token=lease_token,
                updates={"crawl_run_id": crawl_run.run_id},
                principal=principal,
            )
            if crawl_run.status != "succeeded":
                raise SourceFetchError(
                    crawl_run.error_message
                    or f"Discovery crawl finished with status '{crawl_run.status}'."
                )
            return (
                {
                    "crawl_run_id": crawl_run.run_id,
                    "crawl_status": crawl_run.status,
                    "jobs_seen": crawl_run.jobs_seen,
                    "jobs_new": crawl_run.jobs_new,
                    "jobs_updated": crawl_run.jobs_updated,
                    "jobs_reposted": crawl_run.jobs_reposted,
                    "jobs_expired": crawl_run.jobs_expired,
                },
                list(crawl_run.warnings or []),
            )

        if step_name == "job_observation":
            crawl_run_id = ctx.get("crawl_run_id")
            source_id = ctx.get("source_id")
            if crawl_run_id:
                affected = self._discovery_service.list_changed_job_ids_for_run(
                    crawl_run_id=str(crawl_run_id),
                    owner_id=owner_id,
                )
                skip_downstream = False
                if not affected:
                    scoped_jobs = self._discovery_service.list_jobs(
                        owner_id=owner_id,
                        source_id=str(source_id) if source_id else None,
                    )
                    missing_ids = self._coordinator._find_missing_decision_job_ids(
                        owner_id=owner_id, jobs=scoped_jobs
                    )
                    if not missing_ids:
                        skip_downstream = True
                    affected = missing_ids
                ctx["affected_job_ids"] = affected
                ctx["skip_downstream"] = skip_downstream
                return (
                    {
                        "crawl_run_id": str(crawl_run_id),
                        "affected_count": len(affected),
                        "skip_downstream": skip_downstream,
                    },
                    warnings,
                )

            scoped_jobs = self._discovery_service.list_jobs(
                owner_id=owner_id,
                source_id=str(source_id) if source_id else None,
            )
            affected = [j.job_id for j in scoped_jobs]
            ctx["affected_job_ids"] = affected
            ctx["skip_downstream"] = len(affected) == 0
            return (
                {
                    "affected_count": len(affected),
                    "skip_downstream": len(affected) == 0,
                },
                warnings,
            )

        if step_name == "employer_resolution_research":
            target_ids = ctx.get("affected_job_ids")
            if target_ids is None and ctx.get("job_id"):
                target_ids = [str(ctx["job_id"])]
            elif target_ids is None and ctx.get("crawl_run_id"):
                target_ids = self._discovery_service.list_changed_job_ids_for_run(
                    crawl_run_id=str(ctx["crawl_run_id"]), owner_id=owner_id
                )
            if target_ids is None:
                source_id = ctx.get("source_id")
                target_ids = [
                    j.job_id
                    for j in self._discovery_service.list_jobs(
                        owner_id=owner_id,
                        source_id=str(source_id) if source_id else None,
                    )
                ]
            ctx["affected_job_ids"] = target_ids

            resolved_count = 0
            try:
                resolved_list, _ = self._employer_service.resolve_employers_from_discovery(
                    owner_id=owner_id
                )
                resolved_count = len(resolved_list)
            except Exception as exc:
                warnings.append(f"Employer resolution warning ({type(exc).__name__}).")

            researched, skipped_fresh, failed_cnt, res_warn, res_err = (
                await self._coordinator._research_stale_employers(
                    owner_id=owner_id,
                    target_job_ids=set(target_ids) if target_ids else None,
                    force_refresh=bool(ctx.get("force_refresh", False)),
                )
            )
            warnings.extend(res_warn)
            warnings.extend(res_err)
            return (
                {
                    "employers_resolved": resolved_count,
                    "employers_researched": researched,
                    "employers_skipped_fresh": skipped_fresh,
                    "employers_failed": failed_cnt,
                },
                warnings,
            )

        if step_name == "vacancy_verification":
            verify_vacancies = bool(ctx.get("verify_vacancies", True))
            if not verify_vacancies:
                return ({"vacancies_verified": 0, "vacancies_failed": 0, "skipped": True}, warnings)

            job_ids = ctx.get("affected_job_ids")
            if job_ids is None and ctx.get("job_id"):
                job_ids = [str(ctx["job_id"])]
            if job_ids is None:
                source_id = ctx.get("source_id")
                job_ids = [
                    j.job_id
                    for j in self._discovery_service.list_jobs(
                        owner_id=owner_id,
                        source_id=str(source_id) if source_id else None,
                    )
                ]
            verified, failed_cnt, vac_err = await self._coordinator._verify_vacancies(
                owner_id=owner_id,
                job_ids=list(job_ids),
                check_urls=bool(ctx.get("check_vacancy_urls", False)),
                only_if_unverified_or_expired=not bool(ctx.get("crawl_run_id")),
            )
            warnings.extend(vac_err)
            return (
                {
                    "vacancies_verified": verified,
                    "vacancies_failed": failed_cnt,
                },
                warnings,
            )

        if step_name == "relevance_evaluation":
            profile_id = workflow.profile_id or ctx.get("profile_id")
            if profile_id:
                self._candidate_service.get_profile(profile_id=str(profile_id), owner_id=owner_id)
                profile_ids = [str(profile_id)]
            else:
                profile_ids = [
                    p.profile_id for p in self._candidate_service.list_profiles(owner_id=owner_id)
                ]
            target_job_ids = ctx.get("affected_job_ids")
            if target_job_ids is None and ctx.get("job_id"):
                target_job_ids = [str(ctx["job_id"])]
            force_refresh = bool(ctx.get("force_refresh", False))
            evaluated_total = 0
            skipped_total = 0
            for pid in profile_ids:
                batch = self._relevance_service.evaluate_jobs_batch(
                    profile_id=pid,
                    owner_id=owner_id,
                    stale_only=not force_refresh,
                    job_ids=list(target_job_ids) if target_job_ids is not None else None,
                )
                evaluated_total += batch.evaluated_count
                skipped_total += batch.skipped_fresh_count
            return (
                {
                    "profiles_evaluated": len(profile_ids),
                    "relevance_evaluated": evaluated_total,
                    "relevance_skipped_fresh": skipped_total,
                },
                warnings,
            )

        if step_name in ("opportunity_decisions", "action_queue_refresh"):
            profile_id = workflow.profile_id or ctx.get("profile_id")
            if profile_id:
                self._candidate_service.get_profile(profile_id=str(profile_id), owner_id=owner_id)
                profile_ids = [str(profile_id)]
            else:
                profile_ids = [
                    p.profile_id for p in self._candidate_service.list_profiles(owner_id=owner_id)
                ]
            target_job_ids = ctx.get("affected_job_ids")
            if target_job_ids is None and ctx.get("job_id"):
                target_job_ids = [str(ctx["job_id"])]
            force_refresh = bool(ctx.get("force_refresh", False))
            evaluated_total = 0
            skipped_total = 0
            profiles_failed = 0
            for pid in profile_ids:
                try:
                    batch = self._decision_service.refresh_decisions_batch(
                        profile_id=pid,
                        owner_id=owner_id,
                        stale_only=not force_refresh,
                        force_refresh=force_refresh,
                        job_ids=list(target_job_ids) if target_job_ids is not None else None,
                    )
                    evaluated_total += batch.evaluated_count
                    skipped_total += batch.skipped_fresh_count
                except Exception as exc:
                    profiles_failed += 1
                    warnings.append(
                        f"Profile decision refresh failed ({type(exc).__name__})."
                    )
            return (
                {
                    "profiles_processed": len(profile_ids) - profiles_failed,
                    "profiles_failed": profiles_failed,
                    "decisions_evaluated": evaluated_total,
                    "decisions_skipped_fresh": skipped_total,
                },
                warnings,
            )

        if step_name in ("revoke_sessions", "revoke_keys", "delete_storage_objects", "purge_tenant_records"):
            if self._deletion_service is None:
                raise DomainValidationError("Account deletion service is not configured.")
            del_id = str(ctx.get("deletion_id") or "")
            if not del_id:
                raise DomainValidationError("Account deletion workflow missing 'deletion_id'.")
            if step_name == "revoke_sessions":
                return (
                    self._deletion_service.execute_revoke_sessions(
                        owner_id=owner_id, deletion_id=del_id, principal=principal
                    ),
                    warnings,
                )
            if step_name == "revoke_keys":
                return (
                    self._deletion_service.execute_revoke_keys(
                        owner_id=owner_id, deletion_id=del_id, principal=principal
                    ),
                    warnings,
                )
            if step_name == "delete_storage_objects":
                return (
                    self._deletion_service.execute_delete_storage_objects(
                        owner_id=owner_id, deletion_id=del_id, principal=principal
                    ),
                    warnings,
                )
            return (
                self._deletion_service.execute_purge_tenant_records(
                    owner_id=owner_id, deletion_id=del_id, principal=principal
                ),
                warnings,
            )

        if step_name in (
            "cleanup_expired_sessions",
            "cleanup_preview_tokens",
            "cleanup_abandoned_uploads",
            "cleanup_ephemeral_objects",
            "cleanup_deletion_retries",
        ):
            if self._cleanup_service is None:
                raise DomainValidationError("Durable cleanup service is not configured.")
            if step_name == "cleanup_expired_sessions":
                return (self._cleanup_service.cleanup_expired_sessions(), warnings)
            if step_name == "cleanup_preview_tokens":
                return (self._cleanup_service.cleanup_preview_tokens(), warnings)
            if step_name == "cleanup_abandoned_uploads":
                return (self._cleanup_service.cleanup_abandoned_uploads(), warnings)
            if step_name == "cleanup_ephemeral_objects":
                return (self._cleanup_service.cleanup_ephemeral_and_orphan_objects(), warnings)
            return (self._cleanup_service.cleanup_pending_deletions(), warnings)

        raise DomainValidationError(f"Unsupported workflow step '{step_name}'.")

    def run_maintenance_sweep(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Run bounded global retention sweeps cleanly (used during cron ticks and explicit triggers)."""
        if self._cleanup_service is None:
            return {"enabled": False}
        current = now or now_utc()
        summary: dict[str, Any] = {"triggered_at": current.isoformat(), "enabled": True}
        for key, fn in (
            ("expired_sessions", lambda: self._cleanup_service.cleanup_expired_sessions(now=current)),
            ("preview_tokens", lambda: self._cleanup_service.cleanup_preview_tokens(now=current)),
            ("abandoned_uploads", lambda: self._cleanup_service.cleanup_abandoned_uploads(now=current)),
            (
                "ephemeral_and_orphans",
                lambda: self._cleanup_service.cleanup_ephemeral_and_orphan_objects(now=current),
            ),
            ("pending_deletions", lambda: self._cleanup_service.cleanup_pending_deletions()),
        ):
            try:
                summary[key] = fn()
            except Exception as exc:
                logger.warning(
                    "Maintenance cleanup sub-step failed; continuing bounded sweep.",
                    extra={"step": key, "error_type": type(exc).__name__},
                )
                summary[key] = {"error_category": type(exc).__name__}
        return summary

    async def run_cron_tick(
        self,
        *,
        worker_id: str | None = None,
        max_runs: int | None = None,
        time_budget_seconds: float | None = None,
        now: datetime | None = None,
    ) -> CronTickResult:
        """Bounded serverless cron entrypoint: enqueue due sources idempotently and advance due workflows."""
        current = now or now_utc()
        effective_worker = worker_id or f"cron-{uuid.uuid4().hex[:8]}"
        limit = max(1, int(max_runs or self._cron_batch_size))
        budget = float(time_budget_seconds or self._step_budget_seconds)
        deadline = time.monotonic() + budget

        result = CronTickResult(triggered_at=current.isoformat())

        due_sources: list[DueDiscoverySourceRef] = self._repository.list_due_discovery_sources(
            now=current, limit=limit
        )
        result.due_sources_found = len(due_sources)

        for due in due_sources:
            principal = self._resolve_principal(
                owner_id=due.tenant_id,
                actor_id="system:cron_scheduler",
                auth_source="worker_job",
            )
            idem_key = self.build_scheduled_crawl_idempotency_key(
                due.source_id,
                poll_interval_seconds=due.poll_interval_seconds,
                now=current,
            )
            enqueued = self.enqueue(
                owner_id=due.tenant_id,
                profile_id=None,
                workflow_kind="scheduled_discovery_tick",
                idempotency_key=idem_key,
                trigger_type="cron",
                input_refs={"source_id": due.source_id, "trigger_type": "scheduled"},
                principal=principal,
            )
            if enqueued.deduplicated:
                result.deduplicated_scheduled_runs += 1
            else:
                result.enqueued_scheduled_runs += 1

        claimable: list[ClaimableWorkflowRef] = self._repository.list_claimable_workflow_tenants(
            now=current, limit=limit
        )
        result.claimable_found = len(claimable)

        for ref in claimable:
            if result.runs_claimed >= limit or time.monotonic() >= deadline:
                break
            principal = self._resolve_principal(
                owner_id=ref.tenant_id,
                actor_id="system:workflow_runner",
                auth_source="worker_job",
            )
            exec_res = await self.process_workflow_by_id(
                workflow_id=ref.workflow_id,
                owner_id=ref.tenant_id,
                worker_id=effective_worker,
                now=current,
                principal=principal,
            )
            if not exec_res.claimed or exec_res.workflow is None:
                continue
            result.runs_claimed += 1
            result.run_ids.append(exec_res.workflow.workflow_id)
            st = exec_res.workflow.status
            if st == "completed":
                result.runs_completed += 1
            elif st == "retrying":
                result.runs_retrying += 1
            elif st == "dead_lettered":
                result.runs_dead_lettered += 1
            elif st == "cancelled":
                result.runs_cancelled += 1
            else:
                result.runs_failed += 1

        if self._cleanup_service is not None and time.monotonic() < deadline:
            self.run_maintenance_sweep(now=current)

        return result
