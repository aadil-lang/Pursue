"""Hosted PostgreSQL repository for encrypted candidate profiles, versions, and evidence."""

from __future__ import annotations

import json
import logging
from typing import Any

from pursue_api.core.exceptions import (
    DomainValidationError,
    PersistenceError,
    ResourceNotFoundError,
)
from pursue_api.core.principal import TrustedTenantPrincipal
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
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    iso_to_dt,
    optional_iso_to_dt,
    parse_optional_uuid,
    parse_uuid,
)

logger = logging.getLogger("pursue_api.persistence.postgres.candidate_repository")


class PostgresCandidateRepository(PostgresTenantRepositoryBase):
    """Tenant-isolated, RLS-enforced, AES-256-GCM encrypted candidate profile repository."""

    def _decrypt_evidence_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> EvidenceRecord:
        ev_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="evidence_records",
            record_id=ev_id,
            purpose="evidence_record_payload",
            row=row,
        )
        return EvidenceRecord(
            evidence_id=ev_id,
            profile_id=str(row["profile_id"]),
            owner_id=str(row["tenant_id"]),
            attribute_path=str(row["attribute_path"]),
            claim=str(payload["claim"]),
            value=payload["value"],
            source_type=row["source_type"],
            source_reference=payload.get("source_reference"),
            supporting_excerpt=payload.get("supporting_excerpt"),
            confidence=float(row["confidence"]),
            verification_status=row["verification_status"],
            supersedes_evidence_id=(
                str(row["supersedes_evidence_id"])
                if row["supersedes_evidence_id"] is not None
                else None
            ),
            resolution_note=payload.get("resolution_note"),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _insert_evidence_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        record: EvidenceRecord,
        linked_at_version: int,
    ) -> None:
        ev_uuid = parse_uuid(record.evidence_id, resource="Evidence record")
        profile_uuid = parse_uuid(record.profile_id, resource="Candidate profile")
        supersedes_uuid = parse_optional_uuid(
            record.supersedes_evidence_id, resource="Evidence record"
        )
        if supersedes_uuid is not None:
            parent_row = conn.execute(
                "SELECT id FROM evidence_records WHERE id = %s AND profile_id = %s;",
                (supersedes_uuid, profile_uuid),
            ).fetchone()
            if parent_row is None:
                raise DomainValidationError(
                    "Referenced supersedes_evidence_id does not exist on this profile.",
                    code="invalid_evidence_reference",
                )

        encrypted_payload, key_version = self._encrypt_payload(
            principal,
            conn,
            table_name="evidence_records",
            record_id=ev_uuid,
            purpose="evidence_record_payload",
            payload={
                "claim": record.claim,
                "value": record.value,
                "source_reference": record.source_reference,
                "supporting_excerpt": record.supporting_excerpt,
                "resolution_note": record.resolution_note,
            },
        )
        created_dt = iso_to_dt(record.created_at)
        updated_dt = iso_to_dt(record.updated_at)

        conn.execute(
            """
            INSERT INTO evidence_records (
                id, tenant_id, profile_id, attribute_path,
                claim, value_json, source_type, source_reference, supporting_excerpt,
                encrypted_payload, encryption_key_version,
                confidence, verification_status, supersedes_evidence_id, resolution_note,
                created_at, updated_at
            ) VALUES (
                %s, %s, %s, %s,
                NULL, NULL, %s, NULL, NULL,
                %s, %s,
                %s, %s, %s, NULL,
                %s, %s
            );
            """,
            (
                ev_uuid,
                principal.tenant_id,
                profile_uuid,
                record.attribute_path,
                record.source_type,
                encrypted_payload,
                key_version,
                record.confidence,
                record.verification_status,
                supersedes_uuid,
                created_dt,
                updated_dt,
            ),
        )
        conn.execute(
            """
            INSERT INTO attribute_evidence_links (
                tenant_id, profile_id, attribute_path, evidence_id, linked_at_version, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s);
            """,
            (
                principal.tenant_id,
                profile_uuid,
                record.attribute_path,
                ev_uuid,
                linked_at_version,
                created_dt,
            ),
        )

    def _fetch_all_evidence(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        *,
        profile_uuid: Any,
    ) -> list[EvidenceRecord]:
        rows = conn.execute(
            """
            SELECT * FROM evidence_records
            WHERE profile_id = %s
            ORDER BY created_at ASC, id ASC;
            """,
            (profile_uuid,),
        ).fetchall()
        return [self._decrypt_evidence_row(principal, conn, row) for row in rows]

    def create_profile(
        self,
        *,
        profile_record: CandidateProfileRecord,
        version_record: ProfileVersionRecord,
        evidence_records: list[EvidenceRecord],
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(
            principal=principal,
            expected_owner_id=profile_record.owner_id,
        )
        profile_uuid = parse_uuid(profile_record.profile_id, resource="Candidate profile")
        version_uuid = parse_uuid(version_record.version_id, resource="Profile version")
        profile_dict = profile_record.profile.model_dump(mode="json")
        created_dt = iso_to_dt(profile_record.created_at)
        updated_dt = iso_to_dt(profile_record.updated_at)

        with self._storage.tenant_transaction(resolved) as conn:
            self._ensure_initial_key_for_new_candidate(resolved, conn)
            enc_profile, prof_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="candidate_profiles",
                record_id=profile_uuid,
                purpose="candidate_profile_data",
                payload=profile_dict,
            )
            enc_version, ver_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="profile_versions",
                record_id=version_uuid,
                purpose="profile_version_snapshot",
                payload={
                    "profile": profile_dict,
                    "change_reason": version_record.change_reason,
                },
            )

            conn.execute(
                """
                INSERT INTO candidate_profiles (
                    id, tenant_id, current_version, profile_json,
                    encrypted_payload, encryption_key_version, created_at, updated_at
                ) VALUES (%s, %s, %s, NULL, %s, %s, %s, %s);
                """,
                (
                    profile_uuid,
                    resolved.tenant_id,
                    profile_record.current_version,
                    enc_profile,
                    prof_kv,
                    created_dt,
                    updated_dt,
                ),
            )
            conn.execute(
                """
                INSERT INTO profile_versions (
                    id, tenant_id, profile_id, version_number, profile_json,
                    encrypted_payload, encryption_key_version,
                    changed_attributes_json, change_reason, created_by_source, created_at
                ) VALUES (%s, %s, %s, %s, NULL, %s, %s, %s::jsonb, NULL, %s, %s);
                """,
                (
                    version_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    version_record.version_number,
                    enc_version,
                    ver_kv,
                    json.dumps(version_record.changed_attributes, ensure_ascii=True),
                    version_record.created_by_source,
                    iso_to_dt(version_record.created_at),
                ),
            )
            for ev in evidence_records:
                self._insert_evidence_row(resolved, conn, ev, version_record.version_number)

    def get_profile(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> CandidateProfileRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM candidate_profiles WHERE id = %s;",
                (profile_uuid,),
            ).fetchone()
            if row is None:
                return None

            evidence = self._fetch_all_evidence(resolved, conn, profile_uuid=profile_uuid)
            profile_dict = self._decrypt_payload(
                resolved,
                conn,
                table_name="candidate_profiles",
                record_id=profile_uuid,
                purpose="candidate_profile_data",
                row=row,
            )
            profile_data = CandidateProfileData.model_validate(profile_dict)
            return CandidateProfileRecord(
                profile_id=str(row["id"]),
                owner_id=str(row["tenant_id"]),
                current_version=int(row["current_version"]),
                profile=profile_data,
                traceability=build_traceability_summary(evidence),
                created_at=dt_to_iso(row["created_at"]),
                updated_at=dt_to_iso(row["updated_at"]),
            )

    def list_profiles(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[CandidateProfileRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM candidate_profiles
                ORDER BY updated_at DESC, created_at DESC, id DESC;
                """
            ).fetchall()
            results: list[CandidateProfileRecord] = []
            for row in rows:
                profile_uuid = row["id"]
                evidence = self._fetch_all_evidence(resolved, conn, profile_uuid=profile_uuid)
                profile_dict = self._decrypt_payload(
                    resolved,
                    conn,
                    table_name="candidate_profiles",
                    record_id=profile_uuid,
                    purpose="candidate_profile_data",
                    row=row,
                )
                profile_data = CandidateProfileData.model_validate(profile_dict)
                results.append(
                    CandidateProfileRecord(
                        profile_id=str(profile_uuid),
                        owner_id=str(row["tenant_id"]),
                        current_version=int(row["current_version"]),
                        profile=profile_data,
                        traceability=build_traceability_summary(evidence),
                        created_at=dt_to_iso(row["created_at"]),
                        updated_at=dt_to_iso(row["updated_at"]),
                    )
                )
            return results

    def update_profile_version(
        self,
        *,
        profile_id: str,
        owner_id: str,
        expected_version: int,
        updated_profile: CandidateProfileData,
        new_version: ProfileVersionRecord,
        new_evidence: list[EvidenceRecord],
        principal: TrustedTenantPrincipal | None = None,
    ) -> CandidateProfileRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        version_uuid = parse_uuid(new_version.version_id, resource="Profile version")
        profile_dict = updated_profile.model_dump(mode="json")
        updated_dt = iso_to_dt(new_version.created_at)

        with self._storage.tenant_transaction(resolved) as conn:
            enc_profile, prof_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="candidate_profiles",
                record_id=profile_uuid,
                purpose="candidate_profile_data",
                payload=profile_dict,
            )
            cursor = conn.execute(
                """
                UPDATE candidate_profiles
                SET current_version = %s,
                    profile_json = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    updated_at = %s
                WHERE id = %s AND current_version = %s;
                """,
                (
                    new_version.version_number,
                    enc_profile,
                    prof_kv,
                    updated_dt,
                    profile_uuid,
                    expected_version,
                ),
            )
            if cursor.rowcount == 0:
                raise DomainValidationError(
                    "Candidate profile version conflict or profile missing.",
                    code="version_conflict",
                )

            enc_version, ver_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="profile_versions",
                record_id=version_uuid,
                purpose="profile_version_snapshot",
                payload={
                    "profile": profile_dict,
                    "change_reason": new_version.change_reason,
                },
            )
            conn.execute(
                """
                INSERT INTO profile_versions (
                    id, tenant_id, profile_id, version_number, profile_json,
                    encrypted_payload, encryption_key_version,
                    changed_attributes_json, change_reason, created_by_source, created_at
                ) VALUES (%s, %s, %s, %s, NULL, %s, %s, %s::jsonb, NULL, %s, %s);
                """,
                (
                    version_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    new_version.version_number,
                    enc_version,
                    ver_kv,
                    json.dumps(new_version.changed_attributes, ensure_ascii=True),
                    new_version.created_by_source,
                    updated_dt,
                ),
            )
            for ev in new_evidence:
                self._insert_evidence_row(resolved, conn, ev, new_version.version_number)

            row = conn.execute(
                "SELECT created_at, updated_at FROM candidate_profiles WHERE id = %s;",
                (profile_uuid,),
            ).fetchone()
            assert row is not None
            all_evidence = self._fetch_all_evidence(resolved, conn, profile_uuid=profile_uuid)

        return CandidateProfileRecord(
            profile_id=str(profile_uuid),
            owner_id=str(resolved.tenant_id),
            current_version=new_version.version_number,
            profile=updated_profile,
            traceability=build_traceability_summary(all_evidence),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def add_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        current_version: int,
        evidence: EvidenceRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EvidenceRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.tenant_transaction(resolved) as conn:
            self._insert_evidence_row(resolved, conn, evidence, current_version)
        return evidence

    def list_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        attribute_path: str | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: SourceType | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[EvidenceRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []

        with self._storage.tenant_transaction(resolved) as conn:
            records = self._fetch_all_evidence(resolved, conn, profile_uuid=profile_uuid)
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

    def get_evidence_by_id(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EvidenceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            ev_uuid = parse_uuid(evidence_id, resource="Evidence record")
        except ResourceNotFoundError:
            return None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM evidence_records WHERE id = %s AND profile_id = %s;",
                (ev_uuid, profile_uuid),
            ).fetchone()
            return self._decrypt_evidence_row(resolved, conn, row) if row is not None else None

    def update_evidence_review(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
        verification_status: ReviewDecision,
        resolution_note: str | None,
        updated_at: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EvidenceRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        ev_uuid = parse_uuid(evidence_id, resource="Evidence record")
        updated_dt = iso_to_dt(updated_at)

        with self._storage.tenant_transaction(resolved) as conn:
            existing_row = conn.execute(
                "SELECT * FROM evidence_records WHERE id = %s AND profile_id = %s FOR UPDATE;",
                (ev_uuid, profile_uuid),
            ).fetchone()
            if existing_row is None:
                raise ResourceNotFoundError("Evidence record")

            payload = self._decrypt_payload(
                resolved,
                conn,
                table_name="evidence_records",
                record_id=ev_uuid,
                purpose="evidence_record_payload",
                row=existing_row,
            )
            payload["resolution_note"] = resolution_note
            enc_payload, key_version = self._encrypt_payload(
                resolved,
                conn,
                table_name="evidence_records",
                record_id=ev_uuid,
                purpose="evidence_record_payload",
                payload=payload,
            )
            conn.execute(
                """
                UPDATE evidence_records
                SET verification_status = %s,
                    resolution_note = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    updated_at = %s
                WHERE id = %s AND profile_id = %s;
                """,
                (
                    verification_status,
                    enc_payload,
                    key_version,
                    updated_dt,
                    ev_uuid,
                    profile_uuid,
                ),
            )
            row = conn.execute(
                "SELECT * FROM evidence_records WHERE id = %s AND profile_id = %s;",
                (ev_uuid, profile_uuid),
            ).fetchone()
            assert row is not None
            return self._decrypt_evidence_row(resolved, conn, row)

    def list_versions(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[ProfileVersionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []

        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM profile_versions
                WHERE profile_id = %s
                ORDER BY version_number ASC;
                """,
                (profile_uuid,),
            ).fetchall()
            versions: list[ProfileVersionRecord] = []
            for row in rows:
                payload = self._decrypt_payload(
                    resolved,
                    conn,
                    table_name="profile_versions",
                    record_id=row["id"],
                    purpose="profile_version_snapshot",
                    row=row,
                )
                profile_obj = (
                    payload["profile"] if isinstance(payload, dict) and "profile" in payload else payload
                )
                change_reason = (
                    payload.get("change_reason") if isinstance(payload, dict) else None
                )
                versions.append(
                    ProfileVersionRecord(
                        version_id=str(row["id"]),
                        profile_id=str(row["profile_id"]),
                        version_number=int(row["version_number"]),
                        profile=CandidateProfileData.model_validate(profile_obj),
                        changed_attributes=list(row["changed_attributes_json"] or []),
                        change_reason=change_reason,
                        created_by_source=str(row["created_by_source"]),
                        created_at=dt_to_iso(row["created_at"]),
                    )
                )
            return versions
