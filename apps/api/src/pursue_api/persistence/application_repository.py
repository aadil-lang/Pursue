"""SQLCipher repository for application preparation, tailored versions, Q&A, and exports."""

from __future__ import annotations

import json
from typing import Any

from pursue_api.domain.applications import (
    ApplicationExportRecord,
    ApplicationPrepWorkspaceRecord,
    ApplicationQuestionResponseRecord,
    ClaimTraceRecord,
    CoverLetterVersionRecord,
    ProposedResumeChange,
    TailoredResumeVersionRecord,
)
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class SQLCipherApplicationRepository:
    """Stores application workspaces, versions, claims, approvals, and exports in SQLCipher."""

    def __init__(self, boundary: SQLiteStorageBoundary) -> None:
        self._boundary = boundary

    def create_workspace(
        self, workspace: ApplicationPrepWorkspaceRecord
    ) -> ApplicationPrepWorkspaceRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_preparations (
                    id, owner_id, profile_id, job_id, employer_id, decision_id,
                    status, original_resume_reference, original_resume_text,
                    candidate_approved_at, submitted_confirmed_at, submission_note,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    workspace.prep_id,
                    workspace.owner_id,
                    workspace.profile_id,
                    workspace.job_id,
                    workspace.employer_id,
                    workspace.decision_id,
                    workspace.status,
                    workspace.original_resume_reference,
                    workspace.original_resume_text,
                    workspace.candidate_approved_at,
                    workspace.submitted_confirmed_at,
                    workspace.submission_note,
                    workspace.created_at,
                    workspace.updated_at,
                ),
            )
        return workspace

    def update_workspace_status(
        self,
        *,
        prep_id: str,
        owner_id: str,
        status: str,
        candidate_approved_at: str | None = None,
        submitted_confirmed_at: str | None = None,
        submission_note: str | None = None,
        updated_at: str,
    ) -> ApplicationPrepWorkspaceRecord | None:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE application_preparations
                SET status = ?,
                    candidate_approved_at = COALESCE(?, candidate_approved_at),
                    submitted_confirmed_at = COALESCE(?, submitted_confirmed_at),
                    submission_note = COALESCE(?, submission_note),
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (
                    status,
                    candidate_approved_at,
                    submitted_confirmed_at,
                    submission_note,
                    updated_at,
                    prep_id,
                    owner_id,
                ),
            )
        return self.get_workspace(prep_id=prep_id, owner_id=owner_id)

    def get_workspace(
        self, *, prep_id: str, owner_id: str
    ) -> ApplicationPrepWorkspaceRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, employer_id, decision_id,
                   status, original_resume_reference, original_resume_text,
                   candidate_approved_at, submitted_confirmed_at, submission_note,
                   created_at, updated_at
            FROM application_preparations
            WHERE id = ? AND owner_id = ?;
            """,
            (prep_id, owner_id),
        ).fetchone()
        return self._row_to_workspace(row) if row else None

    def list_workspaces(
        self, *, profile_id: str, owner_id: str
    ) -> list[ApplicationPrepWorkspaceRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, employer_id, decision_id,
                   status, original_resume_reference, original_resume_text,
                   candidate_approved_at, submitted_confirmed_at, submission_note,
                   created_at, updated_at
            FROM application_preparations
            WHERE profile_id = ? AND owner_id = ?
            ORDER BY updated_at DESC, rowid DESC;
            """,
            (profile_id, owner_id),
        ).fetchall()
        return [self._row_to_workspace(r) for r in rows]

    def get_by_job(
        self, *, profile_id: str, job_id: str, owner_id: str
    ) -> ApplicationPrepWorkspaceRecord | None:
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, job_id, employer_id, decision_id,
                   status, original_resume_reference, original_resume_text,
                   candidate_approved_at, submitted_confirmed_at, submission_note,
                   created_at, updated_at
            FROM application_preparations
            WHERE profile_id = ? AND job_id = ? AND owner_id = ?
            ORDER BY created_at DESC, rowid DESC
            LIMIT 1;
            """,
            (profile_id, job_id, owner_id),
        ).fetchone()
        return self._row_to_workspace(row) if row else None

    def save_resume_version(
        self, version: TailoredResumeVersionRecord
    ) -> TailoredResumeVersionRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_resume_versions (
                    id, prep_id, owner_id, version_number, generation_mode,
                    summary_text, rendered_text, proposed_changes_json,
                    claims_json, warnings_json, review_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    generation_mode = excluded.generation_mode,
                    summary_text = excluded.summary_text,
                    rendered_text = excluded.rendered_text,
                    proposed_changes_json = excluded.proposed_changes_json,
                    claims_json = excluded.claims_json,
                    warnings_json = excluded.warnings_json,
                    review_status = excluded.review_status;
                """,
                (
                    version.version_id,
                    version.prep_id,
                    version.owner_id,
                    version.version_number,
                    version.generation_mode,
                    version.summary_text,
                    version.rendered_text,
                    json.dumps([c.model_dump(mode="json") for c in version.proposed_changes], ensure_ascii=True),
                    json.dumps([c.model_dump(mode="json") for c in version.claims], ensure_ascii=True),
                    json.dumps(version.warnings, ensure_ascii=True),
                    version.review_status,
                    version.created_at,
                ),
            )
        return version

    def list_resume_versions(
        self, *, prep_id: str, owner_id: str
    ) -> list[TailoredResumeVersionRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, prep_id, owner_id, version_number, generation_mode,
                   summary_text, rendered_text, proposed_changes_json,
                   claims_json, warnings_json, review_status, created_at
            FROM application_resume_versions
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY version_number DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_resume_version(r) for r in rows]

    def save_cover_letter_version(
        self, version: CoverLetterVersionRecord
    ) -> CoverLetterVersionRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_cover_letter_versions (
                    id, prep_id, owner_id, version_number, generation_mode,
                    letter_text, claims_json, warnings_json, candidate_edited,
                    review_status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    generation_mode = excluded.generation_mode,
                    letter_text = excluded.letter_text,
                    claims_json = excluded.claims_json,
                    warnings_json = excluded.warnings_json,
                    candidate_edited = excluded.candidate_edited,
                    review_status = excluded.review_status;
                """,
                (
                    version.version_id,
                    version.prep_id,
                    version.owner_id,
                    version.version_number,
                    version.generation_mode,
                    version.letter_text,
                    json.dumps([c.model_dump(mode="json") for c in version.claims], ensure_ascii=True),
                    json.dumps(version.warnings, ensure_ascii=True),
                    1 if version.candidate_edited else 0,
                    version.review_status,
                    version.created_at,
                ),
            )
        return version

    def list_cover_letter_versions(
        self, *, prep_id: str, owner_id: str
    ) -> list[CoverLetterVersionRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, prep_id, owner_id, version_number, generation_mode,
                   letter_text, claims_json, warnings_json, candidate_edited,
                   review_status, created_at
            FROM application_cover_letter_versions
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY version_number DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_cover_letter(r) for r in rows]

    def save_question_response(
        self, item: ApplicationQuestionResponseRecord
    ) -> ApplicationQuestionResponseRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_question_responses (
                    id, prep_id, owner_id, question_type, question_prompt,
                    answer_text, concise_alternative, claims_json,
                    missing_information_json, warnings_json, candidate_edited,
                    review_status, generation_mode, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    answer_text = excluded.answer_text,
                    concise_alternative = excluded.concise_alternative,
                    claims_json = excluded.claims_json,
                    missing_information_json = excluded.missing_information_json,
                    warnings_json = excluded.warnings_json,
                    candidate_edited = excluded.candidate_edited,
                    review_status = excluded.review_status,
                    generation_mode = excluded.generation_mode,
                    updated_at = excluded.updated_at;
                """,
                (
                    item.question_id,
                    item.prep_id,
                    item.owner_id,
                    item.question_type,
                    item.question_prompt,
                    item.answer_text,
                    item.concise_alternative,
                    json.dumps([c.model_dump(mode="json") for c in item.claims], ensure_ascii=True),
                    json.dumps(item.missing_information, ensure_ascii=True),
                    json.dumps(item.warnings, ensure_ascii=True),
                    1 if item.candidate_edited else 0,
                    item.review_status,
                    item.generation_mode,
                    item.created_at,
                    item.updated_at,
                ),
            )
        return item

    def list_question_responses(
        self, *, prep_id: str, owner_id: str
    ) -> list[ApplicationQuestionResponseRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, prep_id, owner_id, question_type, question_prompt,
                   answer_text, concise_alternative, claims_json,
                   missing_information_json, warnings_json, candidate_edited,
                   review_status, generation_mode, created_at, updated_at
            FROM application_question_responses
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY updated_at DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [self._row_to_question(r) for r in rows]

    def record_export(self, exp: ApplicationExportRecord) -> ApplicationExportRecord:
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO application_exports (
                    id, prep_id, owner_id, resume_version_id, cover_letter_version_id,
                    export_format, filename, content_sha256, byte_size, exported_at, document_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    exp.export_id,
                    exp.prep_id,
                    exp.owner_id,
                    exp.resume_version_id,
                    exp.cover_letter_version_id,
                    exp.export_format,
                    exp.filename,
                    exp.content_sha256,
                    exp.byte_size,
                    exp.exported_at,
                    exp.document_id,
                ),
            )
        return exp

    def list_exports(
        self, *, prep_id: str, owner_id: str
    ) -> list[ApplicationExportRecord]:
        conn = self._boundary.get_connection()
        rows = conn.execute(
            """
            SELECT id, prep_id, owner_id, resume_version_id, cover_letter_version_id,
                   export_format, filename, content_sha256, byte_size, exported_at, document_id
            FROM application_exports
            WHERE prep_id = ? AND owner_id = ?
            ORDER BY exported_at DESC, rowid DESC;
            """,
            (prep_id, owner_id),
        ).fetchall()
        return [
            ApplicationExportRecord(
                export_id=str(r[0]),
                prep_id=str(r[1]),
                owner_id=str(r[2]),
                resume_version_id=str(r[3]) if r[3] is not None else None,
                cover_letter_version_id=str(r[4]) if r[4] is not None else None,
                export_format=str(r[5]),  # type: ignore[arg-type]
                filename=str(r[6]),
                content_sha256=str(r[7]),
                byte_size=int(r[8]),
                exported_at=str(r[9]),
                document_id=str(r[10]) if r[10] is not None else None,
            )
            for r in rows
        ]

    def get_export(
        self, *, export_id: str, prep_id: str, owner_id: str
    ) -> ApplicationExportRecord | None:
        conn = self._boundary.get_connection()
        r = conn.execute(
            """
            SELECT id, prep_id, owner_id, resume_version_id, cover_letter_version_id,
                   export_format, filename, content_sha256, byte_size, exported_at, document_id
            FROM application_exports
            WHERE id = ? AND prep_id = ? AND owner_id = ?;
            """,
            (export_id, prep_id, owner_id),
        ).fetchone()
        if r is None:
            return None
        return ApplicationExportRecord(
            export_id=str(r[0]),
            prep_id=str(r[1]),
            owner_id=str(r[2]),
            resume_version_id=str(r[3]) if r[3] is not None else None,
            cover_letter_version_id=str(r[4]) if r[4] is not None else None,
            export_format=str(r[5]),  # type: ignore[arg-type]
            filename=str(r[6]),
            content_sha256=str(r[7]),
            byte_size=int(r[8]),
            exported_at=str(r[9]),
            document_id=str(r[10]) if r[10] is not None else None,
        )

    @staticmethod
    def _row_to_workspace(r: Any) -> ApplicationPrepWorkspaceRecord:
        return ApplicationPrepWorkspaceRecord(
            prep_id=str(r[0]),
            owner_id=str(r[1]),
            profile_id=str(r[2]),
            job_id=str(r[3]),
            employer_id=str(r[4]) if r[4] is not None else None,
            decision_id=str(r[5]) if r[5] is not None else None,
            status=str(r[6]),  # type: ignore[arg-type]
            original_resume_reference=str(r[7]) if r[7] is not None else None,
            original_resume_text=str(r[8]) if r[8] is not None else None,
            candidate_approved_at=str(r[9]) if r[9] is not None else None,
            submitted_confirmed_at=str(r[10]) if r[10] is not None else None,
            submission_note=str(r[11]) if r[11] is not None else None,
            created_at=str(r[12]),
            updated_at=str(r[13]),
        )

    @staticmethod
    def _row_to_resume_version(r: Any) -> TailoredResumeVersionRecord:
        return TailoredResumeVersionRecord(
            version_id=str(r[0]),
            prep_id=str(r[1]),
            owner_id=str(r[2]),
            version_number=int(r[3]),
            generation_mode=str(r[4]),  # type: ignore[arg-type]
            summary_text=str(r[5]) if r[5] is not None else None,
            rendered_text=str(r[6]),
            proposed_changes=[ProposedResumeChange.model_validate(c) for c in json.loads(str(r[7]))],
            claims=[ClaimTraceRecord.model_validate(c) for c in json.loads(str(r[8]))],
            warnings=json.loads(str(r[9])),
            review_status=str(r[10]),  # type: ignore[arg-type]
            created_at=str(r[11]),
        )

    @staticmethod
    def _row_to_cover_letter(r: Any) -> CoverLetterVersionRecord:
        return CoverLetterVersionRecord(
            version_id=str(r[0]),
            prep_id=str(r[1]),
            owner_id=str(r[2]),
            version_number=int(r[3]),
            generation_mode=str(r[4]),  # type: ignore[arg-type]
            letter_text=str(r[5]),
            claims=[ClaimTraceRecord.model_validate(c) for c in json.loads(str(r[6]))],
            warnings=json.loads(str(r[7])),
            candidate_edited=bool(r[8]),
            review_status=str(r[9]),  # type: ignore[arg-type]
            created_at=str(r[10]),
        )

    @staticmethod
    def _row_to_question(r: Any) -> ApplicationQuestionResponseRecord:
        return ApplicationQuestionResponseRecord(
            question_id=str(r[0]),
            prep_id=str(r[1]),
            owner_id=str(r[2]),
            question_type=str(r[3]),  # type: ignore[arg-type]
            question_prompt=str(r[4]),
            answer_text=str(r[5]),
            concise_alternative=str(r[6]) if r[6] is not None else None,
            claims=[ClaimTraceRecord.model_validate(c) for c in json.loads(str(r[7]))],
            missing_information=json.loads(str(r[8])),
            warnings=json.loads(str(r[9])),
            candidate_edited=bool(r[10]),
            review_status=str(r[11]),  # type: ignore[arg-type]
            generation_mode=str(r[12]),  # type: ignore[arg-type]
            created_at=str(r[13]),
            updated_at=str(r[14]),
        )
