"""Managed Cloud KMS providers and environment selection."""

from __future__ import annotations

import hashlib

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError
from pursue_api.integrations.aws_credentials import (
    AWSCredentialProvider,
    LocalBoto3CredentialProvider,
    VercelOIDCAWSCredentialProvider,
)
from pursue_api.integrations.kms.aws_kms import AWSKMSProvider
from pursue_api.integrations.kms.base import KMSProvider, KMSWrapResult
from pursue_api.integrations.kms.emulator import LocalKMSEmulator
from pursue_api.integrations.kms.gcp_kms import GCPCloudKMSProvider

__all__ = [
    "AWSKMSProvider",
    "GCPCloudKMSProvider",
    "KMSProvider",
    "KMSWrapResult",
    "LocalKMSEmulator",
    "select_kms_provider",
]


def build_hosted_aws_credential_provider(
    settings: Settings,
) -> VercelOIDCAWSCredentialProvider:
    """Build the Vercel OIDC -> STS temporary AWS credential provider from settings."""
    if not settings.aws_role_arn or not settings.aws_role_arn.strip():
        raise ConfigurationError(
            "PURSUE_AWS_ROLE_ARN is required for Vercel OIDC temporary AWS credentials."
        )
    region = settings.effective_aws_region()
    if not region:
        raise ConfigurationError(
            "PURSUE_AWS_REGION (or PURSUE_KMS_REGION) is required for Vercel OIDC temporary AWS credentials."
        )
    return VercelOIDCAWSCredentialProvider(
        role_arn=settings.aws_role_arn,
        region_name=region,
        audience=settings.aws_oidc_audience,
        token_header=settings.vercel_oidc_token_header,
        token_env_var=settings.vercel_oidc_token_env_var,
        duration_seconds=settings.aws_sts_duration_seconds,
        refresh_buffer_seconds=settings.aws_oidc_refresh_buffer_seconds,
    )


def select_kms_provider(
    settings: Settings,
    *,
    aws_credential_provider: AWSCredentialProvider | None = None,
) -> KMSProvider | None:
    """Select the configured KMSProvider; rejects emulator use in production."""
    if settings.kms_provider == "none":
        return None
    if settings.kms_provider == "local_emulator":
        if settings.env == "production":
            raise ConfigurationError(
                "LocalKMSEmulator cannot be selected in production."
            )
        initial_kek: bytes | None = None
        if (
            settings.kms_emulator_master_secret is not None
            and settings.kms_emulator_master_secret.get_secret_value().strip()
        ):
            secret_bytes = (
                settings.kms_emulator_master_secret.get_secret_value().encode("utf-8")
            )
            initial_kek = hashlib.sha256(secret_bytes).digest()
        return LocalKMSEmulator(
            env=settings.env,
            key_id=(settings.kms_key_id or "local-kms-kek").strip(),
            initial_kek=initial_kek,
        )
    if settings.kms_provider == "aws_kms":
        if not settings.kms_key_id:
            raise ConfigurationError("PURSUE_KMS_KEY_ID is required for aws_kms.")
        resolved_region = settings.kms_region or settings.effective_aws_region()
        resolved_cred_provider = aws_credential_provider
        if resolved_cred_provider is None:
            if settings.uses_hosted_aws_kms() or (
                settings.aws_role_arn is not None and settings.aws_role_arn.strip()
            ):
                resolved_cred_provider = build_hosted_aws_credential_provider(settings)
            else:
                resolved_cred_provider = LocalBoto3CredentialProvider(
                    hosted_mode=False,
                    region_name=resolved_region,
                )
        elif settings.uses_hosted_aws_kms() and isinstance(
            resolved_cred_provider, LocalBoto3CredentialProvider
        ):
            raise ConfigurationError(
                "Local boto3 credential-chain fallback is forbidden in hosted AWS mode."
            )
        return AWSKMSProvider(
            key_id=settings.kms_key_id,
            region_name=resolved_region,
            credential_provider=resolved_cred_provider,
        )
    if settings.kms_provider == "gcp_kms":
        if not settings.kms_key_id:
            raise ConfigurationError("PURSUE_KMS_KEY_ID is required for gcp_kms.")
        return GCPCloudKMSProvider(key_name=settings.kms_key_id)
    raise ConfigurationError(f"Unsupported kms_provider: {settings.kms_provider}")
