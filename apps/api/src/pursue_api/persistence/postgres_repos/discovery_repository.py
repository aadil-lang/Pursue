"""Hosted PostgreSQL repository splitting Zone A shared catalog and Zone B tenant subscriptions."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.discovery import (
    CrawlRunRecord,
    DiscoveredJobRecord,
    ExtractedJobListing,
    JobCompensation,
    JobListingStatus,
    JobObservationRecord,
    ObservationEventType,
    RegisteredSource,
    SourceHealthStatus,
    WorkArrangement,
    compute_canonical_dedup_key,
    compute_content_fingerprint,
)
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    iso_to_dt,
    optional_dt_to_iso,
    optional_iso_to_dt,
    parse_uuid,
)

logger = logging.getLogger("pursue_api.persistence.postgres.discovery_repository")


class PostgresDiscoveryRepository(PostgresTenantRepositoryBase):
    """Stores public jobs/sources in Zone A (`public_*`) and per-tenant subscriptions in Zone B under RLS."""

    @staticmethod
    def _row_to_source(row: dict[str, Any], *, tenant_id: str) -> RegisteredSource:
        poll_interval = (
            row.get("custom_poll_interval_seconds")
            if row.get("custom_poll_interval_seconds") is not None
            else row["poll_interval_seconds"]
        )
        enabled = (
            bool(row["sub_enabled"])
            if "sub_enabled" in row and row["sub_enabled"] is not None
            else bool(row["enabled"])
        )
        return RegisteredSource(
            source_id=str(row["id"]),
            owner_id=tenant_id,
            adapter_type=row["adapter_type"],
            employer_name=str(row["employer_name"]),
            board_identifier=row["board_identifier"],
            career_page_url=row["career_page_url"],
            poll_interval_seconds=int(poll_interval),
            enabled=enabled,
            health_status=row["health_status"],
            consecutive_failures=int(row["consecutive_failures"]),
            last_run_at=optional_dt_to_iso(row["last_run_at"]),
            last_success_at=optional_dt_to_iso(row["last_success_at"]),
            last_error_code=row["last_error_code"],
            last_error_message=row["last_error_message"],
            page_structure_fingerprint=row["page_structure_fingerprint"],
            created_at=dt_to_iso(row.get("sub_created_at") or row["created_at"]),
            updated_at=dt_to_iso(row.get("sub_updated_at") or row["updated_at"]),
        )

    @staticmethod
    def _row_to_run(row: dict[str, Any], *, tenant_id: str) -> CrawlRunRecord:
        return CrawlRunRecord(
            run_id=str(row["id"]),
            source_id=str(row["source_id"]),
            owner_id=tenant_id,
            trigger_type=row["trigger_type"],
            status=row["status"],
            started_at=dt_to_iso(row["started_at"]),
            finished_at=optional_dt_to_iso(row["finished_at"]),
            jobs_seen=int(row["jobs_seen"]),
            jobs_new=int(row["jobs_new"]),
            jobs_updated=int(row["jobs_updated"]),
            jobs_reposted=int(row["jobs_reposted"]),
            jobs_expired=int(row["jobs_expired"]),
            duplicates_detected=int(row["duplicates_detected"]),
            warnings=list(row["warnings_json"] or []),
            error_code=row["error_code"],
            error_message=row["error_message"],
        )

    @staticmethod
    def _row_to_job(
        row: dict[str, Any],
        *,
        tenant_id: str,
        duplicate_count: int = 0,
    ) -> DiscoveredJobRecord:
        comp_raw = row["compensation_json"]
        compensation = JobCompensation.model_validate(comp_raw) if comp_raw else None
        return DiscoveredJobRecord(
            job_id=str(row["id"]),
            owner_id=tenant_id,
            source_id=str(row["source_id"]),
            source_kind=row["source_kind"],
            external_listing_id=str(row["external_listing_id"]),
            canonical_dedup_key=str(row["canonical_dedup_key"]),
            employer_name=str(row["employer_name"]),
            title=str(row["title"]),
            description=row["description"],
            responsibilities=list(row["responsibilities_json"] or []),
            qualifications=list(row["qualifications_json"] or []),
            location=row["location"],
            work_arrangement=row["work_arrangement"],
            employment_type=row["employment_type"],
            experience_requirements=row["experience_requirements"],
            compensation=compensation,
            application_url=str(row["application_url"]),
            source_published_at=optional_dt_to_iso(row["source_published_at"]),
            first_seen_at=dt_to_iso(row["first_seen_at"]),
            last_verified_at=dt_to_iso(row["last_verified_at"]),
            last_changed_at=dt_to_iso(row["last_changed_at"]),
            status=row["status"],
            content_fingerprint=str(row["content_fingerprint"]),
            raw_metadata=dict(row["raw_metadata_json"] or {}),
            cross_source_duplicate_count=duplicate_count,
        )

    @staticmethod
    def _row_to_observation(row: dict[str, Any], *, tenant_id: str) -> JobObservationRecord:
        return JobObservationRecord(
            observation_id=str(row["id"]),
            job_id=str(row["job_id"]),
            crawl_run_id=str(row["crawl_run_id"]),
            owner_id=tenant_id,
            event_type=row["event_type"],
            content_fingerprint=str(row["content_fingerprint"]),
            snapshot=dict(row["snapshot_json"] or {}),
            observed_at=dt_to_iso(row["observed_at"]),
        )

    def create_source(
        self,
        source: RegisteredSource,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> RegisteredSource:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=source.owner_id
        )
        proposed_uuid = parse_uuid(source.source_id, resource="Discovery source")
        now_dt = iso_to_dt(source.created_at)
        updated_dt = iso_to_dt(source.updated_at)

        with self._storage.public_transaction(read_only=False) as pub_conn:
            row = pub_conn.execute(
                """
                SELECT pub_register_or_get_discovery_source(
                    %s, %s, %s, %s, %s, %s, %s, %s
                ) AS source_id;
                """,
                (
                    proposed_uuid,
                    source.adapter_type,
                    source.employer_name,
                    source.board_identifier,
                    source.career_page_url,
                    source.poll_interval_seconds,
                    True,
                    now_dt,
                ),
            ).fetchone()
            assert row is not None
            canonical_source_uuid = row["source_id"]

        with self._storage.tenant_transaction(resolved) as t_conn:
            existing_sub = t_conn.execute(
                "SELECT id FROM tenant_source_subscriptions WHERE public_source_id = %s;",
                (canonical_source_uuid,),
            ).fetchone()
            if existing_sub is not None:
                raise DomainValidationError(
                    "Discovery source is already registered for this workspace.",
                    code="duplicate_source",
                )
            t_conn.execute(
                """
                INSERT INTO tenant_source_subscriptions (
                    id, tenant_id, public_source_id, enabled,
                    custom_poll_interval_seconds, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    uuid.uuid4(),
                    resolved.tenant_id,
                    canonical_source_uuid,
                    source.enabled,
                    source.poll_interval_seconds,
                    now_dt,
                    updated_dt,
                ),
            )
            joined = t_conn.execute(
                """
                SELECT p.*,
                       s.enabled AS sub_enabled,
                       s.custom_poll_interval_seconds,
                       s.created_at AS sub_created_at,
                       s.updated_at AS sub_updated_at
                FROM tenant_source_subscriptions s
                JOIN public_discovery_sources p ON p.id = s.public_source_id
                WHERE s.public_source_id = %s;
                """,
                (canonical_source_uuid,),
            ).fetchone()
            assert joined is not None
            return self._row_to_source(joined, tenant_id=str(resolved.tenant_id))

    def list_sources(
        self,
        *,
        owner_id: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[RegisteredSource]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT p.*,
                       s.enabled AS sub_enabled,
                       s.custom_poll_interval_seconds,
                       s.created_at AS sub_created_at,
                       s.updated_at AS sub_updated_at
                FROM tenant_source_subscriptions s
                JOIN public_discovery_sources p ON p.id = s.public_source_id
                ORDER BY s.created_at DESC, p.id DESC;
                """
            ).fetchall()
            return [
                self._row_to_source(row, tenant_id=str(resolved.tenant_id))
                for row in rows
            ]

    def get_source(
        self,
        *,
        source_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> RegisteredSource | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            source_uuid = parse_uuid(source_id, resource="Discovery source")
        except ResourceNotFoundError:
            return None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT p.*,
                       s.enabled AS sub_enabled,
                       s.custom_poll_interval_seconds,
                       s.created_at AS sub_created_at,
                       s.updated_at AS sub_updated_at
                FROM tenant_source_subscriptions s
                JOIN public_discovery_sources p ON p.id = s.public_source_id
                WHERE s.public_source_id = %s;
                """,
                (source_uuid,),
            ).fetchone()
            return (
                self._row_to_source(row, tenant_id=str(resolved.tenant_id))
                if row is not None
                else None
            )

    def update_source(
        self,
        source: RegisteredSource,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=source.owner_id
        )
        source_uuid = parse_uuid(source.source_id, resource="Discovery source")
        updated_dt = iso_to_dt(source.updated_at)

        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                UPDATE tenant_source_subscriptions
                SET enabled = %s,
                    custom_poll_interval_seconds = %s,
                    updated_at = %s
                WHERE public_source_id = %s;
                """,
                (
                    source.enabled,
                    source.poll_interval_seconds,
                    updated_dt,
                    source_uuid,
                ),
            )

    def delete_source(
        self,
        *,
        source_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> bool:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            source_uuid = parse_uuid(source_id, resource="Discovery source")
        except ResourceNotFoundError:
            return False

        with self._storage.tenant_transaction(resolved) as conn:
            cur = conn.execute(
                "DELETE FROM tenant_source_subscriptions WHERE public_source_id = %s;",
                (source_uuid,),
            )
            return int(cur.rowcount) > 0

    def _assert_tenant_subscribed(
        self, resolved: TrustedTenantPrincipal, source_uuid: uuid.UUID
    ) -> None:
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT 1 FROM tenant_source_subscriptions WHERE public_source_id = %s;",
                (source_uuid,),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Discovery source")

    def create_crawl_run(
        self,
        run: CrawlRunRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=run.owner_id)
        run_uuid = parse_uuid(run.run_id, resource="Crawl run")
        source_uuid = parse_uuid(run.source_id, resource="Discovery source")
        self._assert_tenant_subscribed(resolved, source_uuid)

        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                "SELECT pub_create_crawl_run(%s, %s, %s, %s, %s, %s::jsonb);",
                (
                    run_uuid,
                    source_uuid,
                    run.trigger_type,
                    run.status,
                    iso_to_dt(run.started_at),
                    json.dumps(run.warnings, ensure_ascii=True),
                ),
            )

    def cancel_stale_running_runs(self, *, finished_at: str) -> int:
        with self._storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT pub_cancel_stale_crawl_runs(%s) AS cnt;",
                (iso_to_dt(finished_at),),
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0

    def complete_crawl_success(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        listings: list[ExtractedJobListing],
        page_structure_fingerprint: str | None,
        now: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> CrawlRunRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=source.owner_id
        )
        source_uuid = parse_uuid(source.source_id, resource="Discovery source")
        run_uuid = parse_uuid(run.run_id, resource="Crawl run")
        self._assert_tenant_subscribed(resolved, source_uuid)
        now_dt = iso_to_dt(now)

        jobs_new = 0
        jobs_updated = 0
        jobs_reposted = 0
        jobs_expired = 0
        duplicates_detected = 0
        seen_external_ids: set[str] = set()

        with self._storage.public_transaction(read_only=False) as conn:
            existing_rows = conn.execute(
                "SELECT * FROM public_jobs WHERE source_id = %s;",
                (source_uuid,),
            ).fetchall()
            existing_by_ext: dict[str, dict[str, Any]] = {
                str(r["external_listing_id"]): r for r in existing_rows
            }

            for listing in listings:
                if listing.external_listing_id in seen_external_ids:
                    duplicates_detected += 1
                    continue
                seen_external_ids.add(listing.external_listing_id)

                fingerprint = compute_content_fingerprint(listing)
                dedup_key = compute_canonical_dedup_key(
                    employer_name=listing.employer_name,
                    title=listing.title,
                    location=listing.location,
                    work_arrangement=listing.work_arrangement,
                )

                cross_dup = conn.execute(
                    """
                    SELECT id FROM public_jobs
                    WHERE canonical_dedup_key = %s
                      AND source_id <> %s
                      AND status <> 'expired'
                    LIMIT 1;
                    """,
                    (dedup_key, source_uuid),
                ).fetchone()
                if cross_dup is not None:
                    duplicates_detected += 1

                comp_json = (
                    listing.compensation.model_dump_json()
                    if listing.compensation is not None
                    else None
                )
                resp_json = json.dumps(listing.responsibilities, ensure_ascii=True)
                qual_json = json.dumps(listing.qualifications, ensure_ascii=True)
                meta_json = json.dumps(listing.raw_metadata, ensure_ascii=True)
                snapshot_json = json.dumps(listing.model_dump(mode="json"), ensure_ascii=True)

                existing_row = existing_by_ext.get(listing.external_listing_id)
                if existing_row is None:
                    proposed_job_uuid = uuid.uuid4()
                    last_changed_dt = now_dt
                    new_status: JobListingStatus = "active"
                    event_type: ObservationEventType = "new"
                    jobs_new += 1
                else:
                    proposed_job_uuid = existing_row["id"]
                    prev_status = str(existing_row["status"])
                    prev_fp = str(existing_row["content_fingerprint"])
                    if prev_status == "expired":
                        new_status = "reposted"
                        event_type = "reposted"
                        last_changed_dt = now_dt
                        jobs_reposted += 1
                    elif prev_fp != fingerprint:
                        new_status = "updated"
                        event_type = "updated"
                        last_changed_dt = now_dt
                        jobs_updated += 1
                    else:
                        new_status = (
                            prev_status
                            if prev_status in {"active", "updated", "reposted"}
                            else "active"  # type: ignore[assignment]
                        )
                        event_type = "unchanged"
                        last_changed_dt = iso_to_dt(existing_row["last_changed_at"])

                upserted = conn.execute(
                    """
                    SELECT pub_upsert_job(
                        %s, %s, %s, %s, %s, %s, %s, %s,
                        %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s::jsonb,
                        %s, %s, %s, %s, %s, %s, %s::jsonb
                    ) AS job_id;
                    """,
                    (
                        proposed_job_uuid,
                        source_uuid,
                        source.adapter_type,
                        listing.external_listing_id,
                        dedup_key,
                        listing.employer_name,
                        listing.title,
                        listing.description,
                        resp_json,
                        qual_json,
                        listing.location,
                        listing.work_arrangement,
                        listing.employment_type,
                        listing.experience_requirements,
                        comp_json,
                        listing.application_url,
                        optional_iso_to_dt(listing.source_published_at),
                        now_dt,
                        last_changed_dt,
                        new_status,
                        fingerprint,
                        meta_json,
                    ),
                ).fetchone()
                assert upserted is not None
                actual_job_uuid = upserted["job_id"]

                if existing_row is None or event_type != "unchanged":
                    conn.execute(
                        "SELECT pub_insert_job_observation(%s, %s, %s, %s, %s, %s::jsonb, %s);",
                        (
                            uuid.uuid4(),
                            actual_job_uuid,
                            run_uuid,
                            event_type,
                            fingerprint,
                            snapshot_json,
                            now_dt,
                        ),
                    )

            for ext_id, existing_row in existing_by_ext.items():
                if ext_id in seen_external_ids or str(existing_row["status"]) == "expired":
                    continue
                job_uuid = existing_row["id"]
                prev_fp = str(existing_row["content_fingerprint"])
                conn.execute("SELECT pub_mark_job_expired(%s, %s);", (job_uuid, now_dt))
                conn.execute(
                    "SELECT pub_insert_job_observation(%s, %s, %s, 'expired', %s, %s::jsonb, %s);",
                    (
                        uuid.uuid4(),
                        job_uuid,
                        run_uuid,
                        prev_fp,
                        json.dumps(
                            {"status": "expired", "external_listing_id": ext_id},
                            ensure_ascii=True,
                        ),
                        now_dt,
                    ),
                )
                jobs_expired += 1

            conn.execute(
                """
                SELECT pub_complete_source_and_run_success(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s
                );
                """,
                (
                    source_uuid,
                    run_uuid,
                    page_structure_fingerprint,
                    len(seen_external_ids),
                    jobs_new,
                    jobs_updated,
                    jobs_reposted,
                    jobs_expired,
                    duplicates_detected,
                    json.dumps(run.warnings, ensure_ascii=True),
                    now_dt,
                ),
            )
            row = conn.execute(
                "SELECT * FROM public_crawl_runs WHERE id = %s;",
                (run_uuid,),
            ).fetchone()
            assert row is not None
            return self._row_to_run(row, tenant_id=str(resolved.tenant_id))

    def complete_crawl_failure(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        error_code: str,
        error_message: str,
        now: str,
        cancelled: bool = False,
        principal: TrustedTenantPrincipal | None = None,
    ) -> CrawlRunRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=source.owner_id
        )
        source_uuid = parse_uuid(source.source_id, resource="Discovery source")
        run_uuid = parse_uuid(run.run_id, resource="Crawl run")
        self._assert_tenant_subscribed(resolved, source_uuid)

        next_failures = source.consecutive_failures + (0 if cancelled else 1)
        next_health: SourceHealthStatus = source.health_status
        if not cancelled:
            next_health = "failing" if next_failures >= 3 else "degraded"
        run_status = "cancelled" if cancelled else "failed"
        now_dt = iso_to_dt(now)

        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_complete_source_and_run_failure(
                    %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s
                );
                """,
                (
                    source_uuid,
                    run_uuid,
                    next_health,
                    next_failures,
                    run_status,
                    error_code,
                    error_message[:500],
                    json.dumps(run.warnings, ensure_ascii=True),
                    now_dt,
                ),
            )
            row = conn.execute(
                "SELECT * FROM public_crawl_runs WHERE id = %s;",
                (run_uuid,),
            ).fetchone()
            assert row is not None
            return self._row_to_run(row, tenant_id=str(resolved.tenant_id))

    def list_crawl_runs(
        self,
        *,
        source_id: str,
        owner_id: str,
        limit: int = 20,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[CrawlRunRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            source_uuid = parse_uuid(source_id, resource="Discovery source")
        except ResourceNotFoundError:
            return []

        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT r.*
                FROM public_crawl_runs r
                JOIN tenant_source_subscriptions s ON s.public_source_id = r.source_id
                WHERE r.source_id = %s
                ORDER BY r.started_at DESC, r.id DESC
                LIMIT %s;
                """,
                (source_uuid, limit),
            ).fetchall()
            return [self._row_to_run(r, tenant_id=str(resolved.tenant_id)) for r in rows]

    def list_jobs(
        self,
        *,
        owner_id: str,
        source_id: str | None = None,
        status: JobListingStatus | None = None,
        employer_name: str | None = None,
        work_arrangement: WorkArrangement | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DiscoveredJobRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        clauses: list[str] = ["1 = 1"]
        params: list[Any] = []
        if source_id is not None:
            try:
                clauses.append("j.source_id = %s")
                params.append(parse_uuid(source_id, resource="Discovery source"))
            except ResourceNotFoundError:
                return []
        if status is not None:
            clauses.append("j.status = %s")
            params.append(status)
        if employer_name is not None:
            clauses.append("LOWER(j.employer_name) = LOWER(%s)")
            params.append(employer_name.strip())
        if work_arrangement is not None:
            clauses.append("j.work_arrangement = %s")
            params.append(work_arrangement)

        where_sql = " AND ".join(clauses)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                f"""
                SELECT j.*,
                       (
                           SELECT COUNT(*)
                           FROM public_jobs d2
                           JOIN tenant_source_subscriptions s2
                             ON s2.public_source_id = d2.source_id
                           WHERE d2.canonical_dedup_key = j.canonical_dedup_key
                             AND d2.id <> j.id
                             AND d2.status <> 'expired'
                       ) AS dup_count
                FROM public_jobs j
                JOIN tenant_source_subscriptions s ON s.public_source_id = j.source_id
                WHERE {where_sql}
                ORDER BY j.last_verified_at DESC, j.first_seen_at DESC, j.id DESC;
                """,
                tuple(params),
            ).fetchall()
            return [
                self._row_to_job(
                    row,
                    tenant_id=str(resolved.tenant_id),
                    duplicate_count=int(row["dup_count"]),
                )
                for row in rows
            ]

    def get_job(
        self,
        *,
        job_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[DiscoveredJobRecord, list[JobObservationRecord]] | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT j.*,
                       (
                           SELECT COUNT(*)
                           FROM public_jobs d2
                           JOIN tenant_source_subscriptions s2
                             ON s2.public_source_id = d2.source_id
                           WHERE d2.canonical_dedup_key = j.canonical_dedup_key
                             AND d2.id <> j.id
                             AND d2.status <> 'expired'
                       ) AS dup_count
                FROM public_jobs j
                JOIN tenant_source_subscriptions s ON s.public_source_id = j.source_id
                WHERE j.id = %s;
                """,
                (job_uuid,),
            ).fetchone()
            if row is None:
                return None

            obs_rows = conn.execute(
                """
                SELECT * FROM public_job_observations
                WHERE job_id = %s
                ORDER BY observed_at ASC, id ASC;
                """,
                (job_uuid,),
            ).fetchall()
            return (
                self._row_to_job(
                    row,
                    tenant_id=str(resolved.tenant_id),
                    duplicate_count=int(row["dup_count"]),
                ),
                [
                    self._row_to_observation(o, tenant_id=str(resolved.tenant_id))
                    for o in obs_rows
                ],
            )

    def list_changed_job_ids_for_run(
        self,
        *,
        crawl_run_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[str]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            run_uuid = parse_uuid(crawl_run_id, resource="Crawl run")
        except ResourceNotFoundError:
            return []

        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT o.job_id
                FROM public_job_observations o
                JOIN public_crawl_runs r ON r.id = o.crawl_run_id
                JOIN tenant_source_subscriptions s ON s.public_source_id = r.source_id
                WHERE o.crawl_run_id = %s
                  AND o.event_type IN ('new', 'updated', 'reposted', 'expired')
                ORDER BY o.job_id ASC;
                """,
                (run_uuid,),
            ).fetchall()
            return [str(r["job_id"]) for r in rows]
