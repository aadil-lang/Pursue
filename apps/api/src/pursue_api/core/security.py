"""Local API session authentication, token lifecycle, and browser-origin guards."""

from __future__ import annotations

import hmac
import logging
import secrets
import threading
from collections.abc import Mapping
from typing import Any, Literal, Protocol

try:
    from keyring.errors import KeyringError, PasswordDeleteError
except ImportError:  # pragma: no cover - optional in hosted serverless builds
    KeyringError = Exception  # type: ignore[assignment,misc]
    PasswordDeleteError = Exception  # type: ignore[assignment,misc]
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import CredentialStoreError
from pursue_api.core.keyring_utils import resolve_secure_keyring_backend

logger = logging.getLogger("pursue_api.core.security")

DEFAULT_API_KEYRING_SERVICE = "pursue.local.api"
API_SESSION_TOKEN_ACCOUNT = "api-session-token"
_STATE_CHANGING_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def generate_local_api_token() -> SecretStr:
    """Generate a cryptographically random 256-bit URL-safe local session token."""
    return SecretStr(secrets.token_urlsafe(32))


class APISessionTokenStore(Protocol):
    """Persistence boundary for the local API bearer session token (never plaintext files)."""

    @property
    def storage_kind(self) -> Literal["os_keyring", "in_memory", "env"]: ...

    def get_token(self) -> SecretStr | None: ...

    def set_token(self, token: SecretStr) -> None: ...

    def delete_token(self) -> bool: ...


class OSKeyringAPITokenStore:
    """OS credential manager store for the local API session token."""

    def __init__(
        self,
        *,
        service_name: str = DEFAULT_API_KEYRING_SERVICE,
        account_name: str = API_SESSION_TOKEN_ACCOUNT,
        keyring_backend: Any | None = None,
    ) -> None:
        self._service_name = service_name
        self._account_name = account_name
        self._keyring_backend = keyring_backend

    @property
    def storage_kind(self) -> Literal["os_keyring", "in_memory", "env"]:
        return "os_keyring"

    def _resolve_backend(self) -> Any:
        return resolve_secure_keyring_backend(self._keyring_backend)

    def get_token(self) -> SecretStr | None:
        backend = self._resolve_backend()
        try:
            raw = backend.get_password(self._service_name, self._account_name)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to inspect local API token in OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to access local API session token in the OS credential store."
            ) from exc

        if raw is None:
            return None
        cleaned = raw.strip()
        return SecretStr(cleaned) if cleaned else None

    def set_token(self, token: SecretStr) -> None:
        cleaned = token.get_secret_value().strip()
        if not cleaned:
            raise CredentialStoreError("Local API session token cannot be empty.")

        backend = self._resolve_backend()
        try:
            backend.set_password(self._service_name, self._account_name, cleaned)
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to store local API token in OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to store local API session token in the OS credential store."
            ) from exc

    def delete_token(self) -> bool:
        backend = self._resolve_backend()
        try:
            existing = self.get_token()
            if existing is None:
                return False
            backend.delete_password(self._service_name, self._account_name)
            return True
        except PasswordDeleteError:
            return False
        except (KeyringError, Exception) as exc:
            logger.error(
                "Failed to revoke local API token from OS credential store.",
                extra={"error_type": type(exc).__name__},
            )
            raise CredentialStoreError(
                "Unable to remove local API session token from the OS credential store."
            ) from exc


class InMemoryAPITokenStore:
    """In-memory ephemeral store for automated tests or env/memory-only runs."""

    def __init__(
        self,
        *,
        initial_token: SecretStr | None = None,
        storage_kind: Literal["in_memory", "env"] = "in_memory",
    ) -> None:
        self._token = initial_token
        self._storage_kind: Literal["in_memory", "env"] = storage_kind

    @property
    def storage_kind(self) -> Literal["os_keyring", "in_memory", "env"]:
        return self._storage_kind

    def get_token(self) -> SecretStr | None:
        if self._token is None or not self._token.get_secret_value().strip():
            return None
        return self._token

    def set_token(self, token: SecretStr) -> None:
        cleaned = token.get_secret_value().strip()
        if not cleaned:
            raise CredentialStoreError("Local API session token cannot be empty.")
        self._token = SecretStr(cleaned)

    def delete_token(self) -> bool:
        existed = self.get_token() is not None
        self._token = None
        return existed


