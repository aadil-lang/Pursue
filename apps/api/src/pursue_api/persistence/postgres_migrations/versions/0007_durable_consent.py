"""P2-06: Durable tenant-scoped external AI consent grants, audit events, and preview tokens.

Revision ID: 0007_durable_consent
Revises: 0006_object_storage
Create Date: 2026-12-06
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0007_durable_consent"
down_revision: Union[str, Sequence[str], None] = "0006_object_storage"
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
        CREATE TABLE IF NOT EXISTS ai_consent_grants (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL CHECK (
                permitted_operation IN (
                    'extract_resume_suggestions',
                    'generate_application_drafts',
                    'generate_interview_practice'
                )
            ),
            provider TEXT NOT NULL CHECK (provider IN ('gemini')),
            model_tiers_json JSONB NOT NULL,
            allowed_model_ids_json JSONB NOT NULL,
            data_categories_json JSONB NOT NULL,
            include_document_content BOOLEAN NOT NULL DEFAULT FALSE,
            status TEXT NOT NULL CHECK (
                status IN ('active', 'revoked', 'expired', 'superseded')
            ),
            policy_version TEXT NOT NULL,
            disclosure_text TEXT NOT NULL,
            disclosure_sha256 TEXT NOT NULL,
            grant_note TEXT,
            revocation_reason TEXT,
            superseded_by_grant_id UUID,
            granted_by_actor_id TEXT,
            revoked_by_actor_id TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            effective_at TIMESTAMPTZ NOT NULL,
            expires_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            superseded_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL,
            UNIQUE (tenant_id, id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_consent_active_grant
            ON ai_consent_grants (tenant_id, provider, consent_purpose)
            WHERE status = 'active';

        CREATE INDEX IF NOT EXISTS idx_ai_consent_grants_tenant_purpose
            ON ai_consent_grants (tenant_id, consent_purpose, created_at DESC);

        ALTER TABLE ai_consent_grants ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ai_consent_grants FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_ai_consent_grants ON ai_consent_grants
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE ai_consent_grants FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE ai_consent_grants TO {app_role};

        CREATE TABLE IF NOT EXISTS ai_consent_events (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            grant_id UUID,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL,
            event_type TEXT NOT NULL CHECK (
                event_type IN (
                    'granted',
                    'revoked',
                    'superseded',
                    'expired',
                    'transmission_authorized',
                    'transmission_blocked'
                )
            ),
            provider TEXT NOT NULL,
            model_tier TEXT,
            model_id TEXT,
            data_categories_json JSONB NOT NULL,
            include_document_content BOOLEAN NOT NULL DEFAULT FALSE,
            decision TEXT NOT NULL CHECK (
                decision IN ('allowed', 'denied', 'lifecycle_change')
            ),
            reason_code TEXT,
            actor_id TEXT,
            request_id TEXT,
            policy_version TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, grant_id)
                REFERENCES ai_consent_grants(tenant_id, id) ON DELETE SET NULL (grant_id)
        );

        CREATE INDEX IF NOT EXISTS idx_ai_consent_events_tenant_created
            ON ai_consent_events (tenant_id, created_at DESC, id DESC);

        ALTER TABLE ai_consent_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ai_consent_events FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_ai_consent_events ON ai_consent_events
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE ai_consent_events FROM PUBLIC;
        REVOKE ALL ON TABLE ai_consent_events FROM {app_role};
        GRANT SELECT, INSERT ON TABLE ai_consent_events TO {app_role};

        CREATE TABLE IF NOT EXISTS ai_preview_tokens (
            token_sha256 BYTEA PRIMARY KEY CHECK (octet_length(token_sha256) = 32),
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL,
            provider TEXT NOT NULL,
            model_tier TEXT NOT NULL,
            model_id TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            data_categories_json JSONB NOT NULL,
            include_document_content BOOLEAN NOT NULL DEFAULT FALSE,
            source_reference TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ
        );

        CREATE INDEX IF NOT EXISTS idx_ai_preview_tokens_tenant_exp
            ON ai_preview_tokens (tenant_id, expires_at);

        ALTER TABLE ai_preview_tokens ENABLE ROW LEVEL SECURITY;
        ALTER TABLE ai_preview_tokens FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_ai_preview_tokens ON ai_preview_tokens
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE ai_preview_tokens FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE ai_preview_tokens TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS tenant_isolation_ai_preview_tokens ON ai_preview_tokens;
        DROP TABLE IF EXISTS ai_preview_tokens;

        DROP POLICY IF EXISTS tenant_isolation_ai_consent_events ON ai_consent_events;
        DROP TABLE IF EXISTS ai_consent_events;

        DROP POLICY IF EXISTS tenant_isolation_ai_consent_grants ON ai_consent_grants;
        DROP INDEX IF EXISTS uq_ai_consent_active_grant;
        DROP TABLE IF EXISTS ai_consent_grants;
        """
    )
