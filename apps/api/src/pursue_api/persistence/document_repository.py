"""Private document asset repository interfaces and Phase 1 SQLCipher implementation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.persistence.database import DatabaseBoundary

DocumentKind = Literal[
    "resume_source",
    "application_export_pdf",
    "application_export_docx",
    "application_export_markdown",
]

DocumentUploadState = Literal[
    "pending_upload",
    "uploaded",
    "verified",
    "processing",
    "processed",
    "failed",
    "expired",
    "deleted",
]


@dataclass(frozen=True, slots=True)
class DocumentAssetRecord:
    """Persisted metadata and encrypted extraction/failure state for a private document."""

    document_id: str
    owner_id: str
    profile_id: str | None
    prep_id: str | None
    document_kind: DocumentKind
    storage_provider: Literal["local_filesystem", "s3_compatible"]
    storage_bucket: str
    staging_object_key: str | None
    encrypted_object_key: str | None
    ephemeral_download_key: str | None
    ephemeral_download_expires_at: str | None
    upload_state: DocumentUploadState
    content_type: str
    original_filename: str
    expected_size_bytes: int | None
    expected_sha256: str | None
    actual_size_bytes: int | None
    actual_sha256: str | None
    blob_encryption_key_version: int | None
    extracted_text: str | None = None
    character_count: int | None = None
    page_count: int | None = None
    extraction_status: str | None = None
    warnings: list[str] = field(default_factory=list)
    extraction_metadata: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    upload_intent_expires_at: str | None = None
    verified_at: str | None = None
    processed_at: str | None = None
    deleted_at: str | None = None
    created_at: str = ""
    updated_at: str = ""


class DocumentRepository(Protocol):
    """Repository interface for private document asset lifecycle persistence."""

    def create_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        ...

    def get_document(
        self,
        document_id: str,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord | None:
        ...

    def list_documents(
        self,
        *,
        owner_id: str,
        profile_id: str | None = None,
        document_kind: DocumentKind | None = None,
        include_deleted: bool = False,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        ...

    def update_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        ...

    def list_cleanup_candidates(
        self,
        *,
        owner_id: str,
        now_iso: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        ...


class SQLCipherDocumentRepository:
    """SQLCipher-backed document asset repository for local desktop mode."""

    def __init__(self, boundary: DatabaseBoundary) -> None:
        self._boundary = boundary

    def create_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        del principal
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                INSERT INTO document_assets (
                    id, owner_id, profile_id, prep_id, document_kind,
                    storage_provider, storage_bucket,
                    staging_object_key, encrypted_object_key,
                    ephemeral_download_key, ephemeral_download_expires_at,
                    upload_state, content_type, original_filename,
                    expected_size_bytes, expected_sha256,
                    actual_size_bytes, actual_sha256,
                    blob_encryption_key_version,
                    extracted_text, character_count, page_count, extraction_status,
                    warnings_json, extraction_metadata_json,
                    error_code, error_message,
                    upload_intent_expires_at, verified_at, processed_at, deleted_at,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?,
                    ?, ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?, ?, ?,
                    ?, ?
                );
                """,
                (
                    record.document_id,
                    record.owner_id,
                    record.profile_id,
                    record.prep_id,
                    record.document_kind,
                    record.storage_provider,
                    record.storage_bucket,
                    record.staging_object_key,
                    record.encrypted_object_key,
                    record.ephemeral_download_key,
                    record.ephemeral_download_expires_at,
                    record.upload_state,
                    record.content_type,
                    record.original_filename,
                    record.expected_size_bytes,
                    record.expected_sha256,
                    record.actual_size_bytes,
                    record.actual_sha256,
                    record.blob_encryption_key_version,
                    record.extracted_text,
                    record.character_count,
                    record.page_count,
                    record.extraction_status,
                    json.dumps(record.warnings, ensure_ascii=False),
                    (
                        json.dumps(record.extraction_metadata, ensure_ascii=False)
                        if record.extraction_metadata is not None
                        else None
                    ),
                    record.error_code,
                    record.error_message,
                    record.upload_intent_expires_at,
                    record.verified_at,
                    record.processed_at,
                    record.deleted_at,
                    record.created_at,
                    record.updated_at,
                ),
            )
        return record

    def get_document(
        self,
        document_id: str,
        *,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord | None:
        del principal
        conn = self._boundary.get_connection()
        row = conn.execute(
            """
            SELECT id, owner_id, profile_id, prep_id, document_kind,
                   storage_provider, storage_bucket,
                   staging_object_key, encrypted_object_key,
                   ephemeral_download_key, ephemeral_download_expires_at,
                   upload_state, content_type, original_filename,
                   expected_size_bytes, expected_sha256,
                   actual_size_bytes, actual_sha256,
                   blob_encryption_key_version,
                   extracted_text, character_count, page_count, extraction_status,
                   warnings_json, extraction_metadata_json,
                   error_code, error_message,
                   upload_intent_expires_at, verified_at, processed_at, deleted_at,
                   created_at, updated_at
            FROM document_assets
            WHERE id = ? AND owner_id = ?;
            """,
            (document_id, owner_id),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_record(row)

    def list_documents(
        self,
        *,
        owner_id: str,
        profile_id: str | None = None,
        document_kind: DocumentKind | None = None,
        include_deleted: bool = False,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        del principal
        clauses = ["owner_id = ?"]
        params: list[Any] = [owner_id]
        if profile_id is not None:
            clauses.append("profile_id = ?")
            params.append(profile_id)
        if document_kind is not None:
            clauses.append("document_kind = ?")
            params.append(document_kind)
        if not include_deleted:
            clauses.append("upload_state != 'deleted'")
        sql = f"""
            SELECT id, owner_id, profile_id, prep_id, document_kind,
                   storage_provider, storage_bucket,
                   staging_object_key, encrypted_object_key,
                   ephemeral_download_key, ephemeral_download_expires_at,
                   upload_state, content_type, original_filename,
                   expected_size_bytes, expected_sha256,
                   actual_size_bytes, actual_sha256,
                   blob_encryption_key_version,
                   extracted_text, character_count, page_count, extraction_status,
                   warnings_json, extraction_metadata_json,
                   error_code, error_message,
                   upload_intent_expires_at, verified_at, processed_at, deleted_at,
                   created_at, updated_at
            FROM document_assets
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC, rowid DESC;
        """
        rows = self._boundary.get_connection().execute(sql, tuple(params)).fetchall()
        return [self._row_to_record(row) for row in rows]

    def update_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        del principal
        with self._boundary.transaction() as conn:
            conn.execute(
                """
                UPDATE document_assets SET
                    profile_id = ?,
                    prep_id = ?,
                    staging_object_key = ?,
                    encrypted_object_key = ?,
                    ephemeral_download_key = ?,
                    ephemeral_download_expires_at = ?,
                    upload_state = ?,
                    actual_size_bytes = ?,
                    actual_sha256 = ?,
                    blob_encryption_key_version = ?,
                    original_filename = ?,
                    extracted_text = ?,
                    character_count = ?,
                    page_count = ?,
                    extraction_status = ?,
                    warnings_json = ?,
                    extraction_metadata_json = ?,
                    error_code = ?,
                    error_message = ?,
                    upload_intent_expires_at = ?,
                    verified_at = ?,
                    processed_at = ?,
                    deleted_at = ?,
                    updated_at = ?
                WHERE id = ? AND owner_id = ?;
                """,
                (
                    record.profile_id,
                    record.prep_id,
                    record.staging_object_key,
                    record.encrypted_object_key,
                    record.ephemeral_download_key,
                    record.ephemeral_download_expires_at,
                    record.upload_state,
                    record.actual_size_bytes,
                    record.actual_sha256,
                    record.blob_encryption_key_version,
                    record.original_filename,
                    record.extracted_text,
                    record.character_count,
                    record.page_count,
                    record.extraction_status,
                    json.dumps(record.warnings, ensure_ascii=False),
                    (
                        json.dumps(record.extraction_metadata, ensure_ascii=False)
                        if record.extraction_metadata is not None
                        else None
                    ),
                    record.error_code,
                    record.error_message,
                    record.upload_intent_expires_at,
                    record.verified_at,
                    record.processed_at,
                    record.deleted_at,
                    record.updated_at,
                    record.document_id,
                    record.owner_id,
                ),
            )
        return record

    def list_cleanup_candidates(
        self,
        *,
        owner_id: str,
        now_iso: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        del principal
        rows = self._boundary.get_connection().execute(
            """
            SELECT id, owner_id, profile_id, prep_id, document_kind,
                   storage_provider, storage_bucket,
                   staging_object_key, encrypted_object_key,
                   ephemeral_download_key, ephemeral_download_expires_at,
                   upload_state, content_type, original_filename,
                   expected_size_bytes, expected_sha256,
                   actual_size_bytes, actual_sha256,
                   blob_encryption_key_version,
                   extracted_text, character_count, page_count, extraction_status,
                   warnings_json, extraction_metadata_json,
                   error_code, error_message,
                   upload_intent_expires_at, verified_at, processed_at, deleted_at,
                   created_at, updated_at
            FROM document_assets
            WHERE owner_id = ?
              AND (
                    (upload_state IN ('pending_upload', 'uploaded') AND upload_intent_expires_at IS NOT NULL AND upload_intent_expires_at <= ?)
                 OR (staging_object_key IS NOT NULL AND upload_state IN ('processed', 'failed', 'expired', 'deleted'))
                 OR (ephemeral_download_key IS NOT NULL AND ephemeral_download_expires_at IS NOT NULL AND ephemeral_download_expires_at <= ?)
                 OR (upload_state = 'deleted' AND encrypted_object_key IS NOT NULL)
              )
            ORDER BY updated_at ASC;
            """,
            (owner_id, now_iso, now_iso),
        ).fetchall()
        return [self._row_to_record(row) for row in rows]

    @staticmethod
    def _row_to_record(r: Any) -> DocumentAssetRecord:
        return DocumentAssetRecord(
            document_id=str(r[0]),
            owner_id=str(r[1]),
            profile_id=str(r[2]) if r[2] is not None else None,
            prep_id=str(r[3]) if r[3] is not None else None,
            document_kind=str(r[4]),  # type: ignore[arg-type]
            storage_provider=str(r[5]),  # type: ignore[arg-type]
            storage_bucket=str(r[6]),
            staging_object_key=str(r[7]) if r[7] is not None else None,
            encrypted_object_key=str(r[8]) if r[8] is not None else None,
            ephemeral_download_key=str(r[9]) if r[9] is not None else None,
            ephemeral_download_expires_at=str(r[10]) if r[10] is not None else None,
            upload_state=str(r[11]),  # type: ignore[arg-type]
            content_type=str(r[12]),
            original_filename=str(r[13]),
            expected_size_bytes=int(r[14]) if r[14] is not None else None,
            expected_sha256=str(r[15]) if r[15] is not None else None,
            actual_size_bytes=int(r[16]) if r[16] is not None else None,
            actual_sha256=str(r[17]) if r[17] is not None else None,
            blob_encryption_key_version=int(r[18]) if r[18] is not None else None,
            extracted_text=str(r[19]) if r[19] is not None else None,
            character_count=int(r[20]) if r[20] is not None else None,
            page_count=int(r[21]) if r[21] is not None else None,
            extraction_status=str(r[22]) if r[22] is not None else None,
            warnings=list(json.loads(str(r[23]))) if r[23] is not None else [],
            extraction_metadata=dict(json.loads(str(r[24]))) if r[24] is not None else None,
            error_code=str(r[25]) if r[25] is not None else None,
            error_message=str(r[26]) if r[26] is not None else None,
            upload_intent_expires_at=str(r[27]) if r[27] is not None else None,
            verified_at=str(r[28]) if r[28] is not None else None,
            processed_at=str(r[29]) if r[29] is not None else None,
            deleted_at=str(r[30]) if r[30] is not None else None,
            created_at=str(r[31]),
            updated_at=str(r[32]),
        )
