"""P2-05: Private object storage document_assets table and export linkage.

Revision ID: 0006_object_storage
Revises: 0005_encrypted_repos
Create Date: 2026-12-06
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0006_object_storage"
down_revision: Union[str, Sequence[str], None] = "0005_encrypted_repos"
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
        CREATE TABLE IF NOT EXISTS document_assets (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            profile_id UUID,
            prep_id UUID,
            document_kind TEXT NOT NULL CHECK (
                document_kind IN (
                    'resume_source',
                    'application_export_pdf',
                    'application_export_docx',
                    'application_export_markdown'
                )
            ),
            storage_provider TEXT NOT NULL CHECK (
                storage_provider IN ('local_filesystem', 's3_compatible')
            ),
            storage_bucket TEXT NOT NULL,
            staging_object_key TEXT,
            encrypted_object_key TEXT,
            ephemeral_download_key TEXT,
            ephemeral_download_expires_at TIMESTAMPTZ,
            upload_state TEXT NOT NULL CHECK (
                upload_state IN (
                    'pending_upload',
                    'uploaded',
                    'verified',
                    'processing',
                    'processed',
                    'failed',
                    'expired',
                    'deleted'
                )
            ),
            content_type TEXT NOT NULL,
            expected_size_bytes BIGINT,
            expected_sha256 TEXT,
            actual_size_bytes BIGINT,
            actual_sha256 TEXT,
            blob_encryption_key_version INTEGER,
            encrypted_payload BYTEA NOT NULL,
            encryption_key_version INTEGER NOT NULL,
            upload_intent_expires_at TIMESTAMPTZ,
            verified_at TIMESTAMPTZ,
            processed_at TIMESTAMPTZ,
            deleted_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CONSTRAINT chk_p205_document_assets_enc_only
                CHECK (encrypted_payload IS NOT NULL AND encryption_key_version IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE SET NULL (prep_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_document_assets_tenant_state
            ON document_assets (tenant_id, upload_state, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_document_assets_tenant_profile
            ON document_assets (tenant_id, profile_id, created_at DESC);

        CREATE INDEX IF NOT EXISTS idx_document_assets_cleanup
            ON document_assets (upload_state, upload_intent_expires_at, ephemeral_download_expires_at);

        ALTER TABLE document_assets ENABLE ROW LEVEL SECURITY;
        ALTER TABLE document_assets FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_document_assets ON document_assets
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE document_assets FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE document_assets TO {app_role};

        ALTER TABLE application_exports
            ADD COLUMN IF NOT EXISTS document_id UUID;

        ALTER TABLE application_exports
            ADD CONSTRAINT fk_app_exports_tenant_document
            FOREIGN KEY (tenant_id, document_id)
            REFERENCES document_assets(tenant_id, id) ON DELETE SET NULL (document_id);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE application_exports
            DROP CONSTRAINT IF EXISTS fk_app_exports_tenant_document;
        ALTER TABLE application_exports
            DROP COLUMN IF EXISTS document_id;

        DROP POLICY IF EXISTS tenant_isolation_document_assets ON document_assets;
        DROP TABLE IF EXISTS document_assets;
        """
    )
