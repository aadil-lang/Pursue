"""P2-07 Durable Workflows & Background Processing Tests (Unit, SQLCipher, and Docker PostgreSQL 16)."""

from __future__ import annotations

import asyncio
import ipaddress
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import DomainValidationError, SourceFetchError
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.domain.discovery import (
    AdapterFetchResult,
    ExtractedJobListing,
    RegisteredSource,
)
from pursue_api.domain.workflows import (
    classify_workflow_error,
    compute_retry_backoff_seconds,
)
from pursue_api.main import create_app
from pursue_api.persistence.postgres_repos.workflow_repository import PostgresWorkflowRepository
from pursue_api.persistence.workflow_repository import (
    sanitize_workflow_error_message,
    validate_workflow_input_refs,
)

from tests.test_object_storage import _auth_headers, _seed_tenant
from tests.test_postgres_foundation import postgres_cluster  # noqa: F401


def _hosted_p207_settings(
    app_dsn: str, *, cron_secret: str | None = "p207-cron-secret-0123456789"
) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        ai_provider="gemini",
        ai_credential_store="in_memory_test",
        gemini_api_key=SecretStr("AIzaHostedSyntheticKeyP207"),
        kms_provider="local_emulator",
        kms_key_id="local-kms-p207-kek",
        kms_emulator_master_secret=SecretStr(
            "p207-test-kms-emulator-master-secret-key-0123456789"
        ),
        session_cookie_secret=SecretStr(
            "p207-hosted-session-cookie-secret-key-0123456789abcd"
        ),
        session_cookie_secure=False,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-p207-client",
        oidc_client_secret=SecretStr("pursue-p207-oidc-secret"),
        oidc_authorization_endpoint="https://idp.example.test/authorize",
        oidc_token_endpoint="https://idp.example.test/oauth/token",
        oidc_jwks_uri="https://idp.example.test/.well-known/jwks.json",
        oidc_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback",
        cron_secret=SecretStr(cron_secret) if cron_secret else None,
        workflow_lease_seconds=30,
        workflow_max_attempts=3,
        workflow_backoff_base_seconds=5.0,
        workflow_backoff_max_seconds=60.0,
    )


class _CountingFakeAdapter:
    """Deterministic ATS adapter tracking fetch invocation counts."""

    def __init__(self, employer: str = "WorkflowCo", *, fail_times: int = 0) -> None:
        self.employer = employer
        self.fail_times = fail_times
        self.calls = 0

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise SourceFetchError("Temporary 503 upstream failure on board")
        return AdapterFetchResult(
            listings=[
                ExtractedJobListing(
                    external_listing_id="wf-job-1",
                    title="Staff Backend Engineer",
                    employer_name=source.employer_name or self.employer,
                    location="Remote",
                    work_arrangement="remote",
                    employment_type="full_time",
                    description="Python PostgreSQL distributed workflows",
                    application_url="https://boards.greenhouse.io/workflowco/jobs/1",
                    source_published_at="2026-12-01T00:00:00Z",
                )
            ],
            page_structure_fingerprint="fp-wf-1",
            warnings=[],
        )


