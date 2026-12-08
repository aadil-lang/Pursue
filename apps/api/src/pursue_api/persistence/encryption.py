"""Per-candidate AES-256-GCM envelope encryption, DEK lifecycle, and caching."""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pursue_api.core.exceptions import (
    ConfigurationError,
    EncryptionKeyAlreadyExistsError,
    EncryptionKeyCorruptedError,
    EncryptionKeyMissingError,
    EncryptionKeyRevokedError,
    KMSDecryptionError,
    PayloadDecryptionError,
)
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.integrations.kms.base import KMSProvider
from pursue_api.persistence.postgres import PostgresStorageBoundary

logger = logging.getLogger("pursue_api.persistence.encryption")

ENVELOPE_PAYLOAD_VERSION = 1
DEK_ALGORITHM_AES_256_GCM = "AES-256-GCM"
_NONCE_BYTES = 12
_DEK_BYTES = 32


@dataclass(frozen=True, slots=True)
class PayloadAAD:
    """Canonical Associated Authenticated Data binding ciphertext to tenant, record, and purpose."""

    tenant_id: UUID
    table_name: str
    record_id: str | UUID
    purpose: str
    key_version: int
    payload_version: int = ENVELOPE_PAYLOAD_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.tenant_id, UUID) or self.tenant_id.int == 0:
            raise ConfigurationError("PayloadAAD requires a valid non-nil tenant_id UUID.")
        if not self.table_name or not self.table_name.strip():
            raise ConfigurationError("PayloadAAD requires a non-empty table_name.")
        if not str(self.record_id).strip():
            raise ConfigurationError("PayloadAAD requires a non-empty record_id.")
        if not self.purpose or not self.purpose.strip():
            raise ConfigurationError("PayloadAAD requires a non-empty purpose.")
        if self.key_version < 1:
            raise ConfigurationError("PayloadAAD key_version must be >= 1.")
        if self.payload_version != ENVELOPE_PAYLOAD_VERSION:
            raise PayloadDecryptionError("Unsupported encrypted payload version.")

    def to_bytes(self) -> bytes:
        payload = {
            "kv": int(self.key_version),
            "purpose": self.purpose.strip(),
            "record_id": str(self.record_id).strip(),
            "table": self.table_name.strip(),
            "tenant_id": str(self.tenant_id),
            "v": int(self.payload_version),
        }
        return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


@dataclass(frozen=True, slots=True)
class TenantKeyMetadata:
    """Non-secret metadata describing a wrapped per-candidate DEK record."""

    dek_id: UUID
    tenant_id: UUID
    key_version: int
    status: str
    kms_provider: str
    kms_key_id: str
    kms_key_version: str
    wrapping_algorithm: str
    dek_algorithm: str
    created_at: datetime
    rotated_at: datetime | None = None
    revoked_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class EncryptedEnvelopeMetadata:
    """Cryptographic metadata parsed from or written to a versioned ciphertext envelope."""

    payload_version: int
    algorithm: str
    dek_id: UUID
    key_version: int
    kms_key_version: str


@dataclass(slots=True)
class _CachedDEK:
    dek_buffer: bytearray
    dek_id: UUID
    kms_key_version: str
    expires_at: float

    def zeroize(self) -> None:
        for idx in range(len(self.dek_buffer)):
            self.dek_buffer[idx] = 0


