"""Ephemeral database boundary used strictly for Phase 2 P2-00 Vercel staging verification."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pursue_api.core.exceptions import PersistenceError
from pursue_api.persistence.database import DatabaseHealth

logger = logging.getLogger("pursue_api.persistence.staging")


class HostedStagingDatabaseBoundary:
    """Explicit non-persistent boundary for Vercel Preview compatibility verification.

    Allows stateless FastAPI startup, health checks, and streaming resume extraction
    in `/tmp` while failing closed on any persistent database read or transaction
    until PostgreSQL + RLS repositories land in Phase 2 Steps P2-01 through P2-04.
    """

    def initialize(self) -> None:
        logger.info(
            "Hosted staging database boundary initialized without persistent storage."
        )

    def check_health(self) -> DatabaseHealth:
        return DatabaseHealth(
            status="ok",
            backend="vercel_staging",
            encrypted=False,
        )

    def close(self) -> None:
        logger.info("Hosted staging database boundary closed.")

    def _raise_unconfigured(self) -> Any:
        raise PersistenceError(
            "Persistent storage is not configured in vercel_staging mode "
            "(pending Phase 2 PostgreSQL migration P2-01..P2-04).",
            code="staging_persistence_unconfigured",
        )

    def get_connection(self) -> Any:
        self._raise_unconfigured()

    @contextmanager
    def read_connection(self) -> Iterator[Any]:
        self._raise_unconfigured()
        yield None  # pragma: no cover

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        self._raise_unconfigured()
        yield None  # pragma: no cover
