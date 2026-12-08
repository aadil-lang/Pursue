"""P2-08A: Distributed rate limiting, durable tenant account deletion, and retention helpers.

Revision ID: 0009_security_ops_hardening
Revises: 0008_durable_workflows
Create Date: 2026-12-07
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0009_security_ops_hardening"
down_revision: Union[str, Sequence[str], None] = "0008_durable_workflows"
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
        -- 1. Shared PostgreSQL rate-limiting bucket table (hashed keys only; zero raw IPs/PII).
        CREATE TABLE IF NOT EXISTS api_rate_limits (
            bucket_key TEXT PRIMARY KEY CHECK (char_length(bucket_key) <= 190),
            endpoint_class TEXT NOT NULL CHECK (
                endpoint_class IN ('auth', 'ai_generation', 'documents', 'workflows')
            ),
            window_started_at TIMESTAMPTZ NOT NULL,
            window_expires_at TIMESTAMPTZ NOT NULL,
            request_count INTEGER NOT NULL CHECK (request_count >= 1),
            updated_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_api_rate_limits_expires_at
            ON api_rate_limits (window_expires_at);

        ALTER TABLE api_rate_limits ENABLE ROW LEVEL SECURITY;
        ALTER TABLE api_rate_limits FORCE ROW LEVEL SECURITY;
        DO $$
        DECLARE
            v_owner TEXT := current_user;
        BEGIN
            EXECUTE format(
                'CREATE POLICY api_rate_limits_owner_only ON api_rate_limits FOR ALL '
                'USING (current_user = %L) WITH CHECK (current_user = %L)',
                v_owner, v_owner
            );
        END $$;
        REVOKE ALL ON TABLE api_rate_limits FROM PUBLIC, {app_role};

        CREATE OR REPLACE FUNCTION pub_consume_rate_limit(
            p_bucket_key TEXT,
            p_endpoint_class TEXT,
            p_window_seconds INTEGER,
            p_limit INTEGER,
            p_now TIMESTAMPTZ
        )
        RETURNS TABLE (
            allowed BOOLEAN,
            current_count INTEGER,
            reset_at TIMESTAMPTZ,
            retry_after_seconds INTEGER
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_window INTEGER;
            v_limit INTEGER;
            v_expires TIMESTAMPTZ;
            v_count INTEGER;
        BEGIN
            IF p_bucket_key IS NULL OR char_length(btrim(p_bucket_key)) = 0 OR char_length(p_bucket_key) > 190 THEN
                RAISE EXCEPTION 'Invalid rate-limit bucket key';
            END IF;
            IF p_endpoint_class NOT IN ('auth', 'ai_generation', 'documents', 'workflows') THEN
                RAISE EXCEPTION 'Invalid rate-limit endpoint class';
            END IF;
            v_window := LEAST(GREATEST(COALESCE(p_window_seconds, 60), 1), 86400);
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 60), 1), 100000);

            INSERT INTO api_rate_limits (
                bucket_key,
                endpoint_class,
                window_started_at,
                window_expires_at,
                request_count,
                updated_at
            )
            VALUES (
                p_bucket_key,
                p_endpoint_class,
                p_now,
                p_now + make_interval(secs => v_window),
                1,
                p_now
            )
            ON CONFLICT (bucket_key) DO UPDATE SET
                endpoint_class = EXCLUDED.endpoint_class,
                window_started_at = CASE
                    WHEN api_rate_limits.window_expires_at <= p_now THEN p_now
                    ELSE api_rate_limits.window_started_at
                END,
                window_expires_at = CASE
                    WHEN api_rate_limits.window_expires_at <= p_now THEN p_now + make_interval(secs => v_window)
                    ELSE api_rate_limits.window_expires_at
                END,
                request_count = CASE
                    WHEN api_rate_limits.window_expires_at <= p_now THEN 1
                    ELSE api_rate_limits.request_count + 1
                END,
                updated_at = p_now
            RETURNING api_rate_limits.request_count, api_rate_limits.window_expires_at
            INTO v_count, v_expires;

            allowed := v_count <= v_limit;
            current_count := v_count;
            reset_at := v_expires;
            retry_after_seconds := CASE
                WHEN v_count <= v_limit THEN 0
                ELSE GREATEST(1, CEIL(EXTRACT(EPOCH FROM (v_expires - p_now)))::INTEGER)
            END;
            RETURN NEXT;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER, TIMESTAMPTZ) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER, TIMESTAMPTZ) TO {app_role};

        -- 2. Extend durable workflow_runs / workflow_steps constraints for deletion & maintenance cleanup.
        ALTER TABLE workflow_runs DROP CONSTRAINT IF EXISTS workflow_runs_workflow_kind_check;
        ALTER TABLE workflow_runs
            ADD CONSTRAINT workflow_runs_workflow_kind_check CHECK (
                workflow_kind IN (
                    'discovery_crawl_pipeline',
                    'post_discovery_pipeline',
                    'action_queue_refresh',
                    'opportunity_refresh',
                    'scheduled_discovery_tick',
                    'account_deletion',
                    'maintenance_cleanup'
                )
            );

        ALTER TABLE workflow_steps DROP CONSTRAINT IF EXISTS workflow_steps_step_name_check;
        ALTER TABLE workflow_steps
            ADD CONSTRAINT workflow_steps_step_name_check CHECK (
                step_name IN (
                    'discovery_crawl',
                    'job_observation',
                    'employer_resolution_research',
                    'vacancy_verification',
                    'relevance_evaluation',
                    'opportunity_decisions',
                    'action_queue_refresh',
                    'revoke_sessions',
                    'revoke_keys',
                    'delete_storage_objects',
                    'purge_tenant_records',
                    'cleanup_expired_sessions',
                    'cleanup_preview_tokens',
                    'cleanup_abandoned_uploads',
                    'cleanup_ephemeral_objects',
                    'cleanup_deletion_retries'
                )
            );

        -- 3. Minimal non-PII tenant account deletion status ledger.
        CREATE TABLE IF NOT EXISTS account_deletion_jobs (
            id UUID PRIMARY KEY,
            tenant_id UUID,
            tenant_id_sha256 BYTEA NOT NULL UNIQUE CHECK (octet_length(tenant_id_sha256) = 32),
            workflow_id UUID,
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending',
                    'revoking_keys',
                    'deleting_objects',
                    'purging_records',
                    'completed',
                    'partial_failure',
                    'failed'
                )
            ),
            pending_object_keys_json JSONB NOT NULL DEFAULT '[]'::jsonb,
            keys_revoked_count INTEGER NOT NULL DEFAULT 0 CHECK (keys_revoked_count >= 0),
            objects_deleted_count INTEGER NOT NULL DEFAULT 0 CHECK (objects_deleted_count >= 0),
            records_purged BOOLEAN NOT NULL DEFAULT FALSE,
            last_error_category TEXT,
            last_error_message TEXT,
            requested_at TIMESTAMPTZ NOT NULL,
            completed_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_account_deletion_jobs_status
            ON account_deletion_jobs (status, updated_at ASC);

        ALTER TABLE account_deletion_jobs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE account_deletion_jobs FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_account_deletion_jobs ON account_deletion_jobs
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE account_deletion_jobs FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE account_deletion_jobs TO {app_role};

        -- 4. Constrained SECURITY DEFINER tenant deletion & retention cleanup functions.
        CREATE OR REPLACE FUNCTION auth_mark_tenant_deleting(
            p_tenant_id UUID,
            p_now TIMESTAMPTZ
        )
        RETURNS INTEGER
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_ctx_tenant UUID;
            v_revoked INTEGER;
        BEGIN
            v_ctx_tenant := NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
            IF v_ctx_tenant IS NULL OR v_ctx_tenant <> p_tenant_id THEN
                RAISE EXCEPTION 'Tenant context mismatch in auth_mark_tenant_deleting';
            END IF;

            UPDATE tenants
            SET status = 'deleting',
                updated_at = p_now
            WHERE id = p_tenant_id;

            UPDATE auth_sessions
            SET status = 'revoked',
                revoked_at = COALESCE(revoked_at, p_now)
            WHERE tenant_id = p_tenant_id
              AND status = 'active';
            GET DIAGNOSTICS v_revoked = ROW_COUNT;

            UPDATE tenant_memberships
            SET status = 'revoked',
                revoked_at = COALESCE(revoked_at, p_now),
                updated_at = p_now
            WHERE tenant_id = p_tenant_id
              AND status = 'active';

            RETURN v_revoked;
        END;
        $$;

        REVOKE ALL ON FUNCTION auth_mark_tenant_deleting(UUID, TIMESTAMPTZ) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_mark_tenant_deleting(UUID, TIMESTAMPTZ) TO {app_role};

        CREATE OR REPLACE FUNCTION auth_finalize_tenant_deletion(
            p_tenant_id UUID,
            p_now TIMESTAMPTZ
        )
        RETURNS BOOLEAN
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_ctx_tenant UUID;
            v_status TEXT;
            v_orphan_users UUID[];
        BEGIN
            v_ctx_tenant := NULLIF(current_setting('app.current_tenant_id', true), '')::uuid;
            IF v_ctx_tenant IS NULL OR v_ctx_tenant <> p_tenant_id THEN
                RAISE EXCEPTION 'Tenant context mismatch in auth_finalize_tenant_deletion';
            END IF;

            SELECT status INTO v_status FROM tenants WHERE id = p_tenant_id FOR UPDATE;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            IF v_status <> 'deleting' THEN
                RAISE EXCEPTION 'Tenant must be in deleting status before purge';
            END IF;

            SELECT ARRAY(
                SELECT tm.user_id
                FROM tenant_memberships tm
                WHERE tm.tenant_id = p_tenant_id
            ) INTO v_orphan_users;

            -- Clear nullable reference and delete FK-restricted session/membership rows before tenant cascade.
            DELETE FROM auth_sessions WHERE tenant_id = p_tenant_id;
            DELETE FROM tenant_memberships WHERE tenant_id = p_tenant_id;

            -- Anonymize deletion ledger record while preserving completion status.
            UPDATE account_deletion_jobs
            SET tenant_id = NULL,
                status = 'completed',
                pending_object_keys_json = '[]'::jsonb,
                records_purged = TRUE,
                last_error_category = NULL,
                last_error_message = NULL,
                completed_at = COALESCE(completed_at, p_now),
                updated_at = p_now
            WHERE tenant_id = p_tenant_id;

            -- Cascades all remaining Zone B tenant tables; Zone A public tables are untouched.
            DELETE FROM tenants WHERE id = p_tenant_id;

            -- Remove users & external identities only if they belong to no remaining tenant.
            IF v_orphan_users IS NOT NULL AND array_length(v_orphan_users, 1) > 0 THEN
                DELETE FROM users u
                WHERE u.id = ANY(v_orphan_users)
                  AND NOT EXISTS (
                      SELECT 1 FROM tenant_memberships tm WHERE tm.user_id = u.id
                  );
            END IF;

            RETURN TRUE;
        END;
        $$;

        REVOKE ALL ON FUNCTION auth_finalize_tenant_deletion(UUID, TIMESTAMPTZ) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION auth_finalize_tenant_deletion(UUID, TIMESTAMPTZ) TO {app_role};

        CREATE OR REPLACE FUNCTION pub_purge_expired_auth_sessions(
            p_cutoff TIMESTAMPTZ,
            p_limit INTEGER DEFAULT 500
        )
        RETURNS INTEGER
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_limit INTEGER;
            v_deleted INTEGER;
        BEGIN
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 500), 1), 5000);

            DELETE FROM oidc_auth_states WHERE expires_at <= p_cutoff;
            DELETE FROM api_rate_limits WHERE window_expires_at <= p_cutoff;

            WITH target_sessions AS (
                SELECT s.id
                FROM auth_sessions s
                WHERE (
                    s.absolute_expires_at <= p_cutoff
                    OR s.idle_expires_at <= p_cutoff
                    OR (
                        s.status <> 'active'
                        AND COALESCE(s.revoked_at, s.rotated_at, s.last_seen_at) <= p_cutoff
                    )
                )
                ORDER BY s.last_seen_at ASC
                LIMIT v_limit
            )
            DELETE FROM auth_sessions s
            USING target_sessions t
            WHERE s.id = t.id;
            GET DIAGNOSTICS v_deleted = ROW_COUNT;

            RETURN v_deleted;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_purge_expired_auth_sessions(TIMESTAMPTZ, INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_purge_expired_auth_sessions(TIMESTAMPTZ, INTEGER) TO {app_role};

        CREATE OR REPLACE FUNCTION pub_purge_expired_ai_preview_tokens(
            p_cutoff TIMESTAMPTZ,
            p_limit INTEGER DEFAULT 500
        )
        RETURNS INTEGER
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_limit INTEGER;
            v_deleted INTEGER;
        BEGIN
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 500), 1), 5000);
            WITH target_tokens AS (
                SELECT token_sha256
                FROM ai_preview_tokens
                WHERE expires_at <= p_cutoff
                   OR (consumed_at IS NOT NULL AND consumed_at <= p_cutoff)
                ORDER BY expires_at ASC
                LIMIT v_limit
            )
            DELETE FROM ai_preview_tokens p
            USING target_tokens t
            WHERE p.token_sha256 = t.token_sha256;
            GET DIAGNOSTICS v_deleted = ROW_COUNT;
            RETURN v_deleted;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_purge_expired_ai_preview_tokens(TIMESTAMPTZ, INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_purge_expired_ai_preview_tokens(TIMESTAMPTZ, INTEGER) TO {app_role};

        CREATE OR REPLACE FUNCTION pub_list_cleanup_document_candidates(
            p_cutoff TIMESTAMPTZ,
            p_now TIMESTAMPTZ,
            p_limit INTEGER DEFAULT 50
        )
        RETURNS TABLE (
            document_id UUID,
            tenant_id UUID,
            cleanup_reason TEXT
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_limit INTEGER;
        BEGIN
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 50), 1), 500);
            RETURN QUERY
            SELECT
                d.id AS document_id,
                d.tenant_id,
                CASE
                    WHEN d.upload_state = 'pending_upload'
                         AND d.upload_intent_expires_at IS NOT NULL
                         AND d.upload_intent_expires_at <= p_cutoff
                         AND d.verified_at IS NULL
                    THEN 'abandoned_pending_upload'
                    ELSE 'expired_ephemeral_download'
                END AS cleanup_reason
            FROM document_assets d
            WHERE (
                d.upload_state = 'pending_upload'
                AND d.upload_intent_expires_at IS NOT NULL
                AND d.upload_intent_expires_at <= p_cutoff
                AND d.verified_at IS NULL
                AND d.encrypted_object_key IS NULL
            ) OR (
                d.ephemeral_download_key IS NOT NULL
                AND d.ephemeral_download_expires_at IS NOT NULL
                AND d.ephemeral_download_expires_at <= p_now
            )
            ORDER BY d.updated_at ASC
            LIMIT v_limit;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_list_cleanup_document_candidates(TIMESTAMPTZ, TIMESTAMPTZ, INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_list_cleanup_document_candidates(TIMESTAMPTZ, TIMESTAMPTZ, INTEGER) TO {app_role};

        CREATE OR REPLACE FUNCTION pub_list_pending_deletion_tenants(
            p_limit INTEGER DEFAULT 20
        )
        RETURNS TABLE (
            deletion_id UUID,
            tenant_id UUID
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_limit INTEGER;
        BEGIN
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 20), 1), 100);
            RETURN QUERY
            SELECT j.id AS deletion_id, j.tenant_id
            FROM account_deletion_jobs j
            WHERE j.tenant_id IS NOT NULL
              AND j.status IN ('pending', 'revoking_keys', 'deleting_objects', 'partial_failure', 'purging_records')
            ORDER BY j.updated_at ASC
            LIMIT v_limit;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_list_pending_deletion_tenants(INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_list_pending_deletion_tenants(INTEGER) TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS pub_list_pending_deletion_tenants(INTEGER);
        DROP FUNCTION IF EXISTS pub_list_cleanup_document_candidates(TIMESTAMPTZ, TIMESTAMPTZ, INTEGER);
        DROP FUNCTION IF EXISTS pub_purge_expired_ai_preview_tokens(TIMESTAMPTZ, INTEGER);
        DROP FUNCTION IF EXISTS pub_purge_expired_auth_sessions(TIMESTAMPTZ, INTEGER);
        DROP FUNCTION IF EXISTS auth_finalize_tenant_deletion(UUID, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_mark_tenant_deleting(UUID, TIMESTAMPTZ);

        DROP POLICY IF EXISTS tenant_isolation_account_deletion_jobs ON account_deletion_jobs;
        DROP TABLE IF EXISTS account_deletion_jobs;

        ALTER TABLE workflow_steps DROP CONSTRAINT IF EXISTS workflow_steps_step_name_check;
        ALTER TABLE workflow_steps
            ADD CONSTRAINT workflow_steps_step_name_check CHECK (
                step_name IN (
                    'discovery_crawl',
                    'job_observation',
                    'employer_resolution_research',
                    'vacancy_verification',
                    'relevance_evaluation',
                    'opportunity_decisions',
                    'action_queue_refresh'
                )
            );

        ALTER TABLE workflow_runs DROP CONSTRAINT IF EXISTS workflow_runs_workflow_kind_check;
        ALTER TABLE workflow_runs
            ADD CONSTRAINT workflow_runs_workflow_kind_check CHECK (
                workflow_kind IN (
                    'discovery_crawl_pipeline',
                    'post_discovery_pipeline',
                    'action_queue_refresh',
                    'opportunity_refresh',
                    'scheduled_discovery_tick'
                )
            );

        DROP FUNCTION IF EXISTS pub_consume_rate_limit(TEXT, TEXT, INTEGER, INTEGER, TIMESTAMPTZ);
        DROP POLICY IF EXISTS api_rate_limits_owner_only ON api_rate_limits;
        DROP TABLE IF EXISTS api_rate_limits;
        """
    )
