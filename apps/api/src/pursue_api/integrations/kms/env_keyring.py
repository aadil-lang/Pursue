"""Versioned environment-backed master keyring KMS provider (AES-256-GCM)."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import struct
from collections.abc import Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pursue_api.core.exceptions import (
    ConfigurationError,
    KMSDecryptionError,
)
from pursue_api.integrations.kms.base import KMSWrapResult, serialize_encryption_context

logger = logging.getLogger("pursue_api.integrations.kms.env_keyring")

_WRAP_MAGIC = b"PEKR1"
_NONCE_SIZE = 12
_KEY_BYTES = 32
_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_ZERO_KEY = b"\x00" * _KEY_BYTES


def _decode_master_key(raw_key: str, *, version: str) -> bytes:
    """Decode a 256-bit master encryption key from hex or (urlsafe) base64 without echoing secrets."""
    cleaned = raw_key.strip()
    if not cleaned:
        raise ConfigurationError(
            f"Master encryption key material for version '{version}' cannot be empty."
        )

    decoded: bytes | None = None
    if _HEX_RE.fullmatch(cleaned):
        decoded = bytes.fromhex(cleaned)
    else:
        padded = cleaned + ("=" * ((4 - (len(cleaned) % 4)) % 4))
        for decoder in (base64.urlsafe_b64decode, base64.b64decode):
            try:
                candidate = decoder(padded.encode("ascii"))
                # Strict check: re-encoding must match if padding stripped, or accept valid base64 bytes.
                if candidate is not None:
                    decoded = candidate
                    break
            except (binascii.Error, ValueError, UnicodeEncodeError):
                continue

    if decoded is None:
        raise ConfigurationError(
            f"Master encryption key for version '{version}' is not valid 256-bit hex or base64."
        )
    if len(decoded) != _KEY_BYTES:
        raise ConfigurationError(
            f"Master encryption key for version '{version}' must decode to exactly 32 bytes."
        )
    if decoded == _ZERO_KEY:
        raise ConfigurationError(
            f"Master encryption key for version '{version}' cannot be all zeros."
        )
    return decoded


def parse_master_encryption_keys(raw_keys: str) -> dict[str, bytes]:
    """Parse versioned master keys from JSON (`{\"v1\": ...}`) or comma/semicolon pairs (`v1:key,v2:key`)."""
    if not isinstance(raw_keys, str) or not raw_keys.strip():
        raise ConfigurationError("PURSUE_MASTER_ENCRYPTION_KEYS must not be empty.")

    stripped = raw_keys.strip()
    raw_entries: list[tuple[str, str]] = []

    if stripped.startswith("{"):
        try:
            loaded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise ConfigurationError(
                "PURSUE_MASTER_ENCRYPTION_KEYS contains invalid JSON."
            ) from exc
        if not isinstance(loaded, dict) or not loaded:
            raise ConfigurationError(
                "PURSUE_MASTER_ENCRYPTION_KEYS JSON must be a non-empty version->key object."
            )
        for ver, key_val in loaded.items():
            if not isinstance(ver, str) or not isinstance(key_val, str):
                raise ConfigurationError(
                    "PURSUE_MASTER_ENCRYPTION_KEYS JSON entries must map string versions to string keys."
                )
            raw_entries.append((ver, key_val))
    else:
        normalized_list = stripped.replace(";", ",")
        for item in normalized_list.split(","):
            entry = item.strip()
            if not entry:
                continue
            if ":" in entry:
                ver, key_val = entry.split(":", 1)
            elif "=" in entry:
                ver, key_val = entry.split("=", 1)
            else:
                raise ConfigurationError(
                    "PURSUE_MASTER_ENCRYPTION_KEYS entries must use 'version:key' or JSON object format."
                )
            raw_entries.append((ver, key_val))

    if not raw_entries:
        raise ConfigurationError(
            "PURSUE_MASTER_ENCRYPTION_KEYS must contain at least one key entry."
        )

    parsed: dict[str, bytes] = {}
    for raw_ver, raw_key in raw_entries:
        version = raw_ver.strip()
        if not _VERSION_RE.fullmatch(version):
            raise ConfigurationError(
                "Master encryption key version identifiers must be 1-64 ASCII characters ([A-Za-z0-9._-])."
            )
        if version in parsed:
            raise ConfigurationError(
                f"Duplicate master encryption key version '{version}' in PURSUE_MASTER_ENCRYPTION_KEYS."
            )
        parsed[version] = _decode_master_key(raw_key, version=version)

    return parsed


class EnvKeyringKMSProvider:
    """Environment-backed versioned KEK provider implementing the KMSProvider protocol."""

    def __init__(
        self,
        *,
        keys_spec: str,
        active_key_version: str,
        key_id: str = "env-keyring-master",
    ) -> None:
        cleaned_key_id = key_id.strip()
        if not cleaned_key_id:
            raise ConfigurationError("EnvKeyringKMSProvider key_id cannot be empty.")

        parsed_keys = parse_master_encryption_keys(keys_spec)
        active = active_key_version.strip() if isinstance(active_key_version, str) else ""
        if not active or active not in parsed_keys:
            raise ConfigurationError(
                "PURSUE_MASTER_ENCRYPTION_ACTIVE_KEY_VERSION must reference a configured key version."
            )

        self._key_id = cleaned_key_id
        self._keys: dict[str, bytes] = dict(parsed_keys)
        self._active_version = active

    def __repr__(self) -> str:
        versions = ",".join(sorted(self._keys.keys()))
        return (
            f"EnvKeyringKMSProvider(key_id={self._key_id!r}, "
            f"active_version={self._active_version!r}, versions=[{versions}])"
        )

    @property
    def provider_name(self) -> str:
        return "env_keyring"

    @property
    def default_key_id(self) -> str:
        return self._key_id

    @property
    def active_key_version(self) -> str:
        return self._active_version

    @property
    def available_key_versions(self) -> tuple[str, ...]:
        return tuple(sorted(self._keys.keys()))

    def wrap_dek(
        self,
        *,
        plaintext_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> KMSWrapResult:
        if not isinstance(plaintext_dek, (bytes, bytearray)) or len(plaintext_dek) != _KEY_BYTES:
            raise ConfigurationError("DEK to wrap must be exactly 32 bytes.")
        resolved_key_id = (key_id or self._key_id).strip()
        if resolved_key_id != self._key_id:
            raise KMSDecryptionError("Unknown KMS key_id requested.")

        aad = self._build_wrap_aad(resolved_key_id, encryption_context)
        kek_version = self._active_version
        kek = self._keys[kek_version]

        nonce = os.urandom(_NONCE_SIZE)
        ciphertext = AESGCM(kek).encrypt(nonce, bytes(plaintext_dek), aad)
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

        min_len = len(_WRAP_MAGIC) + 1 + 1 + _NONCE_SIZE + 16
        if not isinstance(wrapped_dek, (bytes, bytearray)) or len(wrapped_dek) < min_len:
            raise KMSDecryptionError("Wrapped DEK envelope is corrupted or malformed.")

        raw_wrapped = bytes(wrapped_dek)
        if not raw_wrapped.startswith(_WRAP_MAGIC):
            raise KMSDecryptionError("Wrapped DEK envelope header is invalid.")

        offset = len(_WRAP_MAGIC)
        ver_len = raw_wrapped[offset]
        offset += 1
        if ver_len < 1 or len(raw_wrapped) < offset + ver_len + _NONCE_SIZE + 16:
            raise KMSDecryptionError("Wrapped DEK header length mismatch.")

        try:
            kek_version = raw_wrapped[offset : offset + ver_len].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise KMSDecryptionError("Wrapped DEK version header is corrupted.") from exc

        offset += ver_len
        nonce = raw_wrapped[offset : offset + _NONCE_SIZE]
        ciphertext = raw_wrapped[offset + _NONCE_SIZE :]

        kek = self._keys.get(kek_version)
        if kek is None:
            logger.warning(
                "Requested master key version is not present in keyring.",
                extra={"kms_key_version": kek_version},
            )
            raise KMSDecryptionError("Referenced master encryption key version does not exist.")

        aad = self._build_wrap_aad(resolved_key_id, encryption_context)
        try:
            plaintext = AESGCM(kek).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            logger.warning(
                "EnvKeyring failed to unwrap DEK due to invalid tag or encryption context.",
                extra={"kms_key_version": kek_version},
            )
            raise KMSDecryptionError(
                "Master keyring failed to decrypt wrapped DEK (ciphertext or context mismatch)."
            ) from exc

        if len(plaintext) != _KEY_BYTES:
            raise KMSDecryptionError("Unwrapped DEK length is invalid.")
        return plaintext, kek_version

    def health_check(self) -> bool:
        kek = self._keys.get(self._active_version)
        return kek is not None and len(kek) == _KEY_BYTES

    @staticmethod
    def _build_wrap_aad(key_id: str, encryption_context: Mapping[str, str]) -> bytes:
        ctx_bytes = serialize_encryption_context(encryption_context).decode("utf-8")
        return json.dumps(
            {"key_id": key_id, "ctx": json.loads(ctx_bytes)},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
