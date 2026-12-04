"""SQLCipher-backed repository for opportunity strategy, evaluations, and feedback."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.domain.relevance import (
    HardConstraintFlags,
    JobEvaluationResult,
    OpportunityFeedbackRecord,
    OpportunityStrategyRecord,
    StoredJobEvaluationRecord,
    StrategyCoreSettings,
    StrategyVersionRecord,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class SQLCipherRelevanceRepository:
    """Stores strategy, job evaluations, and feedback inside encrypted SQLCipher tables."""

    def __init__(self, boundary: SQLiteStorageBoundary) -> None:
        self._boundary = boundary

    def get_strategy(
        self, *, profile_id: str, owner_id: str
    ) -> OpportunityStrategyRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, profile_id, owner_id, version, search_breadth,
                   experience_flexibility, compensation_flexibility,
                   compensation_min_override, compensation_target_override,
                   compensation_currency_override, location_strategy,
                   allowed_locations_json, career_direction, hard_constraints_json,
                   temporary_mode, temporary_mode_expires_at, temporary_mode_reason,
                   previous_settings_snapshot_json, created_at, updated_at
            FROM opportunity_strategies
            WHERE profile_id = ? AND owner_id = ?;
            """,
            (profile_id, owner_id),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_strategy(row)

    def save_strategy(
        self,
        *,
        strategy: OpportunityStrategyRecord,
        version_record: StrategyVersionRecord,
    ) -> OpportunityStrategyRecord:
        allowed_locations_json = json.dumps(strategy.allowed_locations, ensure_ascii=True)
        hard_constraints_json = strategy.hard_constraints.model_dump_json()
        prev_json = (
            strategy.previous_settings_snapshot.model_dump_json()
            if strategy.previous_settings_snapshot is not None
            else None
        )
        snapshot_json = json.dumps(version_record.strategy_snapshot, ensure_ascii=True)

        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO opportunity_strategies (
                    id, profile_id, owner_id, version, search_breadth,
                    experience_flexibility, compensation_flexibility,
                    compensation_min_override, compensation_target_override,
                    compensation_currency_override, location_strategy,
                    allowed_locations_json, career_direction, hard_constraints_json,
                    temporary_mode, temporary_mode_expires_at, temporary_mode_reason,
                    previous_settings_snapshot_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, profile_id) DO UPDATE SET
                    version = excluded.version,
                    search_breadth = excluded.search_breadth,
                    experience_flexibility = excluded.experience_flexibility,
                    compensation_flexibility = excluded.compensation_flexibility,
                    compensation_min_override = excluded.compensation_min_override,
                    compensation_target_override = excluded.compensation_target_override,
                    compensation_currency_override = excluded.compensation_currency_override,
                    location_strategy = excluded.location_strategy,
                    allowed_locations_json = excluded.allowed_locations_json,
                    career_direction = excluded.career_direction,
                    hard_constraints_json = excluded.hard_constraints_json,
                    temporary_mode = excluded.temporary_mode,
                    temporary_mode_expires_at = excluded.temporary_mode_expires_at,
                    temporary_mode_reason = excluded.temporary_mode_reason,
                    previous_settings_snapshot_json = excluded.previous_settings_snapshot_json,
                    updated_at = excluded.updated_at;
                """,
                (
                    strategy.strategy_id,
                    strategy.profile_id,
                    strategy.owner_id,
                    strategy.version,
                    strategy.search_breadth,
                    strategy.experience_flexibility,
                    strategy.compensation_flexibility,
                    strategy.compensation_min_override,
                    strategy.compensation_target_override,
                    strategy.compensation_currency_override,
                    strategy.location_strategy,
                    allowed_locations_json,
                    strategy.career_direction,
                    hard_constraints_json,
                    strategy.temporary_mode,
                    strategy.temporary_mode_expires_at,
                    strategy.temporary_mode_reason,
                    prev_json,
                    strategy.created_at,
                    strategy.updated_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO opportunity_strategy_versions (
                    id, strategy_id, profile_id, owner_id, version,
                    strategy_snapshot_json, change_summary, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    version_record.version_id,
                    version_record.strategy_id,
                    version_record.profile_id,
                    version_record.owner_id,
                    version_record.version,
                    snapshot_json,
                    version_record.change_summary,
                    version_record.created_at,
                ),
            )
        return strategy

    def list_strategy_versions(
        self, *, profile_id: str, owner_id: str
    ) -> list[StrategyVersionRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, strategy_id, profile_id, owner_id, version,
                   strategy_snapshot_json, change_summary, created_at
            FROM opportunity_strategy_versions
            WHERE profile_id = ? AND owner_id = ?
            ORDER BY version DESC;
            """,
            (profile_id, owner_id),
        ).fetchall()
        return [
            StrategyVersionRecord(
                version_id=str(row[0]),
                strategy_id=str(row[1]),
                profile_id=str(row[2]),
                owner_id=str(row[3]),
                version=int(row[4]),
                strategy_snapshot=json.loads(str(row[5])),
                change_summary=str(row[6]),
                created_at=str(row[7]),
            )
            for row in rows
        ]

    def upsert_evaluation(
        self, *, evaluation: StoredJobEvaluationRecord
    ) -> StoredJobEvaluationRecord:
        result_json = evaluation.result.model_dump_json()
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO job_evaluations (
                    id, owner_id, profile_id, job_id, strategy_id,
                    profile_version, strategy_version, job_content_fingerprint,
                    candidate_context_fingerprint, category, composite_score,
                    base_score, feedback_adjustment, result_json,
                    evaluated_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_id, profile_id, job_id) DO UPDATE SET
                    strategy_id = excluded.strategy_id,
                    profile_version = excluded.profile_version,
                    strategy_version = excluded.strategy_version,
                    job_content_fingerprint = excluded.job_content_fingerprint,
                    candidate_context_fingerprint = excluded.candidate_context_fingerprint,
                    category = excluded.category,
                    composite_score = excluded.composite_score,
                    base_score = excluded.base_score,
                    feedback_adjustment = excluded.feedback_adjustment,
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at;
                """,
                (
                    evaluation.evaluation_id,
                    evaluation.owner_id,
                    evaluation.profile_id,
                    evaluation.job_id,
                    evaluation.strategy_id,
                    evaluation.profile_version,
                    evaluation.strategy_version,
                    evaluation.job_content_fingerprint,
                    evaluation.candidate_context_fingerprint,
                    evaluation.category,
                    evaluation.composite_score,
                    evaluation.base_score,
                    evaluation.feedback_adjustment,
                    result_json,
                    evaluation.evaluated_at,
                    evaluation.updated_at,
                ),
            )
        return evaluation

    def get_evaluation(
        self, *, owner_id: str, profile_id: str, job_id: str
    ) -> StoredJobEvaluationRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, strategy_id,
                   profile_version, strategy_version, job_content_fingerprint,
                   candidate_context_fingerprint, category, composite_score,
                   base_score, feedback_adjustment, result_json,
                   evaluated_at, updated_at
            FROM job_evaluations
            WHERE owner_id = ? AND profile_id = ? AND job_id = ?;
            """,
            (owner_id, profile_id, job_id),
        ).fetchone()
        return self._row_to_evaluation(row) if row else None

    def list_evaluations(
        self, *, owner_id: str, profile_id: str
    ) -> list[StoredJobEvaluationRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, strategy_id,
                   profile_version, strategy_version, job_content_fingerprint,
                   candidate_context_fingerprint, category, composite_score,
                   base_score, feedback_adjustment, result_json,
                   evaluated_at, updated_at
            FROM job_evaluations
            WHERE owner_id = ? AND profile_id = ?
            ORDER BY composite_score DESC, updated_at DESC, rowid DESC;
            """,
            (owner_id, profile_id),
        ).fetchall()
        return [self._row_to_evaluation(row) for row in rows]

    def create_feedback(
        self, *, feedback: OpportunityFeedbackRecord
    ) -> OpportunityFeedbackRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO opportunity_feedback (
                    id, owner_id, profile_id, job_id, feedback_type, note,
                    job_title_snapshot, employer_name_snapshot, is_active,
                    reversed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    feedback.feedback_id,
                    feedback.owner_id,
                    feedback.profile_id,
                    feedback.job_id,
                    feedback.feedback_type,
                    feedback.note,
                    feedback.job_title_snapshot,
                    feedback.employer_name_snapshot,
                    1 if feedback.is_active else 0,
                    feedback.reversed_at,
                    feedback.created_at,
                    feedback.updated_at,
                ),
            )
        return feedback

    def get_feedback(
        self, *, owner_id: str, feedback_id: str
    ) -> OpportunityFeedbackRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, feedback_type, note,
                   job_title_snapshot, employer_name_snapshot, is_active,
                   reversed_at, created_at, updated_at
            FROM opportunity_feedback
            WHERE owner_id = ? AND id = ?;
            """,
            (owner_id, feedback_id),
        ).fetchone()
        return self._row_to_feedback(row) if row else None

    def list_feedback(
        self, *, owner_id: str, profile_id: str, active_only: bool = False
    ) -> list[OpportunityFeedbackRecord]:
        conn = self._boundary.get_connection()
        query = """
            SELECT id, owner_id, profile_id, job_id, feedback_type, note,
                   job_title_snapshot, employer_name_snapshot, is_active,
                   reversed_at, created_at, updated_at
            FROM opportunity_feedback
            WHERE owner_id = ? AND profile_id = ?
        """
        params: list[Any] = [owner_id, profile_id]
        if active_only:
            query += " AND is_active = 1"
        query += " ORDER BY created_at DESC, rowid DESC;"
        rows = conn.execute(query, params).fetchall()
        return [self._row_to_feedback(row) for row in rows]

    def reverse_feedback(
        self, *, owner_id: str, feedback_id: str, reversed_at: str
    ) -> OpportunityFeedbackRecord | None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE opportunity_feedback
                SET is_active = 0, reversed_at = ?, updated_at = ?
                WHERE owner_id = ? AND id = ?;
                """,
                (reversed_at, reversed_at, owner_id, feedback_id),
            )
        return self.get_feedback(owner_id=owner_id, feedback_id=feedback_id)

    @staticmethod
    def _row_to_strategy(row: Any) -> OpportunityStrategyRecord:
        prev_json = row[17]
        return OpportunityStrategyRecord(
            strategy_id=str(row[0]),
            profile_id=str(row[1]),
            owner_id=str(row[2]),
            version=int(row[3]),
            search_breadth=str(row[4]),  # type: ignore[arg-type]
            experience_flexibility=str(row[5]),  # type: ignore[arg-type]
            compensation_flexibility=str(row[6]),  # type: ignore[arg-type]
            compensation_min_override=float(row[7]) if row[7] is not None else None,
            compensation_target_override=float(row[8]) if row[8] is not None else None,
            compensation_currency_override=str(row[9]) if row[9] is not None else None,
            location_strategy=str(row[10]),  # type: ignore[arg-type]
            allowed_locations=json.loads(str(row[11])),
            career_direction=str(row[12]),  # type: ignore[arg-type]
            hard_constraints=HardConstraintFlags.model_validate_json(str(row[13])),
            temporary_mode=str(row[14]),  # type: ignore[arg-type]
            temporary_mode_expires_at=str(row[15]) if row[15] is not None else None,
            temporary_mode_reason=str(row[16]) if row[16] is not None else None,
            previous_settings_snapshot=(
                StrategyCoreSettings.model_validate_json(str(prev_json))
                if prev_json is not None
                else None
            ),
            created_at=str(row[18]),
            updated_at=str(row[19]),
        )

    @staticmethod
    def _row_to_evaluation(row: Any) -> StoredJobEvaluationRecord:
        return StoredJobEvaluationRecord(
            evaluation_id=str(row[0]),
            owner_id=str(row[1]),
            profile_id=str(row[2]),
            job_id=str(row[3]),
            strategy_id=str(row[4]),
            profile_version=int(row[5]),
            strategy_version=int(row[6]),
            job_content_fingerprint=str(row[7]),
            candidate_context_fingerprint=str(row[8]),
            category=str(row[9]),  # type: ignore[arg-type]
            composite_score=float(row[10]),
            base_score=float(row[11]),
            feedback_adjustment=float(row[12]),
            result=JobEvaluationResult.model_validate_json(str(row[13])),
            evaluated_at=str(row[14]),
            updated_at=str(row[15]),
        )

    @staticmethod
    def _row_to_feedback(row: Any) -> OpportunityFeedbackRecord:
        return OpportunityFeedbackRecord(
            feedback_id=str(row[0]),
            owner_id=str(row[1]),
            profile_id=str(row[2]),
            job_id=str(row[3]),
            feedback_type=str(row[4]),  # type: ignore[arg-type]
            note=str(row[5]) if row[5] is not None else None,
            job_title_snapshot=str(row[6]),
            employer_name_snapshot=str(row[7]),
            is_active=bool(row[8]),
            reversed_at=str(row[9]) if row[9] is not None else None,
            created_at=str(row[10]),
            updated_at=str(row[11]),
        )
