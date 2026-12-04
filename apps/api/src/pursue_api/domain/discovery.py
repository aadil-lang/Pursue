"""Typed domain models, fingerprinting, and protocols for job discovery."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

AdapterType = Literal["greenhouse", "lever", "ashby", "career_page"]
SourceHealthStatus = Literal["unverified", "healthy", "degraded", "failing"]
WorkArrangement = Literal["remote", "hybrid", "onsite", "flexible", "unknown"]
JobListingStatus = Literal["active", "updated", "reposted", "expired"]
CrawlTriggerType = Literal["manual", "scheduled"]
CrawlRunStatus = Literal["running", "succeeded", "failed", "cancelled"]
ObservationEventType = Literal["new", "unchanged", "updated", "reposted", "expired"]


class JobCompensation(BaseModel):
    """Explicitly stated compensation data from a job source (never fabricated)."""

    model_config = ConfigDict(extra="forbid")

    summary: str | None = None
    currency: str | None = None
    min_amount: float | None = Field(default=None, ge=0.0)
    max_amount: float | None = Field(default=None, ge=0.0)
    period: str | None = None


class ExtractedJobListing(BaseModel):
    """Normalized, untrusted listing parsed by a source adapter before persistence."""

    model_config = ConfigDict(extra="forbid")

    external_listing_id: str = Field(min_length=1)
    employer_name: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str | None = None
    responsibilities: list[str] = Field(default_factory=list)
    qualifications: list[str] = Field(default_factory=list)
    location: str | None = None
    work_arrangement: WorkArrangement = "unknown"
    employment_type: str | None = None
    experience_requirements: str | None = None
    compensation: JobCompensation | None = None
    application_url: str = Field(min_length=1)
    source_published_at: str | None = None
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AdapterFetchResult:
    """Output returned by a JobSourceAdapter for a single source crawl."""

    listings: list[ExtractedJobListing]
    page_structure_fingerprint: str | None = None
    warnings: list[str] | None = None


@dataclass(frozen=True, slots=True)
class RegisteredSource:
    """Registered ATS board or public career page monitored locally."""

    source_id: str
    owner_id: str
    adapter_type: AdapterType
    employer_name: str
    board_identifier: str | None
    career_page_url: str | None
    poll_interval_seconds: int
    enabled: bool
    health_status: SourceHealthStatus
    consecutive_failures: int
    last_run_at: str | None
    last_success_at: str | None
    last_error_code: str | None
    last_error_message: str | None
    page_structure_fingerprint: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class DiscoveredJobRecord:
    """Persisted, normalized job record with lifecycle and deduplication metadata."""

    job_id: str
    owner_id: str
    source_id: str
    source_kind: AdapterType
    external_listing_id: str
    canonical_dedup_key: str
    employer_name: str
    title: str
    description: str | None
    responsibilities: list[str]
    qualifications: list[str]
    location: str | None
    work_arrangement: WorkArrangement
    employment_type: str | None
    experience_requirements: str | None
    compensation: JobCompensation | None
    application_url: str
    source_published_at: str | None
    first_seen_at: str
    last_verified_at: str
    last_changed_at: str
    status: JobListingStatus
    content_fingerprint: str
    raw_metadata: dict[str, Any]
    cross_source_duplicate_count: int = 0


@dataclass(frozen=True, slots=True)
class JobObservationRecord:
    """Historical snapshot of a job observation during a crawl run."""

    observation_id: str
    job_id: str
    crawl_run_id: str
    owner_id: str
    event_type: ObservationEventType
    content_fingerprint: str
    snapshot: dict[str, Any]
    observed_at: str


@dataclass(frozen=True, slots=True)
class CrawlRunRecord:
    """Persistent execution record for a manual or scheduled crawl."""

    run_id: str
    source_id: str
    owner_id: str
    trigger_type: CrawlTriggerType
    status: CrawlRunStatus
    started_at: str
    finished_at: str | None
    jobs_seen: int
    jobs_new: int
    jobs_updated: int
    jobs_reposted: int
    jobs_expired: int
    duplicates_detected: int
    warnings: list[str]
    error_code: str | None
    error_message: str | None


def _normalize_token(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value.strip().lower())


def compute_content_fingerprint(listing: ExtractedJobListing) -> str:
    """Compute deterministic SHA-256 fingerprint over meaningful job content."""
    payload = {
        "title": _normalize_token(listing.title),
        "description": _normalize_token(listing.description),
        "responsibilities": [_normalize_token(r) for r in listing.responsibilities],
        "qualifications": [_normalize_token(q) for q in listing.qualifications],
        "location": _normalize_token(listing.location),
        "work_arrangement": listing.work_arrangement,
        "employment_type": _normalize_token(listing.employment_type),
        "experience_requirements": _normalize_token(listing.experience_requirements),
        "compensation": (
            listing.compensation.model_dump(mode="json")
            if listing.compensation is not None
            else None
        ),
        "application_url": listing.application_url.strip(),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_canonical_dedup_key(
    *,
    employer_name: str,
    title: str,
    location: str | None,
    work_arrangement: WorkArrangement,
) -> str:
    """Compute a deterministic cross-source matching key for duplicate detection."""
    loc_key = _normalize_token(location) or work_arrangement
    raw = "|".join(
        [
            _normalize_token(employer_name),
            _normalize_token(title),
            loc_key,
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class JobSourceAdapter(Protocol):
    """Common interface implemented by ATS and career-page adapters."""

    @property
    def adapter_type(self) -> AdapterType: ...

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult: ...


class DiscoveryRepository(Protocol):
    """Encrypted SQLCipher persistence contract for discovery sources, jobs, and crawls."""

    def create_source(self, source: RegisteredSource) -> None: ...

    def list_sources(self, *, owner_id: str | None = None) -> list[RegisteredSource]: ...

    def get_source(
        self, *, source_id: str, owner_id: str
    ) -> RegisteredSource | None: ...

    def update_source(self, source: RegisteredSource) -> None: ...

    def delete_source(self, *, source_id: str, owner_id: str) -> bool: ...

    def create_crawl_run(self, run: CrawlRunRecord) -> None: ...

    def cancel_stale_running_runs(self, *, finished_at: str) -> int: ...

    def complete_crawl_success(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        listings: list[ExtractedJobListing],
        page_structure_fingerprint: str | None,
        now: str,
    ) -> CrawlRunRecord: ...

    def complete_crawl_failure(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        error_code: str,
        error_message: str,
        now: str,
        cancelled: bool = False,
    ) -> CrawlRunRecord: ...

    def list_crawl_runs(
        self, *, source_id: str, owner_id: str, limit: int = 20
    ) -> list[CrawlRunRecord]: ...

    def list_jobs(
        self,
        *,
        owner_id: str,
        source_id: str | None = None,
        status: JobListingStatus | None = None,
        employer_name: str | None = None,
        work_arrangement: WorkArrangement | None = None,
    ) -> list[DiscoveredJobRecord]: ...

    def get_job(
        self, *, job_id: str, owner_id: str
    ) -> tuple[DiscoveredJobRecord, list[JobObservationRecord]] | None: ...

    def list_changed_job_ids_for_run(
        self, *, crawl_run_id: str, owner_id: str
    ) -> list[str]: ...
