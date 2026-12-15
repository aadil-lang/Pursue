"""Private object storage selection and provider-neutral exports."""

from __future__ import annotations

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError
from pursue_api.integrations.storage.base import (
    ObjectStorageProvider,
    ObjectStorageProviderName,
    PresignedDownloadInstruction,
    PresignedUploadInstruction,
    StorageHealth,
    StoredObjectMetadata,
)
from pursue_api.integrations.storage.local import (
    LocalFileObjectStorage,
    validate_opaque_object_key,
)
from pursue_api.integrations.storage.vercel_blob import VercelBlobObjectStorage


def select_object_storage(settings: Settings) -> ObjectStorageProvider | None:
    """Instantiate the configured private object storage backend or return None.

    Never falls back silently to local disk when hosted PostgreSQL mode is active.
    """
    provider = settings.object_storage_provider
    if provider == "none":
        if settings.runtime_mode == "hosted_postgres" and settings.env == "production":
            raise ConfigurationError(
                "Production hosted_postgres mode requires object_storage_provider='vercel_blob'."
            )
        return None

    if provider == "local":
        if settings.runtime_mode == "hosted_postgres":
            raise ConfigurationError(
                "Local filesystem object storage is forbidden in hosted_postgres mode."
            )
        return LocalFileObjectStorage(settings.local_storage_dir)

    if provider == "vercel_blob":
        return VercelBlobObjectStorage(
            token=settings.effective_blob_read_write_token(),
        )

    raise ConfigurationError(f"Unsupported object_storage_provider: {provider!r}")


__all__ = [
    "LocalFileObjectStorage",
    "ObjectStorageProvider",
    "ObjectStorageProviderName",
    "PresignedDownloadInstruction",
    "PresignedUploadInstruction",
    "StorageHealth",
    "StoredObjectMetadata",
    "VercelBlobObjectStorage",
    "select_object_storage",
    "validate_opaque_object_key",
]
