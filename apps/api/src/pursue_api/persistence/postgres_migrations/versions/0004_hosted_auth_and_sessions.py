"""Zone B / Auth boundary: Hosted users, external OIDC identities, tenant memberships, PKCE states, and sessions.

Revision ID: 0004_hosted_auth_and_sessions
Revises: 0003_tenant_envelope_keys
Create Date: 2026-12-05
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0004_hosted_auth_and_sessions"
down_revision: Union[str, Sequence[str], None] = "0003_tenant_envelope_keys"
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
        CREATE TABLE IF NOT EXISTS users (
            id UUID PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
            primary_email TEXT,
            email_verified BOOLEAN NOT NULL DEFAULT FALSE,
            display_name TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            last_login_at TIMESTAMPTZ
        );

        CREATE TABLE IF NOT EXISTS user_external_identities (
            id UUID PRIMARY KEY,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            issuer TEXT NOT NULL,
            subject TEXT NOT NULL,
            email_at_link TEXT,
            email_verified BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL,
            last_seen_at TIMESTAMPTZ NOT NULL,
            UNIQUE (issuer, subject)
        );

        CREATE INDEX IF NOT EXISTS idx_user_external_identities_user_id
            ON user_external_identities (user_id);

        CREATE TABLE IF NOT EXISTS tenant_memberships (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'owner' CHECK (role IN ('owner', 'member')),
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'revoked', 'suspended')),
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            revoked_at TIMESTAMPTZ,
            UNIQUE (tenant_id, user_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_tenant_memberships_user_status
            ON tenant_memberships (user_id, status, created_at);

        CREATE TABLE IF NOT EXISTS oidc_auth_states (
            state_sha256 BYTEA PRIMARY KEY CHECK (octet_length(state_sha256) = 32),
            nonce_sha256 BYTEA NOT NULL CHECK (octet_length(nonce_sha256) = 32),
            code_verifier_ciphertext BYTEA NOT NULL CHECK (octet_length(code_verifier_ciphertext) >= 16),
            code_verifier_nonce BYTEA NOT NULL CHECK (octet_length(code_verifier_nonce) = 12),
            redirect_after_login TEXT NOT NULL,
            issuer TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_oidc_auth_states_expires_at
            ON oidc_auth_states (expires_at);

        CREATE TABLE IF NOT EXISTS auth_sessions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            session_token_sha256 BYTEA NOT NULL UNIQUE CHECK (octet_length(session_token_sha256) = 32),
            csrf_token_sha256 BYTEA NOT NULL CHECK (octet_length(csrf_token_sha256) = 32),
            auth_source TEXT NOT NULL DEFAULT 'oidc' CHECK (auth_source IN ('oidc', 'server_session')),
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'rotated', 'revoked', 'logged_out')),
            created_at TIMESTAMPTZ NOT NULL,
            last_seen_at TIMESTAMPTZ NOT NULL,
            idle_expires_at TIMESTAMPTZ NOT NULL,
            absolute_expires_at TIMESTAMPTZ NOT NULL,
            rotated_at TIMESTAMPTZ,
            revoked_at TIMESTAMPTZ,
            replaced_by_session_id UUID REFERENCES auth_sessions(id) ON DELETE SET NULL,
            FOREIGN KEY (tenant_id, user_id)
                REFERENCES tenant_memberships(tenant_id, user_id)
                ON DELETE RESTRICT
        );

        CREATE INDEX IF NOT EXISTS idx_auth_sessions_tenant_user_status
            ON auth_sessions (tenant_id, user_id, status);

        CREATE TABLE IF NOT EXISTS auth_audit_events (
            id UUID PRIMARY KEY,
            tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
            user_id UUID REFERENCES users(id) ON DELETE SET NULL,
            session_id UUID,
            event_type TEXT NOT NULL,
            outcome TEXT NOT NULL CHECK (outcome IN ('success', 'rejected', 'error')),
            detail_json JSONB NOT NULL DEFAULT '{{}}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_auth_audit_events_tenant_created
            ON auth_audit_events (tenant_id, created_at DESC);

        ALTER TABLE users ENABLE ROW LEVEL SECURITY;
        ALTER TABLE users FORCE ROW LEVEL SECURITY;
        ALTER TABLE user_external_identities ENABLE ROW LEVEL SECURITY;
        ALTER TABLE user_external_identities FORCE ROW LEVEL SECURITY;
        ALTER TABLE tenant_memberships ENABLE ROW LEVEL SECURITY;
        ALTER TABLE tenant_memberships FORCE ROW LEVEL SECURITY;
        ALTER TABLE oidc_auth_states ENABLE ROW LEVEL SECURITY;
        ALTER TABLE oidc_auth_states FORCE ROW LEVEL SECURITY;
        ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE auth_sessions FORCE ROW LEVEL SECURITY;
        ALTER TABLE auth_audit_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE auth_audit_events FORCE ROW LEVEL SECURITY;

        DO $$
        DECLARE
            v_owner TEXT := current_user;
        BEGIN
            IF v_owner = '{app_role}' THEN
                RAISE EXCEPTION 'Migration role cannot match runtime app role %', '{app_role}';
            END IF;

            EXECUTE format(
                'CREATE POLICY auth_users_isolation ON users FOR ALL '
                'USING (current_user = %L OR id = NULLIF(current_setting(''app.current_user_id'', true), '''')::uuid) '
                'WITH CHECK (current_user = %L)',
                v_owner, v_owner
            );
            EXECUTE format(
                'CREATE POLICY auth_external_id_isolation ON user_external_identities FOR ALL '
                'USING (current_user = %L OR user_id = NULLIF(current_setting(''app.current_user_id'', true), '''')::uuid) '
                'WITH CHECK (current_user = %L)',
                v_owner, v_owner
            );
            EXECUTE format(
                'CREATE POLICY auth_memberships_isolation ON tenant_memberships FOR ALL '
                'USING (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid) '
                'WITH CHECK (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid)',
                v_owner, v_owner
            );
            EXECUTE format(
                'CREATE POLICY auth_oidc_states_owner_only ON oidc_auth_states FOR ALL '
                'USING (current_user = %L) WITH CHECK (current_user = %L)',
                v_owner, v_owner
            );
            EXECUTE format(
                'CREATE POLICY auth_sessions_isolation ON auth_sessions FOR ALL '
                'USING (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid) '
                'WITH CHECK (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid)',
                v_owner, v_owner
            );
            EXECUTE format(
                'CREATE POLICY auth_audit_isolation ON auth_audit_events FOR ALL '
                'USING (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid) '
                'WITH CHECK (current_user = %L OR tenant_id = NULLIF(current_setting(''app.current_tenant_id'', true), '''')::uuid)',
                v_owner, v_owner
            );
        END $$;

        REVOKE ALL ON TABLE users, user_external_identities, oidc_auth_states FROM PUBLIC, {app_role};
        REVOKE ALL ON TABLE tenant_memberships, auth_sessions, auth_audit_events FROM PUBLIC;
        GRANT SELECT ON TABLE tenant_memberships, auth_audit_events TO {app_role};
        GRANT SELECT, UPDATE ON TABLE auth_sessions TO {app_role};

        CREATE OR REPLACE FUNCTION auth_store_oidc_state(
            p_state_sha256 BYTEA,
            p_nonce_sha256 BYTEA,
            p_code_verifier_ciphertext BYTEA,
            p_code_verifier_nonce BYTEA,
            p_redirect_after_login TEXT,
            p_issuer TEXT,
            p_created_at TIMESTAMPTZ,
            p_expires_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            DELETE FROM oidc_auth_states WHERE expires_at <= p_created_at;
            INSERT INTO oidc_auth_states (
                state_sha256,
                nonce_sha256,
                code_verifier_ciphertext,
                code_verifier_nonce,
                redirect_after_login,
                issuer,
                created_at,
                expires_at
            ) VALUES (
                p_state_sha256,
                p_nonce_sha256,
                p_code_verifier_ciphertext,
                p_code_verifier_nonce,
                p_redirect_after_login,
                p_issuer,
                p_created_at,
                p_expires_at
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_consume_oidc_state(
            p_state_sha256 BYTEA,
            p_now TIMESTAMPTZ
        ) RETURNS TABLE (
            nonce_sha256 BYTEA,
            code_verifier_ciphertext BYTEA,
            code_verifier_nonce BYTEA,
            redirect_after_login TEXT,
            issuer TEXT,
            expires_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            RETURN QUERY
            DELETE FROM oidc_auth_states AS s
            WHERE s.state_sha256 = p_state_sha256
              AND s.expires_at > p_now
            RETURNING
                s.nonce_sha256,
                s.code_verifier_ciphertext,
                s.code_verifier_nonce,
                s.redirect_after_login,
                s.issuer,
                s.expires_at;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_resolve_or_provision_oidc_user(
            p_user_id UUID,
            p_identity_id UUID,
            p_issuer TEXT,
            p_subject TEXT,
            p_email TEXT,
            p_email_verified BOOLEAN,
            p_display_name TEXT,
            p_auto_provision_tenant BOOLEAN,
            p_tenant_id UUID,
            p_membership_id UUID,
            p_now TIMESTAMPTZ
        ) RETURNS TABLE (
            user_id UUID,
            user_status TEXT,
            provisioned_new_user BOOLEAN
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_user_id UUID;
            v_status TEXT;
            v_is_new BOOLEAN := FALSE;
        BEGIN
            SELECT ei.user_id, u.status
              INTO v_user_id, v_status
              FROM user_external_identities AS ei
              JOIN users AS u ON u.id = ei.user_id
             WHERE ei.issuer = p_issuer
               AND ei.subject = p_subject
             FOR UPDATE OF u;

            IF v_user_id IS NULL THEN
                v_user_id := p_user_id;
                v_status := 'active';
                v_is_new := TRUE;

                INSERT INTO users (
                    id, status, primary_email, email_verified, display_name,
                    created_at, updated_at, last_login_at
                ) VALUES (
                    v_user_id, 'active', p_email, p_email_verified, p_display_name,
                    p_now, p_now, p_now
                );

                INSERT INTO user_external_identities (
                    id, user_id, issuer, subject, email_at_link, email_verified,
                    created_at, last_seen_at
                ) VALUES (
                    p_identity_id, v_user_id, p_issuer, p_subject, p_email, p_email_verified,
                    p_now, p_now
                );

                IF p_auto_provision_tenant THEN
                    INSERT INTO tenants (id, status, created_at, updated_at)
                    VALUES (p_tenant_id, 'active', p_now, p_now);

                    INSERT INTO tenant_memberships (
                        id, tenant_id, user_id, role, status, created_at, updated_at
                    ) VALUES (
                        p_membership_id, p_tenant_id, v_user_id, 'owner', 'active', p_now, p_now
                    );
                END IF;
            ELSE
                UPDATE users
                   SET primary_email = COALESCE(p_email, users.primary_email),
                       email_verified = (users.email_verified OR p_email_verified),
                       display_name = COALESCE(p_display_name, users.display_name),
                       updated_at = p_now,
                       last_login_at = p_now
                 WHERE users.id = v_user_id;

                UPDATE user_external_identities
                   SET email_at_link = COALESCE(p_email, user_external_identities.email_at_link),
                       email_verified = (user_external_identities.email_verified OR p_email_verified),
                       last_seen_at = p_now
                 WHERE user_external_identities.issuer = p_issuer
                   AND user_external_identities.subject = p_subject;
            END IF;

            RETURN QUERY SELECT v_user_id, v_status, v_is_new;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_list_user_memberships(
            p_user_id UUID
        ) RETURNS TABLE (
            tenant_id UUID,
            role TEXT,
            membership_status TEXT,
            tenant_status TEXT
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            RETURN QUERY
            SELECT
                tm.tenant_id,
                tm.role,
                tm.status,
                t.status
            FROM tenant_memberships AS tm
            JOIN tenants AS t ON t.id = tm.tenant_id
            WHERE tm.user_id = p_user_id
            ORDER BY tm.created_at ASC, tm.tenant_id ASC;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_create_session(
            p_session_id UUID,
            p_tenant_id UUID,
            p_user_id UUID,
            p_session_token_sha256 BYTEA,
            p_csrf_token_sha256 BYTEA,
            p_auth_source TEXT,
            p_now TIMESTAMPTZ,
            p_idle_expires_at TIMESTAMPTZ,
            p_absolute_expires_at TIMESTAMPTZ
        ) RETURNS BOOLEAN
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_ok BOOLEAN := FALSE;
        BEGIN
            SELECT TRUE INTO v_ok
            FROM tenant_memberships AS tm
            JOIN users AS u ON u.id = tm.user_id
            JOIN tenants AS t ON t.id = tm.tenant_id
            WHERE tm.tenant_id = p_tenant_id
              AND tm.user_id = p_user_id
              AND tm.status = 'active'
              AND u.status = 'active'
              AND t.status = 'active';

            IF NOT COALESCE(v_ok, FALSE) THEN
                RETURN FALSE;
            END IF;

            INSERT INTO auth_sessions (
                id, tenant_id, user_id, session_token_sha256, csrf_token_sha256,
                auth_source, status, created_at, last_seen_at, idle_expires_at, absolute_expires_at
            ) VALUES (
                p_session_id, p_tenant_id, p_user_id, p_session_token_sha256, p_csrf_token_sha256,
                p_auth_source, 'active', p_now, p_now,
                LEAST(p_idle_expires_at, p_absolute_expires_at), p_absolute_expires_at
            );

            RETURN TRUE;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_resolve_session(
            p_session_token_sha256 BYTEA,
            p_now TIMESTAMPTZ,
            p_new_idle_expires_at TIMESTAMPTZ
        ) RETURNS TABLE (
            session_id UUID,
            tenant_id UUID,
            user_id UUID,
            user_status TEXT,
            primary_email TEXT,
            display_name TEXT,
            membership_role TEXT,
            membership_status TEXT,
            tenant_status TEXT,
            csrf_token_sha256 BYTEA,
            auth_source TEXT,
            session_status TEXT,
            idle_expires_at TIMESTAMPTZ,
            absolute_expires_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_session auth_sessions%ROWTYPE;
            v_user_status TEXT;
            v_email TEXT;
            v_display_name TEXT;
            v_role TEXT;
            v_membership_status TEXT;
            v_tenant_status TEXT;
        BEGIN
            SELECT s.*
              INTO v_session
              FROM auth_sessions AS s
             WHERE s.session_token_sha256 = p_session_token_sha256
             FOR UPDATE;

            IF v_session.id IS NULL THEN
                RETURN;
            END IF;

            SELECT u.status, u.primary_email, u.display_name, tm.role, tm.status, t.status
              INTO v_user_status, v_email, v_display_name, v_role, v_membership_status, v_tenant_status
              FROM users AS u
              JOIN tenant_memberships AS tm
                ON tm.user_id = u.id AND tm.tenant_id = v_session.tenant_id
              JOIN tenants AS t ON t.id = tm.tenant_id
             WHERE u.id = v_session.user_id;

            IF v_session.status = 'active'
               AND v_session.idle_expires_at > p_now
               AND v_session.absolute_expires_at > p_now
               AND v_user_status = 'active'
               AND v_membership_status = 'active'
               AND v_tenant_status = 'active' THEN
                UPDATE auth_sessions
                   SET last_seen_at = p_now,
                       idle_expires_at = LEAST(p_new_idle_expires_at, v_session.absolute_expires_at)
                 WHERE auth_sessions.id = v_session.id;

                v_session.idle_expires_at := LEAST(p_new_idle_expires_at, v_session.absolute_expires_at);
            END IF;

            RETURN QUERY SELECT
                v_session.id,
                v_session.tenant_id,
                v_session.user_id,
                v_user_status,
                v_email,
                v_display_name,
                v_role,
                v_membership_status,
                v_tenant_status,
                v_session.csrf_token_sha256,
                v_session.auth_source,
                v_session.status,
                v_session.idle_expires_at,
                v_session.absolute_expires_at;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_rotate_session(
            p_current_session_token_sha256 BYTEA,
            p_new_session_id UUID,
            p_new_session_token_sha256 BYTEA,
            p_new_csrf_token_sha256 BYTEA,
            p_target_tenant_id UUID,
            p_now TIMESTAMPTZ,
            p_new_idle_expires_at TIMESTAMPTZ,
            p_new_absolute_expires_at TIMESTAMPTZ
        ) RETURNS TABLE (
            session_id UUID,
            tenant_id UUID,
            user_id UUID,
            membership_role TEXT,
            rotated BOOLEAN,
            failure_reason TEXT
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_cur auth_sessions%ROWTYPE;
            v_target_tenant UUID;
            v_user_status TEXT;
            v_membership_status TEXT;
            v_tenant_status TEXT;
            v_role TEXT;
            v_abs_exp TIMESTAMPTZ;
        BEGIN
            SELECT s.*
              INTO v_cur
              FROM auth_sessions AS s
             WHERE s.session_token_sha256 = p_current_session_token_sha256
             FOR UPDATE;

            IF v_cur.id IS NULL THEN
                RETURN QUERY SELECT NULL::UUID, NULL::UUID, NULL::UUID, NULL::TEXT, FALSE, 'session_not_found'::TEXT;
                RETURN;
            END IF;

            IF v_cur.status <> 'active' THEN
                RETURN QUERY SELECT v_cur.id, v_cur.tenant_id, v_cur.user_id, NULL::TEXT, FALSE, 'session_revoked'::TEXT;
                RETURN;
            END IF;

            IF v_cur.idle_expires_at <= p_now OR v_cur.absolute_expires_at <= p_now THEN
                RETURN QUERY SELECT v_cur.id, v_cur.tenant_id, v_cur.user_id, NULL::TEXT, FALSE, 'session_expired'::TEXT;
                RETURN;
            END IF;

            v_target_tenant := COALESCE(p_target_tenant_id, v_cur.tenant_id);

            SELECT u.status, tm.status, tm.role, t.status
              INTO v_user_status, v_membership_status, v_role, v_tenant_status
              FROM users AS u
              LEFT JOIN tenant_memberships AS tm
                ON tm.user_id = u.id AND tm.tenant_id = v_target_tenant
              LEFT JOIN tenants AS t ON t.id = tm.tenant_id
             WHERE u.id = v_cur.user_id;

            IF v_user_status <> 'active' THEN
                RETURN QUERY SELECT v_cur.id, v_target_tenant, v_cur.user_id, NULL::TEXT, FALSE, 'user_disabled'::TEXT;
                RETURN;
            END IF;

            IF v_membership_status IS NULL OR v_membership_status <> 'active' OR v_tenant_status <> 'active' THEN
                RETURN QUERY SELECT v_cur.id, v_target_tenant, v_cur.user_id, NULL::TEXT, FALSE, 'tenant_membership_forbidden'::TEXT;
                RETURN;
            END IF;

            v_abs_exp := LEAST(v_cur.absolute_expires_at, p_new_absolute_expires_at);

            INSERT INTO auth_sessions (
                id, tenant_id, user_id, session_token_sha256, csrf_token_sha256,
                auth_source, status, created_at, last_seen_at, idle_expires_at, absolute_expires_at
            ) VALUES (
                p_new_session_id, v_target_tenant, v_cur.user_id,
                p_new_session_token_sha256, p_new_csrf_token_sha256,
                v_cur.auth_source, 'active', p_now, p_now,
                LEAST(p_new_idle_expires_at, v_abs_exp), v_abs_exp
            );

            UPDATE auth_sessions
               SET status = 'rotated',
                   rotated_at = p_now,
                   replaced_by_session_id = p_new_session_id
             WHERE auth_sessions.id = v_cur.id;

            RETURN QUERY SELECT p_new_session_id, v_target_tenant, v_cur.user_id, v_role, TRUE, NULL::TEXT;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_revoke_session(
            p_session_token_sha256 BYTEA,
            p_reason TEXT,
            p_now TIMESTAMPTZ
        ) RETURNS TABLE (
            session_id UUID,
            tenant_id UUID,
            user_id UUID,
            revoked BOOLEAN
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_reason TEXT := CASE WHEN p_reason = 'logged_out' THEN 'logged_out' ELSE 'revoked' END;
        BEGIN
            RETURN QUERY
            UPDATE auth_sessions AS s
               SET status = v_reason,
                   revoked_at = COALESCE(s.revoked_at, p_now)
             WHERE s.session_token_sha256 = p_session_token_sha256
               AND s.status = 'active'
            RETURNING s.id, s.tenant_id, s.user_id, TRUE;
        END;
        $$;

        CREATE OR REPLACE FUNCTION auth_record_audit_event(
            p_event_id UUID,
            p_tenant_id UUID,
            p_user_id UUID,
            p_session_id UUID,
            p_event_type TEXT,
            p_outcome TEXT,
            p_detail_json JSONB,
            p_now TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO auth_audit_events (
                id, tenant_id, user_id, session_id, event_type, outcome, detail_json, created_at
            ) VALUES (
                p_event_id, p_tenant_id, p_user_id, p_session_id,
                p_event_type, p_outcome, COALESCE(p_detail_json, '{{}}'::jsonb), p_now
            );
        END;
        $$;

        REVOKE ALL ON FUNCTION
            auth_store_oidc_state(BYTEA, BYTEA, BYTEA, BYTEA, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_consume_oidc_state(BYTEA, TIMESTAMPTZ),
            auth_resolve_or_provision_oidc_user(UUID, UUID, TEXT, TEXT, TEXT, BOOLEAN, TEXT, BOOLEAN, UUID, UUID, TIMESTAMPTZ),
            auth_list_user_memberships(UUID),
            auth_create_session(UUID, UUID, UUID, BYTEA, BYTEA, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_resolve_session(BYTEA, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_rotate_session(BYTEA, UUID, BYTEA, BYTEA, UUID, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_revoke_session(BYTEA, TEXT, TIMESTAMPTZ),
            auth_record_audit_event(UUID, UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ)
        FROM PUBLIC;

        GRANT EXECUTE ON FUNCTION
            auth_store_oidc_state(BYTEA, BYTEA, BYTEA, BYTEA, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_consume_oidc_state(BYTEA, TIMESTAMPTZ),
            auth_resolve_or_provision_oidc_user(UUID, UUID, TEXT, TEXT, TEXT, BOOLEAN, TEXT, BOOLEAN, UUID, UUID, TIMESTAMPTZ),
            auth_list_user_memberships(UUID),
            auth_create_session(UUID, UUID, UUID, BYTEA, BYTEA, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_resolve_session(BYTEA, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_rotate_session(BYTEA, UUID, BYTEA, BYTEA, UUID, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ),
            auth_revoke_session(BYTEA, TEXT, TIMESTAMPTZ),
            auth_record_audit_event(UUID, UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ)
        TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS auth_record_audit_event(UUID, UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_revoke_session(BYTEA, TEXT, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_rotate_session(BYTEA, UUID, BYTEA, BYTEA, UUID, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_resolve_session(BYTEA, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_create_session(UUID, UUID, UUID, BYTEA, BYTEA, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_list_user_memberships(UUID);
        DROP FUNCTION IF EXISTS auth_resolve_or_provision_oidc_user(UUID, UUID, TEXT, TEXT, TEXT, BOOLEAN, TEXT, BOOLEAN, UUID, UUID, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_consume_oidc_state(BYTEA, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS auth_store_oidc_state(BYTEA, BYTEA, BYTEA, BYTEA, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ);

        DROP POLICY IF EXISTS auth_audit_isolation ON auth_audit_events;
        DROP POLICY IF EXISTS auth_sessions_isolation ON auth_sessions;
        DROP POLICY IF EXISTS auth_oidc_states_owner_only ON oidc_auth_states;
        DROP POLICY IF EXISTS auth_memberships_isolation ON tenant_memberships;
        DROP POLICY IF EXISTS auth_external_id_isolation ON user_external_identities;
        DROP POLICY IF EXISTS auth_users_isolation ON users;

        DROP INDEX IF EXISTS idx_auth_audit_events_tenant_created;
        DROP INDEX IF EXISTS idx_auth_sessions_tenant_user_status;
        DROP INDEX IF EXISTS idx_oidc_auth_states_expires_at;
        DROP INDEX IF EXISTS idx_tenant_memberships_user_status;
        DROP INDEX IF EXISTS idx_user_external_identities_user_id;

        DROP TABLE IF EXISTS auth_audit_events CASCADE;
        DROP TABLE IF EXISTS auth_sessions CASCADE;
        DROP TABLE IF EXISTS oidc_auth_states CASCADE;
        DROP TABLE IF EXISTS tenant_memberships CASCADE;
        DROP TABLE IF EXISTS user_external_identities CASCADE;
        DROP TABLE IF EXISTS users CASCADE;
        """
    )
