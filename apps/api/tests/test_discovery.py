"""Tests for Continuous Job Discovery: adapters, SSRF guards, lifecycle, and SQLCipher."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import CrawlInProgressError, SourceFetchError, UnsafeSourceURLError
from pursue_api.domain.discovery import AdapterType, RegisteredSource
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService
from pursue_api.integrations.discovery.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
)
from pursue_api.integrations.discovery.adapters.career_page import CareerPageAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient, validate_public_url
from pursue_api.main import create_app
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


def _public_dns_resolver(hostname: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    return [ipaddress.ip_address("93.184.216.34")]


def _build_discovery_app(
    tmp_path: Path,
    transport: httpx.AsyncBaseTransport,
    *,
    max_response_bytes: int = 5 * 1024 * 1024,
    max_retries: int = 2,
    min_interval: float = 0.0,
    ai_provider: Any = None,
) -> tuple[Any, SQLiteStorageBoundary, DiscoveryService]:
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "discovery.db"),
    )
    storage = SQLiteStorageBoundary(
        settings.db_path, key_provider=InMemoryTestKeyProvider(env="test")
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        timeout_seconds=5.0,
        max_retries=max_retries,
        max_response_bytes=max_response_bytes,
        min_request_interval_seconds=min_interval,
        transport=transport,
        dns_resolver=_public_dns_resolver,
        sleep_fn=lambda _: asyncio.sleep(0),
    )
    service = DiscoveryService(
        repository=repo,
        adapters={
            "greenhouse": GreenhouseAdapter(http_client),
            "lever": LeverAdapter(http_client),
            "ashby": AshbyAdapter(http_client),
            "career_page": CareerPageAdapter(http_client),
        },
        dns_resolver=_public_dns_resolver,
        max_concurrent_crawls=2,
    )
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=service,
        ai_provider=ai_provider,
    )
    return app, storage, service


def test_ats_adapters_greenhouse_lever_ashby_normalize_correctly(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "boards-api.greenhouse.io/v1/boards/acme-gh/jobs" in url:
            return httpx.Response(
                200,
                json={
                    "jobs": [
                        {
                            "id": 101,
                            "internal_job_id": 5001,
                            "title": "Backend Engineer",
                            "first_published": "2026-11-01T10:00:00Z",
                            "updated_at": "2026-11-15T12:00:00Z",
                            "location": {"name": "Remote - US"},
                            "absolute_url": "https://boards.greenhouse.io/acme-gh/jobs/101",
                            "content": "&lt;p&gt;Build APIs.&lt;/p&gt;&lt;h3&gt;Responsibilities&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Design services&lt;/li&gt;&lt;/ul&gt;&lt;h3&gt;Qualifications&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;&lt;script&gt;alert(1)&lt;/script&gt;",
                            "departments": [{"id": 1, "name": "Engineering"}],
                        }
                    ]
                },
            )
        if "api.lever.co/v0/postings/acme-lever" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "lever-uuid-1",
                        "text": "Data Platform Engineer",
                        "hostedUrl": "https://jobs.lever.co/acme-lever/lever-uuid-1",
                        "applyUrl": "https://jobs.lever.co/acme-lever/lever-uuid-1/apply",
                        "createdAt": 1730419200000,
                        "workplaceType": "hybrid",
                        "categories": {
                            "team": "Data",
                            "department": "Engineering",
                            "location": "London, UK",
                            "commitment": "Full-time",
                        },
                        "descriptionPlain": "Build batch and streaming pipelines.",
                        "lists": [
                            {"text": "Requirements", "content": "<ul><li>SQL</li></ul>"}
                        ],
                    }
                ],
            )
        if "api.ashbyhq.com/posting-api/job-board/acme-ashby" in url:
            return httpx.Response(
                200,
                json={
                    "apiVersion": "1",
                    "jobs": [
                        {
                            "id": "ashby-uuid-1",
                            "title": "Security Engineer",
                            "location": "New York, NY",
                            "workplaceType": "Hybrid",
                            "isRemote": False,
                            "employmentType": "FullTime",
                            "publishedAt": "2026-10-10T08:30:00Z",
                            "descriptionPlain": "Harden local-first apps.",
                            "jobUrl": "https://jobs.ashbyhq.com/acme-ashby/ashby-uuid-1",
                            "applyUrl": "https://jobs.ashbyhq.com/acme-ashby/ashby-uuid-1/application",
                            "compensation": {
                                "compensationTierSummary": "$160K - $190K",
                                "compensationTiers": [
                                    {
                                        "components": [
                                            {
                                                "compensationType": "Salary",
                                                "currencyCode": "USD",
                                                "minValue": 160000,
                                                "maxValue": 190000,
                                                "interval": "1 YEAR",
                                            }
                                        ]
                                    }
                                ],
                            },
                        }
                    ],
                },
            )
        return httpx.Response(404)

    app, _, _ = _build_discovery_app(tmp_path, httpx.MockTransport(handler))
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        gh_src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Acme GH",
                "board_identifier": "acme-gh",
            },
        ).json()
        lv_src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "lever",
                "employer_name": "Acme Lever",
                "board_identifier": "acme-lever",
            },
        ).json()
        ab_src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "ashby",
                "employer_name": "Acme Ashby",
                "board_identifier": "acme-ashby",
            },
        ).json()

        r1 = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        r2 = client.post(f"/api/v1/discovery/sources/{lv_src['source_id']}/crawl").json()
        r3 = client.post(f"/api/v1/discovery/sources/{ab_src['source_id']}/crawl").json()
        assert r1["status"] == "succeeded" and r1["jobs_new"] == 1
        assert r2["status"] == "succeeded" and r2["jobs_new"] == 1
        assert r3["status"] == "succeeded" and r3["jobs_new"] == 1

        jobs = client.get("/api/v1/discovery/jobs").json()["jobs"]
        assert len(jobs) == 3

        by_ext = {j["external_listing_id"]: j for j in jobs}
        gh_job = by_ext["101"]
        assert gh_job["work_arrangement"] == "remote"
        assert gh_job["responsibilities"] == ["Design services"]
        assert gh_job["qualifications"] == ["Python"]
        assert "alert(1)" not in (gh_job["description"] or "")
        # Publication timestamp preserved separately from first_seen_at.
        assert gh_job["source_published_at"] == "2026-11-01T10:00:00Z"
        assert gh_job["first_seen_at"] != gh_job["source_published_at"]

        lv_job = by_ext["lever-uuid-1"]
        assert lv_job["work_arrangement"] == "hybrid"
        assert lv_job["employment_type"] == "Full-time"
        assert lv_job["qualifications"] == ["SQL"]
        assert lv_job["source_published_at"] is not None

        ab_job = by_ext["ashby-uuid-1"]
        assert ab_job["compensation"]["currency"] == "USD"
        assert ab_job["compensation"]["min_amount"] == 160000.0
        assert ab_job["compensation"]["max_amount"] == 190000.0


def test_career_page_json_ld_fallback_links_and_robots_policy(tmp_path: Path) -> None:
    mode = {"state": "json_ld"}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            if mode["state"] == "robots_block":
                return httpx.Response(200, text="User-agent: *\nDisallow: /careers\n")
            return httpx.Response(404)
        if mode["state"] == "json_ld":
            html_body = """
            <html><head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org/",
              "@type": "JobPosting",
              "title": "Staff Systems Engineer",
              "hiringOrganization": {"@type": "Organization", "name": "Synthetic Labs"},
              "datePosted": "2026-11-10",
              "employmentType": "FULL_TIME",
              "jobLocationType": "TELECOMMUTE",
              "url": "https://careers.synthetic.example/jobs/staff-systems",
              "description": "<p>Build encrypted local software.</p>"
            }
            </script>
            </head><body><main><h1>Careers</h1></main></body></html>
            """
            return httpx.Response(200, headers={"content-type": "text/html"}, text=html_body)
        if mode["state"] == "links_only":
            html_body = """
            <html><body><main>
              <a href="/privacy">Privacy Policy</a>
              <a href="mailto:jobs@synthetic.example">Email Us</a>
              <a href="javascript:void(0)">Apply</a>
              <a href="/jobs/founding-engineer">Founding Engineer</a>
            </main></body></html>
            """
            return httpx.Response(200, headers={"content-type": "text/html"}, text=html_body)
        return httpx.Response(200, headers={"content-type": "text/xml"}, text="<not-valid-xml")

    app, _, _ = _build_discovery_app(tmp_path, httpx.MockTransport(handler))
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "career_page",
                "employer_name": "Synthetic Labs",
                "career_page_url": "https://careers.synthetic.example/careers",
            },
        ).json()

        r1 = client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl").json()
        assert r1["status"] == "succeeded" and r1["jobs_new"] == 1
        jobs1 = client.get("/api/v1/discovery/jobs").json()["jobs"]
        assert jobs1[0]["work_arrangement"] == "remote"
        assert jobs1[0]["source_published_at"] == "2026-11-10"

        # Switch page structure to links_only -> detects format change warning and ignores non-vacancy links.
        mode["state"] = "links_only"
        r2 = client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl").json()
        assert r2["status"] == "succeeded"
        assert any("changed" in w.lower() for w in r2["warnings"])
        active_jobs = client.get(
            "/api/v1/discovery/jobs", params={"status": "active"}
        ).json()["jobs"]
        assert [j["title"] for j in active_jobs] == ["Founding Engineer"]

        # Robots disallow fails safely without expiring existing jobs.
        mode["state"] = "robots_block"
        r3 = client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl").json()
        assert r3["status"] == "failed"
        assert r3["error_code"] == "robots_disallowed"
        still_active = client.get(
            "/api/v1/discovery/jobs", params={"status": "active"}
        ).json()["jobs"]
        assert len(still_active) == 1

        # Malformed XML feed fails safely.
        mode["state"] = "bad_xml"
        r4 = client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl").json()
        assert r4["status"] == "failed"
        assert r4["error_code"] == "malformed_source_payload"


def test_change_detection_update_expire_repost_dedup_and_failure_safeguard(
    tmp_path: Path,
) -> None:
    phase = {"step": "initial"}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "boards-api.greenhouse.io/v1/boards/acme-gh/jobs" in url:
            if phase["step"] == "initial":
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "id": 1,
                                "title": "Platform Engineer",
                                "location": {"name": "Remote"},
                                "absolute_url": "https://boards.greenhouse.io/acme-gh/jobs/1",
                                "content": "Version 1 description",
                                "updated_at": "2026-11-01T00:00:00Z",
                            }
                        ]
                    },
                )
            if phase["step"] == "updated":
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "id": 1,
                                "title": "Platform Engineer",
                                "location": {"name": "Remote"},
                                "absolute_url": "https://boards.greenhouse.io/acme-gh/jobs/1",
                                "content": "Version 2 updated description",
                                "updated_at": "2026-11-02T00:00:00Z",
                            }
                        ]
                    },
                )
            if phase["step"] == "source_outage":
                return httpx.Response(503, text="Upstream outage")
            if phase["step"] == "removed":
                return httpx.Response(200, json={"jobs": []})
            if phase["step"] == "reposted":
                return httpx.Response(
                    200,
                    json={
                        "jobs": [
                            {
                                "id": 1,
                                "title": "Platform Engineer",
                                "location": {"name": "Remote"},
                                "absolute_url": "https://boards.greenhouse.io/acme-gh/jobs/1",
                                "content": "Version 3 reposted description",
                                "updated_at": "2026-11-05T00:00:00Z",
                            }
                        ]
                    },
                )
        if "api.lever.co/v0/postings/acme-lever" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "lev-1",
                        "text": "Platform Engineer",
                        "applyUrl": "https://jobs.lever.co/acme-lever/lev-1/apply",
                        "categories": {"location": "Remote"},
                        "workplaceType": "remote",
                        "descriptionPlain": "Cross-source duplicate listing",
                    }
                ],
            )
        return httpx.Response(404)

    app, storage, _ = _build_discovery_app(
        tmp_path, httpx.MockTransport(handler), max_retries=0
    )
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        gh_src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Acme",
                "board_identifier": "acme-gh",
            },
        ).json()
        lv_src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "lever",
                "employer_name": "Acme",
                "board_identifier": "acme-lever",
            },
        ).json()

        # 1. Initial crawl
        r1 = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        assert r1["jobs_new"] == 1

        # 2. Cross-source duplicate detection
        r_lv = client.post(f"/api/v1/discovery/sources/{lv_src['source_id']}/crawl").json()
        assert r_lv["duplicates_detected"] == 1
        jobs = client.get("/api/v1/discovery/jobs").json()["jobs"]
        assert all(j["cross_source_duplicate_count"] == 1 for j in jobs)

        # 3. Description update
        phase["step"] = "updated"
        r2 = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        assert r2["jobs_updated"] == 1

        # 4. Temporary source failure MUST NOT mark jobs expired
        phase["step"] = "source_outage"
        r_fail = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        assert r_fail["status"] == "failed"
        gh_src_after_fail = client.get(
            f"/api/v1/discovery/sources/{gh_src['source_id']}"
        ).json()
        assert gh_src_after_fail["health_status"] == "degraded"
        assert gh_src_after_fail["consecutive_failures"] == 1
        gh_jobs = client.get(
            "/api/v1/discovery/jobs", params={"source_id": gh_src["source_id"]}
        ).json()["jobs"]
        assert gh_jobs[0]["status"] == "updated"

        # 5. Clean crawl with empty board -> expired
        phase["step"] = "removed"
        r3 = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        assert r3["jobs_expired"] == 1

        # 6. Reposted listing preserves full observation history
        phase["step"] = "reposted"
        r4 = client.post(f"/api/v1/discovery/sources/{gh_src['source_id']}/crawl").json()
        assert r4["jobs_reposted"] == 1
        job_id = gh_jobs[0]["job_id"]
        detail = client.get(f"/api/v1/discovery/jobs/{job_id}").json()
        assert detail["job"]["status"] == "reposted"
        assert [o["event_type"] for o in detail["observations"]] == [
            "new",
            "updated",
            "expired",
            "reposted",
        ]

    # Verify SQLCipher DB cannot be opened with plaintext sqlite3
    plain = sqlite3.connect(str(tmp_path / "discovery.db"))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            plain.execute("SELECT * FROM discovered_jobs;").fetchall()
    finally:
        plain.close()


def test_ssrf_redirects_response_size_retries_and_rate_limiting() -> None:
    # 1. SSRF URL & DNS checks
    for bad_url in (
        "http://localhost:8000/jobs",
        "http://127.0.0.1/jobs",
        "http://10.0.0.5/jobs",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/jobs",
        "file:///etc/passwd",
        "https://user:pass@example.com/jobs",
        "https://internal.local/jobs",
    ):
        with pytest.raises(UnsafeSourceURLError):
            validate_public_url(bad_url, dns_resolver=_public_dns_resolver)

    def private_dns(host: str, port: int):
        return [ipaddress.ip_address("192.168.1.50")]

    with pytest.raises(UnsafeSourceURLError):
        validate_public_url("https://evil-rebind.example/jobs", dns_resolver=private_dns)

    # 2. Unsafe redirect check + retry + rate-limit + response-size limit
    async def run_http_checks() -> None:
        # Unsafe redirect from public URL to 127.0.0.1
        def redirect_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/secret"})

        redirect_client = DiscoveryHttpClient(
            transport=httpx.MockTransport(redirect_handler),
            dns_resolver=_public_dns_resolver,
            min_request_interval_seconds=0.0,
        )
        with pytest.raises(UnsafeSourceURLError):
            await redirect_client.get("https://public.example/careers")

        # Oversized response check
        def large_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"X" * 2048)

        size_client = DiscoveryHttpClient(
            max_response_bytes=512,
            transport=httpx.MockTransport(large_handler),
            dns_resolver=_public_dns_resolver,
            min_request_interval_seconds=0.0,
        )
        with pytest.raises(SourceFetchError) as exc_info:
            await size_client.get("https://public.example/large")
        assert exc_info.value.code == "response_too_large"

        # Retry/backoff & rate limiting
        sleeps: list[float] = []
        attempts = 0
        clock = {"t": 100.0}

        async def fake_sleep(dt: float) -> None:
            sleeps.append(dt)
            clock["t"] += dt

        def flaky_handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                return httpx.Response(503, text="busy")
            return httpx.Response(200, text="ok")

        flaky_client = DiscoveryHttpClient(
            max_retries=2,
            min_request_interval_seconds=1.0,
            transport=httpx.MockTransport(flaky_handler),
            dns_resolver=_public_dns_resolver,
            sleep_fn=fake_sleep,
            clock_fn=lambda: clock["t"],
        )
        ok_res = await flaky_client.get("https://public.example/flaky")
        assert ok_res.text == "ok"
        assert attempts == 3
        assert len(sleeps) >= 2

    asyncio.run(run_http_checks())


def test_scheduler_prevents_overlapping_crawls_and_no_candidate_data_leaks(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    outbound_requests: list[tuple[str, dict[str, str]]] = []
    gate = {"release": False}

    def handler(request: httpx.Request) -> httpx.Response:
        outbound_requests.append((str(request.url), dict(request.headers)))
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 99,
                        "title": "Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/safe-co/jobs/99",
                        "content": "Safe listing",
                    }
                ]
            },
        )

    class _SpyAI:
        def __init__(self) -> None:
            self.calls = 0

        @property
        def provider_name(self):
            return "none"

        def status(self):
            from pursue_api.integrations.ai.base import AIProviderStatus

            return AIProviderStatus(provider="none", configured=False, active=False)

        def generate_structured_json(self, **kwargs):
            self.calls += 1
            raise AssertionError("Gemini must never be called by discovery.")

    spy_ai = _SpyAI()
    app, storage, service = _build_discovery_app(
        tmp_path, httpx.MockTransport(handler), ai_provider=spy_ai
    )

    with caplog.at_level(logging.INFO, logger="pursue_api"):
        with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
            # Store sensitive candidate profile data that must NEVER leave device or hit logs.
            client.post(
                "/api/v1/profiles",
                json={
                    "profile": {
                        "identity": {"headline": "SYNTHETIC_CANDIDATE_DO_NOT_LEAK"},
                        "compensation": {"currency": "USD", "min_amount": 333000, "period": "annual"},
                    }
                },
            )
            src = client.post(
                "/api/v1/discovery/sources",
                json={
                    "adapter_type": "greenhouse",
                    "employer_name": "Safe Co",
                    "board_identifier": "safe-co",
                    "poll_interval_seconds": 60,
                },
            ).json()

            # Run scheduler tick directly.
            repo = SQLCipherDiscoveryRepository(storage)
            scheduler = DiscoveryScheduler(
                discovery_service=service, repository=repo, tick_seconds=1.0
            )
            runs = asyncio.run(scheduler.run_due_sources_once())
            assert len(runs) == 1
            assert runs[0].trigger_type == "scheduled"
            assert runs[0].status == "succeeded"

            # Verify overlapping execution protection.
            async def verify_overlap() -> None:
                async with service._in_flight_lock:
                    service._in_flight_sources.add(src["source_id"])
                try:
                    with pytest.raises(CrawlInProgressError):
                        await service.crawl_source(
                            source_id=src["source_id"],
                            owner_id="local-default",
                        )
                finally:
                    async with service._in_flight_lock:
                        service._in_flight_sources.discard(src["source_id"])

            asyncio.run(verify_overlap())

    assert spy_ai.calls == 0
    for url, headers in outbound_requests:
        serialized = f"{url} {json.dumps(headers)}"
        assert "SYNTHETIC_CANDIDATE_DO_NOT_LEAK" not in serialized
        assert "333000" not in serialized

    combined_logs = "\n".join(
        f"{rec.getMessage()} {vars(rec)}" for rec in caplog.records
    )
    assert "SYNTHETIC_CANDIDATE_DO_NOT_LEAK" not in combined_logs
    assert "333000" not in combined_logs


def test_discovery_repository_rolls_back_on_transaction_error(tmp_path: Path) -> None:
    db_file = tmp_path / "rollback_disc.db"
    storage = SQLiteStorageBoundary(
        str(db_file), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    repo = SQLCipherDiscoveryRepository(storage)

    with pytest.raises(RuntimeError):
        with storage.transaction() as conn:
            conn.execute(
                """
                INSERT INTO discovery_sources (
                    id, owner_id, adapter_type, employer_name, board_identifier,
                    career_page_url, poll_interval_seconds, enabled, health_status,
                    consecutive_failures, created_at, updated_at
                ) VALUES ('src-rb', 'local-default', 'greenhouse', 'RB Co', 'rb-co',
                          NULL, 3600, 1, 'unverified', 0, '2026-12-04T00:00:00Z', '2026-12-04T00:00:00Z');
                """
            )
            raise RuntimeError("Simulated mid-transaction failure")

    assert repo.list_sources(owner_id="local-default") == []
    storage.close()


def test_startup_recovers_stale_running_crawls_with_scheduler_disabled_and_enabled(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    from pursue_api.core.config import Settings
    from pursue_api.domain.discovery import CrawlRunRecord, RegisteredSource
    from pursue_api.main import create_app
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    for sched_enabled, db_name in ((False, "recover_off.db"), (True, "recover_on.db")):
        db_file = tmp_path / db_name
        storage = SQLiteStorageBoundary(
            str(db_file), key_provider=InMemoryTestKeyProvider(env="test")
        )
        storage.initialize()
        repo = SQLCipherDiscoveryRepository(storage)
        now_iso = "2026-12-04T00:00:00Z"
        repo.create_source(
            RegisteredSource(
                source_id="src-rec",
                owner_id="local-default",
                adapter_type="greenhouse",
                employer_name="RecCo",
                board_identifier="recco",
                career_page_url=None,
                poll_interval_seconds=86400,
                enabled=False,
                health_status="healthy",
                consecutive_failures=0,
                last_run_at=None,
                last_success_at=None,
                last_error_code=None,
                last_error_message=None,
                page_structure_fingerprint=None,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )
        repo.create_crawl_run(
            CrawlRunRecord(
                run_id="run-stale",
                source_id="src-rec",
                owner_id="local-default",
                trigger_type="manual",
                status="running",
                started_at="2026-12-04T00:01:00Z",
                finished_at=None,
                jobs_seen=0,
                jobs_new=0,
                jobs_updated=0,
                jobs_reposted=0,
                jobs_expired=0,
                duplicates_detected=0,
                warnings=[],
                error_code=None,
                error_message=None,
            )
        )
        repo.create_crawl_run(
            CrawlRunRecord(
                run_id="run-ok",
                source_id="src-rec",
                owner_id="local-default",
                trigger_type="manual",
                status="succeeded",
                started_at="2026-12-04T00:00:10Z",
                finished_at="2026-12-04T00:00:15Z",
                jobs_seen=2,
                jobs_new=2,
                jobs_updated=0,
                jobs_reposted=0,
                jobs_expired=0,
                duplicates_detected=0,
                warnings=[],
                error_code=None,
                error_message=None,
            )
        )
        repo.create_crawl_run(
            CrawlRunRecord(
                run_id="run-err",
                source_id="src-rec",
                owner_id="local-default",
                trigger_type="manual",
                status="failed",
                started_at="2026-12-04T00:00:20Z",
                finished_at="2026-12-04T00:00:25Z",
                jobs_seen=0,
                jobs_new=0,
                jobs_updated=0,
                jobs_reposted=0,
                jobs_expired=0,
                duplicates_detected=0,
                warnings=[],
                error_code="source_timeout",
                error_message="Timeout",
            )
        )

        settings = Settings(
            _env_file=None,
            env="test",
            db_path=str(db_file),
            discovery_scheduler_enabled=sched_enabled,
            discovery_scheduler_tick_seconds=60.0,
        )
        app = create_app(settings=settings, database=storage)
        with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
            assert client.get("/health").status_code == 200
            assert app.state.discovery_scheduler.is_running is sched_enabled

            runs_by_id = {
                r.run_id: r
                for r in repo.list_crawl_runs(
                    source_id="src-rec", owner_id="local-default", limit=10
                )
            }
            assert runs_by_id["run-stale"].status == "cancelled"
            assert runs_by_id["run-stale"].error_code == "interrupted_shutdown"
            assert runs_by_id["run-stale"].error_message
            assert runs_by_id["run-stale"].finished_at is not None

            assert runs_by_id["run-ok"].status == "succeeded"
            assert runs_by_id["run-ok"].error_code is None
            assert runs_by_id["run-err"].status == "failed"
            assert runs_by_id["run-err"].error_code == "source_timeout"


def test_source_update_enable_disable_delete_validation_and_inflight_guard(
    tmp_path: Path,
) -> None:
    import ipaddress
    from fastapi.testclient import TestClient

    from pursue_api.core.config import Settings
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.adapters.career_page import CareerPageAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.main import create_app
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    storage = SQLiteStorageBoundary(
        str(tmp_path / "src_crud.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    disc_repo = SQLCipherDiscoveryRepository(storage)
    pub_dns = lambda host, port: [ipaddress.ip_address("93.184.216.34")]  # noqa: E731
    http_client = DiscoveryHttpClient(dns_resolver=pub_dns, min_request_interval_seconds=0.0)
    disc_svc = DiscoveryService(
        repository=disc_repo,
        adapters={
            "greenhouse": GreenhouseAdapter(http_client),
            "career_page": CareerPageAdapter(http_client),
        },
        dns_resolver=pub_dns,
    )
    app = create_app(
        settings=Settings(_env_file=None, env="test"),
        database=storage,
        discovery_service=disc_svc,
    )
    with TestClient(app) as client:
        token = app.state.api_token_store.get_token().get_secret_value()
        hdrs = {"Authorization": f"Bearer {token}", "X-Owner-ID": "local-default"}
        other_hdrs = {"Authorization": f"Bearer {token}", "X-Owner-ID": "other-owner"}

        # 1. Register Greenhouse + CareerPage sources
        gh = client.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "greenhouse",
                "employer_name": "PatchCo",
                "board_identifier": "patchco",
                "poll_interval_seconds": 3600,
                "enabled": True,
            },
        )
        assert gh.status_code == 201
        src_id = gh.json()["source_id"]

        cp = client.post(
            "/api/v1/discovery/sources",
            headers=hdrs,
            json={
                "adapter_type": "career_page",
                "employer_name": "CareerSite Co",
                "career_page_url": "https://careersite.example/jobs",
                "poll_interval_seconds": 7200,
            },
        )
        assert cp.status_code == 201
        cp_id = cp.json()["source_id"]

        # 2. Valid PATCH edits configuration and disables/enables source
        patched = client.patch(
            f"/api/v1/discovery/sources/{src_id}",
            headers=hdrs,
            json={
                "employer_name": "PatchCo Renamed",
                "board_identifier": "patchco-eng",
                "poll_interval_seconds": 1800,
                "enabled": False,
            },
        )
        assert patched.status_code == 200
        body = patched.json()
        assert body["employer_name"] == "PatchCo Renamed"
        assert body["board_identifier"] == "patchco-eng"
        assert body["poll_interval_seconds"] == 1800
        assert body["enabled"] is False

        # 3. SSRF/unsafe URL edit rejected on career_page source
        bad_cp = client.patch(
            f"/api/v1/discovery/sources/{cp_id}",
            headers=hdrs,
            json={"career_page_url": "http://127.0.0.1:8080/internal"},
        )
        assert bad_cp.status_code in {400, 422}

        # 4. Cross-owner PATCH / DELETE blocked cleanly (404)
        assert (
            client.patch(
                f"/api/v1/discovery/sources/{src_id}",
                headers=other_hdrs,
                json={"enabled": True},
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/api/v1/discovery/sources/{src_id}", headers=other_hdrs
            ).status_code
            == 404
        )

        # 5. In-flight crawl blocks concurrent PATCH/DELETE with 409 crawl_in_progress
        disc_svc._in_flight_sources.add(src_id)
        try:
            conflict_patch = client.patch(
                f"/api/v1/discovery/sources/{src_id}",
                headers=hdrs,
                json={"enabled": True},
            )
            assert conflict_patch.status_code == 409
            conflict_del = client.delete(
                f"/api/v1/discovery/sources/{src_id}", headers=hdrs
            )
            assert conflict_del.status_code == 409
        finally:
            disc_svc._in_flight_sources.discard(src_id)

        # 6. Delete succeeds once not crawling and cascades cleanly
        deleted = client.delete(f"/api/v1/discovery/sources/{src_id}", headers=hdrs)
        assert deleted.status_code == 200
        assert deleted.json() == {"source_id": src_id, "deleted": True}
        assert (
            client.get(f"/api/v1/discovery/sources/{src_id}", headers=hdrs).status_code
            == 404
        )
