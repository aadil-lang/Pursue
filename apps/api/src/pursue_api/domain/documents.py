"""Private document upload, verification, encryption, presigned download, and cleanup orchestration."""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import tempfile
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pursue_api.core.exceptions import (
    DomainValidationError,
    EmptyFileError,
    FileTooLargeError,
    ObjectNotFoundError,
    ObjectStorageUnavailableError,
    PersistenceError,
    ResourceNotFoundError,
    UploadIntentExpiredError,
)
from pursue_api.core.principal import (
    TrustedTenantPrincipal,
    get_current_trusted_principal,
)
from pursue_api.domain.resumes import (
    ResumeDocumentType,
    ResumeExtractionResult,
    ResumeIngestionService,
    detect_document_type,
    sanitize_filename,
)
from pursue_api.integrations.storage.base import (
    ObjectStorageProvider,
    PresignedDownloadInstruction,
    PresignedUploadInstruction,
)
from pursue_api.persistence.document_repository import (
    DocumentAssetRecord,
    DocumentKind,
    DocumentRepository,
)
from pursue_api.persistence.encryption import EnvelopeEncryptionService

logger = logging.getLogger("pursue_api.domain.documents")

_CANONICAL_MIME_BY_DOC_TYPE: dict[ResumeDocumentType, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

_EXPORT_DOC_SPEC: dict[str, tuple[DocumentKind, str]] = {
    "pdf": ("application_export_pdf", "application/pdf"),
    "docx": (
        "application_export_docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    "markdown": ("application_export_markdown", "text/markdown; charset=utf-8"),
}

_BLOB_PURPOSE_RESUME = "candidate_document_blob"
_BLOB_PURPOSE_EXPORT = "application_export_blob"


def _normalize_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
        raise DomainValidationError(
            "expected_sha256 must be a valid 64-character hexadecimal SHA-256 digest.",
            code="invalid_sha256",
        )
    return cleaned


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _blob_purpose_for_kind(kind: DocumentKind) -> str:
    if kind == "resume_source":
        return _BLOB_PURPOSE_RESUME
    return _BLOB_PURPOSE_EXPORT


@dataclass(frozen=True, slots=True)
class UploadIntentResult:
    """Created document metadata paired with short-lived direct upload instructions."""

    document: DocumentAssetRecord
    upload: PresignedUploadInstruction


@dataclass(frozen=True, slots=True)
class DocumentDownloadResult:
    """Short-lived authorized download instruction with document metadata."""

    document: DocumentAssetRecord
    download: PresignedDownloadInstruction
    expires_in_seconds: int


@dataclass(frozen=True, slots=True)
class DocumentCleanupReport:
    """Summary of expired intents, ephemeral keys, and deleted blobs reconciled."""

    expired_intents: int = 0
    cleaned_staging_objects: int = 0
    cleaned_ephemeral_downloads: int = 0
    cleaned_deleted_objects: int = 0


class DocumentStorageService:
    """Coordinates private object storage, content verification, P2-02 encryption, and cleanup."""

    def __init__(
        self,
        *,
        repository: DocumentRepository,
        storage_provider: ObjectStorageProvider | None,
        resume_service: ResumeIngestionService,
        envelope_service: EnvelopeEncryptionService | None = None,
        bucket_name: str = "local",
        max_upload_size_bytes: int = 10 * 1024 * 1024,
        presign_ttl_seconds: int = 180,
        download_ttl_seconds: int = 120,
        temp_dir: str | None = None,
        validate_profile_owner: Callable[[str, str], None] | None = None,
        validate_export_download_allowed: Callable[[DocumentAssetRecord], None] | None = None,
    ) -> None:
        self._repository = repository
        self._storage = storage_provider
        self._resume_service = resume_service
        self._envelope_service = envelope_service
        self._bucket_name = bucket_name
        self._max_upload_size_bytes = max_upload_size_bytes
        self._presign_ttl_seconds = presign_ttl_seconds
        self._download_ttl_seconds = download_ttl_seconds
        self._temp_dir = temp_dir
        self._validate_profile_owner = validate_profile_owner
        self._validate_export_download_allowed = validate_export_download_allowed

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @property
    def storage_provider(self) -> ObjectStorageProvider | None:
        return self._storage

    @property
    def presigned_supported(self) -> bool:
        return self._storage is not None and self._storage.supports_presigned_urls

    @property
    def max_upload_size_bytes(self) -> int:
        return self._max_upload_size_bytes

    @property
    def presign_ttl_seconds(self) -> int:
        return self._presign_ttl_seconds

    @property
    def download_ttl_seconds(self) -> int:
        return self._download_ttl_seconds

    def _require_storage(self) -> ObjectStorageProvider:
        if self._storage is None:
            raise ObjectStorageUnavailableError(
                "Private object storage is not configured for this runtime."
            )
        return self._storage

    def _resolve_principal(
        self, owner_id: str, principal: TrustedTenantPrincipal | None
    ) -> TrustedTenantPrincipal | None:
        resolved = principal or get_current_trusted_principal()
        if resolved is not None and str(resolved.tenant_id) != owner_id:
            raise ResourceNotFoundError("Document asset not found.")
        return resolved

    def _require_encryption_when_hosted(
        self, storage: ObjectStorageProvider, principal: TrustedTenantPrincipal | None
    ) -> TrustedTenantPrincipal | None:
        if storage.provider_name == "vercel_blob":
            if self._envelope_service is None or principal is None:
                raise PersistenceError(
                    "Tenant envelope encryption and trusted principal are required for hosted object storage.",
                    code="encryption_required",
                )
        return principal

    def _encrypt_and_store_blob(
        self,
        *,
        storage: ObjectStorageProvider,
        resolved_principal: TrustedTenantPrincipal | None,
        owner_id: str,
        doc_id: str,
        document_kind: DocumentKind,
        content_type: str,
        raw_bytes: bytes,
    ) -> tuple[str, int | None]:
        """Encrypt document bytes under the tenant DEK and store ciphertext privately."""
        permanent_key = f"v1/enc/{owner_id}/{doc_id}/{secrets.token_hex(12)}.enc"
        blob_kv: int | None = None
        blob_payload = raw_bytes
        blob_content_type = content_type

        if self._envelope_service is not None:
            if resolved_principal is None:
                raise PersistenceError(
                    "Trusted tenant principal is required to encrypt document blobs.",
                    code="encryption_required",
                )
            encrypted_blob, blob_meta = self._envelope_service.encrypt_bytes(
                resolved_principal,
                table_name="document_assets",
                record_id=doc_id,
                purpose=_blob_purpose_for_kind(document_kind),
                plaintext=raw_bytes,
            )
            blob_payload = encrypted_blob
            blob_kv = blob_meta.key_version
            blob_content_type = "application/octet-stream"
        elif storage.provider_name == "vercel_blob":
            raise PersistenceError(
                "Hosted Vercel Blob object storage requires P2-02 envelope encryption.",
                code="encryption_required",
            )

        storage.put_object(
            permanent_key,
            blob_payload,
            content_type=blob_content_type,
        )
        return permanent_key, blob_kv

    async def upload_and_extract_document(
        self,
        *,
        owner_id: str,
        raw_filename: str | None,
        content_type: str | None,
        chunks: AsyncIterator[bytes],
        profile_id: str | None = None,
        document_kind: DocumentKind = "resume_source",
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        """Stream an upload bounded by max_upload_size_bytes, extract text, encrypt, and archive privately."""
        storage = self._require_storage()
        resolved_principal = self._resolve_principal(owner_id, principal)
        self._require_encryption_when_hosted(storage, resolved_principal)

        if profile_id is not None and self._validate_profile_owner is not None:
            self._validate_profile_owner(profile_id, owner_id)

        if document_kind != "resume_source":
            raise DomainValidationError(
                "Direct browser uploads are only supported for candidate resume documents.",
                code="unsupported_document_kind",
            )

        safe_filename = sanitize_filename(raw_filename)
        doc_type = detect_document_type(safe_filename, content_type)
        canonical_content_type = _CANONICAL_MIME_BY_DOC_TYPE[doc_type]
        doc_id = str(uuid.uuid4())

        if self._temp_dir is not None:
            Path(self._temp_dir).mkdir(parents=True, exist_ok=True)
        temp_fd, temp_path_str = tempfile.mkstemp(
            prefix="pursue_upload_",
            suffix=f".{doc_type}",
            dir=self._temp_dir,
        )
        temp_path = Path(temp_path_str)
        total_bytes = 0
        sha_hasher = hashlib.sha256()

        try:
            with os.fdopen(temp_fd, "wb") as handle:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > self._max_upload_size_bytes:
                        raise FileTooLargeError(self._max_upload_size_bytes)
                    sha_hasher.update(chunk)
                    handle.write(chunk)

            if total_bytes <= 0:
                raise EmptyFileError()

            extraction: ResumeExtractionResult = self._resume_service.extract_from_path(
                file_path=temp_path,
                filename=safe_filename,
                doc_type=doc_type,
                total_bytes=total_bytes,
                extraction_id=doc_id,
            )
            raw_bytes = temp_path.read_bytes()
            actual_sha = sha_hasher.hexdigest()

            permanent_key, blob_kv = self._encrypt_and_store_blob(
                storage=storage,
                resolved_principal=resolved_principal,
                owner_id=owner_id,
                doc_id=doc_id,
                document_kind=document_kind,
                content_type=canonical_content_type,
                raw_bytes=raw_bytes,
            )
            now_iso = self._now().isoformat()
            record = DocumentAssetRecord(
                document_id=doc_id,
                owner_id=owner_id,
                profile_id=profile_id,
                prep_id=None,
                document_kind=document_kind,
                storage_provider=storage.provider_name,
                storage_bucket="vercel-blob" if storage.provider_name == "vercel_blob" else self._bucket_name,
                staging_object_key=None,
                encrypted_object_key=permanent_key,
                ephemeral_download_key=None,
                ephemeral_download_expires_at=None,
                upload_state="processed",
                content_type=canonical_content_type,
                original_filename=safe_filename,
                expected_size_bytes=total_bytes,
                expected_sha256=actual_sha,
                actual_size_bytes=total_bytes,
                actual_sha256=actual_sha,
                blob_encryption_key_version=blob_kv,
                extracted_text=extraction.extracted_text,
                character_count=extraction.character_count,
                page_count=extraction.page_count,
                extraction_status=extraction.status,
                warnings=list(extraction.warnings),
                extraction_metadata=(
                    asdict(extraction.metadata) if extraction.metadata is not None else None
                ),
                error_code=None,
                error_message=None,
                upload_intent_expires_at=None,
                verified_at=now_iso,
                processed_at=now_iso,
                created_at=now_iso,
                updated_at=now_iso,
            )
            try:
                saved = self._repository.create_document(record, principal=resolved_principal)
            except Exception:
                self._safe_delete_storage_key(storage, permanent_key)
                raise

            logger.info(
                "Private document uploaded, verified, extracted, encrypted, and archived.",
                extra={
                    "document_id": saved.document_id,
                    "actual_size_bytes": total_bytes,
                    "extraction_status": saved.extraction_status,
                },
            )
            return saved
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def create_upload_intent(
        self,
        *,
        owner_id: str,
        filename: str,
        content_type: str | None,
        declared_size_bytes: int | None = None,
        expected_sha256: str | None = None,
        profile_id: str | None = None,
        document_kind: DocumentKind = "resume_source",
        principal: TrustedTenantPrincipal | None = None,
    ) -> UploadIntentResult:
        """Issue a short-lived presigned upload URL for a validated document intent."""
        storage = self._require_storage()
        if not storage.supports_presigned_urls:
            raise ObjectStorageUnavailableError(
                "Direct presigned uploads are not enabled for this storage backend."
            )
        resolved_principal = self._resolve_principal(owner_id, principal)
        self._require_encryption_when_hosted(storage, resolved_principal)

        if profile_id is not None and self._validate_profile_owner is not None:
            self._validate_profile_owner(profile_id, owner_id)

        if document_kind != "resume_source":
            raise DomainValidationError(
                "Direct browser uploads are only supported for candidate resume documents.",
                code="unsupported_document_kind",
            )

        safe_filename = sanitize_filename(filename)
        doc_type = detect_document_type(safe_filename, content_type)
        canonical_content_type = _CANONICAL_MIME_BY_DOC_TYPE[doc_type]

        if declared_size_bytes is not None:
            if declared_size_bytes <= 0:
                raise EmptyFileError()
            if declared_size_bytes > self._max_upload_size_bytes:
                raise FileTooLargeError(self._max_upload_size_bytes)

        normalized_sha = _normalize_sha256(expected_sha256)
        doc_id = str(uuid.uuid4())
        nonce = secrets.token_hex(12)
        staging_key = f"v1/stg/{owner_id}/{doc_id}/{nonce}"
        now = self._now()
        now_iso = now.isoformat()
        expires_at = (now + timedelta(seconds=self._presign_ttl_seconds)).isoformat()

        record = DocumentAssetRecord(
            document_id=doc_id,
            owner_id=owner_id,
            profile_id=profile_id,
            prep_id=None,
            document_kind=document_kind,
            storage_provider=storage.provider_name,
            storage_bucket=self._bucket_name,
            staging_object_key=staging_key,
            encrypted_object_key=None,
            ephemeral_download_key=None,
            ephemeral_download_expires_at=None,
            upload_state="pending_upload",
            content_type=canonical_content_type,
            original_filename=safe_filename,
            expected_size_bytes=declared_size_bytes,
            expected_sha256=normalized_sha,
            actual_size_bytes=None,
            actual_sha256=None,
            blob_encryption_key_version=None,
            upload_intent_expires_at=expires_at,
            created_at=now_iso,
            updated_at=now_iso,
        )
        created = self._repository.create_document(record, principal=resolved_principal)
        upload = storage.generate_presigned_upload(
            object_key=staging_key,
            content_type=canonical_content_type,
            max_size_bytes=self._max_upload_size_bytes,
            expires_in_seconds=self._presign_ttl_seconds,
        )
        logger.info(
            "Issued private document upload intent.",
            extra={
                "document_id": doc_id,
                "document_kind": document_kind,
                "storage_provider": storage.provider_name,
                "expires_in_seconds": self._presign_ttl_seconds,
            },
        )
        return UploadIntentResult(document=created, upload=upload)

    def _safe_delete_storage_key(
        self, storage: ObjectStorageProvider, key: str | None
    ) -> bool:
        if not key:
            return False
        try:
            storage.delete_object(key)
            return True
        except Exception as exc:
            logger.warning(
                "Failed to remove staging/temporary object from storage.",
                extra={"error_type": type(exc).__name__},
            )
            return False

    def _mark_failed(
        self,
        record: DocumentAssetRecord,
        *,
        storage: ObjectStorageProvider,
        code: str,
        message: str,
        principal: TrustedTenantPrincipal | None,
    ) -> DocumentAssetRecord:
        self._safe_delete_storage_key(storage, record.staging_object_key)
        failed = replace(
            record,
            staging_object_key=None,
            upload_state="failed",
            error_code=code,
            error_message=message,
            updated_at=self._now().isoformat(),
        )
        return self._repository.update_document(failed, principal=principal)

    def complete_upload(
        self,
        *,
        document_id: str,
        owner_id: str,
        declared_size_bytes: int | None = None,
        declared_sha256: str | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        """Verify an uploaded staging object, extract text, encrypt blob at rest, and purge staging."""
        storage = self._require_storage()
        resolved_principal = self._resolve_principal(owner_id, principal)
        record = self._repository.get_document(
            document_id, owner_id=owner_id, principal=resolved_principal
        )
        if record is None or record.upload_state == "deleted":
            raise ResourceNotFoundError("Document asset not found.")

        # Idempotent retry for already-processed uploads.
        if record.upload_state == "processed":
            return record

        if record.upload_state == "expired":
            raise UploadIntentExpiredError()

        if record.upload_state == "failed":
            raise DomainValidationError(
                record.error_message or "Document upload verification failed.",
                code=record.error_code or "upload_verification_failed",
            )

        now = self._now()
        expires_dt = _parse_iso(record.upload_intent_expires_at)
        if expires_dt is not None and now > expires_dt:
            self._safe_delete_storage_key(storage, record.staging_object_key)
            self._repository.update_document(
                replace(
                    record,
                    staging_object_key=None,
                    upload_state="expired",
                    error_code="upload_intent_expired",
                    error_message="Upload intent expired before completion.",
                    updated_at=now.isoformat(),
                ),
                principal=resolved_principal,
            )
            raise UploadIntentExpiredError()

        if not record.staging_object_key:
            raise DomainValidationError(
                "No active staging object key exists for this document.",
                code="missing_staging_object",
            )

        normalized_declared_sha = _normalize_sha256(declared_sha256)
        head = storage.head_object(record.staging_object_key)
        if head is None:
            raise ObjectNotFoundError(
                "Uploaded object was not found in private staging storage."
            )
        if head.size_bytes <= 0:
            self._mark_failed(
                record,
                storage=storage,
                code="empty_file",
                message="Uploaded file cannot be empty.",
                principal=resolved_principal,
            )
            raise EmptyFileError()
        if head.size_bytes > self._max_upload_size_bytes:
            self._mark_failed(
                record,
                storage=storage,
                code="file_too_large",
                message="Uploaded file exceeds the maximum allowed size.",
                principal=resolved_principal,
            )
            raise FileTooLargeError(self._max_upload_size_bytes)

        expected_size = record.expected_size_bytes or declared_size_bytes
        if expected_size is not None and head.size_bytes != expected_size:
            self._mark_failed(
                record,
                storage=storage,
                code="size_mismatch",
                message="Uploaded object byte size does not match declared upload size.",
                principal=resolved_principal,
            )
            raise DomainValidationError(
                "Uploaded object byte size does not match declared upload size.",
                code="size_mismatch",
            )

        doc_type = detect_document_type(record.original_filename, record.content_type)
        if self._temp_dir is not None:
            Path(self._temp_dir).mkdir(parents=True, exist_ok=True)
        temp_fd, temp_path_str = tempfile.mkstemp(
            prefix="pursue_doc_",
            suffix=f".{doc_type}",
            dir=self._temp_dir,
        )
        os.close(temp_fd)
        temp_path = Path(temp_path_str)

        try:
            storage.get_object_to_path(
                record.staging_object_key,
                temp_path,
                max_bytes=self._max_upload_size_bytes,
            )
            raw_bytes = temp_path.read_bytes()
            actual_size = len(raw_bytes)
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()

            for expected_sha in (record.expected_sha256, normalized_declared_sha):
                if expected_sha is not None and actual_sha != expected_sha:
                    self._mark_failed(
                        record,
                        storage=storage,
                        code="checksum_mismatch",
                        message="Uploaded file SHA-256 digest does not match expected checksum.",
                        principal=resolved_principal,
                    )
                    raise DomainValidationError(
                        "Uploaded file SHA-256 digest does not match expected checksum.",
                        code="checksum_mismatch",
                    )

            verified_at = self._now().isoformat()
            processing_record = self._repository.update_document(
                replace(
                    record,
                    upload_state="processing",
                    actual_size_bytes=actual_size,
                    actual_sha256=actual_sha,
                    verified_at=verified_at,
                    updated_at=verified_at,
                ),
                principal=resolved_principal,
            )

            try:
                extraction: ResumeExtractionResult = self._resume_service.extract_from_path(
                    file_path=temp_path,
                    filename=record.original_filename,
                    doc_type=doc_type,
                    total_bytes=actual_size,
                    extraction_id=record.document_id,
                )
            except Exception as exc:
                err_code = getattr(exc, "code", "extraction_failed")
                err_msg = getattr(exc, "message", str(exc))
                self._mark_failed(
                    processing_record,
                    storage=storage,
                    code=str(err_code),
                    message=str(err_msg),
                    principal=resolved_principal,
                )
                raise

            permanent_key, blob_kv = self._encrypt_and_store_blob(
                storage=storage,
                resolved_principal=resolved_principal,
                owner_id=owner_id,
                doc_id=record.document_id,
                document_kind=record.document_kind,
                content_type=record.content_type,
                raw_bytes=raw_bytes,
            )
            self._safe_delete_storage_key(storage, record.staging_object_key)

            processed_at = self._now().isoformat()
            completed = replace(
                processing_record,
                staging_object_key=None,
                encrypted_object_key=permanent_key,
                upload_state="processed",
                blob_encryption_key_version=blob_kv,
                extracted_text=extraction.extracted_text,
                character_count=extraction.character_count,
                page_count=extraction.page_count,
                extraction_status=extraction.status,
                warnings=list(extraction.warnings),
                extraction_metadata=(
                    asdict(extraction.metadata) if extraction.metadata is not None else None
                ),
                error_code=None,
                error_message=None,
                processed_at=processed_at,
                updated_at=processed_at,
            )
            saved = self._repository.update_document(
                completed, principal=resolved_principal
            )
            logger.info(
                "Private document verified, extracted, encrypted, and archived.",
                extra={
                    "document_id": saved.document_id,
                    "actual_size_bytes": actual_size,
                    "extraction_status": saved.extraction_status,
                },
            )
            return saved
        finally:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def store_approved_export(
        self,
        *,
        owner_id: str,
        prep_id: str,
        profile_id: str | None,
        export_format: str,
        filename: str,
        raw_bytes: bytes,
        sha256_hex: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord | None:
        """Persist a candidate-approved export encrypted at rest when object storage is enabled."""
        if self._storage is None:
            return None
        storage = self._storage
        resolved_principal = self._resolve_principal(owner_id, principal)
        spec = _EXPORT_DOC_SPEC.get(export_format)
        if spec is None:
            raise DomainValidationError(
                f"Unsupported export format: {export_format!r}",
                code="unsupported_export_format",
            )
        doc_kind, content_type = spec
        doc_id = str(uuid.uuid4())
        permanent_key, blob_kv = self._encrypt_and_store_blob(
            storage=storage,
            resolved_principal=resolved_principal,
            owner_id=owner_id,
            doc_id=doc_id,
            document_kind=doc_kind,
            content_type=content_type,
            raw_bytes=raw_bytes,
        )
        now_iso = self._now().isoformat()
        record = DocumentAssetRecord(
            document_id=doc_id,
            owner_id=owner_id,
            profile_id=profile_id,
            prep_id=prep_id,
            document_kind=doc_kind,
            storage_provider=storage.provider_name,
            storage_bucket="vercel-blob" if storage.provider_name == "vercel_blob" else self._bucket_name,
            staging_object_key=None,
            encrypted_object_key=permanent_key,
            ephemeral_download_key=None,
            ephemeral_download_expires_at=None,
            upload_state="processed",
            content_type=content_type,
            original_filename=sanitize_filename(filename),
            expected_size_bytes=len(raw_bytes),
            expected_sha256=sha256_hex,
            actual_size_bytes=len(raw_bytes),
            actual_sha256=sha256_hex,
            blob_encryption_key_version=blob_kv,
            verified_at=now_iso,
            processed_at=now_iso,
            created_at=now_iso,
            updated_at=now_iso,
        )
        return self._repository.create_document(record, principal=resolved_principal)

    def _load_decrypted_document(
        self,
        *,
        document_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None,
    ) -> tuple[ObjectStorageProvider, DocumentAssetRecord, bytes]:
        storage = self._require_storage()
        resolved_principal = self._resolve_principal(owner_id, principal)
        record = self._repository.get_document(
            document_id, owner_id=owner_id, principal=resolved_principal
        )
        if record is None or record.upload_state == "deleted":
            raise ResourceNotFoundError("Document asset not found.")
        if record.upload_state != "processed" or not record.encrypted_object_key:
            raise DomainValidationError(
                "Document is not verified and ready for download.",
                code="document_not_ready",
            )
        if (
            record.document_kind.startswith("application_export_")
            and self._validate_export_download_allowed is not None
        ):
            self._validate_export_download_allowed(record)

        envelope_max_bytes = (
            max(
                self._max_upload_size_bytes,
                int(((record.actual_size_bytes or self._max_upload_size_bytes) * 4) // 3),
            )
            + 65536
        )
        stored_bytes = storage.get_object_bytes(
            record.encrypted_object_key,
            max_bytes=envelope_max_bytes,
        )
        if record.blob_encryption_key_version is not None or self._envelope_service is not None:
            if self._envelope_service is None or resolved_principal is None:
                raise PersistenceError(
                    "Tenant envelope decryption is unavailable for this encrypted document.",
                    code="decryption_unavailable",
                )
            plaintext, blob_meta = self._envelope_service.decrypt_bytes(
                resolved_principal,
                table_name="document_assets",
                record_id=record.document_id,
                purpose=_blob_purpose_for_kind(record.document_kind),
                envelope_bytes=stored_bytes,
            )
            if (
                record.blob_encryption_key_version is not None
                and blob_meta.key_version != record.blob_encryption_key_version
            ):
                raise PersistenceError(
                    "Document blob encryption key version mismatch.",
                    code="payload_decryption_error",
                )
            return storage, record, plaintext

        if storage.provider_name == "vercel_blob":
            raise PersistenceError(
                "Unencrypted hosted object downloads are forbidden.",
                code="encryption_required",
            )
        return storage, record, stored_bytes

    def get_download_url(
        self,
        *,
        document_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentDownloadResult:
        """Decrypt the stored archive under active tenant DEK/KMS and mint a short-lived GET URL."""
        storage, record, plaintext = self._load_decrypted_document(
            document_id=document_id,
            owner_id=owner_id,
            principal=principal,
        )
        if not storage.supports_presigned_urls:
            raise ObjectStorageUnavailableError(
                "Presigned download URLs are not enabled for this storage backend."
            )

        resolved_principal = self._resolve_principal(owner_id, principal)
        self._safe_delete_storage_key(storage, record.ephemeral_download_key)

        dl_key = f"v1/dl/{owner_id}/{record.document_id}/{secrets.token_hex(12)}"
        storage.put_object(
            dl_key,
            plaintext,
            content_type=record.content_type,
        )
        now = self._now()
        dl_expires_at = (
            now + timedelta(seconds=self._download_ttl_seconds)
        ).isoformat()
        updated = self._repository.update_document(
            replace(
                record,
                ephemeral_download_key=dl_key,
                ephemeral_download_expires_at=dl_expires_at,
                updated_at=now.isoformat(),
            ),
            principal=resolved_principal,
        )
        instruction = storage.generate_presigned_download(
            object_key=dl_key,
            filename=sanitize_filename(record.original_filename),
            content_type=record.content_type,
            expires_in_seconds=self._download_ttl_seconds,
        )
        return DocumentDownloadResult(
            document=updated,
            download=instruction,
            expires_in_seconds=self._download_ttl_seconds,
        )

    def get_download_bytes(
        self,
        *,
        document_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> tuple[DocumentAssetRecord, bytes]:
        """Return decrypted document bytes for authenticated direct download."""
        _, record, plaintext = self._load_decrypted_document(
            document_id=document_id,
            owner_id=owner_id,
            principal=principal,
        )
        return record, plaintext

    def get_document(
        self,
        *,
        document_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        resolved_principal = self._resolve_principal(owner_id, principal)
        record = self._repository.get_document(
            document_id, owner_id=owner_id, principal=resolved_principal
        )
        if record is None or record.upload_state == "deleted":
            raise ResourceNotFoundError("Document asset not found.")
        return record

    def list_documents(
        self,
        *,
        owner_id: str,
        profile_id: str | None = None,
        document_kind: DocumentKind | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> list[DocumentAssetRecord]:
        resolved_principal = self._resolve_principal(owner_id, principal)
        return self._repository.list_documents(
            owner_id=owner_id,
            profile_id=profile_id,
            document_kind=document_kind,
            include_deleted=False,
            principal=resolved_principal,
        )

    def delete_document(
        self,
        *,
        document_id: str,
        owner_id: str,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentAssetRecord:
        """Delete a tenant's document objects and mark the asset deleted."""
        storage = self._storage
        resolved_principal = self._resolve_principal(owner_id, principal)
        record = self._repository.get_document(
            document_id, owner_id=owner_id, principal=resolved_principal
        )
        if record is None or record.upload_state == "deleted":
            raise ResourceNotFoundError("Document asset not found.")

        if storage is not None:
            self._safe_delete_storage_key(storage, record.staging_object_key)
            self._safe_delete_storage_key(storage, record.encrypted_object_key)
            self._safe_delete_storage_key(storage, record.ephemeral_download_key)

        now_iso = self._now().isoformat()
        deleted = self._repository.update_document(
            replace(
                record,
                staging_object_key=None,
                encrypted_object_key=None,
                ephemeral_download_key=None,
                ephemeral_download_expires_at=None,
                upload_state="deleted",
                extracted_text=None,
                deleted_at=now_iso,
                updated_at=now_iso,
            ),
            principal=resolved_principal,
        )
        return deleted

    def cleanup_abandoned_documents(
        self,
        *,
        owner_id: str,
        now_override: datetime | None = None,
        principal: TrustedTenantPrincipal | None = None,
    ) -> DocumentCleanupReport:
        """Reconcile expired upload intents, orphaned staging keys, and expired download keys."""
        storage = self._require_storage()
        resolved_principal = self._resolve_principal(owner_id, principal)
        now = now_override or self._now()
        now_iso = now.isoformat()
        candidates = self._repository.list_cleanup_candidates(
            owner_id=owner_id,
            now_iso=now_iso,
            principal=resolved_principal,
        )

        expired_intents = 0
        cleaned_staging = 0
        cleaned_ephemeral = 0
        cleaned_deleted = 0

        for item in candidates:
            updated_item = item
            changed = False

            intent_exp = _parse_iso(item.upload_intent_expires_at)
            if (
                item.upload_state in ("pending_upload", "uploaded")
                and intent_exp is not None
                and intent_exp <= now
            ):
                if self._safe_delete_storage_key(storage, item.staging_object_key):
                    cleaned_staging += 1
                updated_item = replace(
                    updated_item,
                    staging_object_key=None,
                    upload_state="expired",
                    error_code=item.error_code or "upload_intent_expired",
                    error_message=item.error_message or "Upload intent expired.",
                    updated_at=now_iso,
                )
                expired_intents += 1
                changed = True

            if (
                updated_item.staging_object_key is not None
                and updated_item.upload_state in ("processed", "failed", "expired", "deleted")
            ):
                if self._safe_delete_storage_key(storage, updated_item.staging_object_key):
                    cleaned_staging += 1
                updated_item = replace(
                    updated_item,
                    staging_object_key=None,
                    updated_at=now_iso,
                )
                changed = True

            dl_exp = _parse_iso(updated_item.ephemeral_download_expires_at)
            if (
                updated_item.ephemeral_download_key is not None
                and dl_exp is not None
                and dl_exp <= now
            ):
                if self._safe_delete_storage_key(storage, updated_item.ephemeral_download_key):
                    cleaned_ephemeral += 1
                updated_item = replace(
                    updated_item,
                    ephemeral_download_key=None,
                    ephemeral_download_expires_at=None,
                    updated_at=now_iso,
                )
                changed = True

            if (
                updated_item.upload_state == "deleted"
                and updated_item.encrypted_object_key is not None
            ):
                if self._safe_delete_storage_key(storage, updated_item.encrypted_object_key):
                    cleaned_deleted += 1
                updated_item = replace(
                    updated_item,
                    encrypted_object_key=None,
                    updated_at=now_iso,
                )
                changed = True

            if changed:
                self._repository.update_document(updated_item, principal=resolved_principal)

        return DocumentCleanupReport(
            expired_intents=expired_intents,
            cleaned_staging_objects=cleaned_staging,
            cleaned_ephemeral_downloads=cleaned_ephemeral,
            cleaned_deleted_objects=cleaned_deleted,
        )