def select_api_token_store(settings: Settings) -> APISessionTokenStore:
    """Select an OS keyring or safe ephemeral store for the local session token."""
    if settings.api_session_token is not None and settings.api_session_token.get_secret_value().strip():
        return InMemoryAPITokenStore(
            initial_token=settings.api_session_token,
            storage_kind="env",
        )

    if settings.api_token_store == "in_memory" or (
        settings.api_token_store == "auto"
        and (
            settings.env == "test"
            or settings.runtime_mode in ("vercel_staging", "hosted_postgres")
        )
    ):
        return InMemoryAPITokenStore(storage_kind="in_memory")

    return OSKeyringAPITokenStore()


class LocalSessionTokenManager:
    """Thread-safe manager for local API session token verification, rotation, and revocation."""

    def __init__(self, store: APISessionTokenStore) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._active_token: SecretStr | None = None
        self._invalidated: bool = False

    @property
    def storage_kind(self) -> Literal["os_keyring", "in_memory", "env"]:
        return self._store.storage_kind

    @property
    def is_invalidated(self) -> bool:
        with self._lock:
            return self._invalidated or self._active_token is None

    def initialize(self) -> None:
        """Load an existing OS-stored/configured token or mint a fresh 256-bit token."""
        with self._lock:
            existing = self._store.get_token()
            if existing is not None:
                self._active_token = existing
                self._invalidated = False
                return

            minted = generate_local_api_token()
            self._store.set_token(minted)
            self._active_token = minted
            self._invalidated = False
            logger.info(
                "Local API session token initialized.",
                extra={"storage": self._store.storage_kind},
            )

    def verify_bearer_header(self, authorization_header: str | None) -> tuple[bool, str]:
        """Verify Authorization: Bearer <token> in constant time without logging secrets."""
        with self._lock:
            if self._invalidated or self._active_token is None:
                return False, "session_invalidated"
            expected = self._active_token.get_secret_value().strip()

        if not authorization_header:
            return False, "unauthorized"

        scheme, _, raw_token = authorization_header.strip().partition(" ")
        presented = raw_token.strip()
        if scheme.lower() != "bearer" or not presented:
            return False, "unauthorized"

        if not hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8")):
            return False, "unauthorized"
        return True, "ok"

    def rotate(self) -> None:
        """Generate a new 256-bit local session token and invalidate the prior token."""
        with self._lock:
            minted = generate_local_api_token()
            self._store.set_token(minted)
            self._active_token = minted
            self._invalidated = False
            logger.info(
                "Local API session token rotated.",
                extra={"storage": self._store.storage_kind},
            )

    def invalidate(self) -> None:
        """Revoke the active local session token so subsequent protected calls fail with 401."""
        with self._lock:
            self._active_token = None
            self._invalidated = True
            self._store.delete_token()
            logger.warning(
                "Local API session token invalidated.",
                extra={"storage": self._store.storage_kind},
            )


def validate_browser_origin_and_csrf(
    *,
    method: str,
    headers: Mapping[str, str],
    allowed_origins: list[str] | frozenset[str],
    allow_cross_site_get_navigation: bool = False,
) -> tuple[int, str, str] | None:
    """Validate Origin and Fetch Metadata headers against configured local origins.

    Returns `(status_code, code, message)` when blocked, or `None` when permitted.
    Non-browser clients that omit Origin and Sec-Fetch-Site are not rejected here
    (they still must authenticate via Bearer session token or hosted session cookie).
    """
    allowed = {o.strip() for o in allowed_origins if o.strip()}
    upper_method = method.upper()
    if upper_method == "OPTIONS":
        return None

    origin_raw = headers.get("origin")
    origin = origin_raw.strip() if origin_raw is not None else None
    sec_fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
    sec_fetch_mode = (headers.get("sec-fetch-mode") or "").strip().lower()
    sec_fetch_dest = (headers.get("sec-fetch-dest") or "").strip().lower()

    if origin is not None and origin not in allowed:
        return (
            403,
            "untrusted_origin",
            "Request origin is not in the configured local allowlist.",
        )

    is_top_level_doc_nav = (
        upper_method == "GET"
        and sec_fetch_mode == "navigate"
        and sec_fetch_dest in ("document", "")
    )
    if sec_fetch_site == "cross-site" and (origin is None or origin not in allowed):
        if allow_cross_site_get_navigation and is_top_level_doc_nav:
            return None
        return (
            403,
            "cross_site_request_blocked",
            "Cross-site browser requests from untrusted or unspecified origins are blocked.",
        )

    if upper_method in _STATE_CHANGING_METHODS and sec_fetch_mode == "navigate":
        return (
            403,
            "cross_site_navigation_blocked",
            "Browser navigation requests are not permitted for state-changing operations.",
        )

    return None
