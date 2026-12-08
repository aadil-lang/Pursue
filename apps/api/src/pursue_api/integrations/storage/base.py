"""Provider-neutral object storage abstraction and typed metadata models."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

ObjectStorageProviderName = Literal["s3_compatible", "local_filesystem"]


@dataclass(frozen=True, slots=True)
class PresignedUploadInstruction:
    """Short-lived direct-to-storage upload instruction."""

    url: str
    method: Literal["PUT"]
    headers: dict[str, str]
    expires_at: str


@dataclass(frozen=True, slots=True)
class PresignedDownloadInstruction:
    """Short-lived direct-to-storage download instruction."""

    url: str
    method: Literal["GET"]
    expires_at: str


@dataclass(frozen=True, slots=True)
class StoredObjectMetadata:
    """Verified metadata returned directly by the object storage provider."""

    object_key: str
    size_bytes: int
    content_type: str | None
    etag: str | None = None
    last_modified: str | None = None
    server_side_encryption: str | None = None


@dataclass(frozen=True, slots=True)
class StorageHealth:
    """Provider health diagnostic snapshot (never exposes secrets)."""

    status: Literal["ok", "error", "disabled"]
    provider: str
    presigned_supported: bool


class ObjectStorageProvider(Protocol):
    """Provider-neutral private object storage contract."""

    @property
    def provider_name(self) -> ObjectStorageProviderName: ...

    @property
    def supports_presigned_urls(self) -> bool: ...

    def generate_presigned_upload(
        self,
        *,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> PresignedUploadInstruction: ...

    def generate_presigned_download(
        self,
        *,
        object_key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> PresignedDownloadInstruction: ...

    def put_object(
        self,
        object_key: str,
        data: bytes,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> StoredObjectMetadata: ...

    def head_object(self, object_key: str) -> StoredObjectMetadata | None: ...

    def list_objects(
        self,
        prefix: str,
        *,
        max_keys: int = 200,
    ) -> list[StoredObjectMetadata]: ...

    def get_object_to_path(
        self,
        object_key: str,
        dest_path: Path,
        *,
        max_bytes: int,
    ) -> int: ...

    def get_object_bytes(
        self,
        object_key: str,
        *,
        max_bytes: int,
    ) -> bytes: ...

    def delete_object(self, object_key: str) -> bool: ...

    def check_health(self) -> StorageHealth: ...

    def close(self) -> None: ...
