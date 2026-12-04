"""SQLCipher-encrypted implementation of the local-first persistence boundary."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

try:
    from sqlcipher3 import dbapi2 as sqlcipher
except ImportError:  # pragma: no cover - optional in hosted non-SQLite builds
    sqlcipher = None  # type: ignore[assignment]

from pursue_api.core.exceptions import (
    DatabaseDecryptionError,
    MissingEncryptionKeyError,
    PersistenceError,
)
from pursue_api.persistence.database import DatabaseHealth, StorageKeyProvider
from pursue_api.persistence.migrations import apply_migrations

logger = logging.getLogger("pursue_api.persistence.sqlite")

_HEX_KEY_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
_BUSY_TIMEOUT_MS = 5000


def _format_pragma_key(key: str) -> str:
    if _HEX_KEY_PATTERN.fullmatch(key):
        return f"PRAGMA key = \"x'{key}'\";"
    escaped = key.replace("'", "''")
    return f"PRAGMA key = '{escaped}';"


class _LockedCursor:
    """Thread-safe cursor proxy synchronizing row retrieval under the boundary lock."""

    def __init__(self, cursor: Any, lock: threading.RLock) -> None:
        self._cursor = cursor
        self._lock = lock

    def fetchone(self) -> Any:
        with self._lock:
            return self._cursor.fetchone()

    def fetchmany(self, size: int | None = None) -> list[Any]:
        with self._lock:
            return self._cursor.fetchmany(size) if size is not None else self._cursor.fetchmany()

    def fetchall(self) -> list[Any]:
        with self._lock:
            return self._cursor.fetchall()

    def close(self) -> None:
        with self._lock:
            self._cursor.close()

    @property
    def rowcount(self) -> int:
        with self._lock:
            return int(self._cursor.rowcount)

    @property
    def lastrowid(self) -> Any:
        with self._lock:
            return self._cursor.lastrowid

    @property
    def description(self) -> Any:
        with self._lock:
            return self._cursor.description

    def __iter__(self) -> Iterator[Any]:
        with self._lock:
            rows = self._cursor.fetchall()
        return iter(rows)


class _LockedConnectionProxy:
    """Synchronized SQLCipher connection wrapper for legacy single-query callers."""

    def __init__(self, boundary: "SQLiteStorageBoundary") -> None:
        self._boundary = boundary

    def execute(self, sql: str, parameters: Any = ()) -> _LockedCursor:
        with self._boundary._lock:
            conn = self._boundary._ensure_connection()
            cur = conn.execute(sql, parameters) if parameters != () else conn.execute(sql)
            return _LockedCursor(cur, self._boundary._lock)

    def executemany(self, sql: str, seq_of_parameters: Any) -> _LockedCursor:
        with self._boundary._lock:
            conn = self._boundary._ensure_connection()
            return _LockedCursor(conn.executemany(sql, seq_of_parameters), self._boundary._lock)

    def executescript(self, sql_script: str) -> _LockedCursor:
        with self._boundary._lock:
            conn = self._boundary._ensure_connection()
            return _LockedCursor(conn.executescript(sql_script), self._boundary._lock)

    def cursor(self) -> _LockedCursor:
        with self._boundary._lock:
            conn = self._boundary._ensure_connection()
            return _LockedCursor(conn.cursor(), self._boundary._lock)

    @property
    def in_transaction(self) -> bool:
        with self._boundary._lock:
            conn = self._boundary._ensure_connection()
            return bool(conn.in_transaction)


class SQLiteStorageBoundary:
    """Local SQLCipher storage boundary backed by an external StorageKeyProvider.

    Serializes connection initialization, reads, and full transaction lifecycles
    across worker threads and async tasks on the single shared SQLCipher connection.
    Never falls back to unencrypted plaintext SQLite.
    """

    def __init__(
        self,
        db_path: str,
        *,
        key_provider: StorageKeyProvider,
    ) -> None:
        if sqlcipher is None:
            raise PersistenceError(
                "sqlcipher3 package is not installed; local SQLCipher storage is unavailable."
            )
        if key_provider is None or not key_provider.is_encryption_enabled():
            raise PersistenceError(
                "Unencrypted SQLite storage is disabled; an active encryption key provider is required."
            )
        self._db_path = db_path
        self._key_provider = key_provider
        self._connection: Any | None = None
        self._cipher_version: str | None = None
        self._lock = threading.RLock()
        self._in_transaction = False

    @property
    def is_in_memory(self) -> bool:
        return self._db_path == ":memory:"

    @property
    def cipher_version(self) -> str | None:
        with self._lock:
            return self._cipher_version

    def _resolve_or_provision_key(self) -> str:
        db_exists = (
            (not self.is_in_memory)
            and Path(self._db_path).exists()
            and Path(self._db_path).stat().st_size > 0
        )

        existing_key = self._key_provider.get_existing_key()
        if db_exists:
            if existing_key is None:
                raise MissingEncryptionKeyError(
                    "Database file exists on disk, but its encryption key was not found in the credential store."
                )
            return existing_key

        if existing_key is not None:
            return existing_key

        return self._key_provider.create_and_store_key()

    def _open_encrypted_connection(self, key: str) -> tuple[Any, str]:
        if not self.is_in_memory:
            db_file = Path(self._db_path)
            db_file.parent.mkdir(parents=True, exist_ok=True)

        conn = sqlcipher.connect(self._db_path, check_same_thread=False)
        try:
            conn.row_factory = sqlcipher.Row
            conn.execute(_format_pragma_key(key))

            cipher_row = conn.execute("PRAGMA cipher_version;").fetchone()
            cipher_version = str(cipher_row[0]).strip() if cipher_row and cipher_row[0] else ""
            if not cipher_version:
                raise PersistenceError(
                    "SQLCipher encryption could not be verified on the database connection."
                )

            conn.execute(f"PRAGMA busy_timeout = {_BUSY_TIMEOUT_MS};")
            conn.execute("PRAGMA foreign_keys = ON;")
            # Forces SQLCipher to validate key HMAC/header against existing DB pages.
            conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()

            if not self.is_in_memory:
                conn.execute("PRAGMA journal_mode = WAL;")

            return conn, cipher_version
        except PersistenceError:
            conn.close()
            raise
        except sqlcipher.DatabaseError as exc:
            conn.close()
            logger.error(
                "Failed to decrypt or read SQLCipher database.",
                extra={"error_type": type(exc).__name__},
            )
            raise DatabaseDecryptionError(
                "Failed to open encrypted local database. The encryption key may be invalid or the database may be corrupted."
            ) from exc
        except sqlcipher.Error as exc:
            conn.close()
            logger.error(
                "SQLCipher database error during connection setup.",
                extra={"error_type": type(exc).__name__},
            )
            raise PersistenceError("Failed to initialize local encrypted database.") from exc
        except Exception:
            conn.close()
            raise

    def _ensure_connection(self) -> Any:
        """Internal locked helper returning the active raw SQLCipher connection."""
        if self._connection is None:
            self.initialize()
        assert self._connection is not None
        return self._connection

    def initialize(self) -> None:
        """Initialize the encrypted SQLCipher connection and apply schema migrations."""
        with self._lock:
            if self._connection is not None:
                return

            key = self._resolve_or_provision_key()
            conn, cipher_version = self._open_encrypted_connection(key)
            try:
                applied_migrations = apply_migrations(conn)
            except Exception as exc:
                conn.close()
                if isinstance(exc, PersistenceError):
                    raise
                logger.error(
                    "Failed to apply encrypted schema migrations.",
                    extra={"error_type": type(exc).__name__},
                )
                raise PersistenceError("Failed to initialize encrypted database schema.") from exc

            self._connection = conn
            self._cipher_version = cipher_version
            logger.info(
                "Encrypted SQLCipher storage boundary initialized.",
                extra={
                    "backend": "sqlite",
                    "in_memory": self.is_in_memory,
                    "encrypted": True,
                    "cipher_version": cipher_version,
                    "applied_migrations": applied_migrations,
                },
            )

    def check_health(self) -> DatabaseHealth:
        """Verify database reachability and active SQLCipher encryption."""
        with self._lock:
            try:
                conn = self._ensure_connection()
                cipher_row = conn.execute("PRAGMA cipher_version;").fetchone()
                cipher_active = bool(cipher_row and str(cipher_row[0]).strip())
                conn.execute("SELECT 1;").fetchone()

                if not cipher_active or not self._key_provider.is_encryption_enabled():
                    return DatabaseHealth(
                        status="error",
                        backend="sqlite",
                        encrypted=False,
                    )

                return DatabaseHealth(
                    status="ok",
                    backend="sqlite",
                    encrypted=True,
                )
            except (PersistenceError, sqlcipher.Error) as exc:
                logger.warning(
                    "Encrypted database health check failed.",
                    extra={"error_type": type(exc).__name__},
                )
                return DatabaseHealth(
                    status="error",
                    backend="sqlite",
                    encrypted=False,
                )

    def close(self) -> None:
        """Close the active encrypted database connection if open."""
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None
                self._cipher_version = None
                self._in_transaction = False
                logger.info("Encrypted SQLCipher storage boundary closed.")

    def get_connection(self) -> _LockedConnectionProxy:
        """Return a thread-safe SQLCipher connection proxy."""
        with self._lock:
            self._ensure_connection()
        return _LockedConnectionProxy(self)

    @contextmanager
    def read_connection(self) -> Iterator[Any]:
        """Hold the boundary lock across a multi-statement read snapshot."""
        with self._lock:
            conn = self._ensure_connection()
            yield conn

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """Run operations inside an explicit, serialized SQLCipher transaction.

        Prevents cross-thread interleaving and rejects nested transaction attempts
        explicitly instead of silently committing another caller's work.
        """
        with self._lock:
            conn = self._ensure_connection()
            if self._in_transaction or conn.in_transaction:
                raise PersistenceError(
                    "Nested SQLCipher transactions are not supported on the active connection."
                )

            self._in_transaction = True
            conn.execute("BEGIN IMMEDIATE;")
            try:
                yield conn
            except BaseException:
                try:
                    if conn.in_transaction:
                        conn.rollback()
                finally:
                    self._in_transaction = False
                raise
            else:
                try:
                    if conn.in_transaction:
                        conn.commit()
                finally:
                    self._in_transaction = False
