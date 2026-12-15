"""Private object storage adapter backed by the official Vercel Blob Python SDK."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from vercel._internal.core.iter_coroutine import iter_coroutine
from vercel._internal.core.session import SyncSdkSession
from vercel.blob._internal.credentials import (
    default_sync_credentials,
    store_from_read_write_token,
)
from vercel.blob._internal.download import SyncBlobDownload, SyncDownloadContext
from vercel.blob._internal.pagination import query_blobs_sync
from vercel.blob._internal.service import get_sync_blob_service
from vercel.blob.errors import (
    BlobCredentialsError,
    BlobError,
    BlobFileTooLargeError,
    BlobNotFoundError,
)
from vercel.blob.models import (
    BlobCredentials,
    CredentialKind,
    SyncBlobCredentialsFactory,
)
from vercel.blob.sync import SyncBlobServiceOptions

from pursue_api.core.exceptions import (
    ConfigurationError,
    FileTooLargeError,
    ObjectNotFoundError,
    ObjectStorageUnavailableError,
)
from pursue_api.integrations.storage.base import (
    ObjectStorageProviderName,
    PresignedDownloadInstruction,
    PresignedUploadInstruction,
    StorageHealth,
    StoredObjectMetadata,
)
from pursue_api.integrations.storage.local import validate_opaque_object_key

logger = logging.getLogger("pursue_api.integrations.storage.vercel_blob")


def _build_credentials_factory(token: str | None) -> SyncBlobCredentialsFactory:
    cleaned = token.strip() if isinstance(token, str) else ""
    if not cleaned:
        return default_sync_credentials

    store_id = store_from_read_write_token(cleaned)
    creds = BlobCredentials(
        token=cleaned,
        store_id=store_id,
        kind=CredentialKind.READ_WRITE,
    )
    return lambda: creds


class VercelBlobObjectStorage:
    """Private Vercel Blob storage adapter enforcing ciphertext-only paths and server-side access."""

    def __init__(
        self,
        *,
        token: str | None = None,
        base_url: str | None = None,
        httpx_client_factory: Callable[[], Any] | None = None,
    ) -> None:
        try:
            self._credentials_factory = _build_credentials_factory(token)
        except BlobCredentialsError as exc:
            raise ConfigurationError("Invalid Vercel Blob read-write token format.") from exc

        options = SyncBlobServiceOptions(
            base_url=base_url,
            credentials_factory=self._credentials_factory,
        )
        self._session = SyncSdkSession(
            service_options={SyncBlobServiceOptions.service_options_key(): options},
            httpx_client_factory=httpx_client_factory,
        )
        self._service = get_sync_blob_service(self._session)

    @property
    def provider_name(self) -> ObjectStorageProviderName:
        return "vercel_blob"

    @property
    def supports_presigned_urls(self) -> bool:
        return False

    def generate_presigned_upload(
        self,
        *,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> PresignedUploadInstruction:
        del object_key, content_type, max_size_bytes, expires_in_seconds
        raise ObjectStorageUnavailableError(
            "Presigned browser uploads are not used with private Vercel Blob storage; "
            "use direct authenticated server upload."
        )

    def generate_presigned_download(
        self,
        *,
        object_key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> PresignedDownloadInstruction:
        del object_key, filename, content_type, expires_in_seconds
        raise ObjectStorageUnavailableError(
            "Presigned download URLs are not exposed for private Vercel Blob storage; "
            "use authenticated streaming download."
        )

    def put_object(
        self,
        object_key: str,
        data: bytes,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> StoredObjectMetadata:
        del content_disposition  # Private blobs are streamed through authenticated routes with headers.
        safe_key = validate_opaque_object_key(object_key)
        try:
            result = iter_coroutine(
                self._service.put(
                    safe_key,
                    bytes(data),
                    access="private",
                    content_type=content_type,
                    add_random_suffix=False,
                    allow_overwrite=False,
                )
            )
        except BlobFileTooLargeError as exc:
            raise FileTooLargeError(len(data)) from exc
        except BlobError as exc:
            logger.warning(
                "Vercel Blob put_object failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to write encrypted object to private Vercel Blob storage."
            ) from None

        return StoredObjectMetadata(
            object_key=result.pathname,
            size_bytes=len(data),
            content_type=result.content_type,
            etag=result.etag,
            last_modified=None,
            server_side_encryption="AES-256-GCM-APP",
        )

    def head_object(self, object_key: str) -> StoredObjectMetadata | None:
        safe_key = validate_opaque_object_key(object_key)
        try:
            meta = iter_coroutine(self._service.head(safe_key))
        except BlobNotFoundError:
            return None
        except BlobError as exc:
            logger.warning(
                "Vercel Blob head_object failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to inspect object metadata in private Vercel Blob storage."
            ) from None

        return StoredObjectMetadata(
            object_key=meta.pathname,
            size_bytes=int(meta.size),
            content_type=meta.content_type,
            etag=meta.etag,
            last_modified=meta.uploaded_at.isoformat() if meta.uploaded_at else None,
            server_side_encryption="AES-256-GCM-APP",
        )

    def list_objects(
        self,
        prefix: str,
        *,
        max_keys: int = 200,
    ) -> list[StoredObjectMetadata]:
        safe_prefix = validate_opaque_object_key(prefix.rstrip("/") or prefix)
        if prefix.endswith("/") and not safe_prefix.endswith("/"):
            safe_prefix = f"{safe_prefix}/"
        bounded = max(1, min(int(max_keys), 1000))
        page_size = min(bounded, 1000)

        results: list[StoredObjectMetadata] = []
        try:
            for item in query_blobs_sync(
                self._service,
                prefix=safe_prefix,
                page_size=page_size,
            ):
                results.append(
                    StoredObjectMetadata(
                        object_key=item.pathname,
                        size_bytes=int(item.size),
                        content_type=None,
                        etag=item.etag,
                        last_modified=item.uploaded_at.isoformat() if item.uploaded_at else None,
                        server_side_encryption="AES-256-GCM-APP",
                    )
                )
                if len(results) >= bounded:
                    break
        except BlobError as exc:
            logger.warning(
                "Vercel Blob list_objects failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to list objects in private Vercel Blob storage."
            ) from None
        return results

    def _iter_bounded_download(self, safe_key: str, *, max_bytes: int) -> Iterator[bytes]:
        def _opener() -> SyncBlobDownload:
            stream, metadata = iter_coroutine(
                self._service.open_download(safe_key, access="private")
            )
            return SyncBlobDownload(
                stream,
                metadata,
                check_session=self._service.check_open,
            )

        total = 0
        with SyncDownloadContext(_opener) as download:
            if download.metadata.size is not None and download.metadata.size > max_bytes:
                raise FileTooLargeError(max_bytes)
            for chunk in download:
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise FileTooLargeError(max_bytes)
                yield chunk

    def get_object_to_path(
        self,
        object_key: str,
        dest_path: Path,
        *,
        max_bytes: int,
    ) -> int:
        safe_key = validate_opaque_object_key(object_key)
        total = 0
        try:
            with dest_path.open("wb") as handle:
                for chunk in self._iter_bounded_download(safe_key, max_bytes=max_bytes):
                    handle.write(chunk)
                    total += len(chunk)
        except BlobNotFoundError as exc:
            dest_path.unlink(missing_ok=True)
            raise ObjectNotFoundError() from exc
        except FileTooLargeError:
            dest_path.unlink(missing_ok=True)
            raise
        except BlobError as exc:
            dest_path.unlink(missing_ok=True)
            logger.warning(
                "Vercel Blob get_object_to_path failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to download object from private Vercel Blob storage."
            ) from None
        return total

    def get_object_bytes(
        self,
        object_key: str,
        *,
        max_bytes: int,
    ) -> bytes:
        safe_key = validate_opaque_object_key(object_key)
        try:
            return b"".join(self._iter_bounded_download(safe_key, max_bytes=max_bytes))
        except BlobNotFoundError as exc:
            raise ObjectNotFoundError() from exc
        except FileTooLargeError:
            raise
        except BlobError as exc:
            logger.warning(
                "Vercel Blob get_object_bytes failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to read object bytes from private Vercel Blob storage."
            ) from None

    def delete_object(self, object_key: str) -> bool:
        safe_key = validate_opaque_object_key(object_key)
        try:
            iter_coroutine(self._service.delete(safe_key))
            return True
        except BlobNotFoundError:
            return False
        except BlobError as exc:
            logger.warning(
                "Vercel Blob delete_object failed.",
                extra={"error_code": exc.code, "status_code": exc.status_code},
            )
            raise ObjectStorageUnavailableError(
                "Failed to delete object from private Vercel Blob storage."
            ) from None

    def check_health(self) -> StorageHealth:
        """Verify Blob credentials resolve without consuming Hobby Advanced Ops quota."""
        try:
            creds = self._credentials_factory()
            if not creds.token or not creds.store_id:
                raise BlobCredentialsError("Incomplete Blob credentials")
            return StorageHealth(
                status="ok",
                provider=self.provider_name,
                presigned_supported=False,
            )
        except Exception:
            if os.environ.get("BLOB_STORE_ID", "").strip():
                # On Vercel deployments, OIDC credentials may be injected per-request.
                return StorageHealth(
                    status="ok",
                    provider=self.provider_name,
                    presigned_supported=False,
                )
            return StorageHealth(
                status="error",
                provider=self.provider_name,
                presigned_supported=False,
            )

    def close(self) -> None:
        self._session.close()
