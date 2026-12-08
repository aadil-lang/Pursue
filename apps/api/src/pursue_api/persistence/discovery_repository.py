"""SQLCipher repository for job discovery sources, jobs, observations, and crawl runs."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

try:
    from sqlcipher3 import dbapi2 as sqlcipher
except ImportError:  # pragma: no cover - optional in hosted non-SQLite builds
    sqlcipher = None  # type: ignore[assignment]

from pursue_api.core.exceptions import PersistenceError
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
from pursue_api.persistence.sqlite import SQLiteStorageBoundary

logger = logging.getLogger("pursue_api.persistence.discovery_repository")


class SQLCipherDiscoveryRepository:
    """Transactional SQLCipher repository for job discovery state."""

    def __init__(self, storage: SQLiteStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _row_to_source(row: Any) -> RegisteredSource:
        return RegisteredSource(
            source_id=str(row["id"]),
            owner_id=str(row["owner_id"]),
            adapter_type=row["adapter_type"],
            employer_name=str(row["employer_name"]),
            board_identifier=row["board_identifier"],
            career_page_url=row["career_page_url"],
            poll_interval_seconds=int(row["poll_interval_seconds"]),
            enabled=bool(row["enabled"]),
            health_status=row["health_status"],
            consecutive_failures=int(row["consecutive_failures"]),
            last_run_at=row["last_run_at"],
            last_success_at=row["last_success_at"],
            last_error_code=row["last_error_code"],
            last_error_message=row["last_error_message"],
            page_structure_fingerprint=row["page_structure_fingerprint"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _row_to_run(row: Any) -> CrawlRunRecord:
        return CrawlRunRecord(
            run_id=str(row["id"]),
            source_id=str(row["source_id"]),
            owner_id=str(row["owner_id"]),
            trigger_type=row["trigger_type"],
            status=row["status"],
            started_at=str(row["started_at"]),
            finished_at=row["finished_at"],
            jobs_seen=int(row["jobs_seen"]),
            jobs_new=int(row["jobs_new"]),
            jobs_updated=int(row["jobs_updated"]),
            jobs_reposted=int(row["jobs_reposted"]),
            jobs_expired=int(row["jobs_expired"]),
            duplicates_detected=int(row["duplicates_detected"]),
            warnings=list(json.loads(row["warnings_json"])),
            error_code=row["error_code"],
            error_message=row["error_message"],
        )

    @staticmethod
    def _row_to_job(row: Any, duplicate_count: int = 0) -> DiscoveredJobRecord:
        comp_raw = row["compensation_json"]
        compensation = (
            JobCompensation.model_validate_json(comp_raw) if comp_raw else None
        )
        return DiscoveredJobRecord(
            job_id=str(row["id"]),
            owner_id=str(row["owner_id"]),
            source_id=str(row["source_id"]),
            source_kind=row["source_kind"],
            external_listing_id=str(row["external_listing_id"]),
            canonical_dedup_key=str(row["canonical_dedup_key"]),
            employer_name=str(row["employer_name"]),
            title=str(row["title"]),
            description=row["description"],
            responsibilities=list(json.loads(row["responsibilities_json"])),
            qualifications=list(json.loads(row["qualifications_json"])),
            location=row["location"],
            work_arrangement=row["work_arrangement"],
            employment_type=row["employment_type"],
            experience_requirements=row["experience_requirements"],
            compensation=compensation,
            application_url=str(row["application_url"]),
            source_published_at=row["source_published_at"],
            first_seen_at=str(row["first_seen_at"]),
            last_verified_at=str(row["last_verified_at"]),
            last_changed_at=str(row["last_changed_at"]),
            status=row["status"],
            content_fingerprint=str(row["content_fingerprint"]),
            raw_metadata=dict(json.loads(row["raw_metadata_json"])),
            cross_source_duplicate_count=duplicate_count,
        )

    @staticmethod
    def _row_to_observation(row: Any) -> JobObservationRecord:
        return JobObservationRecord(
            observation_id=str(row["id"]),
            job_id=str(row["job_id"]),
            crawl_run_id=str(row["crawl_run_id"]),
            owner_id=str(row["owner_id"]),
            event_type=row["event_type"],
            content_fingerprint=str(row["content_fingerprint"]),
            snapshot=dict(json.loads(row["snapshot_json"])),
            observed_at=str(row["observed_at"]),
        )

    def create_source(self, source: RegisteredSource) -> None:
        try:
            with self._storage.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO discovery_sources (
                        id, owner_id, adapter_type, employer_name, board_identifier,
                        career_page_url, poll_interval_seconds, enabled, health_status,
                        consecutive_failures, last_run_at, last_success_at,
                        last_error_code, last_error_message, page_structure_fingerprint,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        source.source_id,
                        source.owner_id,
                        source.adapter_type,
                        source.employer_name,
                        source.board_identifier,
                        source.career_page_url,
                        source.poll_interval_seconds,
                        1 if source.enabled else 0,
                        source.health_status,
                        source.consecutive_failures,
                        source.last_run_at,
                        source.last_success_at,
                        source.last_error_code,
                        source.last_error_message,
                        source.page_structure_fingerprint,
                        source.created_at,
                        source.updated_at,
                    ),
                )
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to persist discovery source.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to persist discovery source.") from exc

    def list_sources(self, *, owner_id: str | None = None) -> list[RegisteredSource]:
        try:
            with self._storage.read_connection() as conn:
                if owner_id is not None:
                    rows = conn.execute(
                        "SELECT * FROM discovery_sources WHERE owner_id = ? ORDER BY created_at DESC, rowid DESC;",
                        (owner_id,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM discovery_sources ORDER BY created_at DESC, rowid DESC;"
                    ).fetchall()
                return [self._row_to_source(row) for row in rows]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to list discovery sources.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to list discovery sources.") from exc

    def get_source(
        self, *, source_id: str, owner_id: str
    ) -> RegisteredSource | None:
        try:
            with self._storage.read_connection() as conn:
                row = conn.execute(
                    "SELECT * FROM discovery_sources WHERE id = ? AND owner_id = ?;",
                    (source_id, owner_id),
                ).fetchone()
                return self._row_to_source(row) if row is not None else None
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to load discovery source.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load discovery source.") from exc

    def update_source(self, source: RegisteredSource) -> None:
        try:
            with self._storage.transaction() as conn:
                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET employer_name = ?,
                        board_identifier = ?,
                        career_page_url = ?,
                        poll_interval_seconds = ?,
                        enabled = ?,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        source.employer_name,
                        source.board_identifier,
                        source.career_page_url,
                        source.poll_interval_seconds,
                        1 if source.enabled else 0,
                        source.updated_at,
                        source.source_id,
                        source.owner_id,
                    ),
                )
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to update discovery source.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to update discovery source.") from exc

    def delete_source(self, *, source_id: str, owner_id: str) -> bool:
        try:
            with self._storage.transaction() as conn:
                cursor = conn.execute(
                    "DELETE FROM discovery_sources WHERE id = ? AND owner_id = ?;",
                    (source_id, owner_id),
                )
                return int(cursor.rowcount) > 0
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to delete discovery source.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to delete discovery source.") from exc

    def create_crawl_run(self, run: CrawlRunRecord) -> None:
        try:
            with self._storage.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO crawl_runs (
                        id, source_id, owner_id, trigger_type, status,
                        started_at, finished_at, jobs_seen, jobs_new,
                        jobs_updated, jobs_reposted, jobs_expired,
                        duplicates_detected, warnings_json, error_code, error_message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        run.run_id,
                        run.source_id,
                        run.owner_id,
                        run.trigger_type,
                        run.status,
                        run.started_at,
                        run.finished_at,
                        run.jobs_seen,
                        run.jobs_new,
                        run.jobs_updated,
                        run.jobs_reposted,
                        run.jobs_expired,
                        run.duplicates_detected,
                        json.dumps(run.warnings, ensure_ascii=True),
                        run.error_code,
                        run.error_message,
                    ),
                )
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to create crawl run record.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to create crawl run record.") from exc

    def cancel_stale_running_runs(self, *, finished_at: str) -> int:
        try:
            with self._storage.transaction() as conn:
                cursor = conn.execute(
                    """
                    UPDATE crawl_runs
                    SET status = 'cancelled',
                        finished_at = ?,
                        error_code = 'interrupted_shutdown',
                        error_message = COALESCE(
                            error_message,
                            'Crawl was interrupted by an unclean shutdown and cancelled on startup.'
                        )
                    WHERE status = 'running';
                    """,
                    (finished_at,),
                )
                return int(cursor.rowcount)
        except sqlcipher.Error as exc:
            logger.warning(
                "Failed to clean up interrupted crawl runs.",
                extra={"error_type": type(exc).__name__},
            )
            return 0

    @staticmethod
    def _insert_observation(
        conn: Any,
        *,
        job_id: str,
        crawl_run_id: str,
        owner_id: str,
        event_type: ObservationEventType,
        content_fingerprint: str,
        snapshot: dict[str, Any],
        observed_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO job_observations (
                id, job_id, crawl_run_id, owner_id, event_type,
                content_fingerprint, snapshot_json, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                str(uuid.uuid4()),
                job_id,
                crawl_run_id,
                owner_id,
                event_type,
                content_fingerprint,
                json.dumps(snapshot, ensure_ascii=True),
                observed_at,
            ),
        )

    def complete_crawl_success(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        listings: list[ExtractedJobListing],
        page_structure_fingerprint: str | None,
        now: str,
    ) -> CrawlRunRecord:
        jobs_new = 0
        jobs_updated = 0
        jobs_reposted = 0
        jobs_expired = 0
        duplicates_detected = 0
        seen_external_ids: set[str] = set()

        try:
            with self._storage.transaction() as conn:
                existing_rows = conn.execute(
                    """
                    SELECT * FROM discovered_jobs
                    WHERE source_id = ? AND owner_id = ?;
                    """,
                    (source.source_id, source.owner_id),
                ).fetchall()
                existing_by_ext: dict[str, Any] = {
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
                        SELECT id FROM discovered_jobs
                        WHERE owner_id = ? AND canonical_dedup_key = ?
                          AND source_id != ? AND status != 'expired'
                        LIMIT 1;
                        """,
                        (source.owner_id, dedup_key, source.source_id),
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
                    snapshot = listing.model_dump(mode="json")

                    existing_row = existing_by_ext.get(listing.external_listing_id)
                    if existing_row is None:
                        job_id = str(uuid.uuid4())
                        conn.execute(
                            """
                            INSERT INTO discovered_jobs (
                                id, owner_id, source_id, source_kind, external_listing_id,
                                canonical_dedup_key, employer_name, title, description,
                                responsibilities_json, qualifications_json, location,
                                work_arrangement, employment_type, experience_requirements,
                                compensation_json, application_url, source_published_at,
                                first_seen_at, last_verified_at, last_changed_at, status,
                                content_fingerprint, raw_metadata_json
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                job_id,
                                source.owner_id,
                                source.source_id,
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
                                listing.source_published_at,
                                now,
                                now,
                                now,
                                "active",
                                fingerprint,
                                meta_json,
                            ),
                        )
                        self._insert_observation(
                            conn,
                            job_id=job_id,
                            crawl_run_id=run.run_id,
                            owner_id=source.owner_id,
                            event_type="new",
                            content_fingerprint=fingerprint,
                            snapshot=snapshot,
                            observed_at=now,
                        )
                        jobs_new += 1
                    else:
                        job_id = str(existing_row["id"])
                        prev_status = str(existing_row["status"])
                        prev_fp = str(existing_row["content_fingerprint"])
                        preserved_pub = (
                            listing.source_published_at
                            or existing_row["source_published_at"]
                        )

                        if prev_status == "expired":
                            new_status: JobListingStatus = "reposted"
                            event_type: ObservationEventType = "reposted"
                            last_changed_at = now
                            jobs_reposted += 1
                        elif prev_fp != fingerprint:
                            new_status = "updated"
                            event_type = "updated"
                            last_changed_at = now
                            jobs_updated += 1
                        else:
                            new_status = (
                                prev_status
                                if prev_status in {"active", "updated", "reposted"}
                                else "active"
                            )
                            event_type = "unchanged"
                            last_changed_at = str(existing_row["last_changed_at"])

                        conn.execute(
                            """
                            UPDATE discovered_jobs
                            SET canonical_dedup_key = ?, employer_name = ?, title = ?,
                                description = ?, responsibilities_json = ?, qualifications_json = ?,
                                location = ?, work_arrangement = ?, employment_type = ?,
                                experience_requirements = ?, compensation_json = ?,
                                application_url = ?, source_published_at = ?,
                                last_verified_at = ?, last_changed_at = ?, status = ?,
                                content_fingerprint = ?, raw_metadata_json = ?
                            WHERE id = ? AND owner_id = ?;
                            """,
                            (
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
                                preserved_pub,
                                now,
                                last_changed_at,
                                new_status,
                                fingerprint,
                                meta_json,
                                job_id,
                                source.owner_id,
                            ),
                        )
                        if event_type != "unchanged":
                            self._insert_observation(
                                conn,
                                job_id=job_id,
                                crawl_run_id=run.run_id,
                                owner_id=source.owner_id,
                                event_type=event_type,
                                content_fingerprint=fingerprint,
                                snapshot=snapshot,
                                observed_at=now,
                            )

                # Mark missing active/updated/reposted listings as expired ONLY on clean crawl success.
                for ext_id, existing_row in existing_by_ext.items():
                    if ext_id in seen_external_ids:
                        continue
                    if str(existing_row["status"]) == "expired":
                        continue
                    job_id = str(existing_row["id"])
                    prev_fp = str(existing_row["content_fingerprint"])
                    conn.execute(
                        """
                        UPDATE discovered_jobs
                        SET status = 'expired', last_changed_at = ?
                        WHERE id = ? AND owner_id = ?;
                        """,
                        (now, job_id, source.owner_id),
                    )
                    self._insert_observation(
                        conn,
                        job_id=job_id,
                        crawl_run_id=run.run_id,
                        owner_id=source.owner_id,
                        event_type="expired",
                        content_fingerprint=prev_fp,
                        snapshot={"status": "expired", "external_listing_id": ext_id},
                        observed_at=now,
                    )
                    jobs_expired += 1

                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET health_status = 'healthy',
                        consecutive_failures = 0,
                        last_run_at = ?,
                        last_success_at = ?,
                        last_error_code = NULL,
                        last_error_message = NULL,
                        page_structure_fingerprint = COALESCE(?, page_structure_fingerprint),
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        now,
                        now,
                        page_structure_fingerprint,
                        now,
                        source.source_id,
                        source.owner_id,
                    ),
                )

                conn.execute(
                    """
                    UPDATE crawl_runs
                    SET status = 'succeeded',
                        finished_at = ?,
                        jobs_seen = ?,
                        jobs_new = ?,
                        jobs_updated = ?,
                        jobs_reposted = ?,
                        jobs_expired = ?,
                        duplicates_detected = ?,
                        warnings_json = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        now,
                        len(seen_external_ids),
                        jobs_new,
                        jobs_updated,
                        jobs_reposted,
                        jobs_expired,
                        duplicates_detected,
                        json.dumps(run.warnings, ensure_ascii=True),
                        run.run_id,
                        source.owner_id,
                    ),
                )

                row = conn.execute(
                    "SELECT * FROM crawl_runs WHERE id = ?;", (run.run_id,)
                ).fetchone()
                return self._row_to_run(row)
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to persist crawl results.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to persist discovery crawl results.") from exc

    def complete_crawl_failure(
        self,
        *,
        source: RegisteredSource,
        run: CrawlRunRecord,
        error_code: str,
        error_message: str,
        now: str,
        cancelled: bool = False,
    ) -> CrawlRunRecord:
        """Record crawl failure WITHOUT marking existing source jobs as expired."""
        next_failures = source.consecutive_failures + (0 if cancelled else 1)
        next_health: SourceHealthStatus = source.health_status
        if not cancelled:
            next_health = "failing" if next_failures >= 3 else "degraded"
        run_status = "cancelled" if cancelled else "failed"

        try:
            with self._storage.transaction() as conn:
                conn.execute(
                    """
                    UPDATE discovery_sources
                    SET health_status = ?,
                        consecutive_failures = ?,
                        last_run_at = ?,
                        last_error_code = ?,
                        last_error_message = ?,
                        updated_at = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        next_health,
                        next_failures,
                        now,
                        error_code,
                        error_message[:500],
                        now,
                        source.source_id,
                        source.owner_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE crawl_runs
                    SET status = ?,
                        finished_at = ?,
                        warnings_json = ?,
                        error_code = ?,
                        error_message = ?
                    WHERE id = ? AND owner_id = ?;
                    """,
                    (
                        run_status,
                        now,
                        json.dumps(run.warnings, ensure_ascii=True),
                        error_code,
                        error_message[:500],
                        run.run_id,
                        source.owner_id,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM crawl_runs WHERE id = ?;", (run.run_id,)
                ).fetchone()
                return self._row_to_run(row)
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to record crawl failure state.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to record crawl failure state.") from exc

    def list_crawl_runs(
        self, *, source_id: str, owner_id: str, limit: int = 20
    ) -> list[CrawlRunRecord]:
        try:
            conn = self._storage.get_connection()
            rows = conn.execute(
                """
                SELECT * FROM crawl_runs
                WHERE source_id = ? AND owner_id = ?
                ORDER BY started_at DESC, rowid DESC
                LIMIT ?;
                """,
                (source_id, owner_id, limit),
            ).fetchall()
            return [self._row_to_run(row) for row in rows]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to query crawl runs.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load crawl execution history.") from exc

    def list_jobs(
        self,
        *,
        owner_id: str,
        source_id: str | None = None,
        status: JobListingStatus | None = None,
        employer_name: str | None = None,
        work_arrangement: WorkArrangement | None = None,
    ) -> list[DiscoveredJobRecord]:
        try:
            conn = self._storage.get_connection()
            clauses = ["owner_id = ?"]
            params: list[Any] = [owner_id]
            if source_id is not None:
                clauses.append("source_id = ?")
                params.append(source_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            if employer_name is not None:
                clauses.append("LOWER(employer_name) = LOWER(?)")
                params.append(employer_name.strip())
            if work_arrangement is not None:
                clauses.append("work_arrangement = ?")
                params.append(work_arrangement)

            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                f"""
                SELECT j.*,
                       (
                           SELECT COUNT(*)
                           FROM discovered_jobs d2
                           WHERE d2.owner_id = j.owner_id
                             AND d2.canonical_dedup_key = j.canonical_dedup_key
                             AND d2.id != j.id
                             AND d2.status != 'expired'
                       ) AS dup_count
                FROM discovered_jobs j
                WHERE {where_sql}
                ORDER BY j.last_verified_at DESC, j.first_seen_at DESC, j.rowid DESC;
                """,
                tuple(params),
            ).fetchall()
            return [
                self._row_to_job(row, duplicate_count=int(row["dup_count"]))
                for row in rows
            ]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to list discovered jobs.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to query discovered jobs.") from exc

    def get_job(
        self, *, job_id: str, owner_id: str
    ) -> tuple[DiscoveredJobRecord, list[JobObservationRecord]] | None:
        try:
            with self._storage.read_connection() as conn:
                row = conn.execute(
                    """
                    SELECT j.*,
                           (
                               SELECT COUNT(*)
                               FROM discovered_jobs d2
                               WHERE d2.owner_id = j.owner_id
                                 AND d2.canonical_dedup_key = j.canonical_dedup_key
                                 AND d2.id != j.id
                                 AND d2.status != 'expired'
                           ) AS dup_count
                    FROM discovered_jobs j
                    WHERE j.id = ? AND j.owner_id = ?;
                    """,
                    (job_id, owner_id),
                ).fetchone()
                if row is None:
                    return None

                obs_rows = conn.execute(
                    """
                    SELECT * FROM job_observations
                    WHERE job_id = ? AND owner_id = ?
                    ORDER BY observed_at ASC, rowid ASC;
                    """,
                    (job_id, owner_id),
                ).fetchall()
                return (
                    self._row_to_job(row, duplicate_count=int(row["dup_count"])),
                    [self._row_to_observation(o) for o in obs_rows],
                )
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to inspect discovered job.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load discovered job.") from exc

    def list_changed_job_ids_for_run(
        self, *, crawl_run_id: str, owner_id: str
    ) -> list[str]:
        """Return distinct job IDs that were created, updated, reposted, or expired in a run."""
        try:
            with self._storage.read_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT DISTINCT job_id
                    FROM job_observations
                    WHERE crawl_run_id = ?
                      AND owner_id = ?
                      AND event_type IN ('new', 'updated', 'reposted', 'expired')
                    ORDER BY rowid ASC;
                    """,
                    (crawl_run_id, owner_id),
                ).fetchall()
                return [str(r["job_id"]) for r in rows]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to list changed job IDs for crawl run.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to query crawl run observations.") from exc
