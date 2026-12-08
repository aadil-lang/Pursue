"""Zone B: Per-candidate wrapped DEK metadata table with FORCE ROW LEVEL SECURITY.

Revision ID: 0003_tenant_envelope_keys
Revises: 0002_tenant_intel_rls
Create Date: 2026-12-05
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0003_tenant_envelope_keys"
down_revision: Union[str, Sequence[str], None] = "0002_tenant_intel_rls"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def _validated_app_role() -> str:
    raw = context.config.attributes.get("app_role", "pursue_app")
    role = str(raw).strip() if raw is not None else "pursue_app"
    if not _IDENT_RE.fullmatch(role):
        raise ValueError("Invalid PostgreSQL role identifier for app_role.")
    return role


def upgrade() -> None:
    app_role = _validated_app_role()

    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS tenant_encryption_keys (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            key_version INTEGER NOT NULL CHECK (key_version >= 1),
            status TEXT NOT NULL CHECK (
                status IN ('active', 'retired_decrypt_only', 'revoked')
            ),
            kms_provider TEXT NOT NULL CHECK (
                kms_provider IN ('aws_kms', 'gcp_kms', 'local_kms_emulator')
            ),
            kms_key_id TEXT NOT NULL,
            kms_key_version TEXT NOT NULL,
            wrapping_algorithm TEXT NOT NULL,
            dek_algorithm TEXT NOT NULL CHECK (dek_algorithm IN ('AES-256-GCM')),
            wrapped_dek BYTEA,
            encryption_context_json JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            rotated_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            CHECK (
                status = 'revoked'
                OR (wrapped_dek IS NOT NULL AND octet_length(wrapped_dek) >= 16)
            ),
            UNIQUE (tenant_id, key_version),
            UNIQUE (tenant_id, id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_tenant_active_dek
            ON tenant_encryption_keys (tenant_id)
            WHERE status = 'active';

        CREATE INDEX IF NOT EXISTS idx_tenant_encryption_keys_lookup
            ON tenant_encryption_keys (tenant_id, status, key_version DESC);

        ALTER TABLE tenant_encryption_keys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE tenant_encryption_keys FORCE ROW LEVEL SECURITY;

        CREATE POLICY tenant_isolation_tenant_encryption_keys ON tenant_encryption_keys
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);

        REVOKE ALL ON TABLE tenant_encryption_keys FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE ON TABLE tenant_encryption_keys TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS tenant_isolation_tenant_encryption_keys ON tenant_encryption_keys;
        DROP INDEX IF EXISTS uq_tenant_active_dek;
        DROP INDEX IF EXISTS idx_tenant_encryption_keys_lookup;
        DROP TABLE IF EXISTS tenant_encryption_keys CASCADE;
        """
    )