class DEKCache:
    """Thread-safe bounded LRU/TTL cache holding unwrapped DEKs in process RAM only."""

    def __init__(self, *, ttl_seconds: int = 300, max_entries: int = 256) -> None:
        self._ttl_seconds = max(0, int(ttl_seconds))
        self._max_entries = max(0, int(max_entries))
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[UUID, int], _CachedDEK] = OrderedDict()

    @property
    def ttl_seconds(self) -> int:
        return self._ttl_seconds

    def size(self) -> int:
        with self._lock:
            return len(self._entries)

    def get(self, tenant_id: UUID, key_version: int) -> tuple[bytes, UUID, str] | None:
        if self._ttl_seconds == 0 or self._max_entries == 0:
            return None
        key = (tenant_id, key_version)
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._entries.pop(key, None)
                entry.zeroize()
                return None
            self._entries.move_to_end(key)
            return bytes(entry.dek_buffer), entry.dek_id, entry.kms_key_version

    def put(
        self,
        *,
        tenant_id: UUID,
        key_version: int,
        dek: bytes,
        dek_id: UUID,
        kms_key_version: str,
    ) -> None:
        if self._ttl_seconds == 0 or self._max_entries == 0:
            return
        if len(dek) != _DEK_BYTES:
            raise ConfigurationError("DEK must be 32 bytes.")
        key = (tenant_id, key_version)
        expires_at = time.monotonic() + self._ttl_seconds
        with self._lock:
            existing = self._entries.pop(key, None)
            if existing is not None:
                existing.zeroize()
            while len(self._entries) >= self._max_entries:
                _, evicted = self._entries.popitem(last=False)
                evicted.zeroize()
            self._entries[key] = _CachedDEK(
                dek_buffer=bytearray(dek),
                dek_id=dek_id,
                kms_key_version=kms_key_version,
                expires_at=expires_at,
            )

    def invalidate_tenant(self, tenant_id: UUID) -> int:
        with self._lock:
            keys = [k for k in self._entries if k[0] == tenant_id]
            for key in keys:
                entry = self._entries.pop(key, None)
                if entry is not None:
                    entry.zeroize()
            return len(keys)

    def clear(self) -> None:
        with self._lock:
            while self._entries:
                _, entry = self._entries.popitem()
                entry.zeroize()


