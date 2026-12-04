"""Operating-system-backed and test-isolated database key providers."""

from __future__ import annotations

import hashlib
import logging
import secrets
from pathlib import Path
from typing import Any

try:
    from keyring.errors import KeyringError
except ImportError:  # pragma: no cover - optional in hosted serverless builds
    KeyringError = Exception  # type: ignore[assignment,misc]

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError, CredentialStoreError
from pursue_api.core.keyring_utils import resolve_secure_keyring_backend

logger = logging.getLogger("pursue_api.persistence.keys")

DEFAULT_KEYRING_SERVICE = "pursue.local.database"


def generate_database_key() -> str:
    """Generate a cryptographically secure random 256-bit hex key."""
    return secrets.token_hex(32)


def build_key_account_name(db_path: str) -> str:
    """Derive a deterministic, non-sensitive credential identifier for a DB path."""
    if db_path == ":memory:":
        return "db-in-memory"
    resolved = str(Path(db_path).resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:32]
    return f"db-{digest}"


class OSKeyringStorageKeyProvider:
    """StorageKeyProvider backed by the operating system credential manager.

    Targets Windows Credential Manager, macOS Keychain, and Linux Secret Service
    via `keyring`. Fails explicitly when no secure OS keyring backend is active;
    never falls back to plaintext files.
    """

    def __init__(
        self,
        *,
        db_path: str,
        service_name: str = DEFAULT_KEYRING_SERVICE,
        keyring_backend: Any | None = None,
    ) -> None:
        self._service_name = service_name
        self._account_name = build_key_account_name(db_path)
        self._keyring_backend = keyring_backend

    @property
    def service_name(self) -> str:
        return self._service_name

    @property
    def account_name(self) -> str:
        return self._account_name

    def _resolve_backend(self) -> Any:
        return resolve_secure_keyring_backend(self._keyring_backend)

    def is_encryption_enabled(self) -> bool:
        return True

    def get_existing_key(self) -> str | None:
        backend = self._resolve_backend()
        try:
            stored = backend.get_password(self._service_name, self._account_name)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to read database encryption key from OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to access database encryption key in the OS credential store."
            ) from exc

        if stored is None:
            return None
        cleaned = stored.strip()
        return cleaned if cleaned else None

    def create_and_store_key(self) -> str:
        existing = self.get_existing_key()
        if existing is not None:
            raise CredentialStoreError(
                "Refusing to overwrite an existing database encryption key in the credential store."
            )

        backend = self._resolve_backend()
        new_key = generate_database_key()
        try:
            backend.set_password(self._service_name, self._account_name, new_key)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to store database encryption key in OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to store database encryption key in the OS credential store."
            ) from exc

        return new_key


class InMemoryTestKeyProvider:
    """Isolated in-memory StorageKeyProvider strictly restricted to test environments."""

    def __init__(
        self,
        *,
        env: str = "test",
        initial_key: str | None = None,
    ) -> None:
        if env != "test":
            raise ConfigurationError(
                "InMemoryTestKeyProvider may only be used when PURSUE_ENV=test."
            )
        self._key: str | None = initial_key

    def is_encryption_enabled(self) -> bool:
        return True

    def get_existing_key(self) -> str | None:
        return self._key

    def create_and_store_key(self) -> str:
        if self._key is not None:
            raise CredentialStoreError(
                "Refusing to overwrite an existing in-memory test database key."
            )
        self._key = generate_database_key()
        return self._key


def select_key_provider(settings: Settings) -> "OSKeyringStorageKeyProvider | InMemoryTestKeyProvider":
    """Select the appropriate StorageKeyProvider for the configured environment."""
    if settings.db_key_provider == "in_memory_test":
        if settings.env != "test":
            raise ConfigurationError(
                "InMemoryTestKeyProvider cannot be selected outside test environments."
            )
        return InMemoryTestKeyProvider(env=settings.env)

    if settings.db_key_provider == "auto" and settings.env == "test":
        return InMemoryTestKeyProvider(env=settings.env)

    return OSKeyringStorageKeyProvider(db_path=settings.db_path)
