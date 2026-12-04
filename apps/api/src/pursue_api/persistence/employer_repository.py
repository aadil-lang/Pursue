"""SQLCipher-backed repository for Employer Intelligence & Vacancy Verification."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.domain.employer_intelligence import (
    DuplicateRepostRelationRecord,
    EmployerAliasRecord,
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
    EmployerResearchRunRecord,
    VacancyVerificationRecord,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class SQLCipherEmployerRepository:
    """Persists employers, aliases, evidence, verifications, duplicates, and runs in SQLCipher."""

    def __init__(self, boundary: SQLiteStorageBoundary) -> None:
        self._boundary = boundary

    def upsert_employer(self, employer: EmployerRecord) -> EmployerRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO employers (
                    id, owner_id, canonical_name, normalized_name, employer_kind,
                    official_website, official_domain, careers_page_url,
                    identity_status, identity_confidence, industry, summary,
                    products_services_json, engineering_focus_json, locations_json,
                    public_hiring_notes, last_researched_at, stale_after_hours,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    canonical_name = excluded.canonical_name,
                    normalized_name = excluded.normalized_name,
                    employer_kind = excluded.employer_kind,
                    official_website = excluded.official_website,
                    official_domain = excluded.official_domain,
                    careers_page_url = excluded.careers_page_url,
                    identity_status = excluded.identity_status,
                    identity_confidence = excluded.identity_confidence,
                    industry = excluded.industry,
                    summary = excluded.summary,
                    products_services_json = excluded.products_services_json,
                    engineering_focus_json = excluded.engineering_focus_json,
                    locations_json = excluded.locations_json,
                    public_hiring_notes = excluded.public_hiring_notes,
                    last_researched_at = excluded.last_researched_at,
                    stale_after_hours = excluded.stale_after_hours,
                    updated_at = excluded.updated_at;
                """,
                (
                    employer.employer_id,
                    employer.owner_id,
                    employer.canonical_name,
                    employer.normalized_name,
                    employer.employer_kind,
                    employer.official_website,
                    employer.official_domain,
                    employer.careers_page_url,
                    employer.identity_status,
                    employer.identity_confidence,
                    employer.industry,
                    employer.summary,
                    json.dumps(employer.products_services, ensure_ascii=True),
                    json.dumps(employer.engineering_focus, ensure_ascii=True),
                    json.dumps(employer.locations, ensure_ascii=True),
                    employer.public_hiring_notes,
                    employer.last_researched_at,
                    employer.stale_after_hours,
                    employer.created_at,
                    employer.updated_at,
                ),
            )
        return employer

    def list_employers(self, *, owner_id: str) -> list[EmployerRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, owner_id, canonical_name, normalized_name, employer_kind,
                   official_website, official_domain, careers_page_url,
                   identity_status, identity_confidence, industry, summary,
                   products_services_json, engineering_focus_json, locations_json,
                   public_hiring_notes, last_researched_at, stale_after_hours,
                   created_at, updated_at
            FROM employers
            WHERE owner_id = ?
            ORDER BY updated_at DESC, canonical_name ASC;
            """,
            (owner_id,),
        ).fetchall()
        return [self._row_to_employer(r) for r in rows]

    def get_employer(
        self, *, employer_id: str, owner_id: str
    ) -> EmployerRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, canonical_name, normalized_name, employer_kind,
                   official_website, official_domain, careers_page_url,
                   identity_status, identity_confidence, industry, summary,
                   products_services_json, engineering_focus_json, locations_json,
                   public_hiring_notes, last_researched_at, stale_after_hours,
                   created_at, updated_at
            FROM employers
            WHERE id = ? AND owner_id = ?;
            """,
            (employer_id, owner_id),
        ).fetchone()
        return self._row_to_employer(row) if row else None

    def upsert_alias(self, alias: EmployerAliasRecord) -> EmployerAliasRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO employer_aliases (
                    id, employer_id, owner_id, alias_name, normalized_alias,
                    alias_kind, source_id, board_identifier, domain, confidence,
                    resolution_status, rationale, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, employer_id, normalized_alias, alias_kind) DO UPDATE SET
                    alias_name = excluded.alias_name,
                    source_id = COALESCE(excluded.source_id, employer_aliases.source_id),
                    board_identifier = COALESCE(excluded.board_identifier, employer_aliases.board_identifier),
                    domain = COALESCE(excluded.domain, employer_aliases.domain),
                    confidence = excluded.confidence,
                    resolution_status = CASE
                        WHEN employer_aliases.resolution_status IN ('confirmed', 'rejected')
                        THEN employer_aliases.resolution_status
                        ELSE excluded.resolution_status
                    END,
                    rationale = excluded.rationale,
                    updated_at = excluded.updated_at;
                """,
                (
                    alias.alias_id,
                    alias.employer_id,
                    alias.owner_id,
                    alias.alias_name,
                    alias.normalized_alias,
                    alias.alias_kind,
                    alias.source_id,
                    alias.board_identifier,
                    alias.domain,
                    alias.confidence,
                    alias.resolution_status,
                    alias.rationale,
                    alias.created_at,
                    alias.updated_at,
                ),
            )
        return alias

    def update_alias_status(
        self,
        *,
        owner_id: str,
        employer_id: str,
        alias_id: str,
        status: str,
        rationale: str,
        updated_at: str,
    ) -> EmployerAliasRecord | None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE employer_aliases
                SET resolution_status = ?, rationale = ?, updated_at = ?
                WHERE owner_id = ? AND employer_id = ? AND id = ?;
                """,
                (status, rationale, updated_at, owner_id, employer_id, alias_id),
            )
        aliases = self.list_aliases(owner_id=owner_id, employer_id=employer_id)
        for a in aliases:
            if a.alias_id == alias_id:
                return a
        return None

    def list_aliases(
        self, *, owner_id: str, employer_id: str | None = None
    ) -> list[EmployerAliasRecord]:
        conn = self._boundary.get_connection()
        if employer_id is not None:
            rows = conn.execute(
                """
                SELECT id, employer_id, owner_id, alias_name, normalized_alias,
                       alias_kind, source_id, board_identifier, domain, confidence,
                       resolution_status, rationale, created_at, updated_at
                FROM employer_aliases
                WHERE owner_id = ? AND employer_id = ?
                ORDER BY confidence DESC, created_at ASC;
                """,
                (owner_id, employer_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, employer_id, owner_id, alias_name, normalized_alias,
                       alias_kind, source_id, board_identifier, domain, confidence,
                       resolution_status, rationale, created_at, updated_at
                FROM employer_aliases
                WHERE owner_id = ?
                ORDER BY confidence DESC, created_at ASC;
                """,
                (owner_id,),
            ).fetchall()
        return [self._row_to_alias(r) for r in rows]

    def add_evidence(
        self, evidence_list: list[EmployerEvidenceRecord]
    ) -> int:
        if not evidence_list:
            return 0
        with self._boundary.transaction() as conn:
            for ev in evidence_list:
                conn.execute(
                    """
                    INSERT INTO employer_evidence (
                        id, employer_id, owner_id, field_name, claim, value_text,
                        source_url, source_type, retrieved_at, excerpt,
                        confidence, verification_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        ev.evidence_id,
                        ev.employer_id,
                        ev.owner_id,
                        ev.field_name,
                        ev.claim,
                        ev.value_text,
                        ev.source_url,
                        ev.source_type,
                        ev.retrieved_at,
                        ev.excerpt,
                        ev.confidence,
                        ev.verification_status,
                        ev.created_at,
                    ),
                )
        return len(evidence_list)

    def list_evidence(
        self, *, owner_id: str, employer_id: str
    ) -> list[EmployerEvidenceRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, employer_id, owner_id, field_name, claim, value_text,
                   source_url, source_type, retrieved_at, excerpt,
                   confidence, verification_status, created_at
            FROM employer_evidence
            WHERE owner_id = ? AND employer_id = ?
            ORDER BY retrieved_at DESC, confidence DESC, rowid DESC;
            """,
            (owner_id, employer_id),
        ).fetchall()
        return [self._row_to_evidence(r) for r in rows]

    def save_snapshot(
        self, snapshot: EmployerIntelligenceSnapshot
    ) -> EmployerIntelligenceSnapshot:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO employer_snapshots (
                    id, employer_id, owner_id, overview, official_website,
                    industry, products_and_services_json, engineering_and_tech_json,
                    documented_locations_json, careers_page_url, public_hiring_info,
                    conflicting_fields_json, source_urls_json, retrieved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    snapshot.snapshot_id,
                    snapshot.employer_id,
                    snapshot.owner_id,
                    snapshot.overview,
                    snapshot.official_website,
                    snapshot.industry,
                    json.dumps(snapshot.products_and_services, ensure_ascii=True),
                    json.dumps(snapshot.engineering_and_tech, ensure_ascii=True),
                    json.dumps(snapshot.documented_locations, ensure_ascii=True),
                    snapshot.careers_page_url,
                    snapshot.public_hiring_info,
                    json.dumps(snapshot.conflicting_fields, ensure_ascii=True),
                    json.dumps(snapshot.source_urls, ensure_ascii=True),
                    snapshot.retrieved_at,
                ),
            )
        return snapshot

    def get_latest_snapshot(
        self, *, owner_id: str, employer_id: str
    ) -> EmployerIntelligenceSnapshot | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, employer_id, owner_id, overview, official_website,
                   industry, products_and_services_json, engineering_and_tech_json,
                   documented_locations_json, careers_page_url, public_hiring_info,
                   conflicting_fields_json, source_urls_json, retrieved_at
            FROM employer_snapshots
            WHERE owner_id = ? AND employer_id = ?
            ORDER BY retrieved_at DESC, rowid DESC
            LIMIT 1;
            """,
            (owner_id, employer_id),
        ).fetchone()
        return self._row_to_snapshot(row) if row else None

    def save_verification(
        self, record: VacancyVerificationRecord
    ) -> VacancyVerificationRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO vacancy_verifications (
                    id, job_id, employer_id, owner_id, status, confidence,
                    originates_from_official_source, application_url_valid,
                    application_url_belongs_to_employer, recently_verified,
                    multi_source_confirmed, source_conflict_detected,
                    employer_identity_established, original_published_at,
                    first_seen_at, last_verified_at, checks_performed_json,
                    conflicting_or_missing_notes_json, rationale, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    record.verification_id,
                    record.job_id,
                    record.employer_id,
                    record.owner_id,
                    record.status,
                    record.confidence,
                    1 if record.originates_from_official_source else 0,
                    (1 if record.application_url_valid else 0)
                    if record.application_url_valid is not None
                    else None,
                    (1 if record.application_url_belongs_to_employer else 0)
                    if record.application_url_belongs_to_employer is not None
                    else None,
                    1 if record.recently_verified else 0,
                    1 if record.multi_source_confirmed else 0,
                    1 if record.source_conflict_detected else 0,
                    1 if record.employer_identity_established else 0,
                    record.original_published_at,
                    record.first_seen_at,
                    record.last_verified_at,
                    json.dumps(record.checks_performed, ensure_ascii=True),
                    json.dumps(record.conflicting_or_missing_notes, ensure_ascii=True),
                    record.rationale,
                    record.verified_at,
                ),
            )
        return record

    def list_verifications_for_job(
        self, *, owner_id: str, job_id: str
    ) -> list[VacancyVerificationRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, job_id, employer_id, owner_id, status, confidence,
                   originates_from_official_source, application_url_valid,
                   application_url_belongs_to_employer, recently_verified,
                   multi_source_confirmed, source_conflict_detected,
                   employer_identity_established, original_published_at,
                   first_seen_at, last_verified_at, checks_performed_json,
                   conflicting_or_missing_notes_json, rationale, verified_at
            FROM vacancy_verifications
            WHERE owner_id = ? AND job_id = ?
            ORDER BY verified_at DESC, rowid DESC;
            """,
            (owner_id, job_id),
        ).fetchall()
        return [self._row_to_verification(r) for r in rows]

    def upsert_duplicate_relations(
        self, relations: list[DuplicateRepostRelationRecord]
    ) -> None:
        if not relations:
            return
        with self._boundary.transaction() as conn:
            for rel in relations:
                conn.execute(
                    """
                    INSERT INTO job_duplicate_relations (
                        id, owner_id, job_id, related_job_id, employer_id,
                        relationship_type, confidence, auto_merged, rationale, detected_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_id, job_id, related_job_id, relationship_type) DO UPDATE SET
                        confidence = excluded.confidence,
                        rationale = excluded.rationale,
                        detected_at = excluded.detected_at;
                    """,
                    (
                        rel.relation_id,
                        rel.owner_id,
                        rel.job_id,
                        rel.related_job_id,
                        rel.employer_id,
                        rel.relationship_type,
                        rel.confidence,
                        1 if rel.auto_merged else 0,
                        rel.rationale,
                        rel.detected_at,
                    ),
                )

    def list_duplicate_relations_for_job(
        self, *, owner_id: str, job_id: str
    ) -> list[DuplicateRepostRelationRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, owner_id, job_id, related_job_id, employer_id,
                   relationship_type, confidence, auto_merged, rationale, detected_at
            FROM job_duplicate_relations
            WHERE owner_id = ? AND job_id = ?
            ORDER BY confidence DESC, detected_at DESC;
            """,
            (owner_id, job_id),
        ).fetchall()
        return [self._row_to_relation(r) for r in rows]

    def record_research_run(self, run: EmployerResearchRunRecord) -> None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO employer_research_runs (
                    id, employer_id, owner_id, status, providers_queried_json,
                    evidence_added, warnings_json, error_code, error_message,
                    started_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    run.run_id,
                    run.employer_id,
                    run.owner_id,
                    run.status,
                    json.dumps(run.providers_queried, ensure_ascii=True),
                    run.evidence_added,
                    json.dumps(run.warnings, ensure_ascii=True),
                    run.error_code,
                    run.error_message,
                    run.started_at,
                    run.finished_at,
                ),
            )

    def list_research_runs(
        self, *, owner_id: str, employer_id: str
    ) -> list[EmployerResearchRunRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, employer_id, owner_id, status, providers_queried_json,
                   evidence_added, warnings_json, error_code, error_message,
                   started_at, finished_at
            FROM employer_research_runs
            WHERE owner_id = ? AND employer_id = ?
            ORDER BY started_at DESC, rowid DESC;
            """,
            (owner_id, employer_id),
        ).fetchall()
        return [
            EmployerResearchRunRecord(
                run_id=str(r[0]),
                employer_id=str(r[1]),
                owner_id=str(r[2]),
                status=str(r[3]),  # type: ignore[arg-type]
                providers_queried=json.loads(str(r[4])),
                evidence_added=int(r[5]),
                warnings=json.loads(str(r[6])),
                error_code=str(r[7]) if r[7] is not None else None,
                error_message=str(r[8]) if r[8] is not None else None,
                started_at=str(r[9]),
                finished_at=str(r[10]) if r[10] is not None else None,
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_employer(r: Any) -> EmployerRecord:
        return EmployerRecord(
            employer_id=str(r[0]),
            owner_id=str(r[1]),
            canonical_name=str(r[2]),
            normalized_name=str(r[3]),
            employer_kind=str(r[4]),  # type: ignore[arg-type]
            official_website=str(r[5]) if r[5] is not None else None,
            official_domain=str(r[6]) if r[6] is not None else None,
            careers_page_url=str(r[7]) if r[7] is not None else None,
            identity_status=str(r[8]),  # type: ignore[arg-type]
            identity_confidence=float(r[9]),
            industry=str(r[10]) if r[10] is not None else None,
            summary=str(r[11]) if r[11] is not None else None,
            products_services=json.loads(str(r[12])),
            engineering_focus=json.loads(str(r[13])),
            locations=json.loads(str(r[14])),
            public_hiring_notes=str(r[15]) if r[15] is not None else None,
            last_researched_at=str(r[16]) if r[16] is not None else None,
            stale_after_hours=int(r[17]),
            created_at=str(r[18]),
            updated_at=str(r[19]),
        )

    @staticmethod
    def _row_to_alias(r: Any) -> EmployerAliasRecord:
        return EmployerAliasRecord(
            alias_id=str(r[0]),
            employer_id=str(r[1]),
            owner_id=str(r[2]),
            alias_name=str(r[3]),
            normalized_alias=str(r[4]),
            alias_kind=str(r[5]),  # type: ignore[arg-type]
            source_id=str(r[6]) if r[6] is not None else None,
            board_identifier=str(r[7]) if r[7] is not None else None,
            domain=str(r[8]) if r[8] is not None else None,
            confidence=float(r[9]),
            resolution_status=str(r[10]),  # type: ignore[arg-type]
            rationale=str(r[11]),
            created_at=str(r[12]),
            updated_at=str(r[13]),
        )

    @staticmethod
    def _row_to_evidence(r: Any) -> EmployerEvidenceRecord:
        return EmployerEvidenceRecord(
            evidence_id=str(r[0]),
            employer_id=str(r[1]),
            owner_id=str(r[2]),
            field_name=str(r[3]),
            claim=str(r[4]),
            value_text=str(r[5]) if r[5] is not None else None,
            source_url=str(r[6]),
            source_type=str(r[7]),  # type: ignore[arg-type]
            retrieved_at=str(r[8]),
            excerpt=str(r[9]) if r[9] is not None else None,
            confidence=float(r[10]),
            verification_status=str(r[11]),  # type: ignore[arg-type]
            created_at=str(r[12]),
        )

    @staticmethod
    def _row_to_snapshot(r: Any) -> EmployerIntelligenceSnapshot:
        return EmployerIntelligenceSnapshot(
            snapshot_id=str(r[0]),
            employer_id=str(r[1]),
            owner_id=str(r[2]),
            overview=str(r[3]) if r[3] is not None else None,
            official_website=str(r[4]) if r[4] is not None else None,
            industry=str(r[5]) if r[5] is not None else None,
            products_and_services=json.loads(str(r[6])),
            engineering_and_tech=json.loads(str(r[7])),
            documented_locations=json.loads(str(r[8])),
            careers_page_url=str(r[9]) if r[9] is not None else None,
            public_hiring_info=str(r[10]) if r[10] is not None else None,
            conflicting_fields=json.loads(str(r[11])),
            source_urls=json.loads(str(r[12])),
            retrieved_at=str(r[13]),
        )

    @staticmethod
    def _row_to_verification(r: Any) -> VacancyVerificationRecord:
        return VacancyVerificationRecord(
            verification_id=str(r[0]),
            job_id=str(r[1]),
            employer_id=str(r[2]) if r[2] is not None else None,
            owner_id=str(r[3]),
            status=str(r[4]),  # type: ignore[arg-type]
            confidence=float(r[5]),
            originates_from_official_source=bool(r[6]),
            application_url_valid=(bool(r[7]) if r[7] is not None else None),
            application_url_belongs_to_employer=(
                bool(r[8]) if r[8] is not None else None
            ),
            recently_verified=bool(r[9]),
            multi_source_confirmed=bool(r[10]),
            source_conflict_detected=bool(r[11]),
            employer_identity_established=bool(r[12]),
            original_published_at=str(r[13]) if r[13] is not None else None,
            first_seen_at=str(r[14]),
            last_verified_at=str(r[15]),
            checks_performed=json.loads(str(r[16])),
            conflicting_or_missing_notes=json.loads(str(r[17])),
            rationale=str(r[18]),
            verified_at=str(r[19]),
        )

    @staticmethod
    def _row_to_relation(r: Any) -> DuplicateRepostRelationRecord:
        return DuplicateRepostRelationRecord(
            relation_id=str(r[0]),
            owner_id=str(r[1]),
            job_id=str(r[2]),
            related_job_id=str(r[3]),
            employer_id=str(r[4]) if r[4] is not None else None,
            relationship_type=str(r[5]),  # type: ignore[arg-type]
            confidence=float(r[6]),
            auto_merged=bool(r[7]),
            rationale=str(r[8]),
            detected_at=str(r[9]),
        )
