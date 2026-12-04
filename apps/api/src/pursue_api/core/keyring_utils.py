"""Shared OS credential-store backend resolution and validation."""

from __future__ import annotations

from typing import Any

try:
    import keyring
    from keyring.backends import fail, null
except ImportError:  # pragma: no cover - optional in hosted serverless builds
    keyring = None  # type: ignore[assignment]
    fail = None  # type: ignore[assignment]
    null = None  # type: ignore[assignment]

from pursue_api.core.exceptions import CredentialStoreError


def resolve_secure_keyring_backend(injected_backend: Any | None = None) -> Any:
    """Resolve an active, non-plaintext OS credential store backend."""
    if injected_backend is None:
        if keyring is None:
            raise CredentialStoreError(
                "OS keyring package is not installed in this runtime environment."
            )
        backend = keyring.get_keyring()
    else:
        backend = injected_backend
    backend_name = type(backend).__name__.lower()
    is_fail_or_null = (
        fail is not None and null is not None and isinstance(backend, (fail.Keyring, null.Keyring))
    )
    if (
        is_fail_or_null
        or "plaintext" in backend_name
        or "fail" in backend_name
        or "null" in backend_name
    ):
        raise CredentialStoreError(
            "OS credential store is unavailable or insecure; refusing plaintext key fallback."
        )
    return backend
