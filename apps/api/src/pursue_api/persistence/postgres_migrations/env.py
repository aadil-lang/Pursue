"""Alembic migration environment configured for PURSUE PostgreSQL."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from pursue_api.persistence.postgres_migrations import to_sqlalchemy_psycopg_url

config = context.config

if config.config_file_name is not None:
    try:
        fileConfig(config.config_file_name)
    except Exception:
        pass


def _resolve_sqlalchemy_url() -> str:
    attr_url = config.attributes.get("sqlalchemy_url")
    if isinstance(attr_url, str) and attr_url.strip():
        return attr_url.strip()

    env_dsn = (
        os.environ.get("PURSUE_POSTGRES_MIGRATION_DSN", "").strip()
        or os.environ.get("PURSUE_POSTGRES_DSN", "").strip()
    )
    if env_dsn:
        return to_sqlalchemy_psycopg_url(env_dsn)

    main_url = config.get_main_option("sqlalchemy.url")
    if main_url:
        return to_sqlalchemy_psycopg_url(main_url)

    raise RuntimeError(
        "No PostgreSQL migration URL configured (set PURSUE_POSTGRES_MIGRATION_DSN)."
    )


def run_migrations_offline() -> None:
    url = _resolve_sqlalchemy_url()
    context.configure(
        url=url,
        target_metadata=None,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _resolve_sqlalchemy_url()
    connectable = create_engine(url, poolclass=NullPool)

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()

    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
