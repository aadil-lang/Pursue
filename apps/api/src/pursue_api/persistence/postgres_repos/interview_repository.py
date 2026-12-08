"""Hosted PostgreSQL repository for encrypted interview plans, insights, questions, and mock turns."""

from __future__ import annotations

import logging
from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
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
from pursue_api.persistence.postgres_repos.base import (
    PostgresTenantRepositoryBase,
    dt_to_iso,
    iso_to_dt,
    optional_dt_to_iso,
    optional_iso_to_dt,
    parse_optional_uuid,
    parse_uuid,
)

logger = logging.getLogger("pursue_api.persistence.postgres.interview_repository")


class PostgresInterviewRepository(PostgresTenantRepositoryBase):
    """Stores interview prep workspaces, question banks, and mock sessions encrypted per tenant."""

    def _decrypt_workspace_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> InterviewPrepWorkspaceRecord:
        prep_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="interview_preparations",
            record_id=prep_id,
            purpose="interview_prep_workspace",
            row=row,
        )
        return InterviewPrepWorkspaceRecord(
            prep_id=prep_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            employer_id=str(row["employer_id"]) if row["employer_id"] is not None else None,
            decision_id=str(row["decision_id"]) if row["decision_id"] is not None else None,
            app_prep_id=str(row["app_prep_id"]) if row["app_prep_id"] is not None else None,
            status=row["status"],
            plan=InterviewPreparationPlan.model_validate(payload["plan"]),
            topics=[InterviewTopicItem.model_validate(t) for t in (payload.get("topics") or [])],
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _decrypt_insight_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> InterviewInsightRecord:
        insight_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="interview_insights",
            record_id=insight_id,
            purpose="interview_insight_payload",
            row=row,
        )
        return InterviewInsightRecord(
            insight_id=insight_id,
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            employer_id=str(row["employer_id"]) if row["employer_id"] is not None else None,
            title=str(payload["title"]),
            summary=str(payload["summary"]),
            source_url=payload.get("source_url"),
            published_or_retrieved_at=dt_to_iso(row["published_or_retrieved_at"]),
            source_type=row["source_type"],
            origin_kind=row["origin_kind"],
            confidence=float(row["confidence"]),
            is_anecdotal=bool(row["is_anecdotal"]),
            anecdote_notice=str(payload.get("anecdote_notice") or ""),
            excerpt=payload.get("excerpt"),
            created_at=dt_to_iso(row["created_at"]),
        )

    def _decrypt_question_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> InterviewQuestionRecord:
        q_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="interview_questions",
            record_id=q_id,
            purpose="interview_question_payload",
            row=row,
        )
        return InterviewQuestionRecord(
            question_id=q_id,
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            question_category=row["question_category"],
            origin_kind=row["origin_kind"],
            question_text=str(payload["question_text"]),
            topic_id=row["topic_id"],
            rationale=str(payload["rationale"]),
            evidence_ids=list(payload.get("evidence_ids") or []),
            source_attribute_paths=list(payload.get("source_attribute_paths") or []),
            missing_information=list(payload.get("missing_information") or []),
            follow_up_angles=list(payload.get("follow_up_angles") or []),
            preparation_notes=payload.get("preparation_notes"),
            clarification_note=payload.get("clarification_note"),
            is_attempted=bool(row["is_attempted"]),
            confirmation_disclaimer=str(payload["confirmation_disclaimer"]),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    @staticmethod
    def _row_to_session(r: dict[str, Any]) -> InterviewMockSessionRecord:
        return InterviewMockSessionRecord(
            session_id=str(r["id"]),
            prep_id=str(r["prep_id"]),
            owner_id=str(r["tenant_id"]),
            focus_area=r["focus_area"],
            topic_id=r["topic_id"],
            status=r["status"],
            current_question_index=int(r["current_question_index"]),
            started_at=dt_to_iso(r["started_at"]),
            paused_at=optional_dt_to_iso(r["paused_at"]),
            completed_at=optional_dt_to_iso(r["completed_at"]),
            updated_at=dt_to_iso(r["updated_at"]),
        )

    def _decrypt_turn_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> InterviewMockTurnRecord:
        turn_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="interview_mock_turns",
            record_id=turn_id,
            purpose="interview_mock_turn_payload",
            row=row,
        )
        eval_raw = payload.get("evaluation")
        return InterviewMockTurnRecord(
            turn_id=turn_id,
            session_id=str(row["session_id"]),
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            turn_number=int(row["turn_number"]),
            question_id=str(row["question_id"]) if row["question_id"] is not None else None,
            question_category=row["question_category"],
            origin_kind=row["origin_kind"],
            question_text=str(payload["question_text"]),
            is_follow_up=bool(row["is_follow_up"]),
            parent_turn_id=(
                str(row["parent_turn_id"]) if row["parent_turn_id"] is not None else None
            ),
            adaptation_reason=payload.get("adaptation_reason"),
            answer_text=payload.get("answer_text"),
            evaluation=(
                MockAnswerEvaluation.model_validate(eval_raw) if eval_raw is not None else None
            ),
            answered_at=optional_dt_to_iso(row["answered_at"]),
            created_at=dt_to_iso(row["created_at"]),
        )

    def create_workspace(
        self,
        workspace: InterviewPrepWorkspaceRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewPrepWorkspaceRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=workspace.owner_id
        )
        prep_uuid = parse_uuid(workspace.prep_id, resource="Interview preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_ws, ws_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_preparations",
                record_id=prep_uuid,
                purpose="interview_prep_workspace",
                payload={
                    "plan": workspace.plan.model_dump(mode="json"),
                    "topics": [t.model_dump(mode="json") for t in workspace.topics],
                },
            )
            conn.execute(
                """
                INSERT INTO interview_preparations (
                    id, tenant_id, profile_id, job_id, employer_id, decision_id,
                    app_prep_id, status, plan_json, topics_json,
                    encrypted_payload, encryption_key_version, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, NULL, NULL,
                    %s, %s, %s, %s
                );
                """,
                (
                    prep_uuid,
                    resolved.tenant_id,
                    parse_uuid(workspace.profile_id, resource="Candidate profile"),
                    parse_uuid(workspace.job_id, resource="Discovered job"),
                    parse_optional_uuid(workspace.employer_id, resource="Employer"),
                    parse_optional_uuid(workspace.decision_id, resource="Opportunity decision"),
                    parse_optional_uuid(workspace.app_prep_id, resource="Application preparation"),
                    workspace.status,
                    enc_ws,
                    ws_kv,
                    iso_to_dt(workspace.created_at),
                    iso_to_dt(workspace.updated_at),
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
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        prep_uuid = parse_uuid(prep_id, resource="Interview preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_ws, ws_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_preparations",
                record_id=prep_uuid,
                purpose="interview_prep_workspace",
                payload={
                    "plan": plan.model_dump(mode="json"),
                    "topics": [t.model_dump(mode="json") for t in topics],
                },
            )
            conn.execute(
                """
                UPDATE interview_preparations
                SET status = %s,
                    plan_json = NULL,
                    topics_json = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    updated_at = %s
                WHERE id = %s;
                """,
                (status, enc_ws, ws_kv, iso_to_dt(updated_at), prep_uuid),
            )

    def get_workspace(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewPrepWorkspaceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM interview_preparations WHERE id = %s;",
                (prep_uuid,),
            ).fetchone()
            return self._decrypt_workspace_row(resolved, conn, row) if row is not None else None

    def get_workspace_for_profile_job(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewPrepWorkspaceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT * FROM interview_preparations
                WHERE profile_id = %s AND job_id = %s AND status <> 'archived'
                ORDER BY updated_at DESC, id DESC
                LIMIT 1;
                """,
                (profile_uuid, job_uuid),
            ).fetchone()
            return self._decrypt_workspace_row(resolved, conn, row) if row is not None else None

    def list_workspaces(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewPrepWorkspaceRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_preparations
                WHERE profile_id = %s
                ORDER BY updated_at DESC, id DESC;
                """,
                (profile_uuid,),
            ).fetchall()
            return [self._decrypt_workspace_row(resolved, conn, r) for r in rows]

    def add_insight(
        self,
        insight: InterviewInsightRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewInsightRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=insight.owner_id
        )
        insight_uuid = parse_uuid(insight.insight_id, resource="Interview insight")
        prep_uuid = parse_uuid(insight.prep_id, resource="Interview preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_ins, ins_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_insights",
                record_id=insight_uuid,
                purpose="interview_insight_payload",
                payload={
                    "title": insight.title,
                    "summary": insight.summary,
                    "source_url": insight.source_url,
                    "anecdote_notice": insight.anecdote_notice,
                    "excerpt": insight.excerpt,
                },
            )
            conn.execute(
                """
                INSERT INTO interview_insights (
                    id, tenant_id, prep_id, employer_id, title, summary, source_url,
                    published_or_retrieved_at, source_type, origin_kind, confidence,
                    is_anecdotal, anecdote_notice, excerpt,
                    encrypted_payload, encryption_key_version, created_at
                ) VALUES (
                    %s, %s, %s, %s, NULL, NULL, NULL,
                    %s, %s, %s, %s,
                    %s, NULL, NULL,
                    %s, %s, %s
                );
                """,
                (
                    insight_uuid,
                    resolved.tenant_id,
                    prep_uuid,
                    parse_optional_uuid(insight.employer_id, resource="Employer"),
                    iso_to_dt(insight.published_or_retrieved_at),
                    insight.source_type,
                    insight.origin_kind,
                    insight.confidence,
                    insight.is_anecdotal,
                    enc_ins,
                    ins_kv,
                    iso_to_dt(insight.created_at),
                ),
            )
        return insight

    def list_insights(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewInsightRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_insights
                WHERE prep_id = %s
                ORDER BY created_at DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_insight_row(resolved, conn, r) for r in rows]

    def add_questions(
        self,
        questions: list[InterviewQuestionRecord],
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewQuestionRecord]:
        if not questions:
            return []
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=questions[0].owner_id
        )
        with self._storage.tenant_transaction(resolved) as conn:
            for q in questions:
                q_uuid = parse_uuid(q.question_id, resource="Interview question")
                prep_uuid = parse_uuid(q.prep_id, resource="Interview preparation")
                enc_q, q_kv = self._encrypt_payload(
                    resolved,
                    conn,
                    table_name="interview_questions",
                    record_id=q_uuid,
                    purpose="interview_question_payload",
                    payload={
                        "question_text": q.question_text,
                        "rationale": q.rationale,
                        "evidence_ids": q.evidence_ids,
                        "source_attribute_paths": q.source_attribute_paths,
                        "missing_information": q.missing_information,
                        "follow_up_angles": q.follow_up_angles,
                        "preparation_notes": q.preparation_notes,
                        "clarification_note": q.clarification_note,
                        "confirmation_disclaimer": q.confirmation_disclaimer,
                    },
                )
                conn.execute(
                    """
                    INSERT INTO interview_questions (
                        id, tenant_id, prep_id, question_category, origin_kind,
                        question_text, topic_id, rationale, evidence_ids_json,
                        source_attribute_paths_json, missing_information_json,
                        follow_up_angles_json, preparation_notes, clarification_note,
                        encrypted_payload, encryption_key_version,
                        is_attempted, confirmation_disclaimer, created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        NULL, %s, NULL, NULL,
                        NULL, NULL, NULL, NULL, NULL,
                        %s, %s,
                        %s, NULL, %s, %s
                    );
                    """,
                    (
                        q_uuid,
                        resolved.tenant_id,
                        prep_uuid,
                        q.question_category,
                        q.origin_kind,
                        q.topic_id,
                        enc_q,
                        q_kv,
                        q.is_attempted,
                        iso_to_dt(q.created_at),
                        iso_to_dt(q.updated_at),
                    ),
                )
        return questions

    def get_question(
        self,
        *,
        question_id: str,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewQuestionRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            q_uuid = parse_uuid(question_id, resource="Interview question")
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM interview_questions WHERE id = %s AND prep_id = %s;",
                (q_uuid, prep_uuid),
            ).fetchone()
            return self._decrypt_question_row(resolved, conn, row) if row is not None else None

    def list_questions(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewQuestionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_questions
                WHERE prep_id = %s
                ORDER BY created_at ASC, id ASC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_question_row(resolved, conn, r) for r in rows]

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
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        q_uuid = parse_uuid(question_id, resource="Interview question")
        prep_uuid = parse_uuid(prep_id, resource="Interview preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM interview_questions WHERE id = %s AND prep_id = %s FOR UPDATE;",
                (q_uuid, prep_uuid),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Interview question")
            payload = self._decrypt_payload(
                resolved,
                conn,
                table_name="interview_questions",
                record_id=q_uuid,
                purpose="interview_question_payload",
                row=row,
            )
            payload["preparation_notes"] = preparation_notes
            payload["clarification_note"] = clarification_note
            enc_q, q_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_questions",
                record_id=q_uuid,
                purpose="interview_question_payload",
                payload=payload,
            )
            conn.execute(
                """
                UPDATE interview_questions
                SET preparation_notes = NULL,
                    clarification_note = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    is_attempted = %s,
                    updated_at = %s
                WHERE id = %s AND prep_id = %s;
                """,
                (enc_q, q_kv, is_attempted, iso_to_dt(updated_at), q_uuid, prep_uuid),
            )

    def create_mock_session(
        self,
        session: InterviewMockSessionRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewMockSessionRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=session.owner_id
        )
        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                INSERT INTO interview_mock_sessions (
                    id, tenant_id, prep_id, focus_area, topic_id, status,
                    current_question_index, started_at, paused_at, completed_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    parse_uuid(session.session_id, resource="Mock interview session"),
                    resolved.tenant_id,
                    parse_uuid(session.prep_id, resource="Interview preparation"),
                    session.focus_area,
                    session.topic_id,
                    session.status,
                    session.current_question_index,
                    iso_to_dt(session.started_at),
                    optional_iso_to_dt(session.paused_at),
                    optional_iso_to_dt(session.completed_at),
                    iso_to_dt(session.updated_at),
                ),
            )
        return session

    def update_mock_session(
        self,
        session: InterviewMockSessionRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=session.owner_id
        )
        with self._storage.tenant_transaction(resolved) as conn:
            conn.execute(
                """
                UPDATE interview_mock_sessions
                SET status = %s,
                    current_question_index = %s,
                    paused_at = %s,
                    completed_at = %s,
                    updated_at = %s
                WHERE id = %s AND prep_id = %s;
                """,
                (
                    session.status,
                    session.current_question_index,
                    optional_iso_to_dt(session.paused_at),
                    optional_iso_to_dt(session.completed_at),
                    iso_to_dt(session.updated_at),
                    parse_uuid(session.session_id, resource="Mock interview session"),
                    parse_uuid(session.prep_id, resource="Interview preparation"),
                ),
            )

    def get_mock_session(
        self,
        *,
        session_id: str,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewMockSessionRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            sess_uuid = parse_uuid(session_id, resource="Mock interview session")
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM interview_mock_sessions WHERE id = %s AND prep_id = %s;",
                (sess_uuid, prep_uuid),
            ).fetchone()
            return self._row_to_session(row) if row is not None else None

    def list_mock_sessions(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewMockSessionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_mock_sessions
                WHERE prep_id = %s
                ORDER BY updated_at DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._row_to_session(r) for r in rows]

    def add_mock_turn(
        self,
        turn: InterviewMockTurnRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> InterviewMockTurnRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=turn.owner_id)
        turn_uuid = parse_uuid(turn.turn_id, resource="Mock interview turn")
        sess_uuid = parse_uuid(turn.session_id, resource="Mock interview session")
        prep_uuid = parse_uuid(turn.prep_id, resource="Interview preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_turn, turn_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_mock_turns",
                record_id=turn_uuid,
                purpose="interview_mock_turn_payload",
                payload={
                    "question_text": turn.question_text,
                    "adaptation_reason": turn.adaptation_reason,
                    "answer_text": turn.answer_text,
                    "evaluation": (
                        turn.evaluation.model_dump(mode="json")
                        if turn.evaluation is not None
                        else None
                    ),
                },
            )
            conn.execute(
                """
                INSERT INTO interview_mock_turns (
                    id, tenant_id, session_id, prep_id, turn_number, question_id,
                    question_category, origin_kind, question_text, is_follow_up,
                    parent_turn_id, adaptation_reason, answer_text, evaluation_json,
                    encrypted_payload, encryption_key_version, answered_at, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, NULL, %s,
                    %s, NULL, NULL, NULL,
                    %s, %s, %s, %s
                );
                """,
                (
                    turn_uuid,
                    resolved.tenant_id,
                    sess_uuid,
                    prep_uuid,
                    turn.turn_number,
                    parse_optional_uuid(turn.question_id, resource="Interview question"),
                    turn.question_category,
                    turn.origin_kind,
                    turn.is_follow_up,
                    parse_optional_uuid(turn.parent_turn_id, resource="Mock interview turn"),
                    enc_turn,
                    turn_kv,
                    optional_iso_to_dt(turn.answered_at),
                    iso_to_dt(turn.created_at),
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
        principal: TrustedTenantPrincipal | None = None,
    ) -> None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        turn_uuid = parse_uuid(turn_id, resource="Mock interview turn")
        sess_uuid = parse_uuid(session_id, resource="Mock interview session")

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM interview_mock_turns WHERE id = %s AND session_id = %s FOR UPDATE;",
                (turn_uuid, sess_uuid),
            ).fetchone()
            if row is None:
                raise ResourceNotFoundError("Mock interview turn")
            payload = self._decrypt_payload(
                resolved,
                conn,
                table_name="interview_mock_turns",
                record_id=turn_uuid,
                purpose="interview_mock_turn_payload",
                row=row,
            )
            payload["answer_text"] = answer_text
            payload["evaluation"] = evaluation.model_dump(mode="json")
            enc_turn, turn_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="interview_mock_turns",
                record_id=turn_uuid,
                purpose="interview_mock_turn_payload",
                payload=payload,
            )
            conn.execute(
                """
                UPDATE interview_mock_turns
                SET answer_text = NULL,
                    evaluation_json = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    answered_at = %s
                WHERE id = %s AND session_id = %s;
                """,
                (enc_turn, turn_kv, iso_to_dt(answered_at), turn_uuid, sess_uuid),
            )

    def list_mock_turns_for_prep(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewMockTurnRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Interview preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_mock_turns
                WHERE prep_id = %s
                ORDER BY created_at ASC, turn_number ASC, id ASC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_turn_row(resolved, conn, r) for r in rows]

    def list_mock_turns_for_session(
        self,
        *,
        session_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[InterviewMockTurnRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            sess_uuid = parse_uuid(session_id, resource="Mock interview session")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_mock_turns
                WHERE session_id = %s
                ORDER BY turn_number ASC;
                """,
                (sess_uuid,),
            ).fetchall()
            return [self._decrypt_turn_row(resolved, conn, r) for r in rows]
