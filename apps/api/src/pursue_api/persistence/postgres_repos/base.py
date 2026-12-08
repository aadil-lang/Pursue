"""Shared transaction, principal, encryption, and serialization helpers for Postgres repositories."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pursue_api.core.exceptions import (
    ConfigurationError,
    EncryptionKeyMissingError,
    PayloadDecryptionError,
    PersistenceError,
    ResourceNotFoundError,
)
from pursue_api.core.principal import TrustedTenantPrincipal, require_trusted_principal
from pursue_api.persistence.encryption import EnvelopeEncryptionService
from pursue_api.persistence.postgres import PostgresStorageBoundary


def parse_uuid(value: str | UUID, *, resource: str = "Resource") -> UUID:
    """Parse a UUID strictly; raise ResourceNotFoundError if an ID cannot represent a record."""
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value).strip())
    except ValueError as exc:
        raise ResourceNotFoundError(resource) from exc


def parse_optional_uuid(value: str | UUID | None, *, resource: str = "Resource") -> UUID | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    return parse_uuid(cleaned, resource=resource)


def iso_to_dt(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def optional_iso_to_dt(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    return iso_to_dt(value)


def dt_to_iso(value: datetime | str) -> str:
    if isinstance(value, str):
        return value
    return value.astimezone(timezone.utc).isoformat()


def optional_dt_to_iso(value: datetime | str | None) -> str | None:
    if value is None:
        return None
    return dt_to_iso(value)


class PostgresTenantRepositoryBase:
    """Base mixin enforcing TrustedTenantPrincipal and P2-02 envelope encryption."""

    def __init__(
        self,
        storage: PostgresStorageBoundary,
        encryption: EnvelopeEncryptionService | None,
    ) -> None:
        self._storage = storage
        self._encryption = encryption

    def _require_encryption(self) -> EnvelopeEncryptionService:
        if self._encryption is None:
            raise ConfigurationError(
                "EnvelopeEncryptionService and KMS configuration are required for hosted candidate persistence."
            )
        return self._encryption

    @staticmethod
    def _resolve_principal(
        *,
        principal: TrustedTenantPrincipal | None = None,
        expected_owner_id: str | None = None,
    ) -> TrustedTenantPrincipal:
        return require_trusted_principal(
            principal=principal,
            expected_owner_id=expected_owner_id,
        )

    def _encrypt_payload(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        payload: Any,
    ) -> tuple[bytes, int]:
        encryption = self._require_encryption()
        envelope, meta = encryption.encrypt_json(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            payload=payload,
            conn=conn,
        )
        return envelope, meta.key_version

    def _decrypt_payload(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
        *,
        table_name: str,
        record_id: str | UUID,
        purpose: str,
        row: dict[str, Any],
    ) -> Any:
        encryption = self._require_encryption()
        raw_envelope = row.get("encrypted_payload")
        raw_key_version = row.get("encryption_key_version")
        if raw_envelope is None or raw_key_version is None:
            raise PayloadDecryptionError(
                f"Missing mandatory encrypted payload or key version metadata on '{table_name}'."
            )
        decoded, meta = encryption.decrypt_json(
            principal,
            table_name=table_name,
            record_id=record_id,
            purpose=purpose,
            envelope_bytes=bytes(raw_envelope),
            conn=conn,
        )
        if meta.key_version != int(raw_key_version):
            raise PayloadDecryptionError(
                f"Encryption key version mismatch on '{table_name}'."
            )
        return decoded

    def _ensure_initial_key_for_new_candidate(
        self,
        principal: TrustedTenantPrincipal,
        conn: Any,
    ) -> None:
        """Provision initial v1 DEK ONLY if the tenant has zero keys and zero existing data."""
        encryption = self._require_encryption()
        key_manager = encryption.key_manager
        key_rows = conn.execute(
            "SELECT id, status FROM tenant_encryption_keys WHERE tenant_id = %s;",
            (principal.tenant_id,),
        ).fetchall()
        if key_rows:
            return
        # Never regenerate a missing key if tenant data already exists without keys!
        profile_exists = conn.execute(
            "SELECT 1 FROM candidate_profiles WHERE tenant_id = %s LIMIT 1;",
            (principal.tenant_id,),
        ).fetchone()
        if profile_exists is not None:
            raise EncryptionKeyMissingError(
                "Candidate has existing profile data but no encryption key; refusing silent key regeneration."
            )
        key_manager.provision_initial_key(principal, conn=conn)
