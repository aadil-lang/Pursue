"""SQLCipher repository for opportunity decisions, history, and recommendation feedback."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.domain.decisions import (
    DecisionFeedbackRecord,
    OpportunityDecisionHistoryRecord,
    OpportunityDecisionResult,
    StoredOpportunityDecisionRecord,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class SQLCipherDecisionRepository:
    """Stores opportunity decisions, immutable decision history, and feedback in SQLCipher."""

    def __init__(self, boundary: SQLiteStorageBoundary) -> None:
        self._boundary = boundary

    def save_decision_and_history(
        self,
        *,
        decision: StoredOpportunityDecisionRecord,
        history: OpportunityDecisionHistoryRecord,
    ) -> StoredOpportunityDecisionRecord:
        result_json = decision.result.model_dump_json()
        hist_result_json = history.result.model_dump_json()
        versions_json = json.dumps(history.input_versions, ensure_ascii=True)

        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO opportunity_decisions (
                    id, owner_id, profile_id, job_id, employer_id,
                    profile_version, strategy_version, job_content_fingerprint,
                    relevance_evaluation_id, relevance_updated_at,
                    vacancy_verification_id, employer_snapshot_id,
                    pursuit_classification, recommended_action, priority_score,
                    result_json, evaluated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, profile_id, job_id) DO UPDATE SET
                    employer_id = excluded.employer_id,
                    profile_version = excluded.profile_version,
                    strategy_version = excluded.strategy_version,
                    job_content_fingerprint = excluded.job_content_fingerprint,
                    relevance_evaluation_id = excluded.relevance_evaluation_id,
                    relevance_updated_at = excluded.relevance_updated_at,
                    vacancy_verification_id = excluded.vacancy_verification_id,
                    employer_snapshot_id = excluded.employer_snapshot_id,
                    pursuit_classification = excluded.pursuit_classification,
                    recommended_action = excluded.recommended_action,
                    priority_score = excluded.priority_score,
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at;
                """,
                (
                    decision.decision_id,
                    decision.owner_id,
                    decision.profile_id,
                    decision.job_id,
                    decision.employer_id,
                    decision.profile_version,
                    decision.strategy_version,
                    decision.job_content_fingerprint,
                    decision.relevance_evaluation_id,
                    decision.relevance_updated_at,
                    decision.vacancy_verification_id,
                    decision.employer_snapshot_id,
                    decision.pursuit_classification,
                    decision.recommended_action,
                    decision.priority_score,
                    result_json,
                    decision.evaluated_at,
                    decision.updated_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO opportunity_decision_history (
                    id, decision_id, owner_id, profile_id, job_id,
                    pursuit_classification, recommended_action, priority_score,
                    change_reason, input_versions_json, result_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    history.history_id,
                    history.decision_id,
                    history.owner_id,
                    history.profile_id,
                    history.job_id,
                    history.pursuit_classification,
                    history.recommended_action,
                    history.priority_score,
                    history.change_reason,
                    versions_json,
                    hist_result_json,
                    history.created_at,
                ),
            )
        return decision

    def get_decision(
        self, *, owner_id: str, profile_id: str, job_id: str
    ) -> StoredOpportunityDecisionRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, employer_id,
                   profile_version, strategy_version, job_content_fingerprint,
                   relevance_evaluation_id, relevance_updated_at,
                   vacancy_verification_id, employer_snapshot_id,
                   pursuit_classification, recommended_action, priority_score,
                   result_json, evaluated_at, updated_at
            FROM opportunity_decisions
            WHERE owner_id = ? AND profile_id = ? AND job_id = ?;
            """,
            (owner_id, profile_id, job_id),
        ).fetchone()
        return self._row_to_decision(row) if row else None

    def list_decisions(
        self, *, owner_id: str, profile_id: str
    ) -> list[StoredOpportunityDecisionRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, employer_id,
                   profile_version, strategy_version, job_content_fingerprint,
                   relevance_evaluation_id, relevance_updated_at,
                   vacancy_verification_id, employer_snapshot_id,
                   pursuit_classification, recommended_action, priority_score,
                   result_json, evaluated_at, updated_at
            FROM opportunity_decisions
            WHERE owner_id = ? AND profile_id = ?
            ORDER BY priority_score DESC, updated_at DESC, rowid DESC;
            """,
            (owner_id, profile_id),
        ).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def list_history(
        self, *, owner_id: str, profile_id: str, job_id: str
    ) -> list[OpportunityDecisionHistoryRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, decision_id, owner_id, profile_id, job_id,
                   pursuit_classification, recommended_action, priority_score,
                   change_reason, input_versions_json, result_json, created_at
            FROM opportunity_decision_history
            WHERE owner_id = ? AND profile_id = ? AND job_id = ?
            ORDER BY created_at DESC, rowid DESC;
            """,
            (owner_id, profile_id, job_id),
        ).fetchall()
        return [
            OpportunityDecisionHistoryRecord(
                history_id=str(r[0]),
                decision_id=str(r[1]),
                owner_id=str(r[2]),
                profile_id=str(r[3]),
                job_id=str(r[4]),
                pursuit_classification=str(r[5]),  # type: ignore[arg-type]
                recommended_action=str(r[6]),  # type: ignore[arg-type]
                priority_score=float(r[7]),
                change_reason=str(r[8]),
                input_versions=json.loads(str(r[9])),
                result=OpportunityDecisionResult.model_validate_json(str(r[10])),
                created_at=str(r[11]),
            )
            for r in rows
        ]

    def create_feedback(
        self, feedback: DecisionFeedbackRecord
    ) -> DecisionFeedbackRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO decision_feedback (
                    id, owner_id, profile_id, job_id, decision_id,
                    feedback_type, corrected_classification, corrected_action,
                    note, is_active, reversed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    feedback.feedback_id,
                    feedback.owner_id,
                    feedback.profile_id,
                    feedback.job_id,
                    feedback.decision_id,
                    feedback.feedback_type,
                    feedback.corrected_classification,
                    feedback.corrected_action,
                    feedback.note,
                    1 if feedback.is_active else 0,
                    feedback.reversed_at,
                    feedback.created_at,
                    feedback.updated_at,
                ),
            )
        return feedback

    def get_feedback(
        self, *, owner_id: str, feedback_id: str
    ) -> DecisionFeedbackRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, decision_id,
                   feedback_type, corrected_classification, corrected_action,
                   note, is_active, reversed_at, created_at, updated_at
            FROM decision_feedback
            WHERE owner_id = ? AND id = ?;
            """,
            (owner_id, feedback_id),
        ).fetchone()
        return self._row_to_feedback(row) if row else None

    def list_feedback(
        self, *, owner_id: str, profile_id: str, active_only: bool = False
    ) -> list[DecisionFeedbackRecord]:
        conn = self._boundary.get_connection()
        sql = """
            SELECT id, owner_id, profile_id, job_id, decision_id,
                   feedback_type, corrected_classification, corrected_action,
                   note, is_active, reversed_at, created_at, updated_at
            FROM decision_feedback
            WHERE owner_id = ? AND profile_id = ?
        """
        if active_only:
            sql += " AND is_active = 1"
        sql += " ORDER BY created_at DESC, rowid DESC;"
        rows = conn.execute(sql, (owner_id, profile_id)).fetchall()
        return [self._row_to_feedback(r) for r in rows]

    def reverse_feedback(
        self, *, owner_id: str, feedback_id: str, reversed_at: str
    ) -> DecisionFeedbackRecord | None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE decision_feedback
                SET is_active = 0, reversed_at = ?, updated_at = ?
                WHERE owner_id = ? AND id = ?;
                """,
                (reversed_at, reversed_at, owner_id, feedback_id),
            )
        return self.get_feedback(owner_id=owner_id, feedback_id=feedback_id)

    @staticmethod
    def _row_to_decision(r: Any) -> StoredOpportunityDecisionRecord:
        return StoredOpportunityDecisionRecord(
            decision_id=str(r[0]),
            owner_id=str(r[1]),
            profile_id=str(r[2]),
            job_id=str(r[3]),
            employer_id=str(r[4]) if r[4] is not None else None,
            profile_version=int(r[5]),
            strategy_version=int(r[6]),
            job_content_fingerprint=str(r[7]),
            relevance_evaluation_id=str(r[8]),
            relevance_updated_at=str(r[9]),
            vacancy_verification_id=str(r[10]),
            employer_snapshot_id=str(r[11]) if r[11] is not None else None,
            pursuit_classification=str(r[12]),  # type: ignore[arg-type]
            recommended_action=str(r[13]),  # type: ignore[arg-type]
            priority_score=float(r[14]),
            result=OpportunityDecisionResult.model_validate_json(str(r[15])),
            evaluated_at=str(r[16]),
            updated_at=str(r[17]),
        )

    @staticmethod
    def _row_to_feedback(r: Any) -> DecisionFeedbackRecord:
        return DecisionFeedbackRecord(
            feedback_id=str(r[0]),
            owner_id=str(r[1]),
            profile_id=str(r[2]),
            job_id=str(r[3]),
            decision_id=str(r[4]) if r[4] is not None else None,
            feedback_type=str(r[5]),  # type: ignore[arg-type]
            corrected_classification=(str(r[6]) if r[6] is not None else None),  # type: ignore[arg-type]
            corrected_action=(str(r[7]) if r[7] is not None else None),  # type: ignore[arg-type]
            note=str(r[8]) if r[8] is not None else None,
            is_active=bool(r[9]),
            reversed_at=str(r[10]) if r[10] is not None else None,
            created_at=str(r[11]),
            updated_at=str(r[12]),
        )
