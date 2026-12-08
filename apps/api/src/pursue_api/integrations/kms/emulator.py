"""Local cryptographic KMS emulator strictly restricted to test and development."""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pursue_api.core.exceptions import (
    ConfigurationError,
    KMSDecryptionError,
    KMSUnavailableError,
)
from pursue_api.integrations.kms.base import KMSWrapResult, serialize_encryption_context

logger = logging.getLogger("pursue_api.integrations.kms.emulator")

_WRAP_MAGIC = b"PKMS1"
_NONCE_SIZE = 12


class LocalKMSEmulator:
    """Real AES-256-GCM KEK emulator supporting versioned rotation, AAD context binding, and outage tests.

    MUST never be instantiated when `env == "production"`.
    """

    def __init__(
        self,
        *,
        env: str = "test",
        key_id: str = "local-kms-kek",
        initial_kek: bytes | None = None,
    ) -> None:
        if env == "production":
            raise ConfigurationError(
                "LocalKMSEmulator is strictly forbidden when PURSUE_ENV=production."
            )
        if initial_kek is not None and len(initial_kek) != 32:
            raise ConfigurationError("KMS KEK must be exactly 32 bytes (256 bits).")
        self._env = env
        self._key_id = key_id
        self._lock = threading.Lock()
        self._kek_versions: dict[str, bytes] = {
            "v1": initial_kek if initial_kek is not None else os.urandom(32)
        }
        self._active_version = "v1"
        self._available = True

    @property
    def provider_name(self) -> str:
        return "local_kms_emulator"

    @property
    def default_key_id(self) -> str:
        return self._key_id

    @property
    def active_kek_version(self) -> str:
        with self._lock:
            return self._active_version

    def set_available(self, available: bool) -> None:
        """Simulate KMS availability or outage in automated tests."""
        with self._lock:
            self._available = available

    def rotate_kek(self, new_kek: bytes | None = None) -> str:
        """Add a new KEK version while retaining prior versions to unwrap existing wrapped DEKs."""
        if new_kek is not None and len(new_kek) != 32:
            raise ConfigurationError("Rotated KEK must be exactly 32 bytes.")
        with self._lock:
            next_num = len(self._kek_versions) + 1
            version = f"v{next_num}"
            self._kek_versions[version] = new_kek if new_kek is not None else os.urandom(32)
            self._active_version = version
            return version

    def wrap_dek(
        self,
        *,
        plaintext_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> KMSWrapResult:
        if len(plaintext_dek) != 32:
            raise ConfigurationError("DEK to wrap must be exactly 32 bytes.")
        resolved_key_id = (key_id or self._key_id).strip()
        if resolved_key_id != self._key_id:
            raise KMSDecryptionError("Unknown KMS key_id requested.")
        aad = self._build_wrap_aad(resolved_key_id, encryption_context)

        with self._lock:
            if not self._available:
                raise KMSUnavailableError("Local KMS emulator is unavailable.")
            kek_version = self._active_version
            kek = self._kek_versions[kek_version]

        nonce = os.urandom(_NONCE_SIZE)
        ciphertext = AESGCM(kek).encrypt(nonce, plaintext_dek, aad)
        ver_bytes = kek_version.encode("utf-8")
        wrapped = _WRAP_MAGIC + struct.pack(">B", len(ver_bytes)) + ver_bytes + nonce + ciphertext
        return KMSWrapResult(
            wrapped_dek=wrapped,
            kms_provider=self.provider_name,
            kms_key_id=resolved_key_id,
            kms_key_version=kek_version,
            wrapping_algorithm="AES_256_GCM",
        )

    def unwrap_dek(
        self,
        *,
        wrapped_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> tuple[bytes, str]:
        resolved_key_id = (key_id or self._key_id).strip()
        if resolved_key_id != self._key_id:
            raise KMSDecryptionError("Unknown KMS key_id requested.")

        with self._lock:
            if not self._available:
                raise KMSUnavailableError("Local KMS emulator is unavailable.")

        min_len = len(_WRAP_MAGIC) + 1 + 1 + _NONCE_SIZE + 16
        if not wrapped_dek or len(wrapped_dek) < min_len or not wrapped_dek.startswith(_WRAP_MAGIC):
            raise KMSDecryptionError("Wrapped DEK envelope is corrupted or malformed.")

        offset = len(_WRAP_MAGIC)
        ver_len = wrapped_dek[offset]
        offset += 1
        if len(wrapped_dek) < offset + ver_len + _NONCE_SIZE + 16:
            raise KMSDecryptionError("Wrapped DEK header length mismatch.")

        try:
            kek_version = wrapped_dek[offset : offset + ver_len].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise KMSDecryptionError("Wrapped DEK version header is corrupted.") from exc
        offset += ver_len
        nonce = wrapped_dek[offset : offset + _NONCE_SIZE]
        ciphertext = wrapped_dek[offset + _NONCE_SIZE :]

        with self._lock:
            if not self._available:
                raise KMSUnavailableError("Local KMS emulator is unavailable.")
            kek = self._kek_versions.get(kek_version)

        if kek is None:
            raise KMSDecryptionError("Referenced KMS KEK version does not exist.")

        aad = self._build_wrap_aad(resolved_key_id, encryption_context)
        try:
            plaintext = AESGCM(kek).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            logger.warning(
                "KMS emulator failed to unwrap DEK due to invalid tag or encryption context.",
                extra={"kms_key_version": kek_version},
            )
            raise KMSDecryptionError(
                "KMS failed to decrypt wrapped DEK (ciphertext or encryption context mismatch)."
            ) from exc

        if len(plaintext) != 32:
            raise KMSDecryptionError("Unwrapped DEK length is invalid.")
        return plaintext, kek_version

    def health_check(self) -> bool:
        with self._lock:
            return self._available

    @staticmethod
    def _build_wrap_aad(key_id: str, encryption_context: Mapping[str, str]) -> bytes:
        ctx_bytes = serialize_encryption_context(encryption_context).decode("utf-8")
        return json.dumps(
            {"key_id": key_id, "ctx": json.loads(ctx_bytes)},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
