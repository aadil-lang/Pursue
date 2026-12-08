"""API endpoints for inspecting, retrying, cancelling, and cron-triggering durable workflows."""

from __future__ import annotations

import hmac
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.workflows import (
    EnqueueDiscoveryWorkflowRequest,
    WorkflowActionRequest,
    WorkflowCronTickResponseSchema,
    WorkflowListResponseSchema,
    WorkflowRunResponseSchema,
    WorkflowStepSchema,
)
from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.domain.workflows import DurableWorkflowEngine
from pursue_api.persistence.workflow_repository import (
    WorkflowKind,
    WorkflowRunRecord,
    WorkflowStatus,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["workflows"])


def get_workflow_engine(request: Request) -> DurableWorkflowEngine:
    return request.app.state.workflow_engine


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def _to_workflow_schema(record: WorkflowRunRecord) -> WorkflowRunResponseSchema:
    return WorkflowRunResponseSchema(
        workflow_id=record.workflow_id,
        owner_id=record.owner_id,
        profile_id=record.profile_id,
        workflow_kind=record.workflow_kind,
        idempotency_key=record.idempotency_key,
        trigger_type=record.trigger_type,
        status=record.status,
        current_step=record.current_step,
        attempt_count=record.attempt_count,
        max_attempts=record.max_attempts,
        next_retry_at=record.next_retry_at,
        lease_expires_at=record.lease_expires_at,
        heartbeat_at=record.heartbeat_at,
        last_error_category=record.last_error_category,
        last_error_message=record.last_error_message,
        input_refs=record.input_refs,
        result_summary=record.result_summary,
        cancel_requested=record.cancel_requested,
        created_at=record.created_at,
        started_at=record.started_at,
        completed_at=record.completed_at,
        updated_at=record.updated_at,
        steps=[
            WorkflowStepSchema(
                step_id=s.step_id,
                workflow_id=s.workflow_id,
                step_name=s.step_name,
                step_order=s.step_order,
                status=s.status,
                attempt_count=s.attempt_count,
                last_error_category=s.last_error_category,
                last_error_message=s.last_error_message,
                output_summary=s.output_summary,
                started_at=s.started_at,
                completed_at=s.completed_at,
                updated_at=s.updated_at,
            )
            for s in record.steps
        ],
        deduplicated=record.deduplicated,
    )


def verify_cron_bearer_token(request: Request) -> None:
    """Fail closed unless CRON_SECRET / PURSUE_CRON_SECRET matches Authorization Bearer token."""
    settings: Settings = request.app.state.settings
    expected = settings.effective_cron_secret()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "code": "cron_secret_not_configured",
                    "message": "Cron execution endpoint is disabled because CRON_SECRET is not configured.",
                }
            },
        )
    auth_header = request.headers.get("authorization", "")
    prefix = "Bearer "
    if not auth_header.startswith(prefix):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "code": "cron_auth_invalid",
                    "message": "Missing Bearer cron authorization token.",
                }
            },
        )
    provided = auth_header[len(prefix) :].strip()
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {
                    "code": "cron_auth_invalid",
                    "message": "Invalid cron authorization token.",
                }
            },
        )


