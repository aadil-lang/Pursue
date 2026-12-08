"""Hosted PostgreSQL repository for Zone A Shared Employer Intelligence & Vacancy Verification."""

from __future__ import annotations

import json
import logging
from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.employer_intelligence import (
    DuplicateRepostRelationRecord,
    EmployerAliasRecord,
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
    EmployerResearchRunRecord,
    VacancyVerificationRecord,
)
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    iso_to_dt,
    optional_dt_to_iso,
    optional_iso_to_dt,
    parse_optional_uuid,
    parse_uuid,
)

logger = logging.getLogger("pursue_api.persistence.postgres.employer_repository")


class PostgresEmployerRepository(PostgresTenantRepositoryBase):
    """Stores genuinely public employer intelligence in Zone A (`public_*`) without candidate PII."""

    @staticmethod
    def _row_to_employer(r: dict[str, Any], *, tenant_id: str) -> EmployerRecord:
        return EmployerRecord(
            employer_id=str(r["id"]),
            owner_id=tenant_id,
            canonical_name=str(r["canonical_name"]),
            normalized_name=str(r["normalized_name"]),
            employer_kind=r["employer_kind"],
            official_website=r["official_website"],
            official_domain=r["official_domain"],
            careers_page_url=r["careers_page_url"],
            identity_status=r["identity_status"],
            identity_confidence=float(r["identity_confidence"]),
            industry=r["industry"],
            summary=r["summary"],
            products_services=list(r["products_services_json"] or []),
            engineering_focus=list(r["engineering_focus_json"] or []),
            locations=list(r["locations_json"] or []),
            public_hiring_notes=r["public_hiring_notes"],
            last_researched_at=optional_dt_to_iso(r["last_researched_at"]),
            stale_after_hours=int(r["stale_after_hours"]),
            created_at=dt_to_iso(r["created_at"]),
            updated_at=dt_to_iso(r["updated_at"]),
        )

    @staticmethod
    def _row_to_alias(r: dict[str, Any], *, tenant_id: str) -> EmployerAliasRecord:
        return EmployerAliasRecord(
            alias_id=str(r["id"]),
            employer_id=str(r["employer_id"]),
            owner_id=tenant_id,
            alias_name=str(r["alias_name"]),
            normalized_alias=str(r["normalized_alias"]),
            alias_kind=r["alias_kind"],
            source_id=str(r["source_id"]) if r["source_id"] is not None else None,
            board_identifier=r["board_identifier"],
            domain=r["domain"],
            confidence=float(r["confidence"]),
            resolution_status=r["resolution_status"],
            rationale=str(r["rationale"]),
            created_at=dt_to_iso(r["created_at"]),
            updated_at=dt_to_iso(r["updated_at"]),
        )

    @staticmethod
    def _row_to_evidence(r: dict[str, Any], *, tenant_id: str) -> EmployerEvidenceRecord:
        return EmployerEvidenceRecord(
            evidence_id=str(r["id"]),
            employer_id=str(r["employer_id"]),
            owner_id=tenant_id,
            field_name=str(r["field_name"]),
            claim=str(r["claim"]),
            value_text=r["value_text"],
            source_url=str(r["source_url"]),
            source_type=r["source_type"],
            retrieved_at=dt_to_iso(r["retrieved_at"]),
            excerpt=r["excerpt"],
            confidence=float(r["confidence"]),
            verification_status=r["verification_status"],
            created_at=dt_to_iso(r["created_at"]),
        )

    @staticmethod
    def _row_to_snapshot(r: dict[str, Any], *, tenant_id: str) -> EmployerIntelligenceSnapshot:
        return EmployerIntelligenceSnapshot(
            snapshot_id=str(r["id"]),
            employer_id=str(r["employer_id"]),
            owner_id=tenant_id,
            overview=r["overview"],
            official_website=r["official_website"],
            industry=r["industry"],
            products_and_services=list(r["products_and_services_json"] or []),
            engineering_and_tech=list(r["engineering_and_tech_json"] or []),
            documented_locations=list(r["documented_locations_json"] or []),
            careers_page_url=r["careers_page_url"],
            public_hiring_info=r["public_hiring_info"],
            conflicting_fields=list(r["conflicting_fields_json"] or []),
            source_urls=list(r["source_urls_json"] or []),
            retrieved_at=dt_to_iso(r["retrieved_at"]),
        )

    @staticmethod
    def _row_to_verification(r: dict[str, Any], *, tenant_id: str) -> VacancyVerificationRecord:
        return VacancyVerificationRecord(
            verification_id=str(r["id"]),
            job_id=str(r["job_id"]),
            employer_id=str(r["employer_id"]) if r["employer_id"] is not None else None,
            owner_id=tenant_id,
            status=r["status"],
            confidence=float(r["confidence"]),
            originates_from_official_source=bool(r["originates_from_official_source"]),
            application_url_valid=r["application_url_valid"],
            application_url_belongs_to_employer=r["application_url_belongs_to_employer"],
            recently_verified=bool(r["recently_verified"]),
            multi_source_confirmed=bool(r["multi_source_confirmed"]),
            source_conflict_detected=bool(r["source_conflict_detected"]),
            employer_identity_established=bool(r["employer_identity_established"]),
            original_published_at=optional_dt_to_iso(r["original_published_at"]),
            first_seen_at=dt_to_iso(r["first_seen_at"]),
            last_verified_at=dt_to_iso(r["last_verified_at"]),
            checks_performed=list(r["checks_performed_json"] or []),
            conflicting_or_missing_notes=list(r["conflicting_or_missing_notes_json"] or []),
            rationale=str(r["rationale"]),
            verified_at=dt_to_iso(r["verified_at"]),
        )

    @staticmethod
    def _row_to_relation(r: dict[str, Any], *, tenant_id: str) -> DuplicateRepostRelationRecord:
        return DuplicateRepostRelationRecord(
            relation_id=str(r["id"]),
            owner_id=tenant_id,
            job_id=str(r["job_id"]),
            related_job_id=str(r["related_job_id"]),
            employer_id=str(r["employer_id"]) if r["employer_id"] is not None else None,
            relationship_type=r["relationship_type"],
            confidence=float(r["confidence"]),
            auto_merged=bool(r["auto_merged"]),
            rationale=str(r["rationale"]),
            detected_at=dt_to_iso(r["detected_at"]),
        )

    def upsert_employer(
        self,
        employer: EmployerRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerRecord:
        self._resolve_principal(principal=principal, expected_owner_id=employer.owner_id)
        emp_uuid = parse_uuid(employer.employer_id, resource="Employer")
        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_upsert_employer(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s
                );
                """,
                (
                    emp_uuid,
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
                    optional_iso_to_dt(employer.last_researched_at),
                    employer.stale_after_hours,
                    iso_to_dt(employer.created_at),
                    iso_to_dt(employer.updated_at),
                ),
            )
        return employer

    def list_employers(
        self,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[EmployerRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM public_employers
                ORDER BY updated_at DESC, canonical_name ASC;
                """
            ).fetchall()
            return [self._row_to_employer(r, tenant_id=str(resolved.tenant_id)) for r in rows]

    def get_employer(
        self,
        *,
        employer_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            emp_uuid = parse_uuid(employer_id, resource="Employer")
        except ResourceNotFoundError:
            return None
        with self._storage.public_transaction(read_only=True) as conn:
            row = conn.execute(
                "SELECT * FROM public_employers WHERE id = %s;",
                (emp_uuid,),
            ).fetchone()
            return (
                self._row_to_employer(row, tenant_id=str(resolved.tenant_id))
                if row is not None
                else None
            )

    def upsert_alias(
        self,
        alias: EmployerAliasRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerAliasRecord:
        self._resolve_principal(principal=principal, expected_owner_id=alias.owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_upsert_employer_alias(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                );
                """,
                (
                    parse_uuid(alias.alias_id, resource="Employer alias"),
                    parse_uuid(alias.employer_id, resource="Employer"),
                    alias.alias_name,
                    alias.normalized_alias,
                    alias.alias_kind,
                    parse_optional_uuid(alias.source_id, resource="Discovery source"),
                    alias.board_identifier,
                    alias.domain,
                    alias.confidence,
                    alias.resolution_status,
                    alias.rationale,
                    iso_to_dt(alias.created_at),
                    iso_to_dt(alias.updated_at),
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
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerAliasRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            emp_uuid = parse_uuid(employer_id, resource="Employer")
            alias_uuid = parse_uuid(alias_id, resource="Employer alias")
        except ResourceNotFoundError:
            return None

        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                "SELECT pub_update_employer_alias_status(%s, %s, %s, %s, %s);",
                (emp_uuid, alias_uuid, status, rationale, iso_to_dt(updated_at)),
            )
            row = conn.execute(
                "SELECT * FROM public_employer_aliases WHERE employer_id = %s AND id = %s;",
                (emp_uuid, alias_uuid),
            ).fetchone()
            return (
                self._row_to_alias(row, tenant_id=str(resolved.tenant_id))
                if row is not None
                else None
            )

    def list_aliases(
        self,
        *,
        owner_id: str,
        employer_id: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[EmployerAliasRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        with self._storage.public_transaction(read_only=True) as conn:
            if employer_id is not None:
                try:
                    emp_uuid = parse_uuid(employer_id, resource="Employer")
                except ResourceNotFoundError:
                    return []
                rows = conn.execute(
                    """
                    SELECT * FROM public_employer_aliases
                    WHERE employer_id = %s
                    ORDER BY confidence DESC, created_at ASC;
                    """,
                    (emp_uuid,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM public_employer_aliases
                    ORDER BY confidence DESC, created_at ASC;
                    """
                ).fetchall()
            return [self._row_to_alias(r, tenant_id=str(resolved.tenant_id)) for r in rows]

    def add_evidence(
        self,
        evidence_list: list[EmployerEvidenceRecord],
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> int:
        if not evidence_list:
            return 0
        self._resolve_principal(principal=principal, expected_owner_id=evidence_list[0].owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            for ev in evidence_list:
                conn.execute(
                    """
                    SELECT pub_add_employer_evidence(
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    );
                    """,
                    (
                        parse_uuid(ev.evidence_id, resource="Employer evidence"),
                        parse_uuid(ev.employer_id, resource="Employer"),
                        ev.field_name,
                        ev.claim,
                        ev.value_text,
                        ev.source_url,
                        ev.source_type,
                        iso_to_dt(ev.retrieved_at),
                        ev.excerpt,
                        ev.confidence,
                        ev.verification_status,
                        iso_to_dt(ev.created_at),
                    ),
                )
        return len(evidence_list)

    def list_evidence(
        self,
        *,
        owner_id: str,
        employer_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[EmployerEvidenceRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            emp_uuid = parse_uuid(employer_id, resource="Employer")
        except ResourceNotFoundError:
            return []
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM public_employer_evidence
                WHERE employer_id = %s
                ORDER BY retrieved_at DESC, confidence DESC, id DESC;
                """,
                (emp_uuid,),
            ).fetchall()
            return [self._row_to_evidence(r, tenant_id=str(resolved.tenant_id)) for r in rows]

    def save_snapshot(
        self,
        snapshot: EmployerIntelligenceSnapshot,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerIntelligenceSnapshot:
        self._resolve_principal(principal=principal, expected_owner_id=snapshot.owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_save_employer_snapshot(
                    %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb, %s::jsonb, %s
                );
                """,
                (
                    parse_uuid(snapshot.snapshot_id, resource="Employer snapshot"),
                    parse_uuid(snapshot.employer_id, resource="Employer"),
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
                    iso_to_dt(snapshot.retrieved_at),
                ),
            )
        return snapshot

    def get_latest_snapshot(
        self,
        *,
        owner_id: str,
        employer_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> EmployerIntelligenceSnapshot | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            emp_uuid = parse_uuid(employer_id, resource="Employer")
        except ResourceNotFoundError:
            return None
        with self._storage.public_transaction(read_only=True) as conn:
            row = conn.execute(
                """
                SELECT * FROM public_employer_snapshots
                WHERE employer_id = %s
                ORDER BY retrieved_at DESC, id DESC
                LIMIT 1;
                """,
                (emp_uuid,),
            ).fetchone()
            return (
                self._row_to_snapshot(row, tenant_id=str(resolved.tenant_id))
                if row is not None
                else None
            )

    def save_verification(
        self,
        record: VacancyVerificationRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> VacancyVerificationRecord:
        self._resolve_principal(principal=principal, expected_owner_id=record.owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_save_vacancy_verification(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s
                );
                """,
                (
                    parse_uuid(record.verification_id, resource="Vacancy verification"),
                    parse_uuid(record.job_id, resource="Discovered job"),
                    parse_optional_uuid(record.employer_id, resource="Employer"),
                    record.status,
                    record.confidence,
                    record.originates_from_official_source,
                    record.application_url_valid,
                    record.application_url_belongs_to_employer,
                    record.recently_verified,
                    record.multi_source_confirmed,
                    record.source_conflict_detected,
                    record.employer_identity_established,
                    optional_iso_to_dt(record.original_published_at),
                    iso_to_dt(record.first_seen_at),
                    iso_to_dt(record.last_verified_at),
                    json.dumps(record.checks_performed, ensure_ascii=True),
                    json.dumps(record.conflicting_or_missing_notes, ensure_ascii=True),
                    record.rationale,
                    iso_to_dt(record.verified_at),
                ),
            )
        return record

    def list_verifications_for_job(
        self,
        *,
        owner_id: str,
        job_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[VacancyVerificationRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return []
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM public_vacancy_verifications
                WHERE job_id = %s
                ORDER BY verified_at DESC, id DESC;
                """,
                (job_uuid,),
            ).fetchall()
            return [
                self._row_to_verification(r, tenant_id=str(resolved.tenant_id)) for r in rows
            ]

    def upsert_duplicate_relations(
        self,
        relations: list[DuplicateRepostRelationRecord],
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        if not relations:
            return
        self._resolve_principal(principal=principal, expected_owner_id=relations[0].owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            for rel in relations:
                conn.execute(
                    """
                    SELECT pub_upsert_duplicate_relation(
                        %s, %s, %s, %s, %s, %s, %s, %s, %s
                    );
                    """,
                    (
                        parse_uuid(rel.relation_id, resource="Duplicate relation"),
                        parse_uuid(rel.job_id, resource="Discovered job"),
                        parse_uuid(rel.related_job_id, resource="Discovered job"),
                        parse_optional_uuid(rel.employer_id, resource="Employer"),
                        rel.relationship_type,
                        rel.confidence,
                        rel.auto_merged,
                        rel.rationale,
                        iso_to_dt(rel.detected_at),
                    ),
                )

    def list_duplicate_relations_for_job(
        self,
        *,
        owner_id: str,
        job_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DuplicateRepostRelationRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return []
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM public_job_duplicate_relations
                WHERE job_id = %s
                ORDER BY confidence DESC, detected_at DESC;
                """,
                (job_uuid,),
            ).fetchall()
            return [self._row_to_relation(r, tenant_id=str(resolved.tenant_id)) for r in rows]

    def record_research_run(
        self,
        run: EmployerResearchRunRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        self._resolve_principal(principal=principal, expected_owner_id=run.owner_id)
        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT pub_record_employer_research_run(
                    %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s, %s, %s, %s
                );
                """,
                (
                    parse_uuid(run.run_id, resource="Employer research run"),
                    parse_uuid(run.employer_id, resource="Employer"),
                    run.status,
                    json.dumps(run.providers_queried, ensure_ascii=True),
                    run.evidence_added,
                    json.dumps(run.warnings, ensure_ascii=True),
                    run.error_code,
                    run.error_message,
                    iso_to_dt(run.started_at),
                    optional_iso_to_dt(run.finished_at),
                ),
            )

    def list_research_runs(
        self,
        *,
        owner_id: str,
        employer_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[EmployerResearchRunRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            emp_uuid = parse_uuid(employer_id, resource="Employer")
        except ResourceNotFoundError:
            return []
        with self._storage.public_transaction(read_only=True) as conn:
            rows = conn.execute(
                """
                SELECT * FROM public_employer_research_runs
                WHERE employer_id = %s
                ORDER BY started_at DESC, id DESC;
                """,
                (emp_uuid,),
            ).fetchall()
            return [
                EmployerResearchRunRecord(
                    run_id=str(r["id"]),
                    employer_id=str(r["employer_id"]),
                    owner_id=str(resolved.tenant_id),
                    status=r["status"],
                    providers_queried=list(r["providers_queried_json"] or []),
                    evidence_added=int(r["evidence_added"]),
                    warnings=list(r["warnings_json"] or []),
                    error_code=r["error_code"],
                    error_message=r["error_message"],
                    started_at=dt_to_iso(r["started_at"]),
                    finished_at=optional_dt_to_iso(r["finished_at"]),
                )
                for r in rows
            ]