class TenantKeyManager:
    """Manages per-candidate DEK provisioning, KMS unwrapping, rotation, and revocation."""

    def __init__(
        self,
        *,
        storage: PostgresStorageBoundary,
        kms_provider: KMSProvider,
        cache: DEKCache | None = None,
        cache_ttl_seconds: int = 300,
        cache_max_entries: int = 256,
    ) -> None:
        self._storage = storage
        self._kms = kms_provider
        self._cache = cache or DEKCache(
            ttl_seconds=cache_ttl_seconds,
            max_entries=cache_max_entries,
        )

    @property
    def cache(self) -> DEKCache:
        return self._cache

    @staticmethod
    def _build_encryption_context(
        *,
        tenant_id: UUID,
        dek_id: UUID,
        key_version: int,
    ) -> dict[str, str]:
        return {
            "purpose": "candidate_dek",
            "tenant_id": str(tenant_id),
            "dek_id": str(dek_id),
            "key_version": str(key_version),
        }

    @staticmethod
    def _row_to_metadata(row: dict[str, Any]) -> TenantKeyMetadata:
        return TenantKeyMetadata(
            dek_id=row["id"],
            tenant_id=row["tenant_id"],
            key_version=int(row["key_version"]),
            status=str(row["status"]),
            kms_provider=str(row["kms_provider"]),
            kms_key_id=str(row["kms_key_id"]),
            kms_key_version=str(row["kms_key_version"]),
            wrapping_algorithm=str(row["wrapping_algorithm"]),
            dek_algorithm=str(row["dek_algorithm"]),
            created_at=row["created_at"],
            rotated_at=row.get("rotated_at"),
            revoked_at=row.get("revoked_at"),
        )

    def provision_initial_key(
        self,
        principal: TrustedTenantPrincipal,
        *,
        conn: Any | None = None,
    ) -> TenantKeyMetadata:
        """Create and KMS-wrap the first DEK (`key_version=1`) for a new tenant.

        Fails closed if any key row (active, retired, or revoked) already exists for
        the tenant; never silently replaces missing or revoked keys.
        """
        if conn is not None:
            return self._provision_initial_key_in_conn(principal, conn)

        with self._storage.tenant_transaction(principal) as tx_conn:
            return self._provision_initial_key_in_conn(principal, tx_conn)

    def _provision_initial_key_in_conn(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
    ) -> TenantKeyMetadata:
        existing = conn.execute(
            """
            SELECT id, status
            FROM tenant_encryption_keys
            WHERE tenant_id = %s
            ORDER BY key_version DESC;
            """,
            (principal.tenant_id,),
        ).fetchall()
        if existing:
            if any(str(row["status"]) == "revoked" for row in existing):
                raise EncryptionKeyRevokedError(
                    "Candidate encryption keys were revoked; refusing to regenerate a replacement DEK."
                )
            raise EncryptionKeyAlreadyExistsError(
                "Candidate already has provisioned encryption keys."
            )

        dek_id = uuid4()
        key_version = 1
        raw_dek = bytearray(os.urandom(_DEK_BYTES))
        try:
            ctx = self._build_encryption_context(
                tenant_id=principal.tenant_id,
                dek_id=dek_id,
                key_version=key_version,
            )
            wrap_result = self._kms.wrap_dek(
                plaintext_dek=bytes(raw_dek),
                encryption_context=ctx,
            )
        finally:
            for idx in range(len(raw_dek)):
                raw_dek[idx] = 0

        now = datetime.now(timezone.utc)
        inserted = conn.execute(
            """
            INSERT INTO tenant_encryption_keys (
                id,
                tenant_id,
                key_version,
                status,
                kms_provider,
                kms_key_id,
                kms_key_version,
                wrapping_algorithm,
                dek_algorithm,
                wrapped_dek,
                encryption_context_json,
                created_at
            )
            VALUES (%s, %s, %s, 'active', %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            RETURNING id, tenant_id, key_version, status, kms_provider, kms_key_id,
                      kms_key_version, wrapping_algorithm, dek_algorithm, created_at,
                      rotated_at, revoked_at;
            """,
            (
                dek_id,
                principal.tenant_id,
                key_version,
                wrap_result.kms_provider,
                wrap_result.kms_key_id,
                wrap_result.kms_key_version,
                wrap_result.wrapping_algorithm,
                DEK_ALGORITHM_AES_256_GCM,
                wrap_result.wrapped_dek,
                json.dumps(ctx, sort_keys=True),
                now,
            ),
        ).fetchone()
        logger.info(
            "Provisioned initial wrapped candidate DEK.",
            extra={
                "tenant_id": str(principal.tenant_id),
                "dek_id": str(dek_id),
                "key_version": key_version,
                "kms_provider": wrap_result.kms_provider,
                "kms_key_version": wrap_result.kms_key_version,
            },
        )
        return self._row_to_metadata(inserted)

    def get_active_dek(
        self,
        principal: TrustedTenantPrincipal,
        *,
        conn: Any | None = None,
    ) -> tuple[bytes, TenantKeyMetadata]:
        """Retrieve and unwrap the tenant's active DEK for encryption.

        Checks PostgreSQL key state before using RAM cache so cross-instance
        revocations or rotations take effect immediately.
        """
        if conn is not None:
            return self._get_dek_in_conn(principal, conn, target_version=None)

        with self._storage.tenant_transaction(principal) as tx_conn:
            return self._get_dek_in_conn(principal, tx_conn, target_version=None)

    def get_dek_for_version(
        self,
        principal: TrustedTenantPrincipal,
        *,
        key_version: int,
        conn: Any | None = None,
    ) -> tuple[bytes, TenantKeyMetadata]:
        """Retrieve and unwrap a specific active or retired DEK version for decryption."""
        if key_version < 1:
            raise PayloadDecryptionError("Invalid DEK key_version requested.")
        if conn is not None:
            return self._get_dek_in_conn(principal, conn, target_version=key_version)

        with self._storage.tenant_transaction(principal) as tx_conn:
            return self._get_dek_in_conn(principal, tx_conn, target_version=key_version)

    def _get_dek_in_conn(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        *,
        target_version: int | None,
    ) -> tuple[bytes, TenantKeyMetadata]:
        if target_version is None:
            row = conn.execute(
                """
                SELECT *
                FROM tenant_encryption_keys
                WHERE tenant_id = %s
                ORDER BY
                    CASE status
                        WHEN 'active' THEN 0
                        WHEN 'revoked' THEN 1
                        ELSE 2
                    END,
                    key_version DESC
                LIMIT 1;
                """,
                (principal.tenant_id,),
            ).fetchone()
            if row is None:
                raise EncryptionKeyMissingError(
                    "No encryption key exists for this candidate."
                )
            if str(row["status"]) == "revoked":
                self._cache.invalidate_tenant(principal.tenant_id)
                raise EncryptionKeyRevokedError(
                    "Candidate encryption key has been revoked."
                )
            if str(row["status"]) != "active":
                raise EncryptionKeyMissingError(
                    "Candidate has no active encryption key."
                )
        else:
            row = conn.execute(
                """
                SELECT *
                FROM tenant_encryption_keys
                WHERE tenant_id = %s AND key_version = %s;
                """,
                (principal.tenant_id, target_version),
            ).fetchone()
            if row is None:
                raise EncryptionKeyMissingError(
                    f"Candidate encryption key version {target_version} does not exist."
                )
            if str(row["status"]) == "revoked":
                self._cache.invalidate_tenant(principal.tenant_id)
                raise EncryptionKeyRevokedError(
                    f"Candidate encryption key version {target_version} has been revoked."
                )

        metadata = self._row_to_metadata(row)
        wrapped_dek = row.get("wrapped_dek")
        if wrapped_dek is None or len(bytes(wrapped_dek)) < 16:
            raise EncryptionKeyCorruptedError(
                "Stored wrapped DEK material is missing or corrupted."
            )

        cached = self._cache.get(principal.tenant_id, metadata.key_version)
        if cached is not None:
            cached_dek, cached_dek_id, _ = cached
            if cached_dek_id == metadata.dek_id:
                return cached_dek, metadata
            self._cache.invalidate_tenant(principal.tenant_id)

        raw_ctx = row.get("encryption_context_json")
        if not isinstance(raw_ctx, dict):
            raise EncryptionKeyCorruptedError(
                "Stored DEK encryption_context_json is invalid."
            )
        expected_ctx = self._build_encryption_context(
            tenant_id=principal.tenant_id,
            dek_id=metadata.dek_id,
            key_version=metadata.key_version,
        )
        if {str(k): str(v) for k, v in raw_ctx.items()} != expected_ctx:
            raise EncryptionKeyCorruptedError(
                "Stored DEK encryption_context does not match tenant and key version."
            )

        try:
            plaintext_dek, resolved_kms_kv = self._kms.unwrap_dek(
                wrapped_dek=bytes(wrapped_dek),
                encryption_context=expected_ctx,
                key_id=metadata.kms_key_id,
            )
        except KMSDecryptionError as exc:
            self._cache.invalidate_tenant(principal.tenant_id)
            raise EncryptionKeyCorruptedError(
                "KMS failed to unwrap stored candidate DEK."
            ) from exc

        if len(plaintext_dek) != _DEK_BYTES:
            raise EncryptionKeyCorruptedError("Unwrapped DEK length is invalid.")

        self._cache.put(
            tenant_id=principal.tenant_id,
            key_version=metadata.key_version,
            dek=plaintext_dek,
            dek_id=metadata.dek_id,
            kms_key_version=resolved_kms_kv,
        )
        return plaintext_dek, metadata

    def rotate_tenant_key(
        self,
        principal: TrustedTenantPrincipal,
        *,
        conn: Any | None = None,
    ) -> TenantKeyMetadata:
        """Rotate the candidate's active DEK atomically, retaining prior version for decryption."""
        if conn is not None:
            meta = self._rotate_in_conn(principal, conn)
        else:
            with self._storage.tenant_transaction(principal) as tx_conn:
                meta = self._rotate_in_conn(principal, tx_conn)
        self._cache.invalidate_tenant(principal.tenant_id)
        return meta

    def _rotate_in_conn(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
    ) -> TenantKeyMetadata:
        rows = conn.execute(
            """
            SELECT id, key_version, status
            FROM tenant_encryption_keys
            WHERE tenant_id = %s
            ORDER BY key_version DESC
            FOR UPDATE;
            """,
            (principal.tenant_id,),
        ).fetchall()
        if not rows:
            raise EncryptionKeyMissingError(
                "Cannot rotate encryption key: no existing key provisioned for candidate."
            )
        active_rows = [r for r in rows if str(r["status"]) == "active"]
        if not active_rows:
            if any(str(r["status"]) == "revoked" for r in rows):
                raise EncryptionKeyRevokedError(
                    "Cannot rotate encryption keys after tenant keys have been revoked."
                )
            raise EncryptionKeyMissingError(
                "Cannot rotate encryption key: candidate has no active key."
            )

        max_version = int(rows[0]["key_version"])
        new_version = max_version + 1
        new_dek_id = uuid4()
        new_raw_dek = bytearray(os.urandom(_DEK_BYTES))
        try:
            ctx = self._build_encryption_context(
                tenant_id=principal.tenant_id,
                dek_id=new_dek_id,
                key_version=new_version,
            )
            wrap_result = self._kms.wrap_dek(
                plaintext_dek=bytes(new_raw_dek),
                encryption_context=ctx,
            )
        finally:
            for idx in range(len(new_raw_dek)):
                new_raw_dek[idx] = 0

        now = datetime.now(timezone.utc)
        conn.execute(
            """
            UPDATE tenant_encryption_keys
            SET status = 'retired_decrypt_only',
                rotated_at = %s
            WHERE tenant_id = %s AND status = 'active';
            """,
            (now, principal.tenant_id),
        )
        inserted = conn.execute(
            """
            INSERT INTO tenant_encryption_keys (
                id,
                tenant_id,
                key_version,
                status,
                kms_provider,
                kms_key_id,
                kms_key_version,
                wrapping_algorithm,
                dek_algorithm,
                wrapped_dek,
                encryption_context_json,
                created_at
            )
            VALUES (%s, %s, %s, 'active', %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
            RETURNING id, tenant_id, key_version, status, kms_provider, kms_key_id,
                      kms_key_version, wrapping_algorithm, dek_algorithm, created_at,
                      rotated_at, revoked_at;
            """,
            (
                new_dek_id,
                principal.tenant_id,
                new_version,
                wrap_result.kms_provider,
                wrap_result.kms_key_id,
                wrap_result.kms_key_version,
                wrap_result.wrapping_algorithm,
                DEK_ALGORITHM_AES_256_GCM,
                wrap_result.wrapped_dek,
                json.dumps(ctx, sort_keys=True),
                now,
            ),
        ).fetchone()
        logger.info(
            "Rotated candidate DEK.",
            extra={
                "tenant_id": str(principal.tenant_id),
                "dek_id": str(new_dek_id),
                "key_version": new_version,
                "kms_key_version": wrap_result.kms_key_version,
            },
        )
        return self._row_to_metadata(inserted)

    def revoke_tenant_keys(
        self,
        principal: TrustedTenantPrincipal,
        *,
        destroy_wrapped_material: bool = True,
        key_version: int | None = None,
        conn: Any | None = None,
    ) -> int:
        """Revoke tenant DEK(s) and optionally crypto-shred wrapped key material."""
        try:
            if conn is not None:
                return self._revoke_in_conn(
                    principal,
                    conn,
                    destroy_wrapped_material=destroy_wrapped_material,
                    key_version=key_version,
                )
            with self._storage.tenant_transaction(principal) as tx_conn:
                return self._revoke_in_conn(
                    principal,
                    tx_conn,
                    destroy_wrapped_material=destroy_wrapped_material,
                    key_version=key_version,
                )
        finally:
            self._cache.invalidate_tenant(principal.tenant_id)

    def _revoke_in_conn(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        *,
        destroy_wrapped_material: bool,
        key_version: int | None,
    ) -> int:
        now = datetime.now(timezone.utc)
        if key_version is None:
            if destroy_wrapped_material:
                res = conn.execute(
                    """
                    UPDATE tenant_encryption_keys
                    SET status = 'revoked',
                        revoked_at = COALESCE(revoked_at, %s),
                        wrapped_dek = NULL
                    WHERE tenant_id = %s AND (status != 'revoked' OR wrapped_dek IS NOT NULL);
                    """,
                    (now, principal.tenant_id),
                )
            else:
                res = conn.execute(
                    """
                    UPDATE tenant_encryption_keys
                    SET status = 'revoked',
                        revoked_at = COALESCE(revoked_at, %s)
                    WHERE tenant_id = %s AND status != 'revoked';
                    """,
                    (now, principal.tenant_id),
                )
        else:
            if destroy_wrapped_material:
                res = conn.execute(
                    """
                    UPDATE tenant_encryption_keys
                    SET status = 'revoked',
                        revoked_at = COALESCE(revoked_at, %s),
                        wrapped_dek = NULL
                    WHERE tenant_id = %s AND key_version = %s
                      AND (status != 'revoked' OR wrapped_dek IS NOT NULL);
                    """,
                    (now, principal.tenant_id, key_version),
                )
            else:
                res = conn.execute(
                    """
                    UPDATE tenant_encryption_keys
                    SET status = 'revoked',
                        revoked_at = COALESCE(revoked_at, %s)
                    WHERE tenant_id = %s AND key_version = %s AND status != 'revoked';
                    """,
                    (now, principal.tenant_id, key_version),
                )

        logger.warning(
            "Revoked candidate DEK(s).",
            extra={
                "tenant_id": str(principal.tenant_id),
                "key_version": key_version,
                "crypto_shredded": destroy_wrapped_material,
                "updated_count": int(res.rowcount),
            },
        )
        return int(res.rowcount)


