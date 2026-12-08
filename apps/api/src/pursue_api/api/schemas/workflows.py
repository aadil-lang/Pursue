"""Pydantic schemas for durable workflow runs, step progress, and cron dispatch."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class WorkflowStepSchema(BaseModel):
    """Persisted step checkpoint state returned to API clients."""

    model_config = ConfigDict(extra="forbid")

    step_id: str
    workflow_id: str
    step_name: str
    step_order: int
    status: Literal["pending", "running", "completed", "skipped", "failed", "cancelled"]
    attempt_count: int
    last_error_category: str | None = None
    last_error_message: str | None = None
    output_summary: dict[str, Any] = Field(default_factory=dict)
    started_at: str | None = None
    completed_at: str | None = None
    updated_at: str


class WorkflowRunResponseSchema(BaseModel):
    """Durable workflow run status, checkpoints, retry/lease metadata, and counts."""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str
    owner_id: str
    profile_id: str | None = None
    workflow_kind: Literal[
        "discovery_crawl_pipeline",
        "post_discovery_pipeline",
        "action_queue_refresh",
        "opportunity_refresh",
        "scheduled_discovery_tick",
        "account_deletion",
        "maintenance_cleanup",
    ]
    idempotency_key: str
    trigger_type: Literal["manual", "scheduled", "cron", "system_recovery"]
    status: Literal[
        "pending",
        "running",
        "retrying",
        "completed",
        "failed",
        "dead_lettered",
        "cancelled",
    ]
    current_step: str | None = None
    attempt_count: int
    max_attempts: int
    next_retry_at: str | None = None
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
    steps: list[WorkflowStepSchema] = Field(default_factory=list)
    deduplicated: bool = False


class WorkflowListResponseSchema(BaseModel):
    """Paginated list of durable workflow runs for the active candidate/tenant."""

    model_config = ConfigDict(extra="forbid")

    workflows: list[WorkflowRunResponseSchema]


class EnqueueDiscoveryWorkflowRequest(BaseModel):
    """Enqueue a durable discovery + intelligence workflow run."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(..., min_length=1, max_length=128)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=255)
    execute_now: bool = True


class WorkflowActionRequest(BaseModel):
    """Optional parameters when manually retrying or resuming a workflow."""

    model_config = ConfigDict(extra="forbid")

    execute_now: bool = True


class WorkflowCronTickResponseSchema(BaseModel):
    """Summary returned from authenticated cron tick invocation."""

    model_config = ConfigDict(extra="forbid")

    triggered_at: str
    due_sources_found: int
    enqueued_scheduled_runs: int
    deduplicated_scheduled_runs: int
    claimable_found: int
    runs_claimed: int
    runs_completed: int
    runs_retrying: int
    runs_dead_lettered: int
    runs_failed: int
    runs_cancelled: int
    run_ids: list[str]
