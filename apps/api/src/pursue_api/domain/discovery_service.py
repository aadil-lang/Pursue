"""Job discovery orchestration, ingestion pipeline, and local scheduler."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from pursue_api.core.exceptions import (
    CrawlInProgressError,
    DomainValidationError,
    PursueError,
    ResourceNotFoundError,
    UnsafeSourceURLError,
)
from pursue_api.domain.discovery import (
    AdapterType,
    CrawlRunRecord,
    CrawlTriggerType,
    DiscoveredJobRecord,
    DiscoveryRepository,
    JobListingStatus,
    JobObservationRecord,
    JobSourceAdapter,
    RegisteredSource,
    WorkArrangement,
)
from pursue_api.integrations.discovery.adapters.ats import validate_board_identifier
from pursue_api.integrations.discovery.http_client import DNSResolver, validate_public_url

logger = logging.getLogger("pursue_api.domain.discovery")


class DiscoveryService:
    """Coordinates source registration, safe crawling, change detection, and queries."""

    def __init__(
        self,
        *,
        repository: DiscoveryRepository,
        adapters: dict[AdapterType, JobSourceAdapter],
        dns_resolver: DNSResolver | None = None,
        max_concurrent_crawls: int = 3,
        on_crawl_completed: Callable[[CrawlRunRecord], Awaitable[Any]] | None = None,
    ) -> None:
        self._repository = repository
        self._adapters = adapters
        self._dns_resolver = dns_resolver
        self._semaphore = asyncio.Semaphore(max_concurrent_crawls)
        self._in_flight_lock = asyncio.Lock()
        self._in_flight_sources: set[str] = set()
        self._on_crawl_completed = on_crawl_completed

    def set_on_crawl_completed(
        self, callback: Callable[[CrawlRunRecord], Awaitable[Any]] | None
    ) -> None:
        """Register or replace the post-crawl async workflow callback."""
        self._on_crawl_completed = callback

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _validate_source_config(
        self,
        *,
        adapter_type: AdapterType,
        employer_name: str,
        board_identifier: str | None,
        career_page_url: str | None,
        poll_interval_seconds: int,
    ) -> tuple[str, str | None, str | None]:
        cleaned_employer = employer_name.strip()
        if not cleaned_employer:
            raise DomainValidationError("Employer name is required.")

        if poll_interval_seconds < 60 or poll_interval_seconds > 604800:
            raise DomainValidationError(
                "poll_interval_seconds must be between 60 and 604800 seconds."
            )

        validated_board: str | None = None
        validated_url: str | None = None
        if adapter_type in {"greenhouse", "lever", "ashby"}:
            validated_board = validate_board_identifier(board_identifier)
        elif adapter_type == "career_page":
            if not career_page_url:
                raise DomainValidationError(
                    "career_page_url is required for career_page sources."
                )
            validated_url = validate_public_url(
                career_page_url, dns_resolver=self._dns_resolver
            )
        else:
            raise DomainValidationError(f"Unsupported adapter type '{adapter_type}'.")
        return (cleaned_employer, validated_board, validated_url)

    def register_source(
        self,
        *,
        owner_id: str,
        adapter_type: AdapterType,
        employer_name: str,
        board_identifier: str | None = None,
        career_page_url: str | None = None,
        poll_interval_seconds: int = 3600,
        enabled: bool = True,
    ) -> RegisteredSource:
        cleaned_employer, validated_board, validated_url = self._validate_source_config(
            adapter_type=adapter_type,
            employer_name=employer_name,
            board_identifier=board_identifier,
            career_page_url=career_page_url,
            poll_interval_seconds=poll_interval_seconds,
        )

        now = self._now_iso()
        source = RegisteredSource(
            source_id=str(uuid.uuid4()),
            owner_id=owner_id,
            adapter_type=adapter_type,
            employer_name=cleaned_employer,
            board_identifier=validated_board,
            career_page_url=validated_url,
            poll_interval_seconds=poll_interval_seconds,
            enabled=enabled,
            health_status="unverified",
            consecutive_failures=0,
            last_run_at=None,
            last_success_at=None,
            last_error_code=None,
            last_error_message=None,
            page_structure_fingerprint=None,
            created_at=now,
            updated_at=now,
        )
        persisted = self._repository.create_source(source)
        if persisted is not None:
            source = persisted
        logger.info(
            "Registered job discovery source.",
            extra={
                "source_id": source.source_id,
                "adapter_type": source.adapter_type,
                "poll_interval_seconds": source.poll_interval_seconds,
            },
        )
        return source

    def list_sources(self, *, owner_id: str) -> list[RegisteredSource]:
        return self._repository.list_sources(owner_id=owner_id)

    def get_source(self, *, source_id: str, owner_id: str) -> RegisteredSource:
        source = self._repository.get_source(source_id=source_id, owner_id=owner_id)
        if source is None:
            raise ResourceNotFoundError("Discovery source")
        return source

    async def update_source(
        self,
        *,
        source_id: str,
        owner_id: str,
        employer_name: str | None = None,
        board_identifier: str | None = None,
        career_page_url: str | None = None,
        poll_interval_seconds: int | None = None,
        enabled: bool | None = None,
    ) -> RegisteredSource:
        """Update editable configuration or enabled state for a registered source."""
        existing = self.get_source(source_id=source_id, owner_id=owner_id)
        if await self.is_source_in_flight(source_id):
            raise CrawlInProgressError(source_id)

        cleaned_employer, validated_board, validated_url = self._validate_source_config(
            adapter_type=existing.adapter_type,
            employer_name=(
                employer_name if employer_name is not None else existing.employer_name
            ),
            board_identifier=(
                board_identifier
                if board_identifier is not None
                else existing.board_identifier
            ),
            career_page_url=(
                career_page_url
                if career_page_url is not None
                else existing.career_page_url
            ),
            poll_interval_seconds=(
                poll_interval_seconds
                if poll_interval_seconds is not None
                else existing.poll_interval_seconds
            ),
        )
        updated = RegisteredSource(
            source_id=existing.source_id,
            owner_id=existing.owner_id,
            adapter_type=existing.adapter_type,
            employer_name=cleaned_employer,
            board_identifier=validated_board,
            career_page_url=validated_url,
            poll_interval_seconds=(
                poll_interval_seconds
                if poll_interval_seconds is not None
                else existing.poll_interval_seconds
            ),
            enabled=enabled if enabled is not None else existing.enabled,
            health_status=existing.health_status,
            consecutive_failures=existing.consecutive_failures,
            last_run_at=existing.last_run_at,
            last_success_at=existing.last_success_at,
            last_error_code=existing.last_error_code,
            last_error_message=existing.last_error_message,
            page_structure_fingerprint=existing.page_structure_fingerprint,
            created_at=existing.created_at,
            updated_at=self._now_iso(),
        )
        self._repository.update_source(updated)
        logger.info(
            "Updated job discovery source.",
            extra={
                "source_id": updated.source_id,
                "enabled": updated.enabled,
                "poll_interval_seconds": updated.poll_interval_seconds,
            },
        )
        return updated

    async def delete_source(self, *, source_id: str, owner_id: str) -> None:
        """Remove a registered source and its cascade-owned crawl/job history."""
        self.get_source(source_id=source_id, owner_id=owner_id)
        if await self.is_source_in_flight(source_id):
            raise CrawlInProgressError(source_id)
        removed = self._repository.delete_source(source_id=source_id, owner_id=owner_id)
        if not removed:
            raise ResourceNotFoundError("Discovery source")
        logger.info(
            "Deleted job discovery source.",
            extra={"source_id": source_id},
        )

    def list_crawl_runs(
        self, *, source_id: str, owner_id: str, limit: int = 20
    ) -> list[CrawlRunRecord]:
        self.get_source(source_id=source_id, owner_id=owner_id)
        return self._repository.list_crawl_runs(
            source_id=source_id, owner_id=owner_id, limit=limit
        )

    def recover_stale_runs(self) -> int:
        """Mark interrupted 'running' crawl records cancelled after unclean shutdown."""
        return self._repository.cancel_stale_running_runs(
            finished_at=self._now_iso()
        )

    def list_jobs(
        self,
        *,
        owner_id: str,
        source_id: str | None = None,
        status: JobListingStatus | None = None,
        employer_name: str | None = None,
        work_arrangement: WorkArrangement | None = None,
    ) -> list[DiscoveredJobRecord]:
        return self._repository.list_jobs(
            owner_id=owner_id,
            source_id=source_id,
            status=status,
            employer_name=employer_name,
            work_arrangement=work_arrangement,
        )

    def get_job(
        self, *, job_id: str, owner_id: str
    ) -> tuple[DiscoveredJobRecord, list[JobObservationRecord]]:
        result = self._repository.get_job(job_id=job_id, owner_id=owner_id)
        if result is None:
            raise ResourceNotFoundError("Discovered job")
        return result

    def list_changed_job_ids_for_run(
        self, *, crawl_run_id: str, owner_id: str
    ) -> list[str]:
        """Return job IDs that transitioned (new/updated/reposted/expired) during a crawl run."""
        return self._repository.list_changed_job_ids_for_run(
            crawl_run_id=crawl_run_id, owner_id=owner_id
        )

    async def is_source_in_flight(self, source_id: str) -> bool:
        async with self._in_flight_lock:
            return source_id in self._in_flight_sources

    async def crawl_source(
        self,
        *,
        source_id: str,
        owner_id: str,
        trigger_type: CrawlTriggerType = "manual",
        invoke_callback: bool = True,
    ) -> CrawlRunRecord:
        """Execute a single-source crawl with concurrency bounds and failure isolation."""
        source = self.get_source(source_id=source_id, owner_id=owner_id)
        adapter = self._adapters.get(source.adapter_type)
        if adapter is None:
            raise DomainValidationError(
                f"No adapter registered for '{source.adapter_type}'."
            )

        async with self._in_flight_lock:
            if source.source_id in self._in_flight_sources:
                raise CrawlInProgressError(source.source_id)
            self._in_flight_sources.add(source.source_id)

        run_id = str(uuid.uuid4())
        started_at = self._now_iso()
        initial_run = CrawlRunRecord(
            run_id=run_id,
            source_id=source.source_id,
            owner_id=owner_id,
            trigger_type=trigger_type,
            status="running",
            started_at=started_at,
            finished_at=None,
            jobs_seen=0,
            jobs_new=0,
            jobs_updated=0,
            jobs_reposted=0,
            jobs_expired=0,
            duplicates_detected=0,
            warnings=[],
            error_code=None,
            error_message=None,
        )
        self._repository.create_crawl_run(initial_run)

        finished: CrawlRunRecord | None = None
        try:
            async with self._semaphore:
                fetch_result = await adapter.fetch_listings(source)

            warnings = list(fetch_result.warnings or [])
            safe_listings = []
            for listing in fetch_result.listings:
                try:
                    validate_public_url(
                        listing.application_url, dns_resolver=self._dns_resolver
                    )
                    safe_listings.append(listing)
                except UnsafeSourceURLError:
                    warnings.append(
                        f"Discarded listing '{listing.external_listing_id}' due to unsafe application URL."
                    )

            run_with_warnings = CrawlRunRecord(
                run_id=initial_run.run_id,
                source_id=initial_run.source_id,
                owner_id=initial_run.owner_id,
                trigger_type=initial_run.trigger_type,
                status="running",
                started_at=initial_run.started_at,
                finished_at=None,
                jobs_seen=0,
                jobs_new=0,
                jobs_updated=0,
                jobs_reposted=0,
                jobs_expired=0,
                duplicates_detected=0,
                warnings=warnings,
                error_code=None,
                error_message=None,
            )

            finished = self._repository.complete_crawl_success(
                source=source,
                run=run_with_warnings,
                listings=safe_listings,
                page_structure_fingerprint=fetch_result.page_structure_fingerprint,
                now=self._now_iso(),
            )
            logger.info(
                "Discovery crawl succeeded.",
                extra={
                    "source_id": source.source_id,
                    "adapter_type": source.adapter_type,
                    "run_id": finished.run_id,
                    "trigger_type": trigger_type,
                    "jobs_seen": finished.jobs_seen,
                    "jobs_new": finished.jobs_new,
                    "jobs_updated": finished.jobs_updated,
                    "jobs_reposted": finished.jobs_reposted,
                    "jobs_expired": finished.jobs_expired,
                },
            )
        except asyncio.CancelledError:
            self._repository.complete_crawl_failure(
                source=source,
                run=initial_run,
                error_code="crawl_cancelled",
                error_message="Crawl was cancelled during shutdown.",
                now=self._now_iso(),
                cancelled=True,
            )
            logger.warning(
                "Discovery crawl cancelled.",
                extra={"source_id": source.source_id, "run_id": run_id},
            )
            raise
        except PursueError as exc:
            failed = self._repository.complete_crawl_failure(
                source=source,
                run=initial_run,
                error_code=exc.code,
                error_message=exc.message,
                now=self._now_iso(),
            )
            logger.warning(
                "Discovery crawl failed.",
                extra={
                    "source_id": source.source_id,
                    "adapter_type": source.adapter_type,
                    "run_id": run_id,
                    "error_code": exc.code,
                },
            )
            return failed
        except Exception as exc:
            failed = self._repository.complete_crawl_failure(
                source=source,
                run=initial_run,
                error_code="unexpected_crawl_error",
                error_message=f"Unexpected crawl failure ({type(exc).__name__}).",
                now=self._now_iso(),
            )
            logger.error(
                "Discovery crawl encountered unexpected failure.",
                extra={
                    "source_id": source.source_id,
                    "run_id": run_id,
                    "error_type": type(exc).__name__,
                },
            )
            return failed
        finally:
            async with self._in_flight_lock:
                self._in_flight_sources.discard(source.source_id)

        if finished is not None and finished.status == "succeeded" and invoke_callback:
            callback = self._on_crawl_completed
            if callback is not None:
                try:
                    await callback(finished)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning(
                        "Post-discovery coordination failed without invalidating crawl results.",
                        extra={
                            "source_id": source.source_id,
                            "run_id": finished.run_id,
                            "error_type": type(exc).__name__,
                        },
                    )
        assert finished is not None
        return finished


class DiscoveryScheduler:
    """Local-only periodic scheduler active while the PURSUE backend is running."""

    def __init__(
        self,
        *,
        discovery_service: DiscoveryService,
        repository: DiscoveryRepository,
        tick_seconds: float = 30.0,
    ) -> None:
        self._service = discovery_service
        self._repository = repository
        self._tick_seconds = tick_seconds
        self._task: asyncio.Task[None] | None = None
        self._active_crawls: set[asyncio.Task[CrawlRunRecord]] = set()
        self._stop_event = asyncio.Event()

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @staticmethod
    def is_source_due(source: RegisteredSource, now: datetime) -> bool:
        if not source.enabled:
            return False
        if source.last_run_at is None:
            return True
        last_dt = datetime.fromisoformat(source.last_run_at)
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
        elapsed = (now - last_dt).total_seconds()
        return elapsed >= source.poll_interval_seconds

    async def run_due_sources_once(self) -> list[CrawlRunRecord]:
        """Evaluate all registered sources and crawl due ones with bounded concurrency."""
        now = datetime.now(timezone.utc)
        sources = self._repository.list_sources(owner_id=None)
        tasks: list[asyncio.Task[CrawlRunRecord]] = []

        for src in sources:
            if not self.is_source_due(src, now):
                continue
            if await self._service.is_source_in_flight(src.source_id):
                continue

            task = asyncio.create_task(
                self._service.crawl_source(
                    source_id=src.source_id,
                    owner_id=src.owner_id,
                    trigger_type="scheduled",
                )
            )
            self._active_crawls.add(task)
            task.add_done_callback(self._active_crawls.discard)
            tasks.append(task)

        if not tasks:
            return []

        results = await asyncio.gather(*tasks, return_exceptions=True)
        completed: list[CrawlRunRecord] = []
        for item in results:
            if isinstance(item, CrawlRunRecord):
                completed.append(item)
        return completed

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_due_sources_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error(
                    "Discovery scheduler iteration failed.",
                    extra={"error_type": type(exc).__name__},
                )
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(), timeout=self._tick_seconds
                )
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        """Start the local background scheduler (only runs while local agent runs)."""
        self._repository.cancel_stale_running_runs(
            finished_at=datetime.now(timezone.utc).isoformat()
        )
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop())
            logger.info("Local discovery scheduler started.")

    async def stop(self) -> None:
        """Gracefully cancel and await the scheduler loop and any active crawls."""
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        for crawl_task in list(self._active_crawls):
            if not crawl_task.done():
                crawl_task.cancel()
        if self._active_crawls:
            await asyncio.gather(*list(self._active_crawls), return_exceptions=True)
        self._task = None
        logger.info("Local discovery scheduler stopped.")
