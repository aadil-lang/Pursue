"""Health check endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status

from pursue_api.api.schemas.health import (
    AIProviderStatusSchema,
    DatabaseStatusSchema,
    HealthResponseSchema,
)
from pursue_api.domain.system import SystemStatusService

router = APIRouter(tags=["system"])


def get_system_status_service(request: Request) -> SystemStatusService:
    """Resolve the SystemStatusService wired on application state."""
    return request.app.state.system_status_service


@router.get(
    "/health",
    response_model=HealthResponseSchema,
    summary="Check backend and storage health",
)
@router.get(
    "/api/v1/health",
    response_model=HealthResponseSchema,
    summary="Check backend and storage health (Vercel API prefix)",
)
def read_health(
    response: Response,
    service: SystemStatusService = Depends(get_system_status_service),
) -> HealthResponseSchema:
    report = service.get_health()
    if report.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponseSchema(
        status=report.status,
        service=report.service,
        version=report.version,
        environment=report.environment,
        database=DatabaseStatusSchema(
            status=report.database.status,
            backend=report.database.backend,
            encrypted=report.database.encrypted,
        ),
        ai=AIProviderStatusSchema(
            provider=report.ai.provider,
            configured=report.ai.configured,
            active=report.ai.active,
        ),
    )
