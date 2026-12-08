"""Managed Cloud KMS provider contracts and canonical context helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class KMSWrapResult:
    """Result returned by wrapping a per-candidate DEK with a KMS KEK."""

    wrapped_dek: bytes
    kms_provider: str
    kms_key_id: str
    kms_key_version: str
    wrapping_algorithm: str


def serialize_encryption_context(encryption_context: Mapping[str, str]) -> bytes:
    """Canonicalize KMS EncryptionContext / AAD key-value pairs deterministically."""
    normalized: dict[str, str] = {}
    for key, value in encryption_context.items():
        clean_key = str(key).strip()
        clean_value = str(value).strip()
        if not clean_key or not clean_value:
            raise ValueError("KMS encryption_context keys and values must be non-empty.")
        normalized[clean_key] = clean_value
    if not normalized:
        raise ValueError("KMS encryption_context cannot be empty.")
    return json.dumps(normalized, separators=(",", ":"), sort_keys=True).encode("utf-8")


class KMSProvider(Protocol):
    """Protocol abstracting hardware-backed Cloud KMS DEK wrap/unwrap operations."""

    @property
    def provider_name(self) -> str: ...

    @property
    def default_key_id(self) -> str: ...

    def wrap_dek(
        self,
        *,
        plaintext_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> KMSWrapResult:
        """Encrypt a 256-bit DEK under the managed KMS KEK bound to `encryption_context`."""
        ...

    def unwrap_dek(
        self,
        *,
        wrapped_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> tuple[bytes, str]:
        """Decrypt a wrapped DEK and return `(plaintext_dek, kms_key_version)`."""
        ...

    def health_check(self) -> bool:
        """Return whether the KMS provider is reachable and configured."""
        ...