@router.get(
    "",
    response_model=WorkflowListResponseSchema,
    summary="List persisted durable workflows and step checkpoints for the active tenant",
)
def list_workflows(
    workflow_status: WorkflowStatus | None = Query(default=None, alias="status"),
    workflow_kind: WorkflowKind | None = Query(default=None),
    source_id: str | None = Query(default=None),
    profile_id: str | None = Query(default=None),
    limit: int = Query(default=30, ge=1, le=100),
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowListResponseSchema:
    runs = engine.list_workflows(
        owner_id=owner_id,
        status=workflow_status,
        workflow_kind=workflow_kind,
        source_id=source_id,
        profile_id=profile_id,
        limit=limit,
    )
    return WorkflowListResponseSchema(workflows=[_to_workflow_schema(r) for r in runs])


@router.get(
    "/cron/tick",
    response_model=WorkflowCronTickResponseSchema,
    summary="Vercel Cron GET tick to enqueue due discovery crawls and execute due workflow steps",
)
@router.post(
    "/cron/tick",
    response_model=WorkflowCronTickResponseSchema,
    summary="Authenticated Cron POST tick to enqueue due discovery crawls and execute due workflow steps",
)
async def trigger_cron_tick(
    request: Request,
    max_runs: int | None = Query(default=None, ge=1, le=50),
    _: None = Depends(verify_cron_bearer_token),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowCronTickResponseSchema:
    summary = await engine.run_cron_tick(max_runs=max_runs)
    return WorkflowCronTickResponseSchema(**summary.model_dump())


@router.post(
    "/cleanup/run",
    summary="Authenticated maintenance sweep for expired sessions, preview tokens, abandoned uploads, and deletion retries",
)
async def trigger_maintenance_cleanup(
    _: None = Depends(verify_cron_bearer_token),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> dict[str, object]:
    return engine.run_maintenance_sweep()


@router.get(
    "/{workflow_id}",
    response_model=WorkflowRunResponseSchema,
    summary="Inspect a durable workflow run and its step-level checkpoints",
)
def get_workflow(
    workflow_id: str,
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowRunResponseSchema:
    run = engine.get_workflow(workflow_id=workflow_id, owner_id=owner_id)
    if run is None:
        raise ResourceNotFoundError("Workflow run")
    return _to_workflow_schema(run)


@router.post(
    "/discovery/enqueue",
    response_model=WorkflowRunResponseSchema,
    summary="Enqueue a durable discovery + intelligence workflow run with idempotency key",
)
async def enqueue_discovery_workflow(
    payload: EnqueueDiscoveryWorkflowRequest,
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowRunResponseSchema:
    key = payload.idempotency_key or f"manual_discovery:{payload.source_id}:{uuid.uuid4()}"
    run = engine.enqueue(
        owner_id=owner_id,
        profile_id=None,
        workflow_kind="discovery_crawl_pipeline",
        idempotency_key=key,
        trigger_type="manual",
        input_refs={"source_id": payload.source_id, "trigger_type": "manual"},
    )
    if payload.execute_now and run.status in ("pending", "retrying"):
        exec_res = await engine.process_workflow_by_id(
            workflow_id=run.workflow_id, owner_id=owner_id
        )
        if exec_res.workflow is not None:
            return _to_workflow_schema(exec_res.workflow)
    return _to_workflow_schema(run)


@router.post(
    "/{workflow_id}/retry",
    response_model=WorkflowRunResponseSchema,
    summary="Retry a failed, dead-lettered, or cancelled durable workflow without repeating completed steps",
)
async def retry_workflow(
    workflow_id: str,
    payload: WorkflowActionRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowRunResponseSchema:
    req = payload or WorkflowActionRequest()
    retried = engine.retry_workflow(workflow_id=workflow_id, owner_id=owner_id)
    if req.execute_now:
        exec_res = await engine.process_workflow_by_id(
            workflow_id=retried.workflow_id, owner_id=owner_id
        )
        if exec_res.workflow is not None:
            return _to_workflow_schema(exec_res.workflow)
    return _to_workflow_schema(retried)


@router.post(
    "/{workflow_id}/resume",
    response_model=WorkflowRunResponseSchema,
    summary="Claim and advance a pending, retrying, or lease-expired workflow immediately",
)
async def resume_workflow(
    workflow_id: str,
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowRunResponseSchema:
    existing = engine.get_workflow(workflow_id=workflow_id, owner_id=owner_id)
    if existing is None:
        raise ResourceNotFoundError("Workflow run")
    exec_res = await engine.process_workflow_by_id(
        workflow_id=workflow_id, owner_id=owner_id
    )
    if exec_res.workflow is not None:
        return _to_workflow_schema(exec_res.workflow)
    refreshed = engine.get_workflow(workflow_id=workflow_id, owner_id=owner_id)
    assert refreshed is not None
    return _to_workflow_schema(refreshed)


@router.post(
    "/{workflow_id}/cancel",
    response_model=WorkflowRunResponseSchema,
    summary="Cancel a queued/retrying workflow or request cooperative cancellation on a running workflow",
)
def cancel_workflow(
    workflow_id: str,
    owner_id: str = Depends(get_owner_id),
    engine: DurableWorkflowEngine = Depends(get_workflow_engine),
) -> WorkflowRunResponseSchema:
    cancelled = engine.cancel_workflow(workflow_id=workflow_id, owner_id=owner_id)
    return _to_workflow_schema(cancelled)
