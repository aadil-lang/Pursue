"""OS credential storage for AI provider API keys."""

from __future__ import annotations

import logging
from typing import Any, Protocol

try:
    from keyring.errors import KeyringError, PasswordDeleteError
except ImportError:  # pragma: no cover - optional in hosted serverless builds
    KeyringError = Exception  # type: ignore[assignment,misc]
    PasswordDeleteError = Exception  # type: ignore[assignment,misc]
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError, CredentialStoreError
from pursue_api.core.keyring_utils import resolve_secure_keyring_backend

logger = logging.getLogger("pursue_api.integrations.ai.credentials")

DEFAULT_AI_KEYRING_SERVICE = "pursue.local.ai"
GEMINI_CREDENTIAL_ACCOUNT = "gemini-api-key"


class AICredentialStore(Protocol):
    """Interface for storing and retrieving AI provider API keys outside SQLite."""

    def has_credential(self) -> bool: ...

    def get_api_key(self) -> SecretStr | None: ...

    def set_api_key(self, api_key: SecretStr) -> None: ...

    def delete_api_key(self) -> bool: ...


class OSKeyringAICredentialStore:
    """OS-backed AI credential store using Windows Credential Manager, macOS Keychain, or Linux Secret Service."""

    def __init__(
        self,
        *,
        service_name: str = DEFAULT_AI_KEYRING_SERVICE,
        account_name: str = GEMINI_CREDENTIAL_ACCOUNT,
        keyring_backend: Any | None = None,
    ) -> None:
        self._service_name = service_name
        self._account_name = account_name
        self._keyring_backend = keyring_backend

    def _resolve_backend(self) -> Any:
        return resolve_secure_keyring_backend(self._keyring_backend)

    def has_credential(self) -> bool:
        return self.get_api_key() is not None

    def get_api_key(self) -> SecretStr | None:
        backend = self._resolve_backend()
        try:
            stored = backend.get_password(self._service_name, self._account_name)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to read AI credential from OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to access AI credential in the OS credential store."
            ) from exc

        if stored is None:
            return None
        cleaned = stored.strip()
        return SecretStr(cleaned) if cleaned else None

    def set_api_key(self, api_key: SecretStr) -> None:
        cleaned = api_key.get_secret_value().strip()
        if not cleaned:
            raise CredentialStoreError("API key cannot be empty.")

        backend = self._resolve_backend()
        try:
            backend.set_password(self._service_name, self._account_name, cleaned)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to store AI credential in OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to store AI credential in the OS credential store."
            ) from exc

    def delete_api_key(self) -> bool:
        backend = self._resolve_backend()
        try:
            existing = self.get_api_key()
            if existing is None:
                return False
            backend.delete_password(self._service_name, self._account_name)
            return True
        except PasswordDeleteError:
            return False
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to delete AI credential from OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to remove AI credential from the OS credential store."
            ) from exc


class InMemoryTestAICredentialStore:
    """Isolated in-memory AI credential store restricted to test environments."""

    def __init__(
        self,
        *,
        env: str = "test",
        initial_key: SecretStr | None = None,
    ) -> None:
        if env != "test":
            raise ConfigurationError(
                "InMemoryTestAICredentialStore may only be used when PURSUE_ENV=test."
            )
        self._key: SecretStr | None = initial_key

    def has_credential(self) -> bool:
        return self._key is not None and bool(self._key.get_secret_value().strip())

    def get_api_key(self) -> SecretStr | None:
        if not self.has_credential():
            return None
        return self._key

    def set_api_key(self, api_key: SecretStr) -> None:
        cleaned = api_key.get_secret_value().strip()
        if not cleaned:
            raise CredentialStoreError("API key cannot be empty.")
        self._key = SecretStr(cleaned)

    def delete_api_key(self) -> bool:
        existed = self.has_credential()
        self._key = None
        return existed


class EnvOnlyAICredentialStore:
    """Read-only hosted stub denying OS-keyring AI credential mutations."""

    def has_credential(self) -> bool:
        return False

    def get_api_key(self) -> SecretStr | None:
        return None

    def set_api_key(self, api_key: SecretStr) -> None:
        raise CredentialStoreError(
            "Dynamic AI credential storage is disabled in hosted staging mode; configure server env instead."
        )

    def delete_api_key(self) -> bool:
        return False


def select_ai_credential_store(settings: Settings) -> AICredentialStore:
    """Select the appropriate AI credential store for the configured environment."""
    if settings.runtime_mode in ("vercel_staging", "hosted_postgres"):
        return EnvOnlyAICredentialStore()

    if settings.ai_credential_store == "in_memory_test":
        if settings.env != "test":
            raise ConfigurationError(
                "InMemoryTestAICredentialStore cannot be selected outside test environments."
            )
        return InMemoryTestAICredentialStore(
            env=settings.env,
            initial_key=settings.gemini_api_key,
        )

    if settings.ai_credential_store == "auto" and settings.env == "test":
        return InMemoryTestAICredentialStore(
            env=settings.env,
            initial_key=settings.gemini_api_key,
        )

    return OSKeyringAICredentialStore()
