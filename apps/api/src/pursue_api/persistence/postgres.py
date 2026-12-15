"""PostgreSQL pooled storage boundary with transaction-scoped RLS tenant context."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    MissingTenantContextError,
    PersistenceError,
)
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.persistence.database import DatabaseHealth

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError:  # pragma: no cover - optional when postgres extra is absent
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]
    ConnectionPool = None  # type: ignore[assignment,misc]

logger = logging.getLogger("pursue_api.persistence.postgres")

_SSLMODE_IN_DSN_RE = re.compile(r"(?:^|[?&;\s])sslmode=([a-z-]+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class RuntimeRoleStatus:
    """PostgreSQL role privilege audit snapshot for RLS defense-in-depth verification."""

    role_name: str
    is_superuser: bool
    bypass_rls: bool

    @property
    def is_least_privilege(self) -> bool:
        return not self.is_superuser and not self.bypass_rls


class PostgresStorageBoundary:
    """Hosted PostgreSQL persistence boundary backed by psycopg_pool.ConnectionPool.

    Enforces:
    - Short-lived connection pooling compatible with transaction-mode poolers (`prepare_threshold=None`).
    - Transaction-scoped `SET LOCAL` tenant isolation (`app.current_tenant_id`) bound to a
      `TrustedTenantPrincipal`.
    - Connection pool reset on return so pooled connections cannot retain tenant context.
    - Explicit fail-closed separation between Zone A shared reads and Zone B tenant writes/reads.
    """

    def __init__(
        self,
        dsn: str,
        *,
        min_size: int = 1,
        max_size: int = 5,
        connect_timeout_seconds: float = 10.0,
        statement_timeout_ms: int = 15000,
        sslmode: str = "require",
        prepare_statements: bool = False,
        enforce_non_bypass_role: bool = False,
        enforce_secure_ssl: bool = False,
        envelope_encryption_configured: bool = False,
    ) -> None:
        if psycopg is None or ConnectionPool is None or dict_row is None:
            raise PersistenceError(
                "psycopg and psycopg_pool packages are required for PostgresStorageBoundary.",
                code="postgres_driver_missing",
            )
        cleaned_dsn = dsn.strip()
        if not cleaned_dsn:
            raise ConfigurationError("PostgreSQL DSN cannot be empty.")
        if max_size < min_size or max_size < 1:
            raise ConfigurationError("Invalid PostgreSQL pool size configuration.")

        dsn_ssl = _SSLMODE_IN_DSN_RE.search(cleaned_dsn)
        effective_sslmode = dsn_ssl.group(1).lower() if dsn_ssl else sslmode.strip().lower()
        if enforce_secure_ssl and effective_sslmode in ("disable", "allow"):
            raise ConfigurationError(
                "Insecure sslmode ('disable' or 'allow') is forbidden in production hosted_postgres mode."
            )

        self._dsn = cleaned_dsn
        self._min_size = min_size
        self._max_size = max_size
        self._connect_timeout_seconds = connect_timeout_seconds
        self._statement_timeout_ms = statement_timeout_ms
        self._sslmode = effective_sslmode
        self._dsn_has_sslmode = dsn_ssl is not None
        self._prepare_statements = prepare_statements
        self._enforce_non_bypass_role = enforce_non_bypass_role
        self._envelope_encryption_configured = envelope_encryption_configured

        self._pool: Any | None = None
        self._lock = threading.RLock()

    @classmethod
    def from_settings(cls, settings: Settings) -> "PostgresStorageBoundary":
        """Construct a PostgresStorageBoundary from validated Settings."""
        if settings.postgres_dsn is None or not settings.postgres_dsn.get_secret_value().strip():
            raise ConfigurationError(
                "PURSUE_POSTGRES_DSN is required to construct PostgresStorageBoundary."
            )
        return cls(
            settings.postgres_dsn.get_secret_value(),
            min_size=settings.postgres_pool_min_size,
            max_size=settings.postgres_pool_max_size,
            connect_timeout_seconds=settings.postgres_connect_timeout_seconds,
            statement_timeout_ms=settings.postgres_statement_timeout_ms,
            sslmode=settings.postgres_sslmode,
            prepare_statements=settings.postgres_prepare_statements,
            enforce_non_bypass_role=(settings.env == "production"),
            enforce_secure_ssl=(settings.env == "production"),
            envelope_encryption_configured=(settings.kms_provider != "none"),
        )

    @staticmethod
    def _reset_connection(conn: Any) -> None:
        """Clear transaction-local and session-level tenant GUCs before pool return."""
        try:
            if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
                conn.rollback()
            conn.execute("RESET app.current_tenant_id;")
            if not conn.autocommit:
                conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

    def _build_connect_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "row_factory": dict_row,
            "connect_timeout": max(1, int(self._connect_timeout_seconds)),
            "prepare_threshold": 5 if self._prepare_statements else None,
        }
        if not self._dsn_has_sslmode and self._sslmode:
            kwargs["sslmode"] = self._sslmode
        return kwargs

    def _ensure_pool(self) -> Any:
        with self._lock:
            if self._pool is None:
                self.initialize()
            assert self._pool is not None
            return self._pool

    def initialize(self) -> None:
        """Open the PostgreSQL ConnectionPool, verify connectivity, and check role posture."""
        with self._lock:
            if self._pool is not None:
                return
            pool = ConnectionPool(
                conninfo=self._dsn,
                kwargs=self._build_connect_kwargs(),
                min_size=self._min_size,
                max_size=self._max_size,
                open=False,
                check=ConnectionPool.check_connection,
                reset=self._reset_connection,
                timeout=max(5.0, self._connect_timeout_seconds),
            )
            try:
                pool.open(wait=True, timeout=max(5.0, self._connect_timeout_seconds))
                with pool.connection() as conn:
                    row = conn.execute("SELECT 1 AS ok;").fetchone()
                    if not row or int(row["ok"]) != 1:
                        raise PersistenceError("PostgreSQL health probe failed during startup.")
                    if not conn.autocommit:
                        conn.commit()
                self._pool = pool
                if self._enforce_non_bypass_role:
                    role_status = self.verify_runtime_role()
                    if not role_status.is_least_privilege:
                        raise ConfigurationError(
                            "PostgreSQL runtime role must not be SUPERUSER or hold BYPASSRLS."
                        )
                logger.info(
                    "PostgreSQL pooled storage boundary initialized.",
                    extra={
                        "pool_min": self._min_size,
                        "pool_max": self._max_size,
                        "prepare_statements": self._prepare_statements,
                    },
                )
            except Exception as exc:
                pool.close()
                self._pool = None
                if isinstance(exc, (ConfigurationError, PersistenceError)):
                    raise
                logger.error(
                    "Failed to initialize PostgreSQL storage boundary.",
                    extra={"error_type": type(exc).__name__},
                )
                raise PersistenceError(
                    "Failed to initialize PostgreSQL connection pool."
                ) from exc

    def verify_runtime_role(self) -> RuntimeRoleStatus:
        """Inspect the active PostgreSQL runtime role for SUPERUSER or BYPASSRLS."""
        pool = self._ensure_pool()
        with pool.connection() as conn:
            row = conn.execute(
                """
                SELECT
                    current_user AS role_name,
                    rolsuper AS is_superuser,
                    rolbypassrls AS bypass_rls
                FROM pg_roles
                WHERE rolname = current_user;
                """
            ).fetchone()
            if not conn.autocommit:
                conn.commit()
        if not row:
            raise PersistenceError("Unable to inspect current PostgreSQL runtime role.")
        return RuntimeRoleStatus(
            role_name=str(row["role_name"]),
            is_superuser=bool(row["is_superuser"]),
            bypass_rls=bool(row["bypass_rls"]),
        )

    def check_health(self) -> DatabaseHealth:
        """Verify PostgreSQL pool reachability with a lightweight read probe."""
        try:
            pool = self._ensure_pool()
            with pool.connection() as conn:
                row = conn.execute("SELECT 1 AS ok;").fetchone()
                if not conn.autocommit:
                    conn.commit()
            is_ok = bool(row and int(row["ok"]) == 1)
            return DatabaseHealth(
                status="ok" if is_ok else "error",
                backend="postgres",
                encrypted=self._envelope_encryption_configured if is_ok else False,
            )
        except Exception as exc:
            logger.error(
                "PostgreSQL health check failed.",
                extra={"error_type": type(exc).__name__},
            )
            return DatabaseHealth(
                status="error",
                backend="postgres",
                encrypted=False,
            )

    @contextmanager
    def tenant_transaction(
        self, principal: TrustedTenantPrincipal
    ) -> Iterator[Any]:
        """Execute work inside a transaction with `SET LOCAL app.current_tenant_id`."""
        if not isinstance(principal, TrustedTenantPrincipal) or not principal.issued_by_trusted_boundary:
            raise MissingTenantContextError(
                "A server-verified TrustedTenantPrincipal is required for tenant database transactions."
            )
        pool = self._ensure_pool()
        with pool.connection() as conn:
            if not conn.autocommit:
                conn.rollback()
            with conn.transaction():
                conn.execute(
                    "SELECT set_config('statement_timeout', %s, true);",
                    (str(max(100, int(self._statement_timeout_ms))),),
                )
                conn.execute(
                    "SELECT set_config('app.current_tenant_id', %s, true);",
                    (str(principal.tenant_id),),
                )
                try:
                    yield conn
                finally:
                    # Transaction exit commits or rolls back SET LOCAL; clear explicitly if still active.
                    if conn.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS:
                        conn.execute("SELECT set_config('app.current_tenant_id', '', true);")

    @contextmanager
    def public_transaction(self, *, read_only: bool = True) -> Iterator[Any]:
        """Execute Zone A shared public intelligence queries with empty tenant context."""
        pool = self._ensure_pool()
        with pool.connection() as conn:
            if not conn.autocommit:
                conn.rollback()
            with conn.transaction():
                conn.execute(
                    "SELECT set_config('statement_timeout', %s, true);",
                    (str(max(100, int(self._statement_timeout_ms))),),
                )
                conn.execute("SELECT set_config('app.current_tenant_id', '', true);")
                if read_only:
                    conn.execute("SET LOCAL TRANSACTION READ ONLY;")
                yield conn

    def _raise_unmigrated_repository(self) -> Any:
        raise PersistenceError(
            "SQLCipher repository calls are disabled in hosted_postgres mode "
            "(pending Phase 2 P2-04 PostgreSQL repositories).",
            code="postgres_repositories_pending_p2_04",
        )

    def get_connection(self) -> Any:
        self._raise_unmigrated_repository()

    @contextmanager
    def read_connection(self) -> Iterator[Any]:
        self._raise_unmigrated_repository()
        yield None  # pragma: no cover

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        self._raise_unmigrated_repository()
        yield None  # pragma: no cover

    def close(self) -> None:
        """Close the PostgreSQL connection pool gracefully."""
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None
                logger.info("PostgreSQL pooled storage boundary closed.")
