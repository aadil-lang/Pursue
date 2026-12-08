"""SQLCipher repository for candidate profiles, versions, and evidence."""

from __future__ import annotations

import json
import logging
from typing import Any

try:
    from sqlcipher3 import dbapi2 as sqlcipher
except ImportError:  # pragma: no cover - optional in hosted non-SQLite builds
    sqlcipher = None  # type: ignore[assignment]

from pursue_api.core.exceptions import (
    DomainValidationError,
    PersistenceError,
    ResourceNotFoundError,
)
from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfileRecord,
    EvidenceRecord,
    ProfileVersionRecord,
    ReviewDecision,
    SourceType,
    VerificationStatus,
    build_traceability_summary,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary

logger = logging.getLogger("pursue_api.persistence.candidate_repository")


class SQLCipherCandidateRepository:
    """Encrypted SQLCipher repository preserving atomic transactions and ownership isolation."""

    def __init__(self, storage: SQLiteStorageBoundary) -> None:
        self._storage = storage

    @staticmethod
    def _row_to_evidence(row: Any) -> EvidenceRecord:
        return EvidenceRecord(
            evidence_id=str(row["id"]),
            profile_id=str(row["profile_id"]),
            owner_id=str(row["owner_id"]),
            attribute_path=str(row["attribute_path"]),
            claim=str(row["claim"]),
            value=json.loads(row["value_json"]),
            source_type=row["source_type"],
            source_reference=row["source_reference"],
            supporting_excerpt=row["supporting_excerpt"],
            confidence=float(row["confidence"]),
            verification_status=row["verification_status"],
            supersedes_evidence_id=row["supersedes_evidence_id"],
            resolution_note=row["resolution_note"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @staticmethod
    def _insert_evidence_row(
        conn: Any, record: EvidenceRecord, linked_at_version: int
    ) -> None:
        if record.supersedes_evidence_id is not None:
            parent_row = conn.execute(
                "SELECT id FROM evidence_records WHERE id = ? AND profile_id = ? AND owner_id = ?;",
                (record.supersedes_evidence_id, record.profile_id, record.owner_id),
            ).fetchone()
            if parent_row is None:
                raise DomainValidationError(
                    "Referenced supersedes_evidence_id does not exist on this profile.",
                    code="invalid_evidence_reference",
                )

        conn.execute(
            """
            INSERT INTO evidence_records (
                id,
                profile_id,
                owner_id,
                attribute_path,
                claim,
                value_json,
                source_type,
                source_reference,
                supporting_excerpt,
                confidence,
                verification_status,
                supersedes_evidence_id,
                resolution_note,
                created_at,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                record.evidence_id,
                record.profile_id,
                record.owner_id,
                record.attribute_path,
                record.claim,
                json.dumps(record.value, ensure_ascii=True),
                record.source_type,
                record.source_reference,
                record.supporting_excerpt,
                record.confidence,
                record.verification_status,
                record.supersedes_evidence_id,
                record.resolution_note,
                record.created_at,
                record.updated_at,
            ),
        )
        conn.execute(
            """
            INSERT INTO attribute_evidence_links (
                profile_id,
                attribute_path,
                evidence_id,
                linked_at_version,
                created_at
            ) VALUES (?, ?, ?, ?, ?);
            """,
            (
                record.profile_id,
                record.attribute_path,
                record.evidence_id,
                linked_at_version,
                record.created_at,
            ),
        )

    def _fetch_all_evidence(
        self, conn: Any, *, profile_id: str, owner_id: str
    ) -> list[EvidenceRecord]:
        rows = conn.execute(
            """
            SELECT * FROM evidence_records
            WHERE profile_id = ? AND owner_id = ?
            ORDER BY created_at ASC, id ASC;
            """,
            (profile_id, owner_id),
        ).fetchall()
        return [self._row_to_evidence(row) for row in rows]

    def create_profile(
        self,
        *,
        profile_record: CandidateProfileRecord,
        version_record: ProfileVersionRecord,
        evidence_records: list[EvidenceRecord],
    ) -> None:
        profile_json = profile_record.profile.model_dump_json()
        try:
            with self._storage.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO candidate_profiles (
                        id,
                        owner_id,
                        current_version,
                        profile_json,
                        created_at,
                        updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        profile_record.profile_id,
                        profile_record.owner_id,
                        profile_record.current_version,
                        profile_json,
                        profile_record.created_at,
                        profile_record.updated_at,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO profile_versions (
                        id,
                        profile_id,
                        version_number,
                        profile_json,
                        changed_attributes_json,
                        change_reason,
                        created_by_source,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        version_record.version_id,
                        version_record.profile_id,
                        version_record.version_number,
                        profile_json,
                        json.dumps(version_record.changed_attributes, ensure_ascii=True),
                        version_record.change_reason,
                        version_record.created_by_source,
                        version_record.created_at,
                    ),
                )
                for ev in evidence_records:
                    self._insert_evidence_row(conn, ev, version_record.version_number)
        except DomainValidationError:
            raise
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to persist candidate profile in encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to persist candidate profile.") from exc

    def get_profile(
        self, *, profile_id: str, owner_id: str
    ) -> CandidateProfileRecord | None:
        try:
            with self._storage.read_connection() as conn:
                row = conn.execute(
                    "SELECT * FROM candidate_profiles WHERE id = ? AND owner_id = ?;",
                    (profile_id, owner_id),
                ).fetchone()
                if row is None:
                    return None

                evidence = self._fetch_all_evidence(
                    conn, profile_id=profile_id, owner_id=owner_id
                )
                profile_data = CandidateProfileData.model_validate_json(row["profile_json"])
                return CandidateProfileRecord(
                    profile_id=str(row["id"]),
                    owner_id=str(row["owner_id"]),
                    current_version=int(row["current_version"]),
                    profile=profile_data,
                    traceability=build_traceability_summary(evidence),
                    created_at=str(row["created_at"]),
                    updated_at=str(row["updated_at"]),
                )
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to read candidate profile from encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load candidate profile.") from exc

    def list_profiles(self, *, owner_id: str) -> list[CandidateProfileRecord]:
        try:
            with self._storage.read_connection() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM candidate_profiles
                    WHERE owner_id = ?
                    ORDER BY updated_at DESC, created_at DESC, rowid DESC;
                    """,
                    (owner_id,),
                ).fetchall()
                results: list[CandidateProfileRecord] = []
                for row in rows:
                    profile_id = str(row["id"])
                    evidence = self._fetch_all_evidence(
                        conn, profile_id=profile_id, owner_id=owner_id
                    )
                    profile_data = CandidateProfileData.model_validate_json(
                        row["profile_json"]
                    )
                    results.append(
                        CandidateProfileRecord(
                            profile_id=profile_id,
                            owner_id=str(row["owner_id"]),
                            current_version=int(row["current_version"]),
                            profile=profile_data,
                            traceability=build_traceability_summary(evidence),
                            created_at=str(row["created_at"]),
                            updated_at=str(row["updated_at"]),
                        )
                    )
                return results
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to list candidate profiles from encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to list candidate profiles.") from exc

    def update_profile_version(
        self,
        *,
        profile_id: str,
        owner_id: str,
        expected_version: int,
        updated_profile: CandidateProfileData,
        new_version: ProfileVersionRecord,
        new_evidence: list[EvidenceRecord],
    ) -> CandidateProfileRecord:
        profile_json = updated_profile.model_dump_json()
        try:
            with self._storage.transaction() as conn:
                cursor = conn.execute(
                    """
                    UPDATE candidate_profiles
                    SET current_version = ?, profile_json = ?, updated_at = ?
                    WHERE id = ? AND owner_id = ? AND current_version = ?;
                    """,
                    (
                        new_version.version_number,
                        profile_json,
                        new_version.created_at,
                        profile_id,
                        owner_id,
                        expected_version,
                    ),
                )
                if cursor.rowcount == 0:
                    raise DomainValidationError(
                        "Candidate profile version conflict or profile missing.",
                        code="version_conflict",
                    )

                conn.execute(
                    """
                    INSERT INTO profile_versions (
                        id,
                        profile_id,
                        version_number,
                        profile_json,
                        changed_attributes_json,
                        change_reason,
                        created_by_source,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        new_version.version_id,
                        new_version.profile_id,
                        new_version.version_number,
                        profile_json,
                        json.dumps(new_version.changed_attributes, ensure_ascii=True),
                        new_version.change_reason,
                        new_version.created_by_source,
                        new_version.created_at,
                    ),
                )
                for ev in new_evidence:
                    self._insert_evidence_row(conn, ev, new_version.version_number)

                row = conn.execute(
                    "SELECT created_at, updated_at FROM candidate_profiles WHERE id = ? AND owner_id = ?;",
                    (profile_id, owner_id),
                ).fetchone()
                all_evidence = self._fetch_all_evidence(
                    conn, profile_id=profile_id, owner_id=owner_id
                )
        except (DomainValidationError, PersistenceError):
            raise
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to update candidate profile in encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to update candidate profile.") from exc

        return CandidateProfileRecord(
            profile_id=profile_id,
            owner_id=owner_id,
            current_version=new_version.version_number,
            profile=updated_profile,
            traceability=build_traceability_summary(all_evidence),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def add_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        current_version: int,
        evidence: EvidenceRecord,
    ) -> EvidenceRecord:
        try:
            with self._storage.transaction() as conn:
                self._insert_evidence_row(conn, evidence, current_version)
            return evidence
        except DomainValidationError:
            raise
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to add evidence record to encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to persist evidence record.") from exc

    def list_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        attribute_path: str | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: SourceType | None = None,
    ) -> list[EvidenceRecord]:
        try:
            conn = self._storage.get_connection()
            records = self._fetch_all_evidence(
                conn, profile_id=profile_id, owner_id=owner_id
            )
            return [
                rec
                for rec in records
                if (attribute_path is None or rec.attribute_path == attribute_path)
                and (
                    verification_status is None
                    or rec.verification_status == verification_status
                )
                and (source_type is None or rec.source_type == source_type)
            ]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to list evidence records from encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to query evidence records.") from exc

    def get_evidence_by_id(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
    ) -> EvidenceRecord | None:
        try:
            conn = self._storage.get_connection()
            row = conn.execute(
                """
                SELECT * FROM evidence_records
                WHERE id = ? AND profile_id = ? AND owner_id = ?;
                """,
                (evidence_id, profile_id, owner_id),
            ).fetchone()
            return self._row_to_evidence(row) if row is not None else None
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to fetch evidence record from encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load evidence record.") from exc

    def update_evidence_review(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
        verification_status: ReviewDecision,
        resolution_note: str | None,
        updated_at: str,
    ) -> EvidenceRecord:
        try:
            with self._storage.transaction() as conn:
                cursor = conn.execute(
                    """
                    UPDATE evidence_records
                    SET verification_status = ?, resolution_note = ?, updated_at = ?
                    WHERE id = ? AND profile_id = ? AND owner_id = ?;
                    """,
                    (
                        verification_status,
                        resolution_note,
                        updated_at,
                        evidence_id,
                        profile_id,
                        owner_id,
                    ),
                )
                if cursor.rowcount == 0:
                    raise ResourceNotFoundError("Evidence record")
                row = conn.execute(
                    """
                    SELECT * FROM evidence_records
                    WHERE id = ? AND profile_id = ? AND owner_id = ?;
                    """,
                    (evidence_id, profile_id, owner_id),
                ).fetchone()
            return self._row_to_evidence(row)
        except ResourceNotFoundError:
            raise
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to update evidence review status in encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to update evidence verification status.") from exc

    def list_versions(
        self, *, profile_id: str, owner_id: str
    ) -> list[ProfileVersionRecord]:
        try:
            conn = self._storage.get_connection()
            rows = conn.execute(
                """
                SELECT pv.*
                FROM profile_versions pv
                INNER JOIN candidate_profiles cp ON cp.id = pv.profile_id
                WHERE pv.profile_id = ? AND cp.owner_id = ?
                ORDER BY pv.version_number ASC;
                """,
                (profile_id, owner_id),
            ).fetchall()
            return [
                ProfileVersionRecord(
                    version_id=str(row["id"]),
                    profile_id=str(row["profile_id"]),
                    version_number=int(row["version_number"]),
                    profile=CandidateProfileData.model_validate_json(
                        row["profile_json"]
                    ),
                    changed_attributes=list(json.loads(row["changed_attributes_json"])),
                    change_reason=row["change_reason"],
                    created_by_source=str(row["created_by_source"]),
                    created_at=str(row["created_at"]),
                )
                for row in rows
            ]
        except sqlcipher.Error as exc:
            logger.error(
                "Failed to query profile version history from encrypted storage.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to load profile version history.") from exc
