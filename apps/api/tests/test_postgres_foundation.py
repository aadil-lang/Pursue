"""PostgreSQL persistence, Alembic migrations, pooling, and FORCE RLS isolation tests."""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import jsonschema
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    InvalidTenantPrincipalError,
    MissingTenantContextError,
    PersistenceError,
)
from pursue_api.core.logging import SensitiveDataFilter
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.main import create_app
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_migrations import (
    current_postgres_revision,
    downgrade_postgres,
    upgrade_postgres_head,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
HEALTH_SCHEMA_PATH = (
    REPO_ROOT / "packages" / "contracts" / "schemas" / "health-response.schema.json"
)
APP_ROLE_PASSWORD = "pursue_app_test_pw_only"


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_postgres(dsn: str, timeout_seconds: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_seconds
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn:
                conn.execute("SELECT 1;")
                return
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"PostgreSQL did not become ready within {timeout_seconds}s: {last_err}")


def _with_app_role_credentials(admin_dsn: str, role_name: str, password: str) -> str:
    # Build least-privilege runtime DSN on the same host/port/db/sslmode parameters.
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(admin_dsn)
    host_port = parsed.hostname or "127.0.0.1"
    if parsed.port:
        host_port = f"{host_port}:{parsed.port}"
    netloc = f"{role_name}:{password}@{host_port}"
    return urlunparse(parsed._replace(netloc=netloc))


@pytest.fixture(scope="module")
def postgres_cluster() -> Iterator[tuple[str, str]]:
    """Provide `(admin_dsn, pursue_app_dsn)` backed by a real PostgreSQL instance.

    Uses `PURSUE_TEST_POSTGRES_ADMIN_DSN` when supplied, otherwise spins up an
    isolated ephemeral Docker `postgres:16-alpine` container for the module.
    """
    env_admin = os.environ.get("PURSUE_TEST_POSTGRES_ADMIN_DSN", "").strip()
    container_name: str | None = None

    if env_admin:
        admin_dsn = env_admin
        _wait_for_postgres(admin_dsn)
    else:
        docker_bin = shutil.which("docker")
        if not docker_bin:
            pytest.fail(
                "Docker CLI is not installed and PURSUE_TEST_POSTGRES_ADMIN_DSN is unset; "
                "real PostgreSQL is required for P2-01 integration tests."
            )
        port = _find_free_port()
        container_name = f"pursue-pg-test-{uuid.uuid4().hex[:10]}"
        admin_pw = "pursue_admin_test_pw"
        cmd = [
            docker_bin,
            "run",
            "-d",
            "--rm",
            "--name",
            container_name,
            "-e",
            "POSTGRES_USER=pursue_admin",
            "-e",
            f"POSTGRES_PASSWORD={admin_pw}",
            "-e",
            "POSTGRES_DB=pursue_test",
            "-p",
            f"127.0.0.1:{port}:5432",
            "postgres:16-alpine",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            pytest.fail(
                "Unable to start Docker PostgreSQL container for P2-01 tests. "
                f"Ensure Docker daemon is running or set PURSUE_TEST_POSTGRES_ADMIN_DSN. "
                f"stderr: {proc.stderr.strip()}"
            )
        admin_dsn = (
            f"postgresql://pursue_admin:{admin_pw}@127.0.0.1:{port}/pursue_test?sslmode=disable"
        )
        try:
            _wait_for_postgres(admin_dsn)
        except Exception:
            subprocess.run([docker_bin, "rm", "-f", container_name], check=False)
            raise

    try:
        # Clean slate -> run Alembic migrations to head -> assign password to pursue_app.
        downgrade_postgres(admin_dsn, revision="base")
        upgrade_postgres_head(admin_dsn)
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(f"ALTER ROLE pursue_app WITH LOGIN PASSWORD '{APP_ROLE_PASSWORD}';")
            conn.commit()
        app_dsn = _with_app_role_credentials(admin_dsn, "pursue_app", APP_ROLE_PASSWORD)
        yield admin_dsn, app_dsn
    finally:
        if container_name is not None:
            subprocess.run(["docker", "rm", "-f", container_name], check=False)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _seed_tenant_and_profile(
    boundary: PostgresStorageBoundary,
    *,
    tenant_id: uuid.UUID,
    profile_id: uuid.UUID,
    headline: str,
) -> TrustedTenantPrincipal:
    principal = TrustedTenantPrincipal.from_trusted_uuid(tenant_id, actor_id="user-1")
    now = _now()
    with boundary.tenant_transaction(principal) as conn:
        conn.execute(
            """
            INSERT INTO tenants (id, status, created_at, updated_at)
            VALUES (%s, 'active', %s, %s)
            ON CONFLICT (id) DO NOTHING;
            """,
            (tenant_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO candidate_profiles (
                id, tenant_id, current_version, profile_json,
                encrypted_payload, encryption_key_version, created_at, updated_at
            )
            VALUES (%s, %s, 1, NULL, %s, 1, %s, %s);
            """,
            (
                profile_id,
                tenant_id,
                f"rls-test-{headline}".encode("utf-8"),
                now,
                now,
            ),
        )
    return principal


# ---------------------------------------------------------------------------
# Unit tests (no database required)
# ---------------------------------------------------------------------------


def test_trusted_tenant_principal_rejects_untrusted_and_local_default() -> None:
    for bad in ("", "   ", "local-default", "not-a-uuid", "00000000-0000-0000-0000-000000000000"):
        with pytest.raises(InvalidTenantPrincipalError):
            TrustedTenantPrincipal.from_trusted_uuid(bad)

    with pytest.raises(InvalidTenantPrincipalError):
        TrustedTenantPrincipal(
            tenant_id=uuid.uuid4(),
            issued_by_trusted_boundary=False,
        )

    valid = TrustedTenantPrincipal.from_trusted_uuid(str(uuid.uuid4()), actor_id="sub-123")
    assert valid.issued_by_trusted_boundary is True


def test_postgres_settings_validation_and_dsn_log_redaction() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="production", runtime_mode="hosted_postgres")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:s@db.example.com/pursue"),
            postgres_sslmode="disable",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="test",
            postgres_app_role_name="Bad-Role-Name!",
        )

    boundary = PostgresStorageBoundary(
        "postgresql://user:secret_pass@localhost:5432/pursue?sslmode=disable"
    )
    with pytest.raises(MissingTenantContextError):
        with boundary.tenant_transaction(None):  # type: ignore[arg-type]
            pass
    with pytest.raises(PersistenceError, match="P2-04"):
        with boundary.transaction():
            pass

    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    record.postgres_dsn = "postgresql://u:secret_pw@host/db"
    record.dsn = "postgresql://u:secret_pw@host/db"
    log_filter.filter(record)
    assert record.postgres_dsn == "[REDACTED]"
    assert record.dsn == "[REDACTED]"


# ---------------------------------------------------------------------------
# Real PostgreSQL integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_postgres_migrations_upgrade_downgrade_and_reapply(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, _ = postgres_cluster
    assert current_postgres_revision(admin_dsn) == "0010_aws_free_providers"

    downgrade_postgres(admin_dsn, revision="0009_security_ops_hardening")
    assert current_postgres_revision(admin_dsn) == "0009_security_ops_hardening"

    downgrade_postgres(admin_dsn, revision="0008_durable_workflows")
    assert current_postgres_revision(admin_dsn) == "0008_durable_workflows"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.api_rate_limits');").fetchone()[0] is None
        assert conn.execute("SELECT to_regclass('public.account_deletion_jobs');").fetchone()[0] is None

    downgrade_postgres(admin_dsn, revision="0007_durable_consent")
    assert current_postgres_revision(admin_dsn) == "0007_durable_consent"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.workflow_runs');").fetchone()[0] is None
        assert conn.execute("SELECT to_regclass('public.workflow_steps');").fetchone()[0] is None

    downgrade_postgres(admin_dsn, revision="0006_object_storage")
    assert current_postgres_revision(admin_dsn) == "0006_object_storage"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.ai_consent_grants');").fetchone()[0] is None

    downgrade_postgres(admin_dsn, revision="0005_encrypted_repos")
    assert current_postgres_revision(admin_dsn) == "0005_encrypted_repos"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.document_assets');").fetchone()[0] is None

    downgrade_postgres(admin_dsn, revision="0004_hosted_auth_and_sessions")
    assert current_postgres_revision(admin_dsn) == "0004_hosted_auth_and_sessions"

    downgrade_postgres(admin_dsn, revision="0003_tenant_envelope_keys")
    assert current_postgres_revision(admin_dsn) == "0003_tenant_envelope_keys"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.auth_sessions');").fetchone()[0] is None
        assert conn.execute("SELECT to_regclass('public.tenant_encryption_keys');").fetchone()[0] == "tenant_encryption_keys"

    downgrade_postgres(admin_dsn, revision="0002_tenant_intel_rls")
    assert current_postgres_revision(admin_dsn) == "0002_tenant_intel_rls"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.tenant_encryption_keys');").fetchone()[0] is None
        assert conn.execute("SELECT to_regclass('public.candidate_profiles');").fetchone()[0] == "candidate_profiles"

    downgrade_postgres(admin_dsn, revision="0001_shared_catalog")
    assert current_postgres_revision(admin_dsn) == "0001_shared_catalog"
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.candidate_profiles');").fetchone()[0] is None
        assert conn.execute("SELECT to_regclass('public.public_jobs');").fetchone()[0] == "public_jobs"

    downgrade_postgres(admin_dsn, revision="base")
    assert current_postgres_revision(admin_dsn) is None
    with psycopg.connect(admin_dsn) as conn:
        assert conn.execute("SELECT to_regclass('public.public_jobs');").fetchone()[0] is None

    upgrade_postgres_head(admin_dsn)
    assert current_postgres_revision(admin_dsn) == "0010_aws_free_providers"
    with psycopg.connect(admin_dsn) as conn:
        conn.execute(f"ALTER ROLE pursue_app WITH LOGIN PASSWORD '{APP_ROLE_PASSWORD}';")
        conn.commit()


@pytest.mark.postgres_integration
def test_runtime_role_permissions_and_force_rls_enabled_on_all_tenant_tables(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster

    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=3, sslmode="disable")
    try:
        boundary.initialize()
        role_status = boundary.verify_runtime_role()
        assert role_status.role_name == "pursue_app"
        assert role_status.is_superuser is False
        assert role_status.bypass_rls is False
        assert role_status.is_least_privilege is True
    finally:
        boundary.close()

    with psycopg.connect(admin_dsn) as conn:
        rows = conn.execute(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, t.tableowner
            FROM pg_class c
            JOIN pg_tables t ON t.tablename = c.relname AND t.schemaname = 'public'
            WHERE c.relname IN (
                'tenants', 'tenant_source_subscriptions', 'candidate_profiles',
                'profile_versions', 'evidence_records', 'attribute_evidence_links',
                'opportunity_strategies', 'opportunity_strategy_versions',
                'job_evaluations', 'opportunity_feedback',
                'opportunity_decisions', 'opportunity_decision_history', 'decision_feedback',
                'application_preparations', 'application_resume_versions',
                'application_cover_letter_versions', 'application_question_responses',
                'application_exports', 'document_assets',
                'ai_consent_grants', 'ai_consent_events', 'ai_preview_tokens',
                'workflow_runs', 'workflow_steps', 'account_deletion_jobs',
                'interview_preparations', 'interview_insights',
                'interview_questions', 'interview_mock_sessions', 'interview_mock_turns'
            );
            """
        ).fetchall()
        assert len(rows) == 30
        for relname, rls_on, force_rls, owner in rows:
            assert rls_on is True, f"RLS not enabled on {relname}"
            assert force_rls is True, f"FORCE RLS not enabled on {relname}"
            assert owner != "pursue_app", f"Runtime role pursue_app must not own {relname}"


@pytest.mark.postgres_integration
def test_hosted_postgres_fastapi_health_and_unmigrated_routes(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        session_cookie_secret=SecretStr("test-hosted-cookie-secret-key-0123456789abcdef"),
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-test-client",
        oidc_client_secret=SecretStr("pursue-test-oidc-client-secret"),
        oidc_authorization_endpoint="https://idp.example.test/authorize",
        oidc_token_endpoint="https://idp.example.test/oauth/token",
        oidc_jwks_uri="https://idp.example.test/.well-known/jwks.json",
        oidc_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback",
    )
    app = create_app(settings=settings)
    schema = json.loads(HEALTH_SCHEMA_PATH.read_text(encoding="utf-8"))

    # Unauthenticated request must fail closed (401), never fall back to local bearer token.
    with TestClient(app) as client:
        for path in ("/health", "/api/v1/health"):
            res = client.get(path)
            assert res.status_code == 200
            payload = res.json()
            jsonschema.validate(instance=payload, schema=schema)
            assert payload["database"] == {
                "status": "ok",
                "backend": "postgres",
                "encrypted": False,
            }

        unauth_res = client.get("/api/v1/profiles")
        assert unauth_res.status_code == 401
        assert unauth_res.json()["error"]["code"] == "authentication_required"

        # Seed a verified user + tenant + hosted cookie session to reach route boundary.
        from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
        from pursue_api.persistence.auth_repository import PostgresAuthRepository

        bundle = app.state.auth_repository.complete_oidc_login(
            claims=OIDCIdentityClaims(
                issuer="https://idp.example.test",
                subject="foundation-check-sub",
                email="foundation@example.test",
                email_verified=True,
                display_name="Foundation User",
                nonce="n1",
            )
        )
        client.cookies.set(settings.effective_session_cookie_name(), bundle.raw_session_token)
        profiles_res = client.get("/api/v1/profiles")
        assert profiles_res.status_code == 200
        assert profiles_res.json() == {"profiles": []}

    # Keep clean slate on test DB if desired (no side effects on RLS tests below).
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("TRUNCATE users CASCADE;")
        conn.commit()


@pytest.mark.postgres_integration
def test_rls_isolation_commit_rollback_missing_context_and_cross_tenant_fk(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=4, sslmode="disable")
    boundary.initialize()

    try:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        profile_a = uuid.uuid4()
        profile_b = uuid.uuid4()

        principal_a = _seed_tenant_and_profile(
            boundary, tenant_id=tenant_a, profile_id=profile_a, headline="Alice Backend"
        )
        principal_b = _seed_tenant_and_profile(
            boundary, tenant_id=tenant_b, profile_id=profile_b, headline="Bob Security"
        )

        # Rollback leaves zero changes
        rolled_back_profile = uuid.uuid4()
        now = _now()
        with pytest.raises(RuntimeError, match="abort"):
            with boundary.tenant_transaction(principal_a) as conn:
                conn.execute(
                    """
                    INSERT INTO candidate_profiles (
                        id, tenant_id, current_version, profile_json,
                        encrypted_payload, encryption_key_version, created_at, updated_at
                    )
                    VALUES (%s, %s, 1, NULL, E'\\\\x01'::bytea, 1, %s, %s);
                    """,
                    (rolled_back_profile, tenant_a, now, now),
                )
                raise RuntimeError("abort")

        # Tenant A sees only Tenant A
        with boundary.tenant_transaction(principal_a) as conn:
            rows = conn.execute("SELECT id, tenant_id FROM candidate_profiles;").fetchall()
            assert [r["id"] for r in rows] == [profile_a]

            # Cross-tenant UPDATE/DELETE affects 0 rows
            upd = conn.execute(
                "UPDATE candidate_profiles SET current_version = 99 WHERE id = %s;",
                (profile_b,),
            )
            assert upd.rowcount == 0
            dele = conn.execute(
                "DELETE FROM candidate_profiles WHERE id = %s;",
                (profile_b,),
            )
            assert dele.rowcount == 0

            # Cross-tenant INSERT violates RLS WITH CHECK
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    """
                    INSERT INTO candidate_profiles (
                        id, tenant_id, current_version, profile_json,
                        encrypted_payload, encryption_key_version, created_at, updated_at
                    )
                    VALUES (%s, %s, 1, NULL, E'\\\\x01'::bytea, 1, %s, %s);
                    """,
                    (uuid.uuid4(), tenant_b, now, now),
                )

        # Tenant B row intact
        with boundary.tenant_transaction(principal_b) as conn:
            rows_b = conn.execute("SELECT id, current_version FROM candidate_profiles;").fetchall()
            assert rows_b == [{"id": profile_b, "current_version": 1}]

        # Missing tenant context fails closed (0 rows on SELECT, InsufficientPrivilege on INSERT)
        with boundary.public_transaction(read_only=False) as conn:
            assert conn.execute("SELECT id FROM candidate_profiles;").fetchall() == []
            assert conn.execute("SELECT id FROM tenants;").fetchall() == []
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    """
                    INSERT INTO candidate_profiles (
                        id, tenant_id, current_version, profile_json,
                        encrypted_payload, encryption_key_version, created_at, updated_at
                    )
                    VALUES (%s, %s, 1, NULL, E'\\\\x01'::bytea, 1, %s, %s);
                    """,
                    (uuid.uuid4(), tenant_a, now, now),
                )

        # Even as superuser/owner, composite FK blocks Tenant B evidence pointing to Tenant A profile
        with psycopg.connect(admin_dsn) as conn:
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                conn.execute(
                    """
                    INSERT INTO evidence_records (
                        id, tenant_id, profile_id, attribute_path, claim, value_json,
                        encrypted_payload, encryption_key_version,
                        source_type, confidence, verification_status, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, 'skills', NULL, NULL,
                            E'\\\\x01'::bytea, 1, 'user_provided', 1.0, 'confirmed', %s, %s);
                    """,
                    (uuid.uuid4(), tenant_b, profile_a, now, now),
                )
            conn.rollback()
    finally:
        boundary.close()


@pytest.mark.postgres_integration
def test_pooled_connection_cleanup_and_concurrent_multi_tenant_transactions(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    # Small pool forces frequent connection reuse across tenants.
    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=2, sslmode="disable")
    boundary.initialize()

    try:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        profile_a = uuid.uuid4()
        profile_b = uuid.uuid4()
        principal_a = _seed_tenant_and_profile(
            boundary, tenant_id=tenant_a, profile_id=profile_a, headline="Tenant A"
        )
        principal_b = _seed_tenant_and_profile(
            boundary, tenant_id=tenant_b, profile_id=profile_b, headline="Tenant B"
        )

        # Verify pooled connection has clean empty app.current_tenant_id immediately after reuse.
        with boundary.tenant_transaction(principal_a) as conn:
            val = conn.execute("SELECT current_setting('app.current_tenant_id', true) AS v;").fetchone()
            assert val["v"] == str(tenant_a)

        with boundary.public_transaction() as conn:
            reused = conn.execute("SELECT current_setting('app.current_tenant_id', true) AS v;").fetchone()
            assert reused["v"] in (None, "")

        # Concurrent interleaved reads/writes across tenants on pooled connections.
        def _worker(idx: int) -> tuple[uuid.UUID, list[uuid.UUID]]:
            principal = principal_a if idx % 2 == 0 else principal_b
            expected_tenant = tenant_a if idx % 2 == 0 else tenant_b
            profile_id = profile_a if idx % 2 == 0 else profile_b
            ev_id = uuid.uuid4()
            now = _now()
            with boundary.tenant_transaction(principal) as conn:
                conn.execute(
                    """
                    INSERT INTO evidence_records (
                        id, tenant_id, profile_id, attribute_path, claim, value_json,
                        encrypted_payload, encryption_key_version,
                        source_type, confidence, verification_status, created_at, updated_at
                    )
                    VALUES (%s, %s, %s, 'skills', NULL, NULL,
                            E'\\\\x01'::bytea, 1, 'user_provided', 0.9, 'confirmed', %s, %s);
                    """,
                    (
                        ev_id,
                        expected_tenant,
                        profile_id,
                        now,
                        now,
                    ),
                )
                seen = conn.execute(
                    "SELECT DISTINCT tenant_id FROM evidence_records;"
                ).fetchall()
            return expected_tenant, [r["tenant_id"] for r in seen]

        with ThreadPoolExecutor(max_workers=8) as pool_exec:
            results = list(pool_exec.map(_worker, range(30)))

        for expected_tenant, seen_tenants in results:
            assert seen_tenants == [expected_tenant]
    finally:
        boundary.close()


@pytest.mark.postgres_integration
def test_shared_intelligence_zone_a_access_without_candidate_leakage(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    now = _now()
    source_id = uuid.uuid4()
    job_id = uuid.uuid4()

    with psycopg.connect(admin_dsn) as conn:
        # Assert Zone A tables carry zero candidate/tenant identifier columns.
        leak_cols = conn.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name LIKE 'public_%'
              AND column_name IN ('tenant_id', 'owner_id', 'profile_id', 'email', 'resume_text');
            """
        ).fetchall()
        assert leak_cols == []

        conn.execute(
            """
            INSERT INTO public_discovery_sources (
                id, adapter_type, employer_name, board_identifier, poll_interval_seconds,
                enabled, health_status, consecutive_failures, created_at, updated_at
            )
            VALUES (%s, 'greenhouse', 'PublicCo', %s, 3600, TRUE, 'healthy', 0, %s, %s);
            """,
            (source_id, f"publicco-{source_id.hex[:8]}", now, now),
        )
        conn.execute(
            """
            INSERT INTO public_jobs (
                id, source_id, source_kind, external_listing_id, canonical_dedup_key,
                employer_name, title, responsibilities_json, qualifications_json,
                work_arrangement, application_url, first_seen_at, last_verified_at,
                last_changed_at, status, content_fingerprint, raw_metadata_json
            )
            VALUES (%s, %s, 'greenhouse', 'job-1', %s, 'PublicCo', 'Platform Engineer',
                    '[]'::jsonb, '[]'::jsonb, 'remote', 'https://boards.greenhouse.io/publicco/1',
                    %s, %s, %s, 'active', 'fp-1', '{}'::jsonb);
            """,
            (job_id, source_id, f"dedup-{job_id.hex[:8]}", now, now, now),
        )
        conn.commit()

    boundary = PostgresStorageBoundary(app_dsn, min_size=1, max_size=2, sslmode="disable")
    boundary.initialize()
    try:
        with boundary.public_transaction(read_only=True) as conn:
            jobs = conn.execute(
                "SELECT id, title FROM public_jobs WHERE id = %s;",
                (job_id,),
            ).fetchall()
            assert len(jobs) == 1
            assert jobs[0]["title"] == "Platform Engineer"
            assert conn.execute("SELECT id FROM candidate_profiles;").fetchall() == []

        # Runtime role pursue_app cannot mutate Zone A shared tables even outside read-only txn.
        with boundary.public_transaction(read_only=False) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "DELETE FROM public_jobs WHERE id = %s;",
                    (job_id,),
                )
    finally:
        boundary.close()
