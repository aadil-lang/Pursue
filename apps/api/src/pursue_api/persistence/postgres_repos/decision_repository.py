"""Hosted PostgreSQL repository for encrypted opportunity decisions, history, and feedback."""

from __future__ import annotations

import json
import logging
from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.decisions import (
    DecisionFeedbackRecord,
    OpportunityDecisionHistoryRecord,
    OpportunityDecisionResult,
    StoredOpportunityDecisionRecord,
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

logger = logging.getLogger("pursue_api.persistence.postgres.decision_repository")


class PostgresDecisionRepository(PostgresTenantRepositoryBase):
    """Stores opportunity decisions, immutable history, and feedback encrypted per tenant."""

    def _decrypt_decision_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> StoredOpportunityDecisionRecord:
        decision_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="opportunity_decisions",
            record_id=decision_id,
            purpose="opportunity_decision_result",
            row=row,
        )
        return StoredOpportunityDecisionRecord(
            decision_id=decision_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            employer_id=str(row["employer_id"]) if row["employer_id"] is not None else None,
            profile_version=int(row["profile_version"]),
            strategy_version=int(row["strategy_version"]),
            job_content_fingerprint=str(row["job_content_fingerprint"]),
            relevance_evaluation_id=str(row["relevance_evaluation_id"]),
            relevance_updated_at=dt_to_iso(row["relevance_updated_at"]),
            vacancy_verification_id=(
                str(row["vacancy_verification_id"])
                if row["vacancy_verification_id"] is not None
                else ""
            ),
            employer_snapshot_id=(
                str(row["employer_snapshot_id"])
                if row["employer_snapshot_id"] is not None
                else None
            ),
            pursuit_classification=row["pursuit_classification"],
            recommended_action=row["recommended_action"],
            priority_score=float(row["priority_score"]),
            result=OpportunityDecisionResult.model_validate(payload),
            evaluated_at=dt_to_iso(row["evaluated_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _decrypt_feedback_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> DecisionFeedbackRecord:
        fb_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="decision_feedback",
            record_id=fb_id,
            purpose="decision_feedback_note",
            row=row,
        )
        return DecisionFeedbackRecord(
            feedback_id=fb_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            decision_id=str(row["decision_id"]) if row["decision_id"] is not None else None,
            feedback_type=row["feedback_type"],
            corrected_classification=row["corrected_classification"],
            corrected_action=row["corrected_action"],
            note=payload.get("note"),
            is_active=bool(row["is_active"]),
            reversed_at=optional_dt_to_iso(row["reversed_at"]),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def save_decision_and_history(
        self,
        *,
        decision: StoredOpportunityDecisionRecord,
        history: OpportunityDecisionHistoryRecord,
        principal: TrustedTenantPrincipal | None = None,
    ) -> StoredOpportunityDecisionRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=decision.owner_id
        )
        profile_uuid = parse_uuid(decision.profile_id, resource="Candidate profile")
        job_uuid = parse_uuid(decision.job_id, resource="Discovered job")
        proposed_decision_uuid = parse_uuid(decision.decision_id, resource="Opportunity decision")
        history_uuid = parse_uuid(history.history_id, resource="Decision history")

        with self._storage.tenant_transaction(resolved) as conn:
            existing = conn.execute(
                """
                SELECT id FROM opportunity_decisions
                WHERE profile_id = %s AND job_id = %s
                FOR UPDATE;
                """,
                (profile_uuid, job_uuid),
            ).fetchone()
            canonical_decision_uuid = (
                existing["id"] if existing is not None else proposed_decision_uuid
            )
            enc_dec, dec_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="opportunity_decisions",
                record_id=canonical_decision_uuid,
                purpose="opportunity_decision_result",
                payload=decision.result.model_dump(mode="json"),
            )
            conn.execute(
                """
                INSERT INTO opportunity_decisions (
                    id, tenant_id, profile_id, job_id, employer_id,
                    profile_version, strategy_version, job_content_fingerprint,
                    relevance_evaluation_id, relevance_updated_at,
                    vacancy_verification_id, employer_snapshot_id,
                    pursuit_classification, recommended_action, priority_score,
                    result_json, encrypted_payload, encryption_key_version,
                    evaluated_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s, %s,
                    NULL, %s, %s,
                    %s, %s
                )
                ON CONFLICT (tenant_id, profile_id, job_id) DO UPDATE SET
                    employer_id = EXCLUDED.employer_id,
                    profile_version = EXCLUDED.profile_version,
                    strategy_version = EXCLUDED.strategy_version,
                    job_content_fingerprint = EXCLUDED.job_content_fingerprint,
                    relevance_evaluation_id = EXCLUDED.relevance_evaluation_id,
                    relevance_updated_at = EXCLUDED.relevance_updated_at,
                    vacancy_verification_id = EXCLUDED.vacancy_verification_id,
                    employer_snapshot_id = EXCLUDED.employer_snapshot_id,
                    pursuit_classification = EXCLUDED.pursuit_classification,
                    recommended_action = EXCLUDED.recommended_action,
                    priority_score = EXCLUDED.priority_score,
                    result_json = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    updated_at = EXCLUDED.updated_at;
                """,
                (
                    canonical_decision_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    job_uuid,
                    parse_optional_uuid(decision.employer_id, resource="Employer"),
                    decision.profile_version,
                    decision.strategy_version,
                    decision.job_content_fingerprint,
                    parse_uuid(decision.relevance_evaluation_id, resource="Job evaluation"),
                    iso_to_dt(decision.relevance_updated_at),
                    parse_optional_uuid(
                        decision.vacancy_verification_id, resource="Vacancy verification"
                    ),
                    parse_optional_uuid(decision.employer_snapshot_id, resource="Employer snapshot"),
                    decision.pursuit_classification,
                    decision.recommended_action,
                    decision.priority_score,
                    enc_dec,
                    dec_kv,
                    iso_to_dt(decision.evaluated_at),
                    iso_to_dt(decision.updated_at),
                ),
            )

            enc_hist, hist_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="opportunity_decision_history",
                record_id=history_uuid,
                purpose="decision_history_snapshot",
                payload=history.result.model_dump(mode="json"),
            )
            conn.execute(
                """
                INSERT INTO opportunity_decision_history (
                    id, tenant_id, decision_id, profile_id, job_id,
                    pursuit_classification, recommended_action, priority_score,
                    change_reason, input_versions_json, result_json,
                    encrypted_payload, encryption_key_version, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    %s, %s::jsonb, NULL,
                    %s, %s, %s
                );
                """,
                (
                    history_uuid,
                    resolved.tenant_id,
                    canonical_decision_uuid,
                    profile_uuid,
                    job_uuid,
                    history.pursuit_classification,
                    history.recommended_action,
                    history.priority_score,
                    history.change_reason,
                    json.dumps(history.input_versions, ensure_ascii=True),
                    enc_hist,
                    hist_kv,
                    iso_to_dt(history.created_at),
                ),
            )
            row = conn.execute(
                "SELECT * FROM opportunity_decisions WHERE id = %s;",
                (canonical_decision_uuid,),
            ).fetchone()
            assert row is not None
            return self._decrypt_decision_row(resolved, conn, row)

    def get_decision(
        self,
        *,
        owner_id: str,
        profile_id: str,
        job_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> StoredOpportunityDecisionRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM opportunity_decisions WHERE profile_id = %s AND job_id = %s;",
                (profile_uuid, job_uuid),
            ).fetchone()
            return self._decrypt_decision_row(resolved, conn, row) if row is not None else None

    def list_decisions(
        self,
        *,
        owner_id: str,
        profile_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[StoredOpportunityDecisionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM opportunity_decisions
                WHERE profile_id = %s
                ORDER BY priority_score DESC, updated_at DESC, id DESC;
                """,
                (profile_uuid,),
            ).fetchall()
            return [self._decrypt_decision_row(resolved, conn, r) for r in rows]

    def list_history(
        self,
        *,
        owner_id: str,
        profile_id: str,
        job_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[OpportunityDecisionHistoryRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM opportunity_decision_history
                WHERE profile_id = %s AND job_id = %s
                ORDER BY created_at DESC, id DESC;
                """,
                (profile_uuid, job_uuid),
            ).fetchall()
            out: list[OpportunityDecisionHistoryRecord] = []
            for row in rows:
                payload = self._decrypt_payload(
                    resolved,
                    conn,
                    table_name="opportunity_decision_history",
                    record_id=row["id"],
                    purpose="decision_history_snapshot",
                    row=row,
                )
                out.append(
                    OpportunityDecisionHistoryRecord(
                        history_id=str(row["id"]),
                        decision_id=str(row["decision_id"]),
                        owner_id=str(row["tenant_id"]),
                        profile_id=str(row["profile_id"]),
                        job_id=str(row["job_id"]),
                        pursuit_classification=row["pursuit_classification"],
                        recommended_action=row["recommended_action"],
                        priority_score=float(row["priority_score"]),
                        change_reason=str(row["change_reason"]),
                        input_versions=dict(row["input_versions_json"] or {}),
                        result=OpportunityDecisionResult.model_validate(payload),
                        created_at=dt_to_iso(row["created_at"]),
                    )
                )
            return out

    def create_feedback(
        self,
        feedback: DecisionFeedbackRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DecisionFeedbackRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=feedback.owner_id
        )
        fb_uuid = parse_uuid(feedback.feedback_id, resource="Decision feedback")
        profile_uuid = parse_uuid(feedback.profile_id, resource="Candidate profile")
        job_uuid = parse_uuid(feedback.job_id, resource="Discovered job")
        decision_uuid = parse_optional_uuid(feedback.decision_id, resource="Opportunity decision")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_fb, fb_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="decision_feedback",
                record_id=fb_uuid,
                purpose="decision_feedback_note",
                payload={"note": feedback.note},
            )
            conn.execute(
                """
                INSERT INTO decision_feedback (
                    id, tenant_id, profile_id, job_id, decision_id,
                    feedback_type, corrected_classification, corrected_action,
                    note, encrypted_payload, encryption_key_version,
                    is_active, reversed_at, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s,
                    NULL, %s, %s,
                    %s, %s, %s, %s
                );
                """,
                (
                    fb_uuid,
                    resolved.tenant_id,
                    profile_uuid,
                    job_uuid,
                    decision_uuid,
                    feedback.feedback_type,
                    feedback.corrected_classification,
                    feedback.corrected_action,
                    enc_fb,
                    fb_kv,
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
    ) -> DecisionFeedbackRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            fb_uuid = parse_uuid(feedback_id, resource="Decision feedback")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM decision_feedback WHERE id = %s;",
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
    ) -> list[DecisionFeedbackRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            sql = "SELECT * FROM decision_feedback WHERE profile_id = %s"
            if active_only:
                sql += " AND is_active = TRUE"
            sql += " ORDER BY created_at DESC, id DESC;"
            rows = conn.execute(sql, (profile_uuid,)).fetchall()
            return [self._decrypt_feedback_row(resolved, conn, r) for r in rows]

    def reverse_feedback(
        self,
        *,
        owner_id: str,
        feedback_id: str,
        reversed_at: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DecisionFeedbackRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            fb_uuid = parse_uuid(feedback_id, resource="Decision feedback")
        except ResourceNotFoundError:
            return None
        rev_dt = iso_to_dt(reversed_at)
        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                UPDATE decision_feedback
                SET is_active = FALSE, reversed_at = %s, updated_at = %s
                WHERE id = %s;
                """,
                (rev_dt, rev_dt, fb_uuid),
            )
            row = conn.execute(
                "SELECT * FROM decision_feedback WHERE id = %s;",
                (fb_uuid,),
            ).fetchone()
            return self._decrypt_feedback_row(resolved, conn, row) if row is not None else None
