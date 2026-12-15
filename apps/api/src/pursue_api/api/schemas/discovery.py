"""Pydantic schemas for continuous job discovery endpoints."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.discovery import (
    AdapterType,
    CrawlRunStatus,
    CrawlTriggerType,
    JobCompensation,
    JobListingStatus,
    ObservationEventType,
    SourceHealthStatus,
    WorkArrangement,
)


class RegisterSourceRequest(BaseModel):
    """Request to register a public ATS board or employer career page."""

    model_config = ConfigDict(extra="forbid")

    adapter_type: AdapterType
    employer_name: str = Field(min_length=1)
    board_identifier: str | None = None
    career_page_url: str | None = None
    poll_interval_seconds: int = Field(default=3600, ge=60, le=604800)
    enabled: bool = True


class UpdateSourceRequest(BaseModel):
    """Partial update request for an existing registered discovery source."""

    model_config = ConfigDict(extra="forbid")

    employer_name: str | None = Field(default=None, min_length=1)
    board_identifier: str | None = None
    career_page_url: str | None = None
    poll_interval_seconds: int | None = Field(default=None, ge=60, le=604800)
    enabled: bool | None = None


class DeleteSourceResponseSchema(BaseModel):
    """Confirmation returned after deleting a registered discovery source."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    deleted: bool


class RegisteredSourceResponseSchema(BaseModel):
    """Registered discovery source with health and verification metadata."""

    model_config = ConfigDict(extra="forbid")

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


class DiscoverySourceListResponseSchema(BaseModel):
    """Response listing registered sources and local scheduler status."""

    model_config = ConfigDict(extra="forbid")

    scheduler_running: bool
    monitoring_scope: str
    sources: list[RegisteredSourceResponseSchema]


class CrawlRunResponseSchema(BaseModel):
    """Persistent execution status and change counts for a crawl run."""

    model_config = ConfigDict(extra="forbid")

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


class CrawlRunListResponseSchema(BaseModel):
    """Crawl execution history for a registered source."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    runs: list[CrawlRunResponseSchema]


class CrawlTriggerAcceptedResponseSchema(BaseModel):
    """HTTP 202 acceptance payload when a durable discovery crawl is enqueued for async execution."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool = True
    workflow_id: str
    source_id: str
    workflow_kind: str
    status: str
    deduplicated: bool = False
    crawl_run_id: str | None = None


class DiscoveredJobResponseSchema(BaseModel):
    """Normalized job listing with lifecycle and deduplication metadata."""

    model_config = ConfigDict(extra="forbid")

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
    cross_source_duplicate_count: int


class DiscoveredJobListResponseSchema(BaseModel):
    """Filtered list of discovered jobs."""

    model_config = ConfigDict(extra="forbid")

    jobs: list[DiscoveredJobResponseSchema]


class JobObservationResponseSchema(BaseModel):
    """Historical observation snapshot for a discovered job."""

    model_config = ConfigDict(extra="forbid")

    observation_id: str
    job_id: str
    crawl_run_id: str
    event_type: ObservationEventType
    content_fingerprint: str
    snapshot: dict[str, Any]
    observed_at: str


class DiscoveredJobDetailResponseSchema(BaseModel):
    """Single discovered job with full observation history."""

    model_config = ConfigDict(extra="forbid")

    job: DiscoveredJobResponseSchema
    observations: list[JobObservationResponseSchema]