def _public_dns_resolver(
    hostname: str, port: int
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    return [ipaddress.ip_address("93.184.216.34")]


def _seed_profile_and_source(
    app: Any,
    *,
    headers: dict[str, str],
    client: TestClient,
    source_slug: str,
    adapter: _CountingFakeAdapter | None = None,
) -> tuple[str, str]:
    prof_res = client.post(
        "/api/v1/profiles",
        headers=headers,
        json={
            "profile": {
                "identity": {
                    "headline": "Senior Backend Engineer",
                    "current_title": "Backend Engineer",
                    "years_of_experience": 6,
                },
                "skills": [{"name": "Python", "years_used": 6}],
            }
        },
    )
    assert prof_res.status_code == 201, prof_res.text
    profile_id = prof_res.json()["profile_id"]

    if adapter is not None:
        app.state.discovery_service._adapters["greenhouse"] = adapter
        app.state.discovery_service._dns_resolver = _public_dns_resolver

    src_res = client.post(
        "/api/v1/discovery/sources",
        headers=headers,
        json={
            "adapter_type": "greenhouse",
            "employer_name": f"WorkflowCo {source_slug}",
            "board_identifier": source_slug,
            "poll_interval_seconds": 60,
            "enabled": True,
        },
    )
    assert src_res.status_code == 201, src_res.text
    source_id = src_res.json()["source_id"]
    return profile_id, source_id


# ---------------------------------------------------------------------------
# Unit tests (no Docker / DB external dependency)
# ---------------------------------------------------------------------------


def test_workflow_input_refs_rejects_pii_and_sanitizes_errors() -> None:
    safe = validate_workflow_input_refs(
        {"source_id": "src-123", "profile_id": "prof-1", "verify_vacancies": True}
    )
    assert safe["source_id"] == "src-123"
    assert safe["verify_vacancies"] is True

    with pytest.raises(DomainValidationError):
        validate_workflow_input_refs({"resume_text": "John Doe secret resume"})
    with pytest.raises(DomainValidationError):
        validate_workflow_input_refs({"arbitrary_blob": {"nested": 1}})
    with pytest.raises(DomainValidationError):
        validate_workflow_input_refs({"source_id": "x" * 300})

    msg = "Failed calling https://secret.example.com?token=abc with Bearer xyz123 and AIzaFakeSecretKey123456\nTraceback (most recent call last)"
    redacted = sanitize_workflow_error_message(msg)
    assert redacted is not None
    assert "secret.example.com" not in redacted
    assert "xyz123" not in redacted
    assert "AIzaFakeSecretKey123456" not in redacted
    assert "Traceback" not in redacted


def test_retry_backoff_and_error_classification() -> None:
    d1 = compute_retry_backoff_seconds(1, base_seconds=10.0, max_seconds=100.0, jitter_ratio=0.0)
    d2 = compute_retry_backoff_seconds(2, base_seconds=10.0, max_seconds=100.0, jitter_ratio=0.0)
    d5 = compute_retry_backoff_seconds(5, base_seconds=10.0, max_seconds=100.0, jitter_ratio=0.0)
    assert d1 == 10.0
    assert d2 == 20.0
    assert d5 == 100.0

    cat_fetch, retry_fetch = classify_workflow_error(SourceFetchError("timeout"))
    assert retry_fetch is True
    assert cat_fetch

    cat_val, retry_val = classify_workflow_error(DomainValidationError("bad input"))
    assert retry_val is False
    assert cat_val == "domain_validation_error"


def test_local_sqlite_workflow_endpoints_and_coordinator_preserved(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        env="test",
        runtime_mode="local",
        db_path=str(tmp_path / "local-p207.db"),
        db_key_provider="in_memory_test",
        ai_provider="none",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        stored_tok = app.state.api_token_store.get_token()
        assert stored_tok is not None
        headers = {"Authorization": f"Bearer {stored_tok.get_secret_value()}"}

        prof = client.post(
            "/api/v1/profiles",
            headers=headers,
            json={"profile": {"identity": {"headline": "Local Engineer"}}},
        )
        assert prof.status_code == 201, prof.text
        profile_id = prof.json()["profile_id"]

        adapter = _CountingFakeAdapter("LocalCo")
        app.state.discovery_service._adapters["greenhouse"] = adapter
        app.state.discovery_service._dns_resolver = _public_dns_resolver

        src = client.post(
            "/api/v1/discovery/sources",
            headers=headers,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "LocalCo",
                "board_identifier": "localco",
                "poll_interval_seconds": 600,
                "enabled": True,
            },
        )
        assert src.status_code == 201, src.text
        source_id = src.json()["source_id"]

        crawl = client.post(f"/api/v1/discovery/sources/{source_id}/crawl", headers=headers)
        assert crawl.status_code == 200
        assert crawl.json()["status"] == "succeeded"

        enq = client.post(
            "/api/v1/workflows/discovery/enqueue",
            headers=headers,
            json={"source_id": source_id, "execute_now": True},
        )
        assert enq.status_code == 200
        wf = enq.json()
        assert wf["status"] == "completed"
        assert len(wf["steps"]) == 6

        listed = client.get("/api/v1/workflows", headers=headers)
        assert listed.status_code == 200
        assert any(w["workflow_id"] == wf["workflow_id"] for w in listed.json()["workflows"])

        aq = client.post(
            f"/api/v1/coordinator/profiles/{profile_id}/action-queue/refresh",
            headers=headers,
            json={"verify_vacancies": False},
        )
        assert aq.status_code == 200


# ---------------------------------------------------------------------------
# Real PostgreSQL 16 integration tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_hosted_concurrent_claims_idempotency_and_fencing(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn)
    app = create_app(settings)

    with TestClient(app):
        sess = _seed_tenant(
            app,
            subject="p207-claim-user",
            email="claims@example.test",
            name="Claim Tester",
        )
        tenant_id = str(sess.context.tenant_id)
        principal = sess.context.principal
        repo: PostgresWorkflowRepository = app.state.workflow_repository

        first = repo.enqueue_workflow(
            owner_id=tenant_id,
            profile_id=None,
            workflow_kind="discovery_crawl_pipeline",
            idempotency_key="same-key-001",
            trigger_type="manual",
            step_names=["discovery_crawl", "job_observation"],
            input_refs={"source_id": str(uuid.uuid4())},
            principal=principal,
        )
        second = repo.enqueue_workflow(
            owner_id=tenant_id,
            profile_id=None,
            workflow_kind="discovery_crawl_pipeline",
            idempotency_key="same-key-001",
            trigger_type="manual",
            step_names=["discovery_crawl", "job_observation"],
            input_refs={"source_id": str(uuid.uuid4())},
            principal=principal,
        )
        assert first.deduplicated is False
        assert second.deduplicated is True
        assert second.workflow_id == first.workflow_id

        # 6 concurrent workers compete via FOR UPDATE SKIP LOCKED; only 1 wins.
        def _claim(idx: int):
            return repo.claim_next_workflow(
                owner_id=tenant_id,
                worker_id=f"worker-{idx}",
                lease_seconds=30,
                workflow_id=first.workflow_id,
                principal=principal,
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            claims = list(pool.map(_claim, range(6)))

        winners = [c for c in claims if c is not None]
        assert len(winners) == 1
        winner = winners[0]
        assert winner.attempt_count == 1
        assert winner.lease_token is not None

        # Fencing: wrong lease_token must fail safely.
        wrong_lease = str(uuid.uuid4())
        with pytest.raises(DomainValidationError):
            repo.mark_step_completed(
                workflow_id=winner.workflow_id,
                owner_id=tenant_id,
                step_name="discovery_crawl",
                lease_token=wrong_lease,
                output_summary={"jobs_seen": 1},
                principal=principal,
            )


@pytest.mark.postgres_integration
def test_hosted_mid_pipeline_crash_resumes_without_reexecuting_completed_steps(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn)
    app = create_app(settings)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p207-resume-user",
            email="resume@example.test",
            name="Resume Tester",
        )
        headers = _auth_headers(client, cookie_name, sess.raw_session_token)
        adapter = _CountingFakeAdapter("ResumeCo")
        _, source_id = _seed_profile_and_source(
            app, headers=headers, client=client, source_slug="resumeco", adapter=adapter
        )

        # Simulate crash in step 4 (vacancy_verification) on first attempt.
        orig_verify = app.state.career_coordinator._verify_vacancies
        calls = {"count": 0}

        async def _flaky_verify(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                raise SourceFetchError("Simulated worker timeout during vacancy check")
            return await orig_verify(*args, **kwargs)

        app.state.career_coordinator._verify_vacancies = _flaky_verify

        enq_res = client.post(
            "/api/v1/workflows/discovery/enqueue",
            headers=headers,
            json={"source_id": source_id, "idempotency_key": "resume-test-1", "execute_now": True},
        )
        assert enq_res.status_code == 200, enq_res.text
        wf1 = enq_res.json()
        assert wf1["status"] == "retrying"
        assert wf1["attempt_count"] == 1
        assert wf1["next_retry_at"] is not None
        assert adapter.calls == 1

        step_map_1 = {s["step_name"]: s["status"] for s in wf1["steps"]}
        assert step_map_1["discovery_crawl"] == "completed"
        assert step_map_1["job_observation"] == "completed"
        assert step_map_1["employer_resolution_research"] == "completed"
        assert step_map_1["vacancy_verification"] == "failed"

        # Fast-forward past next_retry_at and resume on fresh engine call (simulated restart).
        future = datetime.now(timezone.utc) + timedelta(seconds=120)
        resumed = asyncio.run(
            app.state.workflow_engine.process_workflow_by_id(
                workflow_id=wf1["workflow_id"],
                owner_id=str(sess.context.tenant_id),
                now=future,
            )
        )
        assert resumed.claimed is True
        assert resumed.workflow is not None
        assert resumed.workflow.status == "completed"
        assert resumed.workflow.attempt_count == 2
        # Critical durability guarantee: discovery_crawl was NOT re-executed on retry!
        assert adapter.calls == 1
        assert "discovery_crawl" in resumed.skipped_completed_steps
        assert "job_observation" in resumed.skipped_completed_steps
        assert "employer_resolution_research" in resumed.skipped_completed_steps
        assert "vacancy_verification" in resumed.executed_steps


@pytest.mark.postgres_integration
def test_hosted_expired_lease_recovery_dead_letter_and_manual_retry(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn)
    app = create_app(settings)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p207-dlq-user",
            email="dlq@example.test",
            name="DLQ Tester",
        )
        headers = _auth_headers(client, cookie_name, sess.raw_session_token)
        adapter = _CountingFakeAdapter("DeadLetterCo", fail_times=2)
        _, source_id = _seed_profile_and_source(
            app, headers=headers, client=client, source_slug="dlqco", adapter=adapter
        )
        tenant_id = str(sess.context.tenant_id)
        principal = sess.context.principal
        repo: PostgresWorkflowRepository = app.state.workflow_repository

        enqueued = app.state.workflow_engine.enqueue(
            owner_id=tenant_id,
            profile_id=None,
            workflow_kind="discovery_crawl_pipeline",
            idempotency_key="lease-dlq-1",
            trigger_type="manual",
            input_refs={"source_id": source_id, "trigger_type": "manual"},
            max_attempts=2,
            principal=principal,
        )

        # Worker A claims and hangs past lease expiration.
        t0 = datetime.now(timezone.utc)
        claimed_a = repo.claim_next_workflow(
            owner_id=tenant_id,
            worker_id="dead-worker-a",
            lease_seconds=10,
            workflow_id=enqueued.workflow_id,
            now=t0,
            principal=principal,
        )
        assert claimed_a is not None and claimed_a.attempt_count == 1

        # Before expiry -> cannot steal.
        assert (
            repo.claim_next_workflow(
                owner_id=tenant_id,
                worker_id="worker-b",
                lease_seconds=10,
                workflow_id=enqueued.workflow_id,
                now=t0 + timedelta(seconds=5),
                principal=principal,
            )
            is None
        )

        # After expiry -> Worker B recovers attempt 2 -> hits transient adapter error #1 -> exhausts max_attempts=2 -> dead_lettered!
        res = asyncio.run(
            app.state.workflow_engine.process_workflow_by_id(
                workflow_id=enqueued.workflow_id,
                owner_id=tenant_id,
                now=t0 + timedelta(seconds=20),
                principal=principal,
            )
        )
        assert res.claimed is True
        assert res.workflow is not None
        assert res.workflow.status == "dead_lettered"
        assert res.workflow.attempt_count == 2
        assert res.workflow.last_error_message is not None

        # Clear remaining simulated failure and trigger manual Retry via API.
        adapter.fail_times = 1
        retried = client.post(
            f"/api/v1/workflows/{enqueued.workflow_id}/retry",
            headers=headers,
            json={"execute_now": True},
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "completed"


@pytest.mark.postgres_integration
def test_hosted_cron_tick_auth_dedup_and_cross_tenant_rls_isolation(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn, cron_secret="super-cron-token-p207")
    app = create_app(settings)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client_a, TestClient(app) as client_b:
        sess_a = _seed_tenant(
            app, subject="p207-cron-a", email="crona@example.test", name="Cron A"
        )
        sess_b = _seed_tenant(
            app, subject="p207-cron-b", email="cronb@example.test", name="Cron B"
        )
        headers_a = _auth_headers(client_a, cookie_name, sess_a.raw_session_token)
        headers_b = _auth_headers(client_b, cookie_name, sess_b.raw_session_token)

        adapter = _CountingFakeAdapter("CronCo")
        _seed_profile_and_source(
            app, headers=headers_a, client=client_a, source_slug="cronco-a", adapter=adapter
        )
        _seed_profile_and_source(
            app, headers=headers_b, client=client_b, source_slug="cronco-b", adapter=adapter
        )

        # Cron endpoint must fail closed without valid bearer secret.
        with TestClient(app) as cron_client:
            assert cron_client.get("/api/v1/workflows/cron/tick").status_code == 401
            assert (
                cron_client.post(
                    "/api/v1/workflows/cron/tick",
                    headers={"Authorization": "Bearer wrong-token"},
                ).status_code
                == 401
            )

            # Run cron tick with valid secret.
            tick1 = cron_client.get(
                "/api/v1/workflows/cron/tick",
                headers={"Authorization": "Bearer super-cron-token-p207"},
            )
            assert tick1.status_code == 200, tick1.text
            t1 = tick1.json()
            assert t1["due_sources_found"] >= 2
            assert t1["runs_completed"] >= 2

            # Second immediate tick must NOT enqueue duplicates inside the same window.
            tick2 = cron_client.post(
                "/api/v1/workflows/cron/tick",
                headers={"Authorization": "Bearer super-cron-token-p207"},
            )
            assert tick2.status_code == 200
            t2 = tick2.json()
            assert t2["enqueued_scheduled_runs"] == 0

        # Verify strict cross-tenant RLS isolation.
        wf_a = client_a.get("/api/v1/workflows", headers=headers_a).json()["workflows"]
        wf_b = client_b.get("/api/v1/workflows", headers=headers_b).json()["workflows"]
        assert len(wf_a) >= 1
        assert len(wf_b) >= 1
        ids_a = {w["workflow_id"] for w in wf_a}
        ids_b = {w["workflow_id"] for w in wf_b}
        assert ids_a.isdisjoint(ids_b)

        cross = client_b.get(f"/api/v1/workflows/{wf_a[0]['workflow_id']}", headers=headers_b)
        assert cross.status_code == 404


@pytest.mark.postgres_integration
def test_hosted_consent_revocation_between_enqueue_and_execution_and_cancel(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn)
    app = create_app(settings)
    cookie_name = settings.effective_session_cookie_name()

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p207-consent-wf",
            email="consentwf@example.test",
            name="Consent WF Tester",
        )
        headers = _auth_headers(client, cookie_name, sess.raw_session_token)
        profile_id, _ = _seed_profile_and_source(
            app, headers=headers, client=client, source_slug="consentco"
        )

        # Grant active consent.
        grant_res = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "acknowledge_disclosure": True,
                "include_document_content": True,
            },
        )
        assert grant_res.status_code == 201, grant_res.text
        grant_id = grant_res.json()["grant"]["grant_id"]

        # Enqueue an AI-gated workflow without running immediately.
        principal = sess.context.principal
        wf = app.state.workflow_engine.enqueue(
            owner_id=str(sess.context.tenant_id),
            profile_id=profile_id,
            workflow_kind="action_queue_refresh",
            idempotency_key="ai-gated-wf-1",
            trigger_type="manual",
            input_refs={
                "profile_id": profile_id,
                "require_ai_consent_purpose": "resume_profile_extraction",
            },
            principal=principal,
        )

        # Revoke consent BEFORE execution.
        rev_res = client.post(
            f"/api/v1/consent/grants/{grant_id}/revoke",
            headers=headers,
            json={"reason": "user withdrew"},
        )
        assert rev_res.status_code == 200

        # Execute now -> must fail closed as non-retryable consent failure.
        resumed = client.post(f"/api/v1/workflows/{wf.workflow_id}/resume", headers=headers)
        assert resumed.status_code == 200, resumed.text
        body = resumed.json()
        assert body["status"] == "failed"
        assert body["last_error_category"] == "consent_required"
        assert body["attempt_count"] == 1

        # Cancellation check on pending workflow.
        wf_cancel = app.state.workflow_engine.enqueue(
            owner_id=str(sess.context.tenant_id),
            profile_id=profile_id,
            workflow_kind="action_queue_refresh",
            idempotency_key="cancel-wf-1",
            trigger_type="manual",
            input_refs={"profile_id": profile_id},
            principal=principal,
        )
        cancel_res = client.post(
            f"/api/v1/workflows/{wf_cancel.workflow_id}/cancel",
            headers=headers,
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "cancelled"


@pytest.mark.postgres_integration
def test_hosted_crawl_returns_202_and_budget_yield_resumes_from_checkpoint(
    postgres_cluster: tuple[str, str],
) -> None:
    _, app_dsn = postgres_cluster
    settings = _hosted_p207_settings(app_dsn).model_copy(
        update={
            "kms_provider": "env_keyring",
            "master_encryption_keys": SecretStr("v1:" + ("a" * 64)),
            "master_encryption_active_key_version": "v1",
            "object_storage_provider": "vercel_blob",
            "blob_read_write_token": SecretStr("vercel_blob_rw_teststore_secret0123"),
            "oidc_issuer": "https://accounts.google.com",
        }
    )
    app = create_app(settings)
    adapter = _CountingFakeAdapter("YieldCo")

    with TestClient(app) as client:
        sess = _seed_tenant(
            app,
            subject="p207-yield-user",
            email="yield@example.test",
            name="Yield Tester",
        )
        headers = _auth_headers(
            client, settings.effective_session_cookie_name(), sess.raw_session_token
        )
        _, source_id = _seed_profile_and_source(
            app, headers=headers, client=client, source_slug="yieldco", adapter=adapter
        )
        app.state.workflow_engine._invocation_budget_seconds = 0.0  # noqa: SLF001

        # POST /crawl in hosted_postgres persists workflow and accepts with HTTP 202
        crawl_resp = client.post(
            f"/api/v1/discovery/sources/{source_id}/crawl",
            headers=headers,
        )
        assert crawl_resp.status_code == 202, crawl_resp.text
        accepted = crawl_resp.json()
        assert accepted["accepted"] is True
        wf_id = accepted["workflow_id"]

        # With invocation_budget_seconds=0.0, engine yields cleanly to 'retrying' (due immediately, attempt_count=0) while preserving checkpoints
        wf_state = client.get(f"/api/v1/workflows/{wf_id}", headers=headers)
        assert wf_state.status_code == 200
        wf_json = wf_state.json()
        assert wf_json["status"] == "retrying"
        assert wf_json["attempt_count"] == 0
        assert wf_json["steps"][0]["status"] == "completed"
        assert wf_json["steps"][1]["status"] == "pending"

        # Restore normal budget -> resuming completes remaining steps from checkpoint without re-crawling step 1
        app.state.workflow_engine._invocation_budget_seconds = 60.0  # noqa: SLF001
        resumed = client.post(f"/api/v1/workflows/{wf_id}/resume", headers=headers)
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["status"] == "completed"
        assert all(step["status"] == "completed" for step in resumed.json()["steps"])
        assert app.state.discovery_service._adapters["greenhouse"].calls == 1  # noqa: SLF001
