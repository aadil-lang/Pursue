"""Hosted PostgreSQL repository for private document_assets metadata (RLS + AES-256-GCM)."""

from __future__ import annotations

from typing import Any

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.persistence.document_repository import (
    DocumentAssetRecord,
    DocumentKind,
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

_DOCUMENT_PAYLOAD_PURPOSE = "document_asset_metadata"


def _sensitive_payload(record: DocumentAssetRecord) -> dict[str, Any]:
    return {
        "original_filename": record.original_filename,
        "extracted_text": record.extracted_text,
        "character_count": record.character_count,
        "page_count": record.page_count,
        "extraction_status": record.extraction_status,
        "warnings": list(record.warnings),
        "extraction_metadata": record.extraction_metadata,
        "error_code": record.error_code,
        "error_message": record.error_message,
    }


class PostgresDocumentRepository(PostgresTenantRepositoryBase):
    """Tenant-isolated PostgreSQL repository storing sensitive document metadata encrypted."""

    def create_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=record.owner_id)
        doc_uuid = parse_uuid(record.document_id, resource="Document asset")
        with self._storage.tenant_transaction(resolved) as conn:
            self._ensure_initial_key_for_new_candidate(resolved, conn)
            ciphertext, key_version = self._encrypt_payload(
                resolved,
                conn,
                table_name="document_assets",
                record_id=doc_uuid,
                purpose=_DOCUMENT_PAYLOAD_PURPOSE,
                payload=_sensitive_payload(record),
            )
            conn.execute(
                """
                INSERT INTO document_assets (
                    id, tenant_id, profile_id, prep_id, document_kind,
                    storage_provider, storage_bucket,
                    staging_object_key, encrypted_object_key,
                    ephemeral_download_key, ephemeral_download_expires_at,
                    upload_state, content_type,
                    expected_size_bytes, expected_sha256,
                    actual_size_bytes, actual_sha256,
                    blob_encryption_key_version,
                    encrypted_payload, encryption_key_version,
                    upload_intent_expires_at, verified_at, processed_at, deleted_at,
                    created_at, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s,
                    %s,
                    %s, %s,
                    %s, %s, %s, %s,
                    %s, %s
                );
                """,
                (
                    doc_uuid,
                    resolved.tenant_id,
                    parse_optional_uuid(record.profile_id, resource="Candidate profile"),
                    parse_optional_uuid(record.prep_id, resource="Application preparation"),
                    record.document_kind,
                    record.storage_provider,
                    record.storage_bucket,
                    record.staging_object_key,
                    record.encrypted_object_key,
                    record.ephemeral_download_key,
                    optional_iso_to_dt(record.ephemeral_download_expires_at),
                    record.upload_state,
                    record.content_type,
                    record.expected_size_bytes,
                    record.expected_sha256,
                    record.actual_size_bytes,
                    record.actual_sha256,
                    record.blob_encryption_key_version,
                    ciphertext,
                    key_version,
                    optional_iso_to_dt(record.upload_intent_expires_at),
                    optional_iso_to_dt(record.verified_at),
                    optional_iso_to_dt(record.processed_at),
                    optional_iso_to_dt(record.deleted_at),
                    iso_to_dt(record.created_at),
                    iso_to_dt(record.updated_at),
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
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        try:
            doc_uuid = parse_uuid(document_id, resource="Document asset")
        except ResourceNotFoundError:
            return None
        with self._storage.tenant_transaction(resolved) as conn:
            row = conn.execute(
                "SELECT * FROM document_assets WHERE id = %s;",
                (doc_uuid,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_record(resolved, conn, row)

    def list_documents(
        self,
        *,
        owner_id: str,
        profile_id: str | None = None,
        document_kind: DocumentKind | None = None,
        include_deleted: bool = False,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        clauses: list[str] = ["1=1"]
        params: list[Any] = []
        if profile_id is not None:
            try:
                clauses.append("profile_id = %s")
                params.append(parse_uuid(profile_id, resource="Candidate profile"))
            except ResourceNotFoundError:
                return []
        if document_kind is not None:
            clauses.append("document_kind = %s")
            params.append(document_kind)
        if not include_deleted:
            clauses.append("upload_state != 'deleted'")
        sql = f"""
            SELECT * FROM document_assets
            WHERE {' AND '.join(clauses)}
            ORDER BY created_at DESC, id DESC;
        """
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [self._row_to_record(resolved, conn, row) for row in rows]

    def update_document(
        self,
        record: DocumentAssetRecord,
        *,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=record.owner_id)
        doc_uuid = parse_uuid(record.document_id, resource="Document asset")
        with self._storage.tenant_transaction(resolved) as conn:
            ciphertext, key_version = self._encrypt_payload(
                resolved,
                conn,
                table_name="document_assets",
                record_id=doc_uuid,
                purpose=_DOCUMENT_PAYLOAD_PURPOSE,
                payload=_sensitive_payload(record),
            )
            cur = conn.execute(
                """
                UPDATE document_assets SET
                    profile_id = %s,
                    prep_id = %s,
                    staging_object_key = %s,
                    encrypted_object_key = %s,
                    ephemeral_download_key = %s,
                    ephemeral_download_expires_at = %s,
                    upload_state = %s,
                    actual_size_bytes = %s,
                    actual_sha256 = %s,
                    blob_encryption_key_version = %s,
                    encrypted_payload = %s,
                    encryption_key_version = %s,
                    upload_intent_expires_at = %s,
                    verified_at = %s,
                    processed_at = %s,
                    deleted_at = %s,
                    updated_at = %s
                WHERE id = %s;
                """,
                (
                    parse_optional_uuid(record.profile_id, resource="Candidate profile"),
                    parse_optional_uuid(record.prep_id, resource="Application preparation"),
                    record.staging_object_key,
                    record.encrypted_object_key,
                    record.ephemeral_download_key,
                    optional_iso_to_dt(record.ephemeral_download_expires_at),
                    record.upload_state,
                    record.actual_size_bytes,
                    record.actual_sha256,
                    record.blob_encryption_key_version,
                    ciphertext,
                    key_version,
                    optional_iso_to_dt(record.upload_intent_expires_at),
                    optional_iso_to_dt(record.verified_at),
                    optional_iso_to_dt(record.processed_at),
                    optional_iso_to_dt(record.deleted_at),
                    iso_to_dt(record.updated_at),
                    doc_uuid,
                ),
            )
            if cur.rowcount == 0:
                raise ResourceNotFoundError("Document asset not found.")
        return record

    def list_cleanup_candidates(
        self,
        *,
        owner_id: str,
        now_iso: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        resolved = self._resolve_principal(principal=principal, expected_owner_id=owner_id)
        now_dt = iso_to_dt(now_iso)
        with self._storage.tenant_transaction(resolved) as conn:
            rows = conn.execute(
                """
                SELECT * FROM document_assets
                WHERE (upload_state IN ('pending_upload', 'uploaded') AND upload_intent_expires_at IS NOT NULL AND upload_intent_expires_at <= %s)
                   OR (staging_object_key IS NOT NULL AND upload_state IN ('processed', 'failed', 'expired', 'deleted'))
                   OR (ephemeral_download_key IS NOT NULL AND ephemeral_download_expires_at IS NOT NULL AND ephemeral_download_expires_at <= %s)
                   OR (upload_state = 'deleted' AND encrypted_object_key IS NOT NULL)
                ORDER BY updated_at ASC;
                """,
                (now_dt, now_dt),
            ).fetchall()
            return [self._row_to_record(resolved, conn, row) for row in rows]

    def _row_to_record(
        self,
        resolved: TrustedTenantPrincipal,
        conn: Any,
        row: dict[str, Any],
    ) -> DocumentAssetRecord:
        payload = self._decrypt_payload(
            resolved,
            conn,
            table_name="document_assets",
            record_id=row["id"],
            purpose=_DOCUMENT_PAYLOAD_PURPOSE,
            row=row,
        )
        return DocumentAssetRecord(
            document_id=str(row["id"]),
            owner_id=str(row["tenant_id"]),
            profile_id=str(row["profile_id"]) if row["profile_id"] is not None else None,
            prep_id=str(row["prep_id"]) if row["prep_id"] is not None else None,
            document_kind=row["document_kind"],
            storage_provider=row["storage_provider"],
            storage_bucket=str(row["storage_bucket"]),
            staging_object_key=(
                str(row["staging_object_key"])
                if row["staging_object_key"] is not None
                else None
            ),
            encrypted_object_key=(
                str(row["encrypted_object_key"])
                if row["encrypted_object_key"] is not None
                else None
            ),
            ephemeral_download_key=(
                str(row["ephemeral_download_key"])
                if row["ephemeral_download_key"] is not None
                else None
            ),
            ephemeral_download_expires_at=optional_dt_to_iso(
                row["ephemeral_download_expires_at"]
            ),
            upload_state=row["upload_state"],
            content_type=str(row["content_type"]),
            original_filename=str(payload["original_filename"]),
            expected_size_bytes=(
                int(row["expected_size_bytes"])
                if row["expected_size_bytes"] is not None
                else None
            ),
            expected_sha256=(
                str(row["expected_sha256"]) if row["expected_sha256"] is not None else None
            ),
            actual_size_bytes=(
                int(row["actual_size_bytes"])
                if row["actual_size_bytes"] is not None
                else None
            ),
            actual_sha256=(
                str(row["actual_sha256"]) if row["actual_sha256"] is not None else None
            ),
            blob_encryption_key_version=(
                int(row["blob_encryption_key_version"])
                if row["blob_encryption_key_version"] is not None
                else None
            ),
            extracted_text=(
                str(payload["extracted_text"])
                if payload.get("extracted_text") is not None
                else None
            ),
            character_count=(
                int(payload["character_count"])
                if payload.get("character_count") is not None
                else None
            ),
            page_count=(
                int(payload["page_count"])
                if payload.get("page_count") is not None
                else None
            ),
            extraction_status=(
                str(payload["extraction_status"])
                if payload.get("extraction_status") is not None
                else None
            ),
            warnings=list(payload.get("warnings") or []),
            extraction_metadata=(
                dict(payload["extraction_metadata"])
                if payload.get("extraction_metadata") is not None
                else None
            ),
            error_code=(
                str(payload["error_code"])
                if payload.get("error_code") is not None
                else None
            ),
            error_message=(
                str(payload["error_message"])
                if payload.get("error_message") is not None
                else None
            ),
            upload_intent_expires_at=optional_dt_to_iso(row["upload_intent_expires_at"]),
            verified_at=optional_dt_to_iso(row["verified_at"]),
            processed_at=optional_dt_to_iso(row["processed_at"]),
            deleted_at=optional_dt_to_iso(row["deleted_at"]),
            created_at=dt_to_iso(row["created_at"]),
            updated_at=dt_to_iso(row["updated_at"]),
        )
