"""Deterministic tests for Task 8: Employer Intelligence & Opportunity Verification."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfileService,
    ProfessionalIdentity,
    SkillEntry,
)
from pursue_api.domain.discovery import (
    CrawlRunRecord,
    DiscoveredJobRecord,
    ExtractedJobListing,
    RegisteredSource,
)
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_intelligence import (
    classify_employer_kind,
    normalize_employer_name,
)
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.integrations.discovery.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
)
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.integrations.employer_research.base import (
    EmployerResearchFinding,
    EmployerResearchProviderOutput,
    EmployerResearchQuery,
)
from pursue_api.integrations.employer_research.official_website import (
    OfficialWebsiteResearchProvider,
)
from pursue_api.main import create_app
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


class _BlockedGeminiProvider:
    provider_name = "gemini"

    def __getattr__(self, name: str):
        raise AssertionError(f"Employer intelligence must never call Gemini attribute '{name}'")


class _MockThirdPartyProvider:
    """Deterministic third-party provider used to verify official vs third-party conflict handling."""

    @property
    def provider_name(self) -> str:
        return "third_party_directory"

    async def research(
        self, query: EmployerResearchQuery
    ) -> EmployerResearchProviderOutput:
        now = datetime.now(timezone.utc).isoformat()
        return EmployerResearchProviderOutput(
            provider_name=self.provider_name,
            overview="Third-party aggregator claims completely different overview",
            industry="AdTech",  # Conflicts with official Fintech Organization JSON-LD
            engineering_focus=["Kubernetes"],
            findings=[
                EmployerResearchFinding(
                    field_name="industry",
                    claim="Third-party profile reports industry: AdTech",
                    value_text="AdTech",
                    source_url="https://directory.example/company/acme",
                    source_type="third_party_public",
                    retrieved_at=now,
                    excerpt="Category: AdTech",
                    confidence=0.60,
                    verification_status="reported_third_party",
                )
            ],
            source_urls=["https://directory.example/company/acme"],
        )


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


def _seed_source_and_listings(
    discovery_repo: SQLCipherDiscoveryRepository,
    *,
    employer_name: str,
    adapter_type: str = "greenhouse",
    board_identifier: str | None = None,
    career_page_url: str | None = None,
    listings: list[ExtractedJobListing],
    health_status: str = "healthy",
) -> tuple[RegisteredSource, list[DiscoveredJobRecord]]:
    now = datetime.now(timezone.utc).isoformat()
    src_id = str(uuid.uuid4())
    source = RegisteredSource(
        source_id=src_id,
        owner_id="local-default",
        adapter_type=adapter_type,  # type: ignore[arg-type]
        employer_name=employer_name,
        board_identifier=board_identifier,
        career_page_url=career_page_url,
        poll_interval_seconds=3600,
        enabled=True,
        health_status=health_status,  # type: ignore[arg-type]
        consecutive_failures=1 if health_status == "failing" else 0,
        last_run_at=now,
        last_success_at=now if health_status == "healthy" else None,
        last_error_code="source_http_503" if health_status == "failing" else None,
        last_error_message="Temporary 503" if health_status == "failing" else None,
        page_structure_fingerprint=None,
        created_at=now,
        updated_at=now,
    )
    discovery_repo.create_source(source)
    run = CrawlRunRecord(
        run_id=str(uuid.uuid4()),
        source_id=src_id,
        owner_id="local-default",
        trigger_type="manual",
        status="running",
        started_at=now,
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
    discovery_repo.create_crawl_run(run)
    discovery_repo.complete_crawl_success(
        source=source,
        run=run,
        listings=listings,
        page_structure_fingerprint="fp-1",
        now=now,
    )
    jobs = discovery_repo.list_jobs(owner_id="local-default", source_id=src_id)
    return source, jobs


def test_employer_normalization_intermediary_and_ambiguous_aliases(tmp_path: Path) -> None:
    assert normalize_employer_name("Acme Robotics, Inc.") == "acme robotics"
    assert normalize_employer_name("Acme Robotics LLC") == "acme robotics"

    kind_agency, reasons_agency = classify_employer_kind(
        employer_name="Apex Technical Staffing Partners"
    )
    assert kind_agency == "staffing_intermediary"
    assert reasons_agency

    kind_client, _ = classify_employer_kind(
        employer_name="Stealth Co",
        job_descriptions=["Hiring Python developer on behalf of our client in Boston."],
    )
    assert kind_client == "staffing_intermediary"

    storage = SQLiteStorageBoundary(
        str(tmp_path / "emp_id.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    try:
        disc_repo = SQLCipherDiscoveryRepository(storage)
        disc_svc = DiscoveryService(repository=disc_repo, adapters={})
        emp_repo = SQLCipherEmployerRepository(storage)
        emp_svc = EmployerIntelligenceService(
            repository=emp_repo, discovery_service=disc_svc
        )

        # Two sources for same normalized legal entity ("Acme Robotics, Inc." & "Acme Robotics LLC")
        _seed_source_and_listings(
            disc_repo,
            employer_name="Acme Robotics, Inc.",
            adapter_type="greenhouse",
            board_identifier="acmerobotics",
            listings=[
                ExtractedJobListing(
                    external_listing_id="gh-1",
                    employer_name="Acme Robotics, Inc.",
                    title="Backend Engineer",
                    description="Build Python APIs.",
                    application_url="https://boards.greenhouse.io/acmerobotics/jobs/1",
                )
            ],
        )
        _seed_source_and_listings(
            disc_repo,
            employer_name="Acme Robotics LLC",
            adapter_type="lever",
            board_identifier="acmerobotics",
            listings=[
                ExtractedJobListing(
                    external_listing_id="lv-1",
                    employer_name="Acme Robotics LLC",
                    title="Backend Engineer",
                    description="Build Python APIs.",
                    application_url="https://jobs.lever.co/acmerobotics/1",
                )
            ],
        )
        # Ambiguous distinct entity ("Acme Robotics Cloud" without shared domain) -> NOT auto-merged!
        _seed_source_and_listings(
            disc_repo,
            employer_name="Acme Robotics Cloud",
            adapter_type="ashby",
            board_identifier="acmecloud",
            listings=[
                ExtractedJobListing(
                    external_listing_id="ab-1",
                    employer_name="Acme Robotics Cloud",
                    title="Platform Engineer",
                    description="Cloud runtime engineering.",
                    application_url="https://jobs.ashbyhq.com/acmecloud/1",
                )
            ],
        )

        employers, relations = emp_svc.resolve_employers_from_discovery(owner_id="local-default")
        # Two employers: "acme robotics" (merged legal variant) + "acme robotics cloud" (preserved separately!)
        assert len(employers) == 2
        assert any(e.identity_status == "ambiguous_review_required" for e in employers)

        all_ambiguous = []
        for emp in employers:
            detail = emp_svc.get_employer_detail(
                employer_id=emp.employer_id, owner_id="local-default"
            )
            all_ambiguous.extend(
                a for a in detail.aliases if a.resolution_status == "ambiguous"
            )
        assert len(all_ambiguous) == 1

        # Candidate explicitly reviews ambiguous alias
        reviewed = emp_svc.review_alias(
            employer_id=all_ambiguous[0].employer_id,
            alias_id=all_ambiguous[0].alias_id,
            owner_id="local-default",
            decision="rejected",
            note="Different company division",
        )
        assert reviewed.resolution_status == "rejected"

        # Cross-platform duplicate relation detected across Greenhouse and Lever without auto-merging
        assert any(
            r.relationship_type == "cross_platform_same_vacancy" and not r.auto_merged
            for r in relations
        )
    finally:
        storage.close()


@pytest.mark.anyio
async def test_official_vs_third_party_evidence_ssrf_and_no_candidate_leak(tmp_path: Path) -> None:
    outbound_urls_and_headers: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        outbound_urls_and_headers.append((url, dict(request.headers)))
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if url == "https://acme.example/":
            html = """
            <html><head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org",
              "@type": "Organization",
              "name": "Acme Corp",
              "description": "Privacy-preserving telemetry software.",
              "industry": "Developer Tools",
              "knowsAbout": ["Local Telemetry", "Encrypted Analytics"],
              "address": {"addressLocality": "Austin", "addressRegion": "TX", "addressCountry": "US"}
            }
            </script>
            </head><body>
            <a href="/careers">Careers at Acme</a>
            </body></html>
            """
            return httpx.Response(200, text=html)
        if url == "https://acme.example/careers":
            return httpx.Response(
                200,
                text="<html><head><title>Acme Careers</title></head><body>We build with Python and Rust.</body></html>",
            )
        if url == "https://big.example/":
            return httpx.Response(200, content=b"x" * 2048)
        return httpx.Response(404)

    storage = SQLiteStorageBoundary(
        str(tmp_path / "emp_research.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    try:
        # Seed a candidate profile to guarantee zero candidate data ever touches HTTP requests
        cand_svc = CandidateProfileService(SQLCipherCandidateRepository(storage))
        cand_svc.create_profile(
            owner_id="local-default",
            profile_data=CandidateProfileData(
                identity=ProfessionalIdentity(headline="SECRET_CANDIDATE_HEADLINE_XYZ"),
                skills=[SkillEntry(name="SecretSkillToken999")],
            ),
        )

        http_client = DiscoveryHttpClient(
            transport=httpx.MockTransport(handler),
            dns_resolver=_pub_dns,
            min_request_interval_seconds=0.0,
            max_response_bytes=1024,  # Tight cap to test response-size guard
        )
        disc_repo = SQLCipherDiscoveryRepository(storage)
        disc_svc = DiscoveryService(repository=disc_repo, adapters={})
        emp_repo = SQLCipherEmployerRepository(storage)
        emp_svc = EmployerIntelligenceService(
            repository=emp_repo,
            discovery_service=disc_svc,
            providers=[OfficialWebsiteResearchProvider(http_client), _MockThirdPartyProvider()],
            http_client=http_client,
        )

        _seed_source_and_listings(
            disc_repo,
            employer_name="Acme Corp",
            adapter_type="career_page",
            career_page_url="https://acme.example/careers",
            listings=[
                ExtractedJobListing(
                    external_listing_id="job-1",
                    employer_name="Acme Corp",
                    title="Rust Systems Engineer",
                    description="Build encrypted developer tools.",
                    application_url="https://acme.example/careers",
                )
            ],
        )

        employers, _ = emp_svc.resolve_employers_from_discovery(owner_id="local-default")
        emp_id = employers[0].employer_id

        detail = await emp_svc.research_employer(
            employer_id=emp_id,
            owner_id="local-default",
            website_url="https://acme.example/",
        )
        assert detail.employer.summary == "Privacy-preserving telemetry software."
        # Official Organization JSON-LD industry wins over conflicting AdTech third-party claim!
        assert detail.employer.industry == "Developer Tools"
        assert detail.latest_snapshot is not None
        assert "industry" in detail.latest_snapshot.conflicting_fields
        assert "Rust" in detail.employer.engineering_focus
        assert any(ev.verification_status == "verified_official" for ev in detail.evidence)
        assert any(ev.verification_status == "conflicting" for ev in detail.evidence)

        # Idempotent call when fresh skips external fetch cleanly
        detail_2 = await emp_svc.research_employer(
            employer_id=emp_id,
            owner_id="local-default",
            force_refresh=False,
        )
        assert detail_2.research_runs[0].status == "skipped_fresh"

        # Verify SSRF private URL and oversized page are blocked cleanly
        detail_ssrf = await emp_svc.research_employer(
            employer_id=emp_id,
            owner_id="local-default",
            force_refresh=True,
            website_url="http://127.0.0.1:8080/internal",
        )
        assert any("Loopback" in w or "not permitted" in w for w in detail_ssrf.research_runs[0].warnings)

        detail_big = await emp_svc.research_employer(
            employer_id=emp_id,
            owner_id="local-default",
            force_refresh=True,
            website_url="https://big.example/",
        )
        assert any("exceeds" in w for w in detail_big.research_runs[0].warnings)

        # Verify zero candidate data leaked into any outbound URL or header
        serialized_req = repr(outbound_urls_and_headers)
        assert "SECRET_CANDIDATE_HEADLINE_XYZ" not in serialized_req
        assert "SecretSkillToken999" not in serialized_req
    finally:
        storage.close()


@pytest.mark.anyio
async def test_vacancy_verification_states_repost_updates_and_source_failures(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if url == "https://boards.greenhouse.io/goodco/jobs/active":
            return httpx.Response(200, text="<html><body>Apply for Backend Engineer</body></html>")
        if url == "https://boards.greenhouse.io/goodco/jobs/closed-200":
            # Must NOT equate HTTP 200 with active when closed text is present!
            return httpx.Response(200, text="<html><body>Sorry, this position has been filled.</body></html>")
        if url == "https://goodco.example/transient":
            return httpx.Response(503, text="Service temporarily unavailable")
        if url == "https://redirect.example/apply":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(404)

    storage = SQLiteStorageBoundary(
        str(tmp_path / "emp_verify.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    storage.initialize()
    try:
        http_client = DiscoveryHttpClient(
            transport=httpx.MockTransport(handler),
            dns_resolver=_pub_dns,
            min_request_interval_seconds=0.0,
            max_retries=0,
        )
        disc_repo = SQLCipherDiscoveryRepository(storage)
        disc_svc = DiscoveryService(repository=disc_repo, adapters={})
        emp_repo = SQLCipherEmployerRepository(storage)
        emp_svc = EmployerIntelligenceService(
            repository=emp_repo,
            discovery_service=disc_svc,
            http_client=http_client,
            stale_threshold_hours=48,
        )

        _, jobs_active = _seed_source_and_listings(
            disc_repo,
            employer_name="GoodCo",
            adapter_type="greenhouse",
            board_identifier="goodco",
            listings=[
                ExtractedJobListing(
                    external_listing_id="j-active",
                    employer_name="GoodCo",
                    title="Backend Engineer",
                    description="Build Python APIs cleanly.",
                    application_url="https://boards.greenhouse.io/goodco/jobs/active",
                    source_published_at="2026-11-15T10:00:00Z",
                ),
                ExtractedJobListing(
                    external_listing_id="j-repost",
                    employer_name="GoodCo",
                    title="Backend Engineer",
                    description="Build Python APIs cleanly.",
                    application_url="https://boards.greenhouse.io/goodco/jobs/closed-200",
                ),
                ExtractedJobListing(
                    external_listing_id="j-distinct",
                    employer_name="GoodCo",
                    title="Frontend Engineer",
                    description="Build React UI.",
                    application_url="https://unrelated-domain.example/job",
                ),
                ExtractedJobListing(
                    external_listing_id="j-ssrf",
                    employer_name="GoodCo",
                    title="Security Engineer",
                    description="AppSec team.",
                    application_url="https://redirect.example/apply",
                ),
            ],
        )

        # Transient 503 source failure -> must stay UNVERIFIED, NOT expired
        _, jobs_failing = _seed_source_and_listings(
            disc_repo,
            employer_name="GoodCo",
            adapter_type="career_page",
            career_page_url="https://goodco.example/careers",
            health_status="failing",
            listings=[
                ExtractedJobListing(
                    external_listing_id="j-temp-down",
                    employer_name="GoodCo",
                    title="SRE Engineer",
                    description="Reliability.",
                    application_url="https://goodco.example/transient",
                )
            ],
        )

        # Stale listing (verified timestamp 10 days ago)
        _, jobs_stale = _seed_source_and_listings(
            disc_repo,
            employer_name="GoodCo",
            adapter_type="greenhouse",
            board_identifier="goodco-stale",
            listings=[
                ExtractedJobListing(
                    external_listing_id="j-stale",
                    employer_name="GoodCo",
                    title="Staff Engineer",
                    description="Systems architecture.",
                    application_url="https://boards.greenhouse.io/goodco-stale/jobs/1",
                )
            ],
        )
        old_ts = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
        with storage.transaction() as conn:
            conn.execute(
                "UPDATE discovered_jobs SET last_verified_at = ? WHERE id = ?;",
                (old_ts, jobs_stale[0].job_id),
            )

        by_ext = {j.external_listing_id: j for j in (jobs_active + jobs_failing + jobs_stale)}

        # 1. Verified active listing preserves original publication timestamp
        res_active = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-active"].job_id, owner_id="local-default", check_url=True
        )
        assert res_active.latest_verification.status == "verified"
        assert res_active.latest_verification.original_published_at == "2026-11-15T10:00:00Z"
        assert any(
            r.relationship_type == "reposted_new_identifier"
            for r in res_active.duplicate_relations
        )

        # 2. HTTP 200 page saying "position has been filled" -> EXPIRED
        res_closed_200 = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-repost"].job_id, owner_id="local-default", check_url=True
        )
        assert res_closed_200.latest_verification.status == "expired"

        # 3. Unrelated application domain -> CONFLICTING_INFORMATION
        res_conflict = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-distinct"].job_id, owner_id="local-default", check_url=False
        )
        assert res_conflict.latest_verification.status == "conflicting_information"

        # 4. SSRF redirect to link-local IP -> blocked safely
        res_ssrf = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-ssrf"].job_id, owner_id="local-default", check_url=True
        )
        assert res_ssrf.latest_verification.application_url_valid is False

        # 5. Temporary 503 source failure -> NOT marked expired!
        res_temp = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-temp-down"].job_id, owner_id="local-default", check_url=True
        )
        assert res_temp.latest_verification.status != "expired"
        assert res_temp.latest_verification.status == "unverified"

        # 6. Stale timestamp -> STALE
        res_stale = await emp_svc.verify_job_vacancy(
            job_id=by_ext["j-stale"].job_id, owner_id="local-default", check_url=False
        )
        assert res_stale.latest_verification.status == "stale"
    finally:
        storage.close()


def test_http_api_employer_and_credibility_flow(tmp_path: Path) -> None:
    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 321,
                        "title": "Python Security Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/secureco/jobs/321",
                        "content": "<p>Build encrypted apps.</p>",
                        "updated_at": "2026-11-28T00:00:00Z",
                    }
                ]
            },
        )

    storage = SQLiteStorageBoundary(
        str(tmp_path / "emp_api.db"), key_provider=InMemoryTestKeyProvider(env="test")
    )
    disc_repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=_pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_svc = DiscoveryService(
        repository=disc_repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client), "lever": LeverAdapter(http_client), "ashby": AshbyAdapter(http_client)},
        dns_resolver=_pub_dns,
    )
    app = create_app(
        settings=Settings(_env_file=None, env="test"),
        database=storage,
        ai_provider=_BlockedGeminiProvider(),  # type: ignore[arg-type]
        discovery_service=disc_svc,
    )

    with TestClient(
        app,
        headers={
            "Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"
        },
    ) as client:
        src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "SecureCo",
                "board_identifier": "secureco",
            },
        ).json()
        client.post(f"/api/v1/discovery/sources/{src['source_id']}/crawl")
        job_id = client.get("/api/v1/discovery/jobs").json()["jobs"][0]["job_id"]

        res_resolve = client.post("/api/v1/employers/resolve")
        assert res_resolve.status_code == 200
        assert res_resolve.json()["employer_count"] == 1
        emp_id = res_resolve.json()["employers"][0]["employer_id"]

        res_emp_detail = client.get(f"/api/v1/employers/{emp_id}")
        assert res_emp_detail.status_code == 200
        assert res_emp_detail.json()["employer"]["canonical_name"] == "SecureCo"

        res_cred = client.get(f"/api/v1/jobs/{job_id}/credibility")
        assert res_cred.status_code == 200
        body = res_cred.json()
        assert body["employer"]["canonical_name"] == "SecureCo"
        assert body["latest_verification"]["status"] == "verified"
        assert len(body["verification_history"]) == 1
