"""Lightweight endpoints for explicit CareerCoordinator workflow triggers and diagnostics."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.domain.coordinator import (
    CareerCoordinator,
    CoordinatorStatusSummary,
    DiscoveryPipelineSummary,
    OpportunityRefreshResult,
    ProfileWorkflowSummary,
)

router = APIRouter(prefix="/api/v1/coordinator", tags=["coordinator"])


def get_career_coordinator(request: Request) -> CareerCoordinator:
    """Resolve the in-process CareerCoordinator from FastAPI application state."""
    return request.app.state.career_coordinator


class TriggerDiscoveryPipelineRequest(BaseModel):
    """Request body for running post-discovery coordination explicitly."""

    model_config = ConfigDict(extra="forbid")

    source_id: str | None = None
    check_vacancy_urls: bool = True


class RefreshActionQueueRequest(BaseModel):
    """Request body for explicitly refreshing a candidate's Action Queue."""

    model_config = ConfigDict(extra="forbid")

    force_refresh: bool = False
    verify_vacancies: bool = True
    check_vacancy_urls: bool = False


class RefreshOpportunityPipelineRequest(BaseModel):
    """Request body for explicitly refreshing one opportunity end-to-end."""

    model_config = ConfigDict(extra="forbid")

    research_employer: bool = True
    verify_vacancy: bool = True
    check_vacancy_url: bool = True
    force_refresh: bool = False


@router.get("/status", response_model=CoordinatorStatusSummary)
async def get_coordinator_status(
    owner_id: str = Depends(get_owner_id),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> CoordinatorStatusSummary:
    return coordinator.get_status(owner_id=owner_id)


@router.post("/discovery/run", response_model=DiscoveryPipelineSummary)
async def run_post_discovery_pipeline(
    payload: TriggerDiscoveryPipelineRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> DiscoveryPipelineSummary:
    req = payload or TriggerDiscoveryPipelineRequest()
    return await coordinator.on_discovery_completed(
        owner_id=owner_id,
        crawl_run=None,
        source_id=req.source_id,
        check_vacancy_urls=req.check_vacancy_urls,
    )


@router.post(
    "/profiles/{profile_id}/action-queue/refresh",
    response_model=ProfileWorkflowSummary,
)
async def refresh_candidate_action_queue(
    profile_id: str,
    payload: RefreshActionQueueRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> ProfileWorkflowSummary:
    req = payload or RefreshActionQueueRequest()
    return await coordinator.refresh_action_queue(
        profile_id=profile_id,
        owner_id=owner_id,
        force_refresh=req.force_refresh,
        verify_vacancies=req.verify_vacancies,
        check_vacancy_urls=req.check_vacancy_urls,
    )


@router.post(
    "/profiles/{profile_id}/opportunities/{job_id}/refresh",
    response_model=OpportunityRefreshResult,
)
async def refresh_single_opportunity_pipeline(
    profile_id: str,
    job_id: str,
    payload: RefreshOpportunityPipelineRequest | None = None,
    owner_id: str = Depends(get_owner_id),
    coordinator: CareerCoordinator = Depends(get_career_coordinator),
) -> OpportunityRefreshResult:
    req = payload or RefreshOpportunityPipelineRequest()
    _, result = await coordinator.refresh_opportunity(
        profile_id=profile_id,
        job_id=job_id,
        owner_id=owner_id,
        research_employer=req.research_employer,
        verify_vacancy=req.verify_vacancy,
        check_vacancy_url=req.check_vacancy_url,
        force_refresh=req.force_refresh,
    )
    return result
