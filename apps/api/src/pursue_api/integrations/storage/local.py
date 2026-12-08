"""Explicit local-disk object storage strictly restricted to Phase 1 local development."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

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

logger = logging.getLogger("pursue_api.integrations.storage.local")

_SAFE_KEY_CHARS: Final[str] = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/_-."


def validate_opaque_object_key(object_key: str) -> str:
    """Reject traversal, empty keys, or unsafe characters in storage object keys."""
    cleaned = object_key.strip()
    if (
        not cleaned
        or cleaned.startswith("/")
        or "\\" in cleaned
        or ".." in cleaned.split("/")
        or any(ch not in _SAFE_KEY_CHARS for ch in cleaned)
    ):
        raise ConfigurationError("Invalid private storage object key format.")
    return cleaned


class LocalFileObjectStorage:
    """Local filesystem storage backend for local/desktop development only."""

    def __init__(self, root_dir: str | Path) -> None:
        self._root = Path(root_dir).resolve()

    @property
    def provider_name(self) -> ObjectStorageProviderName:
        return "local_filesystem"

    @property
    def supports_presigned_urls(self) -> bool:
        return False

    def _resolve_path(self, object_key: str) -> Path:
        safe_key = validate_opaque_object_key(object_key)
        candidate = (self._root / safe_key).resolve()
        try:
            candidate.relative_to(self._root)
        except ValueError as exc:
            raise ConfigurationError("Object key escapes local storage root.") from exc
        return candidate

    def generate_presigned_upload(
        self,
        *,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> PresignedUploadInstruction:
        raise ObjectStorageUnavailableError(
            "Presigned direct uploads are only available with hosted S3-compatible object storage."
        )

    def generate_presigned_download(
        self,
        *,
        object_key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> PresignedDownloadInstruction:
        raise ObjectStorageUnavailableError(
            "Presigned download URLs are only available with hosted S3-compatible object storage."
        )

    def put_object(
        self,
        object_key: str,
        data: bytes,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> StoredObjectMetadata:
        path = self._resolve_path(object_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(f"{path.suffix}.tmp")
        try:
            with tmp_path.open("wb") as handle:
                handle.write(data)
            os.replace(tmp_path, path)
        finally:
            tmp_path.unlink(missing_ok=True)
        stat = path.stat()
        return StoredObjectMetadata(
            object_key=validate_opaque_object_key(object_key),
            size_bytes=int(stat.st_size),
            content_type=content_type,
            last_modified=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            server_side_encryption=None,
        )

    def head_object(self, object_key: str) -> StoredObjectMetadata | None:
        path = self._resolve_path(object_key)
        if not path.is_file():
            return None
        stat = path.stat()
        return StoredObjectMetadata(
            object_key=validate_opaque_object_key(object_key),
            size_bytes=int(stat.st_size),
            content_type=None,
            last_modified=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            server_side_encryption=None,
        )

    def get_object_to_path(
        self,
        object_key: str,
        dest_path: Path,
        *,
        max_bytes: int,
    ) -> int:
        src = self._resolve_path(object_key)
        if not src.is_file():
            raise ObjectNotFoundError()
        total = 0
        with src.open("rb") as r_handle, dest_path.open("wb") as w_handle:
            while True:
                chunk = r_handle.read(64 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise FileTooLargeError(max_bytes)
                w_handle.write(chunk)
        return total

    def get_object_bytes(
        self,
        object_key: str,
        *,
        max_bytes: int,
    ) -> bytes:
        src = self._resolve_path(object_key)
        if not src.is_file():
            raise ObjectNotFoundError()
        size = int(src.stat().st_size)
        if size > max_bytes:
            raise FileTooLargeError(max_bytes)
        return src.read_bytes()

    def delete_object(self, object_key: str) -> bool:
        path = self._resolve_path(object_key)
        if not path.is_file():
            return False
        path.unlink(missing_ok=True)
        return True

    def list_objects(
        self,
        prefix: str,
        *,
        max_keys: int = 200,
    ) -> list[StoredObjectMetadata]:
        safe_prefix = validate_opaque_object_key(prefix.rstrip("/") or prefix)
        target_dir = self._resolve_path(safe_prefix)
        if not self._root.exists():
            return []
        results: list[StoredObjectMetadata] = []
        search_root = target_dir if target_dir.is_dir() else target_dir.parent
        if not search_root.exists():
            return []
        for candidate in sorted(search_root.rglob("*")):
            if not candidate.is_file():
                continue
            rel = candidate.relative_to(self._root).as_posix()
            if not rel.startswith(safe_prefix):
                continue
            stat = candidate.stat()
            results.append(
                StoredObjectMetadata(
                    object_key=rel,
                    size_bytes=int(stat.st_size),
                    content_type=None,
                    last_modified=datetime.fromtimestamp(
                        stat.st_mtime, tz=timezone.utc
                    ).isoformat(),
                    server_side_encryption=None,
                )
            )
            if len(results) >= max(1, min(int(max_keys), 1000)):
                break
        return results

    def check_health(self) -> StorageHealth:
        try:
            self._root.mkdir(parents=True, exist_ok=True)
            return StorageHealth(
                status="ok",
                provider=self.provider_name,
                presigned_supported=False,
            )
        except OSError:
            return StorageHealth(
                status="error",
                provider=self.provider_name,
                presigned_supported=False,
            )

    def close(self) -> None:
        return None
