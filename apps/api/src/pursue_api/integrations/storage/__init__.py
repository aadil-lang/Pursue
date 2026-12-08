"""Private object storage selection and provider-neutral exports."""

from __future__ import annotations

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError
from pursue_api.integrations.aws_credentials import (
    AWSCredentialProvider,
    LocalBoto3CredentialProvider,
    is_aws_s3_endpoint,
)
from pursue_api.integrations.kms import build_hosted_aws_credential_provider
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
from pursue_api.integrations.storage.s3 import S3CompatibleObjectStorage


def select_object_storage(
    settings: Settings,
    *,
    aws_credential_provider: AWSCredentialProvider | None = None,
) -> ObjectStorageProvider | None:
    """Instantiate the configured private object storage backend or return None.

    Never falls back silently to local disk when hosted PostgreSQL mode is active,
    and never falls back to static access keys in hosted AWS OIDC mode.
    """
    provider = settings.object_storage_provider
    if provider == "none":
        if settings.runtime_mode == "hosted_postgres" and settings.env == "production":
            raise ConfigurationError(
                "Production hosted_postgres mode requires object_storage_provider='s3_compatible'."
            )
        return None

    if provider == "local":
        if settings.runtime_mode == "hosted_postgres":
            raise ConfigurationError(
                "Local filesystem object storage is forbidden in hosted_postgres mode."
            )
        return LocalFileObjectStorage(settings.local_storage_dir)

    if provider == "s3_compatible":
        if (
            settings.object_storage_bucket is None
            or not settings.object_storage_bucket.strip()
            or settings.object_storage_endpoint is None
            or not settings.object_storage_endpoint.strip()
        ):
            raise ConfigurationError(
                "Incomplete S3-compatible object storage configuration."
            )

        force_path_style = settings.effective_object_storage_force_path_style()
        uses_aws_oidc = settings.uses_hosted_aws_s3() or (
            settings.aws_role_arn is not None
            and bool(settings.aws_role_arn.strip())
            and is_aws_s3_endpoint(settings.object_storage_endpoint)
        )
        if uses_aws_oidc:
            if (
                settings.object_storage_access_key_id is not None
                and settings.object_storage_access_key_id.get_secret_value().strip()
            ) or (
                settings.object_storage_secret_access_key is not None
                and settings.object_storage_secret_access_key.get_secret_value().strip()
            ):
                raise ConfigurationError(
                    "Static AWS S3 access keys are forbidden when Vercel OIDC role auth is active."
                )
            cred_provider = aws_credential_provider or build_hosted_aws_credential_provider(
                settings
            )
            if settings.uses_hosted_aws_s3() and isinstance(
                cred_provider, LocalBoto3CredentialProvider
            ):
                raise ConfigurationError(
                    "Local boto3 credential-chain fallback is forbidden in hosted AWS mode."
                )
            region = settings.effective_aws_region() or settings.object_storage_region
            return S3CompatibleObjectStorage(
                bucket=settings.object_storage_bucket,
                region=region,
                endpoint_url=settings.object_storage_endpoint,
                credential_provider=cred_provider,
                force_path_style=force_path_style,
                server_side_encryption=settings.object_storage_server_side_encryption,
                kms_key_id=settings.object_storage_kms_key_id,
                timeout_seconds=settings.object_storage_timeout_seconds,
            )

        if (
            settings.object_storage_access_key_id is None
            or not settings.object_storage_access_key_id.get_secret_value().strip()
            or settings.object_storage_secret_access_key is None
            or not settings.object_storage_secret_access_key.get_secret_value().strip()
        ):
            raise ConfigurationError(
                "Incomplete S3-compatible object storage configuration."
            )
        return S3CompatibleObjectStorage(
            bucket=settings.object_storage_bucket,
            region=settings.object_storage_region,
            endpoint_url=settings.object_storage_endpoint,
            access_key_id=settings.object_storage_access_key_id.get_secret_value(),
            secret_access_key=settings.object_storage_secret_access_key.get_secret_value(),
            force_path_style=force_path_style,
            server_side_encryption=settings.object_storage_server_side_encryption,
            kms_key_id=settings.object_storage_kms_key_id,
            timeout_seconds=settings.object_storage_timeout_seconds,
        )

    raise ConfigurationError(f"Unsupported object_storage_provider: {provider!r}")


__all__ = [
    "LocalFileObjectStorage",
    "ObjectStorageProvider",
    "ObjectStorageProviderName",
    "PresignedDownloadInstruction",
    "PresignedUploadInstruction",
    "S3CompatibleObjectStorage",
    "StorageHealth",
    "StoredObjectMetadata",
    "select_object_storage",
    "validate_opaque_object_key",
]
