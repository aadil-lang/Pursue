"""API endpoints for registering sources, triggering crawls, and inspecting discovered jobs."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, status
from fastapi.responses import JSONResponse

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.discovery import (
    CrawlRunListResponseSchema,
    CrawlRunResponseSchema,
    CrawlTriggerAcceptedResponseSchema,
    DeleteSourceResponseSchema,
    DiscoveredJobDetailResponseSchema,
    DiscoveredJobListResponseSchema,
    DiscoveredJobResponseSchema,
    DiscoverySourceListResponseSchema,
    JobObservationResponseSchema,
    RegisteredSourceResponseSchema,
    RegisterSourceRequest,
    UpdateSourceRequest,
)
from pursue_api.domain.discovery import (
    CrawlRunRecord,
    DiscoveredJobRecord,
    JobListingStatus,
    JobObservationRecord,
    RegisteredSource,
    WorkArrangement,
)
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService

router = APIRouter(prefix="/api/v1/discovery", tags=["discovery"])
logger = logging.getLogger("pursue_api.api.discovery")


def get_discovery_service(request: Request) -> DiscoveryService:
    return request.app.state.discovery_service


def get_discovery_scheduler(request: Request) -> DiscoveryScheduler:
    return request.app.state.discovery_scheduler


def _to_source_schema(src: RegisteredSource) -> RegisteredSourceResponseSchema:
    return RegisteredSourceResponseSchema(
        source_id=src.source_id,
        owner_id=src.owner_id,
        adapter_type=src.adapter_type,
        employer_name=src.employer_name,
        board_identifier=src.board_identifier,
        career_page_url=src.career_page_url,
        poll_interval_seconds=src.poll_interval_seconds,
        enabled=src.enabled,
        health_status=src.health_status,
        consecutive_failures=src.consecutive_failures,
        last_run_at=src.last_run_at,
        last_success_at=src.last_success_at,
        last_error_code=src.last_error_code,
        last_error_message=src.last_error_message,
        page_structure_fingerprint=src.page_structure_fingerprint,
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


def _to_run_schema(run: CrawlRunRecord) -> CrawlRunResponseSchema:
    return CrawlRunResponseSchema(
        run_id=run.run_id,
        source_id=run.source_id,
        owner_id=run.owner_id,
        trigger_type=run.trigger_type,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        jobs_seen=run.jobs_seen,
        jobs_new=run.jobs_new,
        jobs_updated=run.jobs_updated,
        jobs_reposted=run.jobs_reposted,
        jobs_expired=run.jobs_expired,
        duplicates_detected=run.duplicates_detected,
        warnings=run.warnings,
        error_code=run.error_code,
        error_message=run.error_message,
    )


def _to_job_schema(job: DiscoveredJobRecord) -> DiscoveredJobResponseSchema:
    return DiscoveredJobResponseSchema(
        job_id=job.job_id,
        owner_id=job.owner_id,
        source_id=job.source_id,
        source_kind=job.source_kind,
        external_listing_id=job.external_listing_id,
        canonical_dedup_key=job.canonical_dedup_key,
        employer_name=job.employer_name,
        title=job.title,
        description=job.description,
        responsibilities=job.responsibilities,
        qualifications=job.qualifications,
        location=job.location,
        work_arrangement=job.work_arrangement,
        employment_type=job.employment_type,
        experience_requirements=job.experience_requirements,
        compensation=job.compensation,
        application_url=job.application_url,
        source_published_at=job.source_published_at,
        first_seen_at=job.first_seen_at,
        last_verified_at=job.last_verified_at,
        last_changed_at=job.last_changed_at,
        status=job.status,
        content_fingerprint=job.content_fingerprint,
        raw_metadata=job.raw_metadata,
        cross_source_duplicate_count=job.cross_source_duplicate_count,
    )


def _to_observation_schema(obs: JobObservationRecord) -> JobObservationResponseSchema:
    return JobObservationResponseSchema(
        observation_id=obs.observation_id,
        job_id=obs.job_id,
        crawl_run_id=obs.crawl_run_id,
        event_type=obs.event_type,
        content_fingerprint=obs.content_fingerprint,
        snapshot=obs.snapshot,
        observed_at=obs.observed_at,
    )


@router.post(
    "/sources",
    response_model=RegisteredSourceResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Register an ATS job board or public employer career page",
)
def register_source(
    body: RegisterSourceRequest,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> RegisteredSourceResponseSchema:
    created = service.register_source(
        owner_id=owner_id,
        adapter_type=body.adapter_type,
        employer_name=body.employer_name,
        board_identifier=body.board_identifier,
        career_page_url=body.career_page_url,
        poll_interval_seconds=body.poll_interval_seconds,
        enabled=body.enabled,
    )
    return _to_source_schema(created)


@router.get(
    "/sources",
    response_model=DiscoverySourceListResponseSchema,
    summary="List registered job discovery sources and health status",
)
def list_sources(
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
    scheduler: DiscoveryScheduler = Depends(get_discovery_scheduler),
) -> DiscoverySourceListResponseSchema:
    sources = service.list_sources(owner_id=owner_id)
    return DiscoverySourceListResponseSchema(
        scheduler_running=scheduler.is_running,
        monitoring_scope="local_agent_only",
        sources=[_to_source_schema(s) for s in sources],
    )


@router.get(
    "/sources/{source_id}",
    response_model=RegisteredSourceResponseSchema,
    summary="Inspect a registered source and its health status",
)
def get_source(
    source_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> RegisteredSourceResponseSchema:
    src = service.get_source(source_id=source_id, owner_id=owner_id)
    return _to_source_schema(src)


@router.patch(
    "/sources/{source_id}",
    response_model=RegisteredSourceResponseSchema,
    summary="Update configuration or enable/disable state for a registered source",
)
async def update_source(
    source_id: str,
    body: UpdateSourceRequest,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> RegisteredSourceResponseSchema:
    updated = await service.update_source(
        source_id=source_id,
        owner_id=owner_id,
        employer_name=body.employer_name,
        board_identifier=body.board_identifier,
        career_page_url=body.career_page_url,
        poll_interval_seconds=body.poll_interval_seconds,
        enabled=body.enabled,
    )
    return _to_source_schema(updated)


@router.delete(
    "/sources/{source_id}",
    response_model=DeleteSourceResponseSchema,
    summary="Remove a registered discovery source",
)
async def delete_source(
    source_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> DeleteSourceResponseSchema:
    await service.delete_source(source_id=source_id, owner_id=owner_id)
    return DeleteSourceResponseSchema(source_id=source_id, deleted=True)


async def _dispatch_enqueued_workflow_background(
    engine: object,
    *,
    workflow_id: str,
    owner_id: str,
) -> None:
    """Best-effort post-response execution using detached worker_job principal and DB lease."""
    try:
        await engine.process_workflow_by_id(  # type: ignore[attr-defined]
            workflow_id=workflow_id,
            owner_id=owner_id,
            principal=None,
        )
    except Exception as exc:
        logger.warning(
            "Background workflow dispatch exited early; pending checkpoints remain recoverable.",
            extra={
                "workflow_id": workflow_id,
                "error_type": type(exc).__name__,
            },
        )


@router.post(
    "/sources/{source_id}/crawl",
    response_model=CrawlRunResponseSchema | CrawlTriggerAcceptedResponseSchema,
    summary="Enqueue (hosted 202) or execute (local 200) an authorized manual crawl for a registered source",
)
async def trigger_manual_crawl(
    request: Request,
    background_tasks: BackgroundTasks,
    source_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> CrawlRunResponseSchema | JSONResponse:
    if getattr(request.app.state, "durable_workflows_enabled", False):
        service.get_source(source_id=source_id, owner_id=owner_id)
        engine = request.app.state.workflow_engine
        idem_header = (request.headers.get("Idempotency-Key") or "").strip()
        idem_key = idem_header[:255] if idem_header else f"manual_crawl:{source_id}:{uuid.uuid4()}"
        wf = engine.enqueue(
            owner_id=owner_id,
            profile_id=None,
            workflow_kind="discovery_crawl_pipeline",
            idempotency_key=idem_key,
            trigger_type="manual",
            input_refs={"source_id": source_id, "trigger_type": "manual"},
        )
        if wf.status in ("pending", "retrying"):
            background_tasks.add_task(
                _dispatch_enqueued_workflow_background,
                engine,
                workflow_id=wf.workflow_id,
                owner_id=owner_id,
            )
        crawl_run_id = wf.input_refs.get("crawl_run_id") or wf.result_summary.get(
            "discovery_crawl", {}
        ).get("crawl_run_id")
        accepted = CrawlTriggerAcceptedResponseSchema(
            accepted=True,
            workflow_id=wf.workflow_id,
            source_id=source_id,
            workflow_kind=wf.workflow_kind,
            status=wf.status,
            deduplicated=wf.deduplicated,
            crawl_run_id=str(crawl_run_id) if crawl_run_id else None,
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content=accepted.model_dump(),
        )

    run = await service.crawl_source(
        source_id=source_id,
        owner_id=owner_id,
        trigger_type="manual",
    )
    return _to_run_schema(run)


@router.get(
    "/sources/{source_id}/runs",
    response_model=CrawlRunListResponseSchema,
    summary="View crawl execution status and history for a source",
)
def list_source_runs(
    source_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> CrawlRunListResponseSchema:
    runs = service.list_crawl_runs(
        source_id=source_id, owner_id=owner_id, limit=limit
    )
    return CrawlRunListResponseSchema(
        source_id=source_id,
        runs=[_to_run_schema(r) for r in runs],
    )


@router.get(
    "/jobs",
    response_model=DiscoveredJobListResponseSchema,
    summary="List normalized discovered jobs",
)
def list_discovered_jobs(
    source_id: str | None = Query(default=None),
    status_filter: JobListingStatus | None = Query(default=None, alias="status"),
    employer_name: str | None = Query(default=None),
    work_arrangement: WorkArrangement | None = Query(default=None),
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> DiscoveredJobListResponseSchema:
    jobs = service.list_jobs(
        owner_id=owner_id,
        source_id=source_id,
        status=status_filter,
        employer_name=employer_name,
        work_arrangement=work_arrangement,
    )
    return DiscoveredJobListResponseSchema(
        jobs=[_to_job_schema(j) for j in jobs]
    )


@router.get(
    "/jobs/{job_id}",
    response_model=DiscoveredJobDetailResponseSchema,
    summary="Inspect a discovered job and its historical observations",
)
def get_discovered_job(
    job_id: str,
    owner_id: str = Depends(get_owner_id),
    service: DiscoveryService = Depends(get_discovery_service),
) -> DiscoveredJobDetailResponseSchema:
    job, observations = service.get_job(job_id=job_id, owner_id=owner_id)
    return DiscoveredJobDetailResponseSchema(
        job=_to_job_schema(job),
        observations=[_to_observation_schema(o) for o in observations],
    )
