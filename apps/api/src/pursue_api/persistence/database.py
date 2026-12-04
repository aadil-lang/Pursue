"""Storage boundary protocols and encryption-readiness contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True, slots=True)
class DatabaseHealth:
    """Health snapshot reported by the persistence boundary."""

    status: Literal["ok", "error"]
    backend: Literal["sqlite", "vercel_staging", "postgres"]
    encrypted: bool


class StorageKeyProvider(Protocol):
    """Interface for retrieving and provisioning the database encryption key."""

    def is_encryption_enabled(self) -> bool:
        """Return whether database encryption is active."""
        ...

    def get_existing_key(self) -> str | None:
        """Return the existing database key if present, or None if not yet stored."""
        ...

    def create_and_store_key(self) -> str:
        """Generate a new cryptographically secure key and store it outside the DB."""
        ...


class UnencryptedStorageKeyProvider:
    """Explicit unencrypted marker; rejected by SQLCipher storage boundary."""

    def is_encryption_enabled(self) -> bool:
        return False

    def get_existing_key(self) -> str | None:
        return None

    def create_and_store_key(self) -> str:
        raise RuntimeError("Unencrypted storage key provider cannot generate keys.")


class DatabaseBoundary(Protocol):
    """Persistence boundary isolating SQLCipher details from domain and API layers."""

    def initialize(self) -> None:
        """Prepare the local encrypted database connection and apply migrations."""
        ...

    def check_health(self) -> DatabaseHealth:
        """Verify database reachability and active encryption."""
        ...

    def close(self) -> None:
        """Release any open database resources."""
        ...
