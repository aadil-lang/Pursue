"""P2-07: Durable workflow queue, step checkpoints, and constrained cron dispatchers.

Revision ID: 0008_durable_workflows
Revises: 0007_durable_consent
Create Date: 2026-12-06
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0008_durable_workflows"
down_revision: Union[str, Sequence[str], None] = "0007_durable_consent"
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
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            profile_id UUID,
            workflow_kind TEXT NOT NULL CHECK (
                workflow_kind IN (
                    'discovery_crawl_pipeline',
                    'post_discovery_pipeline',
                    'action_queue_refresh',
                    'opportunity_refresh',
                    'scheduled_discovery_tick'
                )
            ),
            idempotency_key TEXT NOT NULL CHECK (char_length(idempotency_key) <= 255),
            trigger_type TEXT NOT NULL CHECK (
                trigger_type IN ('manual', 'scheduled', 'cron', 'system_recovery')
            ),
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending',
                    'running',
                    'retrying',
                    'completed',
                    'failed',
                    'dead_lettered',
                    'cancelled'
                )
            ),
            current_step TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1 AND max_attempts <= 20),
            next_retry_at TIMESTAMPTZ,
            lease_owner TEXT,
            lease_token UUID,
            lease_expires_at TIMESTAMPTZ,
            heartbeat_at TIMESTAMPTZ,
            last_error_category TEXT,
            last_error_message TEXT,
            input_refs_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            result_summary_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL,
            started_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL,
            UNIQUE (tenant_id, id)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_runs_active_or_done_idempotency
            ON workflow_runs (tenant_id, idempotency_key)
            WHERE status IN ('pending', 'running', 'retrying', 'completed');

        CREATE INDEX IF NOT EXISTS idx_workflow_runs_claimable
            ON workflow_runs (tenant_id, status, next_retry_at, lease_expires_at, created_at);

        CREATE INDEX IF NOT EXISTS idx_workflow_runs_tenant_created
            ON workflow_runs (tenant_id, created_at DESC, id DESC);

        ALTER TABLE workflow_runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow_runs FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_workflow_runs ON workflow_runs
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE workflow_runs FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE workflow_runs TO {app_role};

        CREATE TABLE IF NOT EXISTS workflow_steps (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            workflow_id UUID NOT NULL,
            step_name TEXT NOT NULL CHECK (
                step_name IN (
                    'discovery_crawl',
                    'job_observation',
                    'employer_resolution_research',
                    'vacancy_verification',
                    'relevance_evaluation',
                    'opportunity_decisions',
                    'action_queue_refresh'
                )
            ),
            step_order INTEGER NOT NULL CHECK (step_order >= 1),
            status TEXT NOT NULL CHECK (
                status IN ('pending', 'running', 'completed', 'skipped', 'failed', 'cancelled')
            ),
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            lease_token UUID,
            lease_expires_at TIMESTAMPTZ,
            last_error_category TEXT,
            last_error_message TEXT,
            output_summary_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            started_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, workflow_id)
                REFERENCES workflow_runs(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (workflow_id, step_name)
        );

        CREATE INDEX IF NOT EXISTS idx_workflow_steps_workflow_order
            ON workflow_steps (tenant_id, workflow_id, step_order ASC);

        ALTER TABLE workflow_steps ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow_steps FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_workflow_steps ON workflow_steps
            FOR ALL
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE workflow_steps FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE workflow_steps TO {app_role};

        -- Constrained SECURITY DEFINER cron dispatchers (return non-PII UUIDs only).
        CREATE OR REPLACE FUNCTION pub_list_due_discovery_sources(
            p_now TIMESTAMPTZ,
            p_limit INTEGER DEFAULT 25
        )
        RETURNS TABLE (
            tenant_id UUID,
            source_id UUID,
            poll_interval_seconds INTEGER,
            last_run_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_limit INTEGER;
        BEGIN
            v_limit := LEAST(GREATEST(COALESCE(p_limit, 25), 1), 100);
            RETURN QUERY
            SELECT
                s.tenant_id,
                p.id AS source_id,
                COALESCE(s.custom_poll_interval_seconds, p.poll_interval_seconds) AS poll_interval_seconds,
                p.last_run_at
            FROM tenant_source_subscriptions s
            JOIN public_discovery_sources p ON p.id = s.public_source_id
            JOIN tenants t ON t.id = s.tenant_id
            WHERE t.status = 'active'
              AND s.enabled = TRUE
              AND p.enabled = TRUE
              AND (
                  p.last_run_at IS NULL
                  OR p.last_run_at + make_interval(
                      secs => COALESCE(s.custom_poll_interval_seconds, p.poll_interval_seconds)
                  ) <= p_now
              )
            ORDER BY p.last_run_at ASC NULLS FIRST, s.created_at ASC
            LIMIT v_limit;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_list_due_discovery_sources(TIMESTAMPTZ, INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_list_due_discovery_sources(TIMESTAMPTZ, INTEGER) TO {app_role};

        CREATE OR REPLACE FUNCTION pub_list_claimable_workflow_tenants(
            p_now TIMESTAMPTZ,
            p_limit INTEGER DEFAULT 20
        )
        RETURNS TABLE (
            workflow_id UUID,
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
            SELECT
                w.id AS workflow_id,
                w.tenant_id
            FROM workflow_runs w
            JOIN tenants t ON t.id = w.tenant_id
            WHERE t.status = 'active'
              AND w.cancel_requested = FALSE
              AND (
                  (
                      w.status IN ('pending', 'retrying')
                      AND (w.next_retry_at IS NULL OR w.next_retry_at <= p_now)
                  )
                  OR (
                      w.status = 'running'
                      AND w.lease_expires_at IS NOT NULL
                      AND w.lease_expires_at <= p_now
                  )
              )
            ORDER BY
                CASE WHEN w.status = 'running' THEN 0 ELSE 1 END ASC,
                w.created_at ASC
            LIMIT v_limit;
        END;
        $$;

        REVOKE ALL ON FUNCTION pub_list_claimable_workflow_tenants(TIMESTAMPTZ, INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION pub_list_claimable_workflow_tenants(TIMESTAMPTZ, INTEGER) TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS pub_list_claimable_workflow_tenants(TIMESTAMPTZ, INTEGER);
        DROP FUNCTION IF EXISTS pub_list_due_discovery_sources(TIMESTAMPTZ, INTEGER);

        DROP POLICY IF EXISTS tenant_isolation_workflow_steps ON workflow_steps;
        DROP TABLE IF EXISTS workflow_steps;

        DROP POLICY IF EXISTS tenant_isolation_workflow_runs ON workflow_runs;
        DROP INDEX IF EXISTS uq_workflow_runs_active_or_done_idempotency;
        DROP TABLE IF EXISTS workflow_runs;
        """
    )
