"""System status domain service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pursue_api.integrations.ai.base import AIProvider, AIProviderStatus
from pursue_api.persistence.database import DatabaseBoundary, DatabaseHealth


@dataclass(frozen=True, slots=True)
class SystemHealthReport:
    """Domain-level system health summary independent of HTTP transport."""

    status: Literal["ok", "degraded"]
    service: str
    version: str
    environment: str
    database: DatabaseHealth
    ai: AIProviderStatus


class SystemStatusService:
    """Coordinates status checks across persistence and integration boundaries."""

    def __init__(
        self,
        *,
        service_name: str,
        version: str,
        environment: str,
        database: DatabaseBoundary,
        ai_provider: AIProvider,
    ) -> None:
        self._service_name = service_name
        self._version = version
        self._environment = environment
        self._database = database
        self._ai_provider = ai_provider

    def get_health(self) -> SystemHealthReport:
        db_health = self._database.check_health()
        ai_status = self._ai_provider.status()
        overall_status: Literal["ok", "degraded"] = (
            "ok" if db_health.status == "ok" else "degraded"
        )
        return SystemHealthReport(
            status=overall_status,
            service=self._service_name,
            version=self._version,
            environment=self._environment,
            database=db_health,
            ai=ai_status,
        )
