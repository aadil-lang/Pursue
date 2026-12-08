"""Hosted PostgreSQL repository for encrypted application preparations, versions, Q&A, and exports."""

from __future__ import annotations

import logging
from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.applications import (
    ApplicationExportRecord,
    ApplicationPrepWorkspaceRecord,
    ApplicationQuestionResponseRecord,
    ClaimTraceRecord,
    CoverLetterVersionRecord,
    ProposedResumeChange,
    TailoredResumeVersionRecord,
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

logger = logging.getLogger("pursue_api.persistence.postgres.application_repository")


class PostgresApplicationRepository(PostgresTenantRepositoryBase):
    """Stores application preparation workspaces and artifacts encrypted per tenant."""

    def _decrypt_workspace_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> ApplicationPrepWorkspaceRecord:
        prep_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="application_preparations",
            record_id=prep_id,
            purpose="application_prep_workspace",
            row=row,
        )
        return ApplicationPrepWorkspaceRecord(
            prep_id=prep_id,
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]),
            job_id=str(row["job_id"]),
            employer_id=str(row["employer_id"]) if row["employer_id"] is not None else None,
            decision_id=str(row["decision_id"]) if row["decision_id"] is not None else None,
            status=row["status"],
            original_resume_reference=payload.get("original_resume_reference"),
            original_resume_text=payload.get("original_resume_text"),
            candidate_approved_at=optional_dt_to_iso(row["candidate_approved_at"]),
            submitted_confirmed_at=optional_dt_to_iso(row["submitted_confirmed_at"]),
            submission_note=payload.get("submission_note"),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def _decrypt_resume_version_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> TailoredResumeVersionRecord:
        version_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="application_resume_versions",
            record_id=version_id,
            purpose="application_resume_version",
            row=row,
        )
        return TailoredResumeVersionRecord(
            version_id=version_id,
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            version_number=int(row["version_number"]),
            generation_mode=row["generation_mode"],
            summary_text=payload.get("summary_text"),
            rendered_text=str(payload["rendered_text"]),
            proposed_changes=[
                ProposedResumeChange.model_validate(c)
                for c in (payload.get("proposed_changes") or [])
            ],
            claims=[ClaimTraceRecord.model_validate(c) for c in (payload.get("claims") or [])],
            warnings=list(payload.get("warnings") or []),
            review_status=row["review_status"],
            created_at=dt_to_iso(row["created_at"]),
        )

    def _decrypt_cover_letter_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> CoverLetterVersionRecord:
        version_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="application_cover_letter_versions",
            record_id=version_id,
            purpose="application_cover_letter_version",
            row=row,
        )
        return CoverLetterVersionRecord(
            version_id=version_id,
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            version_number=int(row["version_number"]),
            generation_mode=row["generation_mode"],
            letter_text=str(payload["letter_text"]),
            claims=[ClaimTraceRecord.model_validate(c) for c in (payload.get("claims") or [])],
            warnings=list(payload.get("warnings") or []),
            candidate_edited=bool(row["candidate_edited"]),
            review_status=row["review_status"],
            created_at=dt_to_iso(row["created_at"]),
        )

    def _decrypt_question_row(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> ApplicationQuestionResponseRecord:
        question_id = str(row["id"])
        payload = self._decrypt_payload(
            principal,
            conn,
            table_name="application_question_responses",
            record_id=question_id,
            purpose="application_question_response",
            row=row,
        )
        return ApplicationQuestionResponseRecord(
            question_id=question_id,
            prep_id=str(row["prep_id"]),
            owner_id=str(row["tenant_id"]),
            question_type=row["question_type"],
            question_prompt=str(payload["question_prompt"]),
            answer_text=str(payload["answer_text"]),
            concise_alternative=payload.get("concise_alternative"),
            claims=[ClaimTraceRecord.model_validate(c) for c in (payload.get("claims") or [])],
            missing_information=list(payload.get("missing_information") or []),
            warnings=list(payload.get("warnings") or []),
            candidate_edited=bool(row["candidate_edited"]),
            review_status=row["review_status"],
            generation_mode=row["generation_mode"],
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )

    def create_workspace(
        self,
        workspace: ApplicationPrepWorkspaceRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationPrepWorkspaceRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=workspace.owner_id
        )
        prep_uuid = parse_uuid(workspace.prep_id, resource="Application preparation")
        with self._storage.tenant_transaction(resolved) as conn:
            enc_ws, ws_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_preparations",
                record_id=prep_uuid,
                purpose="application_prep_workspace",
                payload={
                    "original_resume_reference": workspace.original_resume_reference,
                    "original_resume_text": workspace.original_resume_text,
                    "submission_note": workspace.submission_note,
                },
            )
            conn.execute(
                """
                INSERT INTO application_preparations (
                    id, tenant_id, profile_id, job_id, employer_id, decision_id,
                    status, original_resume_reference, original_resume_text,
                    encrypted_payload, encryption_key_version,
                    candidate_approved_at, submitted_confirmed_at, submission_note,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s,
                    %s, NULL, NULL,
                    %s, %s,
                    %s, %s, NULL,
                    %s, %s
                );
                """,
                (
                    prep_uuid,
                    resolved.tenant_id,
                    parse_uuid(workspace.profile_id, resource="Candidate profile"),
                    parse_uuid(workspace.job_id, resource="Discovered job"),
                    parse_optional_uuid(workspace.employer_id, resource="Employer"),
                    parse_optional_uuid(workspace.decision_id, resource="Opportunity decision"),
                    workspace.status,
                    enc_ws,
                    ws_kv,
                    optional_iso_to_dt(workspace.candidate_approved_at),
                    optional_iso_to_dt(workspace.submitted_confirmed_at),
                    iso_to_dt(workspace.created_at),
                    iso_to_dt(workspace.updated_at),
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
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationPrepWorkspaceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return None

        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM application_preparations WHERE id = %s FOR UPDATE;",
                (prep_uuid,),
            ).fetchone()
            if row is None:
                return None

            payload = self._decrypt_payload(
                resolved,
                conn,
                table_name="application_preparations",
                record_id=prep_uuid,
                purpose="application_prep_workspace",
                row=row,
            )
            if submission_note is not None:
                payload["submission_note"] = submission_note
            enc_ws, ws_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_preparations",
                record_id=prep_uuid,
                purpose="application_prep_workspace",
                payload=payload,
            )
            conn.execute(
                """
                UPDATE application_preparations
                SET status = %s,
                    candidate_approved_at = COALESCE(%s, candidate_approved_at),
                    submitted_confirmed_at = COALESCE(%s, submitted_confirmed_at),
                    submission_note = NULL,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    updated_at = %s
                WHERE id = %s;
                """,
                (
                    status,
                    optional_iso_to_dt(candidate_approved_at),
                    optional_iso_to_dt(submitted_confirmed_at),
                    enc_ws,
                    ws_kv,
                    iso_to_dt(updated_at),
                    prep_uuid,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM application_preparations WHERE id = %s;",
                (prep_uuid,),
            ).fetchone()
            assert updated is not None
            return self._decrypt_workspace_row(resolved, conn, updated)

    def get_workspace(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationPrepWorkspaceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM application_preparations WHERE id = %s;",
                (prep_uuid,),
            ).fetchone()
            return self._decrypt_workspace_row(resolved, conn, row) if row is not None else None

    def list_workspaces(
        self,
        *,
        profile_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[ApplicationPrepWorkspaceRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_preparations
                WHERE profile_id = %s
                ORDER BY updated_at DESC, id DESC;
                """,
                (profile_uuid,),
            ).fetchall()
            return [self._decrypt_workspace_row(resolved, conn, r) for r in rows]

    def get_by_job(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationPrepWorkspaceRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            profile_uuid = parse_uuid(profile_id, resource="Candidate profile")
            job_uuid = parse_uuid(job_id, resource="Discovered job")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT * FROM application_preparations
                WHERE profile_id = %s AND job_id = %s
                ORDER BY created_at DESC, id DESC
                LIMIT 1;
                """,
                (profile_uuid, job_uuid),
            ).fetchone()
            return self._decrypt_workspace_row(resolved, conn, row) if row is not None else None

    def save_resume_version(
        self,
        version: TailoredResumeVersionRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> TailoredResumeVersionRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=version.owner_id
        )
        ver_uuid = parse_uuid(version.version_id, resource="Resume version")
        prep_uuid = parse_uuid(version.prep_id, resource="Application preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_ver, ver_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_resume_versions",
                record_id=ver_uuid,
                purpose="application_resume_version",
                payload={
                    "summary_text": version.summary_text,
                    "rendered_text": version.rendered_text,
                    "proposed_changes": [
                        c.model_dump(mode="json") for c in version.proposed_changes
                    ],
                    "claims": [c.model_dump(mode="json") for c in version.claims],
                    "warnings": version.warnings,
                },
            )
            conn.execute(
                """
                INSERT INTO application_resume_versions (
                    id, tenant_id, prep_id, version_number, generation_mode,
                    summary_text, rendered_text, encrypted_payload, encryption_key_version,
                    proposed_changes_json, claims_json, warnings_json, review_status, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    NULL, NULL, %s, %s,
                    NULL, NULL, NULL, %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    generation_mode = EXCLUDED.generation_mode,
                    summary_text = NULL,
                    rendered_text = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    proposed_changes_json = NULL,
                    claims_json = NULL,
                    warnings_json = NULL,
                    review_status = EXCLUDED.review_status;
                """,
                (
                    ver_uuid,
                    resolved.tenant_id,
                    prep_uuid,
                    version.version_number,
                    version.generation_mode,
                    enc_ver,
                    ver_kv,
                    version.review_status,
                    iso_to_dt(version.created_at),
                ),
            )
        return version

    def list_resume_versions(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[TailoredResumeVersionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_resume_versions
                WHERE prep_id = %s
                ORDER BY version_number DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_resume_version_row(resolved, conn, r) for r in rows]

    def save_cover_letter_version(
        self,
        version: CoverLetterVersionRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> CoverLetterVersionRecord:
        resolved = self._resolve_principal(
            principal=principal, expected_owner_id=version.owner_id
        )
        ver_uuid = parse_uuid(version.version_id, resource="Cover letter version")
        prep_uuid = parse_uuid(version.prep_id, resource="Application preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_ver, ver_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_cover_letter_versions",
                record_id=ver_uuid,
                purpose="application_cover_letter_version",
                payload={
                    "letter_text": version.letter_text,
                    "claims": [c.model_dump(mode="json") for c in version.claims],
                    "warnings": version.warnings,
                },
            )
            conn.execute(
                """
                INSERT INTO application_cover_letter_versions (
                    id, tenant_id, prep_id, version_number, generation_mode,
                    letter_text, encrypted_payload, encryption_key_version,
                    claims_json, warnings_json, candidate_edited, review_status, created_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    NULL, %s, %s,
                    NULL, NULL, %s, %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    generation_mode = EXCLUDED.generation_mode,
                    letter_text = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    claims_json = NULL,
                    warnings_json = NULL,
                    candidate_edited = EXCLUDED.candidate_edited,
                    review_status = EXCLUDED.review_status;
                """,
                (
                    ver_uuid,
                    resolved.tenant_id,
                    prep_uuid,
                    version.version_number,
                    version.generation_mode,
                    enc_ver,
                    ver_kv,
                    version.candidate_edited,
                    version.review_status,
                    iso_to_dt(version.created_at),
                ),
            )
        return version

    def list_cover_letter_versions(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[CoverLetterVersionRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_cover_letter_versions
                WHERE prep_id = %s
                ORDER BY version_number DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_cover_letter_row(resolved, conn, r) for r in rows]

    def save_question_response(
        self,
        item: ApplicationQuestionResponseRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationQuestionResponseRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=item.owner_id)
        q_uuid = parse_uuid(item.question_id, resource="Question response")
        prep_uuid = parse_uuid(item.prep_id, resource="Application preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_q, q_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_question_responses",
                record_id=q_uuid,
                purpose="application_question_response",
                payload={
                    "question_prompt": item.question_prompt,
                    "answer_text": item.answer_text,
                    "concise_alternative": item.concise_alternative,
                    "claims": [c.model_dump(mode="json") for c in item.claims],
                    "missing_information": item.missing_information,
                    "warnings": item.warnings,
                },
            )
            conn.execute(
                """
                INSERT INTO application_question_responses (
                    id, tenant_id, prep_id, question_type, question_prompt,
                    answer_text, concise_alternative, encrypted_payload,
                    encryption_key_version, claims_json, missing_information_json,
                    warnings_json, candidate_edited, review_status,
                    generation_mode, created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, NULL,
                    NULL, NULL, %s,
                    %s, NULL, NULL,
                    NULL, %s, %s,
                    %s, %s, %s
                )
                ON CONFLICT (id) DO UPDATE SET
                    question_prompt = NULL,
                    answer_text = NULL,
                    concise_alternative = NULL,
                    encrypted_payload = EXCLUDED.encrypted_payload,
                    encryption_key_version = EXCLUDED.encryption_key_version,
                    claims_json = NULL,
                    missing_information_json = NULL,
                    warnings_json = NULL,
                    candidate_edited = EXCLUDED.candidate_edited,
                    review_status = EXCLUDED.review_status,
                    generation_mode = EXCLUDED.generation_mode,
                    updated_at = EXCLUDED.updated_at;
                """,
                (
                    q_uuid,
                    resolved.tenant_id,
                    prep_uuid,
                    item.question_type,
                    enc_q,
                    q_kv,
                    item.candidate_edited,
                    item.review_status,
                    item.generation_mode,
                    iso_to_dt(item.created_at),
                    iso_to_dt(item.updated_at),
                ),
            )
        return item

    def list_question_responses(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[ApplicationQuestionResponseRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_question_responses
                WHERE prep_id = %s
                ORDER BY updated_at DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            return [self._decrypt_question_row(resolved, conn, r) for r in rows]

    def record_export(
        self,
        exp: ApplicationExportRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationExportRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=exp.owner_id)
        exp_uuid = parse_uuid(exp.export_id, resource="Application export")
        prep_uuid = parse_uuid(exp.prep_id, resource="Application preparation")

        with self._storage.tenant_transaction(resolved) as conn:
            enc_exp, exp_kv = self._encrypt_payload(
                resolved,
                conn,
                table_name="application_exports",
                record_id=exp_uuid,
                purpose="application_export_metadata",
                payload={"filename": exp.filename},
            )
            conn.execute(
                """
                INSERT INTO application_exports (
                    id, tenant_id, prep_id, resume_version_id, cover_letter_version_id,
                    export_format, filename, content_sha256, byte_size,
                    encrypted_payload, encryption_key_version, exported_at, document_id
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, NULL, %s, %s,
                    %s, %s, %s, %s
                );
                """,
                (
                    exp_uuid,
                    resolved.tenant_id,
                    prep_uuid,
                    parse_optional_uuid(exp.resume_version_id, resource="Resume version"),
                    parse_optional_uuid(
                        exp.cover_letter_version_id, resource="Cover letter version"
                    ),
                    exp.export_format,
                    exp.content_sha256,
                    exp.byte_size,
                    enc_exp,
                    exp_kv,
                    iso_to_dt(exp.exported_at),
                    parse_optional_uuid(exp.document_id, resource="Document asset"),
                ),
            )
        return exp

    def list_exports(
        self,
        *,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[ApplicationExportRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return []
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_exports
                WHERE prep_id = %s
                ORDER BY exported_at DESC, id DESC;
                """,
                (prep_uuid,),
            ).fetchall()
            out: list[ApplicationExportRecord] = []
            for row in rows:
                payload = self._decrypt_payload(
                    resolved,
                    conn,
                    table_name="application_exports",
                    record_id=row["id"],
                    purpose="application_export_metadata",
                    row=row,
                )
                out.append(
                    ApplicationExportRecord(
                        export_id=str(row["id"]),
                        prep_id=str(row["prep_id"]),
                        owner_id=str(row["tenant_id"]),
                        resume_version_id=(
                            str(row["resume_version_id"])
                            if row["resume_version_id"] is not None
                            else None
                        ),
                        cover_letter_version_id=(
                            str(row["cover_letter_version_id"])
                            if row["cover_letter_version_id"] is not None
                            else None
                        ),
                        export_format=row["export_format"],
                        filename=str(payload["filename"]),
                        content_sha256=str(row["content_sha256"]),
                        byte_size=int(row["byte_size"]),
                        exported_at=dt_to_iso(row["exported_at"]),
                        document_id=(
                            str(row["document_id"])
                            if row.get("document_id") is not None
                            else None
                        ),
                    )
                )
            return out

    def get_export(
        self,
        *,
        export_id: str,
        prep_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> ApplicationExportRecord | None:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            exp_uuid = parse_uuid(export_id, resource="Application export")
            prep_uuid = parse_uuid(prep_id, resource="Application preparation")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                """
                SELECT * FROM application_exports
                WHERE id = %s AND prep_id = %s;
                """,
                (exp_uuid, prep_uuid),
            ).fetchone()
            if row is None:
                return None
            payload = self._decrypt_payload(
                resolved,
                conn,
                table_name="application_exports",
                record_id=row["id"],
                purpose="application_export_metadata",
                row=row,
            )
            return ApplicationExportRecord(
                export_id=str(row["id"]),
                prep_id=str(row["prep_id"]),
                owner_id=str(row["tenant_id"]),
                resume_version_id=(
                    str(row["resume_version_id"])
                    if row["resume_version_id"] is not None
                    else None
                ),
                cover_letter_version_id=(
                    str(row["cover_letter_version_id"])
                    if row["cover_letter_version_id"] is not None
                    else None
                ),
                export_format=row["export_format"],
                filename=str(payload["filename"]),
                content_sha256=str(row["content_sha256"]),
                byte_size=int(row["byte_size"]),
                exported_at=dt_to_iso(row["exported_at"]),
                document_id=(
                    str(row["document_id"])
                    if row.get("document_id") is not None
                    else None
                ),
            )
