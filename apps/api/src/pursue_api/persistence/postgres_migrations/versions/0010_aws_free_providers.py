"""AWS-free encryption & private storage provider migration with legacy-data guardrails.

Revision ID: 0010_aws_free_providers
Revises: 0009_security_ops_hardening
Create Date: 2026-12-14
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0010_aws_free_providers"
down_revision: Union[str, Sequence[str], None] = "0009_security_ops_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_conname TEXT;
            v_has_legacy_kms BOOLEAN := FALSE;
            v_has_legacy_storage BOOLEAN := FALSE;
        BEGIN
            FOR v_conname IN
                SELECT c.conname
                FROM pg_constraint c
                JOIN pg_class t ON c.conrelid = t.oid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = current_schema()
                  AND t.relname = 'tenant_encryption_keys'
                  AND c.contype = 'c'
                  AND pg_get_constraintdef(c.oid) LIKE '%kms_provider%'
            LOOP
                EXECUTE format(
                    'ALTER TABLE tenant_encryption_keys DROP CONSTRAINT IF EXISTS %I',
                    v_conname
                );
            END LOOP;

            SELECT EXISTS (
                SELECT 1
                FROM tenant_encryption_keys
                WHERE kms_provider IN ('aws_kms', 'gcp_kms')
            ) INTO v_has_legacy_kms;

            IF v_has_legacy_kms THEN
                RAISE WARNING 'Legacy aws_kms/gcp_kms rows detected in tenant_encryption_keys; retaining temporary compatibility in chk_p210_kms_provider until rewrapped.';
                ALTER TABLE tenant_encryption_keys
                    ADD CONSTRAINT chk_p210_kms_provider CHECK (
                        kms_provider IN ('env_keyring', 'local_kms_emulator', 'aws_kms', 'gcp_kms')
                    );
            ELSE
                ALTER TABLE tenant_encryption_keys
                    ADD CONSTRAINT chk_p210_kms_provider CHECK (
                        kms_provider IN ('env_keyring', 'local_kms_emulator')
                    );
            END IF;

            FOR v_conname IN
                SELECT c.conname
                FROM pg_constraint c
                JOIN pg_class t ON c.conrelid = t.oid
                JOIN pg_namespace n ON n.oid = t.relnamespace
                WHERE n.nspname = current_schema()
                  AND t.relname = 'document_assets'
                  AND c.contype = 'c'
                  AND pg_get_constraintdef(c.oid) LIKE '%storage_provider%'
            LOOP
                EXECUTE format(
                    'ALTER TABLE document_assets DROP CONSTRAINT IF EXISTS %I',
                    v_conname
                );
            END LOOP;

            SELECT EXISTS (
                SELECT 1
                FROM document_assets
                WHERE storage_provider = 's3_compatible'
            ) INTO v_has_legacy_storage;

            IF v_has_legacy_storage THEN
                RAISE WARNING 'Legacy s3_compatible rows detected in document_assets; retaining temporary compatibility in chk_p210_storage_provider until migrated.';
                ALTER TABLE document_assets
                    ADD CONSTRAINT chk_p210_storage_provider CHECK (
                        storage_provider IN ('local_filesystem', 'vercel_blob', 's3_compatible')
                    );
            ELSE
                ALTER TABLE document_assets
                    ADD CONSTRAINT chk_p210_storage_provider CHECK (
                        storage_provider IN ('local_filesystem', 'vercel_blob')
                    );
            END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            v_has_new_kms BOOLEAN := FALSE;
            v_has_new_storage BOOLEAN := FALSE;
        BEGIN
            SELECT EXISTS (
                SELECT 1
                FROM tenant_encryption_keys
                WHERE kms_provider = 'env_keyring'
            ) INTO v_has_new_kms;

            SELECT EXISTS (
                SELECT 1
                FROM document_assets
                WHERE storage_provider = 'vercel_blob'
            ) INTO v_has_new_storage;

            IF v_has_new_kms THEN
                RAISE EXCEPTION 'Cannot downgrade 0010_aws_free_providers while env_keyring DEK rows exist.';
            END IF;
            IF v_has_new_storage THEN
                RAISE EXCEPTION 'Cannot downgrade 0010_aws_free_providers while vercel_blob document rows exist.';
            END IF;

            ALTER TABLE tenant_encryption_keys DROP CONSTRAINT IF EXISTS chk_p210_kms_provider;
            ALTER TABLE tenant_encryption_keys
                ADD CONSTRAINT tenant_encryption_keys_kms_provider_check CHECK (
                    kms_provider IN ('aws_kms', 'gcp_kms', 'local_kms_emulator')
                );

            ALTER TABLE document_assets DROP CONSTRAINT IF EXISTS chk_p210_storage_provider;
            ALTER TABLE document_assets
                ADD CONSTRAINT document_assets_storage_provider_check CHECK (
                    storage_provider IN ('local_filesystem', 's3_compatible')
                );
        END $$;
        """
    )
