"""Hosted PostgreSQL repository for encrypted strategy, job evaluations, and relevance feedback."""

from __future__ import annotations

import logging
from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.relevance import (
    HardConstraintFlags,
    JobEvaluationResult,
    OpportunityFeedbackRecord,
    OpportunityStrategyRecord,
    StoredJobEvaluationRecord,
    StrategyCoreSettings,
    StrategyVersionRecord,
)
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    iso_to_dt,
    optional_dt_to_iso,
    optional_iso_to_dt,
    parse_uuid,
)

logger = logging.getLogger("pursue_api.persistence.postgres.relevance_repository")


class PostgresRelevanceRepository(PostgresTenantRepositoryBase):
    """Stores strategy, evaluations, and relevance feedback encrypted per tenant."""

    def _decrypt_strategy_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> OpportunityStrategyRecord:
        strategy_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="opportunity_strategies",
            record_id=strategy_id,
            purpose="opportunity_strategy_settings",
            row=row,
        )
        prev_raw = payload.get("previous_settings_snapshot")
        return OpportunityStrategyRecord(
            strategy_id=strategy_id,
            profile_id=str(row["profile_id"]),
            owner_id=str(row["tenant_id"]),
            version=int(row["version"]),
            search_breadth=row["search_breadth"],
            experience_flexibility=row["experience_flexibility"],
            compensation_flexibility=row["compensation_flexibility"],
            compensation_min_override=payload.get("compensation_min_override"),
            compensation_target_override=payload.get("compensation_target_override"),
            compensation_currency_override=payload.get("compensation_currency_override"),
            location_strategy=row["location_strategy"],
            allowed_locations=list(payload.get("allowed_locations") or []),
            career_direction=row["career_direction"],
            hard_constraints=HardConstraintFlags.model_validate(
                payload["hard_constraints"]
            ),
            temporary_mode=row["temporary_mode"],
            temporary_mode_expires_at=optional_dt_to_iso(
                row["temporary_mode_expires_at"]
            ),
            temporary_mode_reason=payload.get("temporary_mode_reason"),
            previous_settings_snapshot=(
                StrategyCoreSettings.model_validate(prev_raw)
                if prev_raw is not None
                else None
            ),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _decrypt_evaluation_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> StoredJobEvaluationRecord:
        eval_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="job_evaluations",
            record_id=eval_id,
            purpose="job_evaluation_result",
            row=row,
        )
        return StoredJobEvaluationRecord(
            evaluation_id=eval_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            strategy_id=str(row["strategy_id"]),
            profile_version=int(row["profile_version"]),
            strategy_version=int(row["strategy_version"]),
            job_content_fingerprint=str(row["job_content_fingerprint"]),
            candidate_context_fingerprint=str(row["candidate_context_fingerprint"]),
            category=row["category"],
            composite_score=float(row["composite_score"]),
            base_score=float(row["base_score"]),
            feedback_adjustment=float(row["feedback_adjustment"]),
            result=JobEvaluationResult.model_validate(payload),
            evaluated_at=dt_to_iso(row["evaluated_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _decrypt_feedback_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> OpportunityFeedbackRecord:
        fb_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="opportunity_feedback",
            record_id=fb_id,
            purpose="opportunity_feedback_note",
            row=row,
        )
        return OpportunityFeedbackRecord(
            feedback_id=fb_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            feedback_type=row["feedback_type"],
            note=payload.get("note"),
            job_title_snapshot=str(row["job_title_snapshot"]),
            employer_name_snapshot=str(row["employer_name_snapshot"]),
            is_active=bool(row["is_active"]),
            reversed_at=optional_dt_to_iso(row["reversed_at"]),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def get_strategy(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> OpportunityStrategyRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM opportunity_strategies WHERE profile_id = %s;",
                (profile_uuid,),
            ).fetchone()
            return self._decrypt_strategy_row(resolved, conn, row) if row is not None else None

    def save_strategy(
        self,
        *,
        strategy: OpportunityStrategyRecord,
        version_record: StrategyVersionRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> OpportunityStrategyRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=strategy.owner_id
        )
        profile_uuid = parse_uuid(strategy.profile_id, resource="Candidate profile")
        proposed_strategy_uuid = parse_uuid(strategy.strategy_id, resource="Opportunity strategy")
        version_uuid = parse_uuid(version_record.version_id, resource="Strategy version")

        with self._storage.tenant_transaction(resolved) as conn:
            existing = conn.execute(
                "SELECT id FROM opportunity_strategies WHERE profile_id = %s FOR UPDATE;",
                (profile_uuid,),
            ).fetchone()
            canonical_strategy_uuid = (
                existing["id"] if existing is not None else proposed_strategy_uuid
            )
            strategy_payload = {
                "compensation_min_override": strategy.compensation_min_override,
                "compensation_target_override": strategy.compensation_target_override,
                "compensation_currency_override": strategy.compensation_currency_override,
                "allowed_locations": strategy.allowed_locations,
                "hard_constraints": strategy.hard_constraints.model_dump(mode="json"),
                "temporary_mode_reason": strategy.temporary_mode_reason,
                "previous_settings_snapshot": (
                    strategy.previous_settings_snapshot.model_dump(mode="json")
                    if strategy.previous_settings_snapshot is not None
                    else None
                ),
            }
            enc_strategy, strat_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="opportunity_strategies",
                record_id=canonical_strategy_uuid,
                purpose="opportunity_strategy_settings",
                payload=strategy_payload,
            )

            conn.execute(
                """
                INSERT INTO opportunity_strategies (
                    id, tenant_id, profile_id, version, search_breadth,
                    experience_flexibility, compensation_flexibility,
                    compensation_min_override, compensation_target_override,
                    compensation_currency_override, location_strategy,
                    allowed_locations_json, career_direction, hard_constraints_json,
                    temporary_mode, temporary_mode_expires_at, temporary_mode_reason,
                    previous_settings_snapshot_json, encrypted_payload,
                    encryption_key_version, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s,
                    NULL, NULL, NULL, %s,
                    NULL, %s, NULL,
                    %s, %s, NULL,
                    NULL, %s, %s, %s, %s
                )
                ON CONFLICT (tenant_id, profile_id) DO UPDATE SET
                    version = EXCLUDED.version,
                    search_breadth = EXCLUDED.search_breadth,
                    experience_flexibility = EXCLUDED.experience_flexibility,
                    compensation_flexibility = EXCLUDED.compensation_flexibility,
                    compensation_min_override = NULL,
                    compensation_target_override = NULL,
                    compensation_currency_override = NULL,
                    location_strategy = EXCLUDED.location_strategy,
                    allowed_locations_json = NULL,
                    career_direction = EXCLUDED.career_direction,
                    hard_constraints_json = NULL,
                    temporary_mode = EXCLUDED.temporary_mode,
                    temporary_mode_expires_at = EXCLUDED.temporary_mode_expires_at,
                    temporary_mode_reason = NULL,
                    previous_settings_snapshot_json = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    updated_at = EXCLUDED.updated_at;
                """,
                (
                    canonical_strategy_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    strategy.version,
                    strategy.search_breadth,
                    strategy.experience_flexibility,
                    strategy.compensation_flexibility,
                    strategy.location_strategy,
                    strategy.career_direction,
                    strategy.temporary_mode,
                    optional_iso_to_dt(strategy.temporary_mode_expires_at),
                    enc_strategy,
                    strat_kv,
                    iso_to_dt(strategy.created_at),
                    iso_to_dt(strategy.updated_at),
                ),
            )

            enc_ver, ver_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="opportunity_strategy_versions",
                record_id=version_uuid,
                purpose="strategy_version_snapshot",
                payload={
                    "strategy_snapshot": version_record.strategy_snapshot,
                    "change_summary": version_record.change_summary,
                },
            )
            conn.execute(
                """
                INSERT INTO opportunity_strategy_versions (
                    id, tenant_id, strategy_id, profile_id, version,
                    strategy_snapshot_json, encrypted_payload,
                    encryption_key_version, change_summary, created_at
                ) VALUES (%s, %s, %s, %s, %s, NULL, %s, %s, NULL, %s);
                """,
                (
                    version_uuid,
                    resolved.tenant_id,
                    canonical_strategy_uuid,
                    profile_uuid,
                    version_record.version,
                    enc_ver,
                    ver_kv,
                    iso_to_dt(version_record.created_at),
                ),
            )
            row = conn.execute(
                "SELECT * FROM opportunity_strategies WHERE id = %s;",
                (canonical_strategy_uuid,),
            ).fetchone()
            assert row is not None
            return self._decrypt_strategy_row(resolved, conn, row)

    def list_strategy_versions(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[StrategyVersionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM opportunity_strategy_versions
                WHERE profile_id = %s
                ORDER BY version DESC;
                """,
                (profile_uuid,),
            ).fetchall()
            out: list[StrategyVersionRecord] = []
            for row in rows:
                payload = self._decrypt_payload(
                    resolved,
                    conn,
                    table_name="opportunity_strategy_versions",
                    record_id=row["id"],
                    purpose="strategy_version_snapshot",
                    row=row,
                )
                out.append(
                    StrategyVersionRecord(
                        version_id=str(row["id"]),
                        strategy_id=str(row["strategy_id"]),
                        profile_id=str(row["profile_id"]),
                        owner_id=str(row["tenant_id"]),
                        version=int(row["version"]),
                        strategy_snapshot=dict(payload["strategy_snapshot"]),
                        change_summary=str(payload["change_summary"]),
                        created_at=dt_to_iso(row["created_at"]),
                    )
                )
            return out

    def upsert_evaluation(
        self,
        *,
        evaluation: StoredJobEvaluationRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> StoredJobEvaluationRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=evaluation.owner_id
        )
        profile_uuid = parse_uuid(evaluation.profile_id, resource="Candidate profile")
        job_uuid = parse_uuid(evaluation.job_id, resource="Discovered job")
        strategy_uuid = parse_uuid(evaluation.strategy_id, resource="Opportunity strategy")
        proposed_eval_uuid = parse_uuid(evaluation.evaluation_id, resource="Job evaluation")

        with self._storage.tenant_transaction(resolved) as conn:
            existing = conn.execute(
                """
                SELECT id FROM job_evaluations
                WHERE profile_id = %s AND job_id = %s
                FOR UPDATE;
                """,
                (profile_uuid, job_uuid),
            ).fetchone()
            canonical_eval_uuid = (
                existing["id"] if existing is not None else proposed_eval_uuid
            )
            enc_eval, eval_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="job_evaluations",
                record_id=canonical_eval_uuid,
                purpose="job_evaluation_result",
                payload=evaluation.result.model_dump(mode="json"),
            )
            conn.execute(
                """
                INSERT INTO job_evaluations (
                    id, tenant_id, profile_id, job_id, strategy_id,
                    profile_version, strategy_version, job_content_fingerprint,
                    candidate_context_fingerprint, category, composite_score,
                    base_score, feedback_adjustment, result_json,
                    encrypted_payload, encryption_key_version,
                    evaluated_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s,
                    %s, %s, NULL,
                    %s, %s,
                    %s, %s
                )
                ON CONFLICT (tenant_id, profile_id, job_id) DO UPDATE SET
                    strategy_id = EXCLUDED.strategy_id,
                    profile_version = EXCLUDED.profile_version,
                    strategy_version = EXCLUDED.strategy_version,
                    job_content_fingerprint = EXCLUDED.job_content_fingerprint,
                    candidate_context_fingerprint = EXCLUDED.candidate_context_fingerprint,
                    category = EXCLUDED.category,
                    composite_score = EXCLUDED.composite_score,
                    base_score = EXCLUDED.base_score,
                    feedback_adjustment = EXCLUDED.feedback_adjustment,
                    result_json = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    updated_at = EXCLUDED.updated_at;
                """,
                (
                    canonical_eval_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    job_uuid,
                    strategy_uuid,
                    evaluation.profile_version,
                    evaluation.strategy_version,
                    evaluation.job_content_fingerprint,
                    evaluation.candidate_context_fingerprint,
                    evaluation.category,
                    evaluation.composite_score,
                    evaluation.base_score,
                    evaluation.feedback_adjustment,
                    enc_eval,
                    eval_kv,
                    iso_to_dt(evaluation.evaluated_at),
                    iso_to_dt(evaluation.updated_at),
                ),
            )
            row = conn.execute(
                "SELECT * FROM job_evaluations WHERE id = %s;",
                (canonical_eval_uuid,),
            ).fetchone()
            assert row is not None
            return self._decrypt_evaluation_row(resolved, conn, row)

    def get_evaluation(
        self,
        *,
        owner_id: str,
        profile_id: str,
        job_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> StoredJobEvaluationRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM job_evaluations WHERE profile_id = %s AND job_id = %s;",
                (profile_uuid, job_uuid),
            ).fetchone()
            return self._decrypt_evaluation_row(resolved, conn, row) if row is not None else None

    def list_evaluations(
        self,
        *,
        owner_id: str,
        profile_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[StoredJobEvaluationRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM job_evaluations
                WHERE profile_id = %s
                ORDER BY composite_score DESC, updated_at DESC, id DESC;
                """,
                (profile_uuid,),
            ).fetchall()
            return [self._decrypt_evaluation_row(resolved, conn, r) for r in rows]

    def create_feedback(
        self,
        *,
        feedback: OpportunityFeedbackRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> OpportunityFeedbackRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=feedback.owner_id
        )
        fb_uuid = parse_uuid(feedback.feedback_id, resource="Opportunity feedback")
        profile_uuid = parse_uuid(feedback.profile_id, resource="Candidate profile")
        job_uuid = parse_uuid(feedback.job_id, resource="Discovered job")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_fb, fb_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="opportunity_feedback",
                record_id=fb_uuid,
                purpose="opportunity_feedback_note",
                payload={"note": feedback.note},
            )
            conn.execute(
                """
                INSERT INTO opportunity_feedback (
                    id, tenant_id, profile_id, job_id, feedback_type,
                    note, encrypted_payload, encryption_key_version,
                    job_title_snapshot, employer_name_snapshot, is_active,
                    reversed_at, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    NULL, %s, %s,
                    %s, %s, %s,
                    %s, %s, %s
                );
                """,
                (
                    fb_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    job_uuid,
                    feedback.feedback_type,
                    enc_fb,
                    fb_kv,
                    feedback.job_title_snapshot,
                    feedback.employer_name_snapshot,
                    feedback.is_active,
                    optional_iso_to_dt(feedback.reversed_at),
                    iso_to_dt(feedback.created_at),
                    iso_to_dt(feedback.updated_at),
                ),
            )
        return feedback

    def get_feedback(
        self,
        *,
        owner_id: str,
        feedback_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> OpportunityFeedbackRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            fb_uuid = parse_uuid(feedback_id, resource="Opportunity feedback")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM opportunity_feedback WHERE id = %s;",
                (fb_uuid,),
            ).fetchone()
            return self._decrypt_feedback_row(resolved, conn, row) if row is not None else None

    def list_feedback(
        self,
        *,
        owner_id: str,
        profile_id: str,
        active_only: bool = False,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[OpportunityFeedbackRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            query = "SELECT * FROM opportunity_feedback WHERE profile_id = %s"
            if active_only:
                query += " AND is_active = TRUE"
            query += " ORDER BY created_at DESC, id DESC;"
            rows = conn.execute(query, (profile_uuid,)).fetchall()
            return [self._decrypt_feedback_row(resolved, conn, r) for r in rows]

    def reverse_feedback(
        self,
        *,
        owner_id: str,
        feedback_id: str,
        reversed_at: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> OpportunityFeedbackRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            fb_uuid = parse_uuid(feedback_id, resource="Opportunity feedback")
        except ResourceNotFoundError:
            return None
        rev_dt = iso_to_dt(reversed_at)
        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                UPDATE opportunity_feedback
                SET is_active = FALSE, reversed_at = %s, updated_at = %s
                WHERE id = %s;
                """,
                (rev_dt, rev_dt, fb_uuid),
            )
            row = conn.execute(
                "SELECT * FROM opportunity_feedback WHERE id = %s;",
                (fb_uuid,),
            ).fetchone()
            return self._decrypt_feedback_row(resolved, conn, row) if row is not None else None
