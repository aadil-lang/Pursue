"""Programmatic Alembic migration helpers for PURSUE PostgreSQL foundation."""

from __future__ import annotations

import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

_PG_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_MIGRATIONS_DIR = Path(__file__).resolve().parent
_ALEMBIC_INI_PATH = _MIGRATIONS_DIR.parents[3] / "alembic.ini"


def to_sqlalchemy_psycopg_url(dsn: str) -> str:
    """Normalize a standard PostgreSQL DSN to SQLAlchemy's psycopg v3 driver URL."""
    cleaned = dsn.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    if cleaned.startswith("postgresql+psycopg://"):
        return cleaned
    raise ValueError("PostgreSQL DSN must start with 'postgres://' or 'postgresql://'.")


def build_alembic_config(
    *,
    dsn: str,
    app_role: str = "pursue_app",
    crawler_role: str = "pursue_public_crawler",
) -> Config:
    """Create an Alembic Config bound dynamically without exposing credentials in ini files."""
    if not _PG_IDENTIFIER_RE.fullmatch(app_role):
        raise ValueError("Invalid app_role PostgreSQL identifier.")
    if not _PG_IDENTIFIER_RE.fullmatch(crawler_role):
        raise ValueError("Invalid crawler_role PostgreSQL identifier.")

    cfg = Config(str(_ALEMBIC_INI_PATH)) if _ALEMBIC_INI_PATH.exists() else Config()
    cfg.set_main_option("script_location", str(_MIGRATIONS_DIR).replace("%", "%%"))
    cfg.attributes["sqlalchemy_url"] = to_sqlalchemy_psycopg_url(dsn)
    cfg.attributes["app_role"] = app_role
    cfg.attributes["crawler_role"] = crawler_role
    return cfg


def upgrade_postgres_head(
    dsn: str,
    *,
    app_role: str = "pursue_app",
    crawler_role: str = "pursue_public_crawler",
    revision: str = "head",
) -> None:
    """Apply PostgreSQL Alembic migrations forward to `revision` (default: head)."""
    cfg = build_alembic_config(dsn=dsn, app_role=app_role, crawler_role=crawler_role)
    command.upgrade(cfg, revision)


def downgrade_postgres(
    dsn: str,
    *,
    revision: str = "base",
    app_role: str = "pursue_app",
    crawler_role: str = "pursue_public_crawler",
) -> None:
    """Roll back PostgreSQL Alembic migrations cleanly to `revision` (default: base)."""
    cfg = build_alembic_config(dsn=dsn, app_role=app_role, crawler_role=crawler_role)
    command.downgrade(cfg, revision)


def current_postgres_revision(dsn: str) -> str | None:
    """Return the active Alembic revision string from `alembic_version`, or None if uninitialized."""
    engine = create_engine(to_sqlalchemy_psycopg_url(dsn), poolclass=NullPool)
    try:
        with engine.connect() as conn:
            exists = conn.execute(
                text(
                    "SELECT to_regclass('public.alembic_version') IS NOT NULL;"
                )
            ).scalar()
            if not exists:
                return None
            return conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1;")).scalar()
    finally:
        engine.dispose()
