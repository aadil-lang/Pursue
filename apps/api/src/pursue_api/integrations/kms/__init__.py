"""Application-level KMS providers and environment selection."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from pursue_api.core.exceptions import ConfigurationError
from pursue_api.integrations.kms.base import KMSProvider, KMSWrapResult
from pursue_api.integrations.kms.emulator import LocalKMSEmulator
from pursue_api.integrations.kms.env_keyring import EnvKeyringKMSProvider

if TYPE_CHECKING:
    from pursue_api.core.config import Settings

__all__ = [
    "EnvKeyringKMSProvider",
    "KMSProvider",
    "KMSWrapResult",
    "LocalKMSEmulator",
    "select_kms_provider",
]


def select_kms_provider(settings: Settings) -> KMSProvider | None:
    """Select the configured KMSProvider; enforces EnvKeyring in production."""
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
    if settings.kms_provider == "env_keyring":
        if settings.master_encryption_keys is None:
            raise ConfigurationError(
                "PURSUE_MASTER_ENCRYPTION_KEYS is required when kms_provider='env_keyring'."
            )
        return EnvKeyringKMSProvider(
            keys_spec=settings.master_encryption_keys.get_secret_value(),
            active_key_version=settings.master_encryption_active_key_version or "",
            key_id=(settings.kms_key_id or "env-keyring-master").strip(),
        )
    raise ConfigurationError(f"Unsupported kms_provider: {settings.kms_provider}")