class EnvelopeEncryptionService:
    """AES-256-GCM application encryption service bound to tenant, record, and purpose AAD."""

    def __init__(self, key_manager: TenantKeyManager) -> None:
        self._key_manager = key_manager

    @property
    def key_manager(self) -> TenantKeyManager:
        """Return the TenantKeyManager backing DEK provisioning and unwrapping."""
        return self._key_manager

    @staticmethod
    def parse_envelope_header(envelope_bytes: bytes) -> tuple[EncryptedEnvelopeMetadata, bytes, bytes]:
        """Parse and strictly validate a versioned encrypted payload envelope."""
        if not isinstance(envelope_bytes, (bytes, bytearray)) or not envelope_bytes:
            raise PayloadDecryptionError("Encrypted payload envelope is empty.")
        try:
            parsed = json.loads(bytes(envelope_bytes).decode("utf-8"))
        except Exception as exc:
            raise PayloadDecryptionError("Encrypted payload envelope is malformed.") from exc
        if not isinstance(parsed, dict):
            raise PayloadDecryptionError("Encrypted payload envelope must be a JSON object.")

        version = parsed.get("v")
        algorithm = parsed.get("alg")
        raw_dek_id = parsed.get("dek_id")
        key_version = parsed.get("kv")
        kms_kv = parsed.get("kms_kv")
        raw_iv = parsed.get("iv")
        raw_ct = parsed.get("ct")

        if version != ENVELOPE_PAYLOAD_VERSION:
            raise PayloadDecryptionError("Unsupported encrypted payload version.")
        if algorithm != DEK_ALGORITHM_AES_256_GCM:
            raise PayloadDecryptionError("Unsupported encryption algorithm in payload envelope.")
        if not isinstance(key_version, int) or key_version < 1:
            raise PayloadDecryptionError("Invalid key_version in encrypted payload envelope.")
        if not isinstance(kms_kv, str) or not kms_kv.strip():
            raise PayloadDecryptionError("Missing kms_key_version in encrypted payload envelope.")
        try:
            dek_id = UUID(str(raw_dek_id))
            nonce = base64.urlsafe_b64decode(str(raw_iv).encode("ascii"))
            ciphertext = base64.urlsafe_b64decode(str(raw_ct).encode("ascii"))
        except Exception as exc:
            raise PayloadDecryptionError("Corrupted binary fields in encrypted payload envelope.") from exc

        if len(nonce) != _NONCE_BYTES or len(ciphertext) < 16:
            raise PayloadDecryptionError("Invalid AES-GCM nonce or ciphertext tag length.")

        meta = EncryptedEnvelopeMetadata(
            payload_version=ENVELOPE_PAYLOAD_VERSION,
            algorithm=DEK_ALGORITHM_AES_256_GCM,
            dek_id=dek_id,
            key_version=key_version,
            kms_key_version=kms_kv,
        )
        return meta, nonce, ciphertext

    def encrypt_bytes(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        plaintext: bytes,
        conn: Any | None = None,
    ) -> tuple[bytes, EncryptedEnvelopeMetadata]:
        """Encrypt raw bytes locally with the tenant's active 256-bit DEK and record-bound AAD."""
        if not isinstance(plaintext, (bytes, bytearray)):
            raise ConfigurationError("Plaintext to encrypt must be bytes.")
        dek, key_meta = self._key_manager.get_active_dek(principal, conn=conn)
        aad = PayloadAAD(
            tenant_id=principal.tenant_id,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            key_version=key_meta.key_version,
        ).to_bytes()
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = AESGCM(dek).encrypt(nonce, bytes(plaintext), aad)

        envelope = {
            "v": ENVELOPE_PAYLOAD_VERSION,
            "alg": DEK_ALGORITHM_AES_256_GCM,
            "dek_id": str(key_meta.dek_id),
            "kv": key_meta.key_version,
            "kms_kv": key_meta.kms_key_version,
            "iv": base64.urlsafe_b64encode(nonce).decode("ascii"),
            "ct": base64.urlsafe_b64encode(ciphertext).decode("ascii"),
        }
        encoded = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")
        meta = EncryptedEnvelopeMetadata(
            payload_version=ENVELOPE_PAYLOAD_VERSION,
            algorithm=DEK_ALGORITHM_AES_256_GCM,
            dek_id=key_meta.dek_id,
            key_version=key_meta.key_version,
            kms_key_version=key_meta.kms_key_version,
        )
        return encoded, meta

    def decrypt_bytes(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        envelope_bytes: bytes,
        conn: Any | None = None,
    ) -> tuple[bytes, EncryptedEnvelopeMetadata]:
        """Verify AAD, unwrap/fetch the matching DEK version, and decrypt ciphertext."""
        meta, nonce, ciphertext = self.parse_envelope_header(envelope_bytes)
        dek, key_meta = self._key_manager.get_dek_for_version(
            principal,
            key_version=meta.key_version,
            conn=conn,
        )
        if key_meta.dek_id != meta.dek_id:
            raise PayloadDecryptionError(
                "Envelope DEK identity does not match tenant key metadata."
            )
        aad = PayloadAAD(
            tenant_id=principal.tenant_id,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            key_version=meta.key_version,
            payload_version=meta.payload_version,
        ).to_bytes()
        try:
            plaintext = AESGCM(dek).decrypt(nonce, ciphertext, aad)
        except InvalidTag as exc:
            raise PayloadDecryptionError(
                "Encrypted payload authentication failed (wrong key, tampered ciphertext, or AAD mismatch)."
            ) from exc
        return plaintext, meta

    def encrypt_text(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        plaintext: str,
        conn: Any | None = None,
    ) -> tuple[bytes, EncryptedEnvelopeMetadata]:
        return self.encrypt_bytes(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            plaintext=plaintext.encode("utf-8"),
            conn=conn,
        )

    def decrypt_text(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        envelope_bytes: bytes,
        conn: Any | None = None,
    ) -> tuple[str, EncryptedEnvelopeMetadata]:
        raw, meta = self.decrypt_bytes(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            envelope_bytes=envelope_bytes,
            conn=conn,
        )
        try:
            return raw.decode("utf-8"), meta
        except UnicodeDecodeError as exc:
            raise PayloadDecryptionError("Decrypted payload is not valid UTF-8.") from exc

    def encrypt_json(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        payload: Any,
        conn: Any | None = None,
    ) -> tuple[bytes, EncryptedEnvelopeMetadata]:
        serialized = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        return self.encrypt_text(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            plaintext=serialized,
            conn=conn,
        )

    def decrypt_json(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        envelope_bytes: bytes,
        conn: Any | None = None,
    ) -> tuple[Any, EncryptedEnvelopeMetadata]:
        text, meta = self.decrypt_text(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            envelope_bytes=envelope_bytes,
            conn=conn,
        )
        try:
            return json.loads(text), meta
        except json.JSONDecodeError as exc:
            raise PayloadDecryptionError("Decrypted payload is not valid JSON.") from exc

    def reencrypt_bytes(
        self,
        principal: TrustedTenantPrincipal,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        envelope_bytes: bytes,
        conn: Any | None = None,
    ) -> tuple[bytes, EncryptedEnvelopeMetadata]:
        """Decrypt using the payload's DEK version and re-encrypt under the current active DEK."""
        plaintext, _ = self.decrypt_bytes(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            envelope_bytes=envelope_bytes,
            conn=conn,
        )
        return self.encrypt_bytes(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            plaintext=plaintext,
            conn=conn,
        )
