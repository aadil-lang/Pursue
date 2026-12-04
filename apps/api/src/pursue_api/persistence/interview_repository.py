"""SQLCipher repository for interview plans, insights, question banks, and mock sessions."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.domain.interviews import (
    InterviewInsightRecord,
    InterviewMockSessionRecord,
    InterviewMockTurnRecord,
    InterviewPrepStatus,
    InterviewPrepWorkspaceRecord,
    InterviewPreparationPlan,
    InterviewQuestionRecord,
    InterviewTopicItem,
    MockAnswerEvaluation,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class SQLCipherInterviewRepository:
    """Persists interview preparation state inside encrypted SQLCipher storage."""

    def __init__(self, boundary: SQLiteStorageBoundary) -> None:
        self._boundary = boundary

    def create_workspace(
        self, workspace: InterviewPrepWorkspaceRecord
    ) -> InterviewPrepWorkspaceRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO interview_preparations (
                    id, owner_id, profile_id, job_id, employer_id, decision_id,
                    app_prep_id, status, plan_json, topics_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    workspace.prep_id,
                    workspace.owner_id,
                    workspace.profile_id,
                    workspace.job_id,
                    workspace.employer_id,
                    workspace.decision_id,
                    workspace.app_prep_id,
                    workspace.status,
                    workspace.plan.model_dump_json(),
                    json.dumps([t.model_dump() for t in workspace.topics]),
                    workspace.created_at,
                    workspace.updated_at,
                ),
            )
        return workspace

    def update_workspace(
        self,
        *,
        prep_id: str,
        owner_id: str,
        status: InterviewPrepStatus,
        plan: InterviewPreparationPlan,
        topics: list[InterviewTopicItem],
        updated_at: str,
    ) -> None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE interview_preparations
                SET status = ?, plan_json = ?, topics_json = ?, updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (
                    status,
                    plan.model_dump_json(),
                    json.dumps([t.model_dump() for t in topics]),
                    updated_at,
                    prep_id,
                    owner_id,
                ),
            )

    def _row_to_workspace(self, row: Any) -> InterviewPrepWorkspaceRecord:
        plan = InterviewPreparationPlan.model_validate_json(row["plan_json"])
        topics = [
            InterviewTopicItem.model_validate(item)
            for item in json.loads(row["topics_json"])
        ]
        return InterviewPrepWorkspaceRecord(
            prep_id=row["id"],
            owner_id=row["owner_id"],
            profile_id=row["profile_id"],
            job_id=row["job_id"],
            employer_id=row["employer_id"],
            decision_id=row["decision_id"],
            app_prep_id=row["app_prep_id"],
            status=row["status"],
            plan=plan,
            topics=topics,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def get_workspace(
        self, *, prep_id: str, owner_id: str
    ) -> InterviewPrepWorkspaceRecord | None:
        row = self._boundary.get_connection().execute(
            "SELECT * FROM interview_preparations WHERE id = ? AND owner_id = ?;",
            (prep_id, owner_id),
        ).fetchone()
        return self._row_to_workspace(row) if row is not None else None

    def get_workspace_for_profile_job(
        self, *, profile_id: str, job_id: str, owner_id: str
    ) -> InterviewPrepWorkspaceRecord | None:
        row = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_preparations
            WHERE owner_id = ? AND profile_id = ? AND job_id = ? AND status != 'archived'
            ORDER BY updated_at DESC, rowid DESC LIMIT 1;
            """,
            (owner_id, profile_id, job_id),
        ).fetchone()
        return self._row_to_workspace(row) if row is not None else None

    def list_workspaces(
        self, *, profile_id: str, owner_id: str
    ) -> list[InterviewPrepWorkspaceRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_preparations
            WHERE owner_id = ? AND profile_id = ?
            ORDER BY updated_at DESC, rowid DESC;
            """,
            (owner_id, profile_id),
        ).fetchall()
        return [self._row_to_workspace(r) for r in rows]

    def add_insight(self, insight: InterviewInsightRecord) -> InterviewInsightRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO interview_insights (
                    id, prep_id, owner_id, employer_id, title, summary,
                    source_url, published_or_retrieved_at, source_type, origin_kind,
                    confidence, is_anecdotal, anecdote_notice, excerpt, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    insight.insight_id,
                    insight.prep_id,
                    insight.owner_id,
                    insight.employer_id,
                    insight.title,
                    insight.summary,
                    insight.source_url,
                    insight.published_or_retrieved_at,
                    insight.source_type,
                    insight.origin_kind,
                    insight.confidence,
                    1 if insight.is_anecdotal else 0,
                    insight.anecdote_notice,
                    insight.excerpt,
                    insight.created_at,
                ),
            )
        return insight

    def list_insights(
        self, *, prep_id: str, owner_id: str
    ) -> list[InterviewInsightRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_insights
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY created_at DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [
            InterviewInsightRecord(
                insight_id=r["id"],
                prep_id=r["prep_id"],
                owner_id=r["owner_id"],
                employer_id=r["employer_id"],
                title=r["title"],
                summary=r["summary"],
                source_url=r["source_url"],
                published_or_retrieved_at=r["published_or_retrieved_at"],
                source_type=r["source_type"],
                origin_kind=r["origin_kind"],
                confidence=float(r["confidence"]),
                is_anecdotal=bool(r["is_anecdotal"]),
                anecdote_notice=r["anecdote_notice"] or "",
                excerpt=r["excerpt"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_questions(
        self, questions: list[InterviewQuestionRecord]
    ) -> list[InterviewQuestionRecord]:
        if not questions:
            return []
        with self._boundary.transaction() as conn:
            for q in questions:
                conn.execute(
                    """
                    INSERT INTO interview_questions (
                        id, prep_id, owner_id, question_category, origin_kind,
                        question_text, topic_id, rationale, evidence_ids_json,
                        source_attribute_paths_json, missing_information_json,
                        follow_up_angles_json, preparation_notes, clarification_note,
                        is_attempted, confirmation_disclaimer, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        q.question_id,
                        q.prep_id,
                        q.owner_id,
                        q.question_category,
                        q.origin_kind,
                        q.question_text,
                        q.topic_id,
                        q.rationale,
                        json.dumps(q.evidence_ids),
                        json.dumps(q.source_attribute_paths),
                        json.dumps(q.missing_information),
                        json.dumps(q.follow_up_angles),
                        q.preparation_notes,
                        q.clarification_note,
                        1 if q.is_attempted else 0,
                        q.confirmation_disclaimer,
                        q.created_at,
                        q.updated_at,
                    ),
                )
        return questions

    def _row_to_question(self, r: Any) -> InterviewQuestionRecord:
        return InterviewQuestionRecord(
            question_id=r["id"],
            prep_id=r["prep_id"],
            owner_id=r["owner_id"],
            question_category=r["question_category"],
            origin_kind=r["origin_kind"],
            question_text=r["question_text"],
            topic_id=r["topic_id"],
            rationale=r["rationale"],
            evidence_ids=list(json.loads(r["evidence_ids_json"])),
            source_attribute_paths=list(json.loads(r["source_attribute_paths_json"])),
            missing_information=list(json.loads(r["missing_information_json"])),
            follow_up_angles=list(json.loads(r["follow_up_angles_json"])),
            preparation_notes=r["preparation_notes"],
            clarification_note=r["clarification_note"],
            is_attempted=bool(r["is_attempted"]),
            confirmation_disclaimer=r["confirmation_disclaimer"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    def get_question(
        self, *, question_id: str, prep_id: str, owner_id: str
    ) -> InterviewQuestionRecord | None:
        row = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_questions
            WHERE id = ? AND prep_id = ? AND owner_id = ?;
            """,
            (question_id, prep_id, owner_id),
        ).fetchone()
        return self._row_to_question(row) if row is not None else None

    def list_questions(
        self, *, prep_id: str, owner_id: str
    ) -> list[InterviewQuestionRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_questions
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY created_at ASC, rowid ASC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def update_question(
        self,
        *,
        question_id: str,
        prep_id: str,
        owner_id: str,
        preparation_notes: str | None,
        clarification_note: str | None,
        is_attempted: bool,
        updated_at: str,
    ) -> None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE interview_questions
                SET preparation_notes = ?, clarification_note = ?, is_attempted = ?, updated_at = ?
                WHERE id = ? AND prep_id = ? AND owner_id = ?;
                """,
                (
                    preparation_notes,
                    clarification_note,
                    1 if is_attempted else 0,
                    updated_at,
                    question_id,
                    prep_id,
                    owner_id,
                ),
            )

    def create_mock_session(
        self, session: InterviewMockSessionRecord
    ) -> InterviewMockSessionRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO interview_mock_sessions (
                    id, prep_id, owner_id, focus_area, topic_id, status,
                    current_question_index, started_at, paused_at, completed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    session.session_id,
                    session.prep_id,
                    session.owner_id,
                    session.focus_area,
                    session.topic_id,
                    session.status,
                    session.current_question_index,
                    session.started_at,
                    session.paused_at,
                    session.completed_at,
                    session.updated_at,
                ),
            )
        return session

    def update_mock_session(self, session: InterviewMockSessionRecord) -> None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE interview_mock_sessions
                SET status = ?, current_question_index = ?, paused_at = ?, completed_at = ?, updated_at = ?
                WHERE id = ? AND prep_id = ? AND owner_id = ?;
                """,
                (
                    session.status,
                    session.current_question_index,
                    session.paused_at,
                    session.completed_at,
                    session.updated_at,
                    session.session_id,
                    session.prep_id,
                    session.owner_id,
                ),
            )

    def _row_to_session(self, r: Any) -> InterviewMockSessionRecord:
        return InterviewMockSessionRecord(
            session_id=r["id"],
            prep_id=r["prep_id"],
            owner_id=r["owner_id"],
            focus_area=r["focus_area"],
            topic_id=r["topic_id"],
            status=r["status"],
            current_question_index=int(r["current_question_index"]),
            started_at=r["started_at"],
            paused_at=r["paused_at"],
            completed_at=r["completed_at"],
            updated_at=r["updated_at"],
        )

    def get_mock_session(
        self, *, session_id: str, prep_id: str, owner_id: str
    ) -> InterviewMockSessionRecord | None:
        row = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_mock_sessions
            WHERE id = ? AND prep_id = ? AND owner_id = ?;
            """,
            (session_id, prep_id, owner_id),
        ).fetchone()
        return self._row_to_session(row) if row is not None else None

    def list_mock_sessions(
        self, *, prep_id: str, owner_id: str
    ) -> list[InterviewMockSessionRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_mock_sessions
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY updated_at DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def add_mock_turn(self, turn: InterviewMockTurnRecord) -> InterviewMockTurnRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO interview_mock_turns (
                    id, session_id, prep_id, owner_id, turn_number, question_id,
                    question_category, origin_kind, question_text, is_follow_up,
                    parent_turn_id, adaptation_reason, answer_text, evaluation_json,
                    answered_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    turn.turn_id,
                    turn.session_id,
                    turn.prep_id,
                    turn.owner_id,
                    turn.turn_number,
                    turn.question_id,
                    turn.question_category,
                    turn.origin_kind,
                    turn.question_text,
                    1 if turn.is_follow_up else 0,
                    turn.parent_turn_id,
                    turn.adaptation_reason,
                    turn.answer_text,
                    turn.evaluation.model_dump_json() if turn.evaluation else None,
                    turn.answered_at,
                    turn.created_at,
                ),
            )
        return turn

    def update_mock_turn_answer(
        self,
        *,
        turn_id: str,
        session_id: str,
        owner_id: str,
        answer_text: str,
        evaluation: MockAnswerEvaluation,
        answered_at: str,
    ) -> None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE interview_mock_turns
                SET answer_text = ?, evaluation_json = ?, answered_at = ?
                WHERE id = ? AND session_id = ? AND owner_id = ?;
                """,
                (
                    answer_text,
                    evaluation.model_dump_json(),
                    answered_at,
                    turn_id,
                    session_id,
                    owner_id,
                ),
            )

    def _row_to_turn(self, r: Any) -> InterviewMockTurnRecord:
        eval_obj = (
            MockAnswerEvaluation.model_validate_json(r["evaluation_json"])
            if r["evaluation_json"]
            else None
        )
        return InterviewMockTurnRecord(
            turn_id=r["id"],
            session_id=r["session_id"],
            prep_id=r["prep_id"],
            owner_id=r["owner_id"],
            turn_number=int(r["turn_number"]),
            question_id=r["question_id"],
            question_category=r["question_category"],
            origin_kind=r["origin_kind"],
            question_text=r["question_text"],
            is_follow_up=bool(r["is_follow_up"]),
            parent_turn_id=r["parent_turn_id"],
            adaptation_reason=r["adaptation_reason"],
            answer_text=r["answer_text"],
            evaluation=eval_obj,
            answered_at=r["answered_at"],
            created_at=r["created_at"],
        )

    def list_mock_turns_for_prep(
        self, *, prep_id: str, owner_id: str
    ) -> list[InterviewMockTurnRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_mock_turns
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY created_at ASC, rowid ASC, turn_number ASC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_turn(r) for r in rows]

    def list_mock_turns_for_session(
        self, *, session_id: str, owner_id: str
    ) -> list[InterviewMockTurnRecord]:
        rows = self._boundary.get_connection().execute(
            """
            SELECT * FROM interview_mock_turns
            WHERE session_id = ? AND owner_id = ?
            ORDER BY turn_number ASC;
            """,
            (session_id, owner_id),
        ).fetchall()
        return [self._row_to_turn(r) for r in rows]
