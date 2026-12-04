"""Self-contained local FastAPI test server harness for headless Chromium E2E testing."""

from __future__ import annotations

import ipaddress
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from pursue_api.core.config import Settings
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.integrations.discovery.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
)
from pursue_api.integrations.discovery.adapters.career_page import CareerPageAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.integrations.employer_research.official_website import (
    OfficialWebsiteResearchProvider,
)
from pursue_api.main import create_app
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.keys import InMemoryTestKeyProvider
from pursue_api.persistence.sqlite import SQLiteStorageBoundary


def _pub_dns(host: str, port: int):
    return [ipaddress.ip_address("93.184.216.34")]


def _mock_external_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    host = (request.url.host or "").lower()
    path = request.url.path

    if path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nAllow: /\n")

    if host == "citadellocal.example":
        if path in {"/", ""}:
            return httpx.Response(
                200,
                text=(
                    "<html><head><title>CitadelLocal Engineering</title>"
                    "<meta name='description' content='Privacy-preserving desktop systems.'/>"
                    "</head><body><p>Python, FastAPI, SQLCipher</p></body></html>"
                ),
                headers={"Content-Type": "text/html"},
            )
        if path == "/careers":
            ld = {
                "@context": "https://schema.org/",
                "@type": "JobPosting",
                "identifier": {"value": "browser-e2e-1"},
                "title": "Staff Python Security Engineer",
                "description": (
                    "Build local encrypted Python FastAPI services and SQLCipher security layers."
                ),
                "hiringOrganization": {"name": "CitadelLocal"},
                "jobLocationType": "TELECOMMUTE",
                "url": "https://citadellocal.example/jobs/browser-e2e-1",
            }
            return httpx.Response(
                200,
                text=f'<html><body><script type="application/ld+json">{json.dumps(ld)}</script></body></html>',
                headers={"Content-Type": "text/html"},
            )
        if path.startswith("/jobs/"):
            return httpx.Response(200, text="<html><body>Apply Here</body></html>")

    if host == "boards-api.greenhouse.io" and "/citadel/" in url:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 777,
                        "title": "Staff Python Security Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/citadel/jobs/777",
                        "content": "<p>Python FastAPI SQLCipher security engineering.</p>",
                        "updated_at": "2026-12-04T00:00:00Z",
                    }
                ]
            },
        )
    return httpx.Response(404, text="Not found")


def main() -> None:
    api_port = int(sys.argv[1])
    web_port = int(sys.argv[2])
    tmp_dir = tempfile.mkdtemp(prefix="pursue_browser_e2e_")
    db_path = Path(tmp_dir) / "browser_e2e.db"

    storage = SQLiteStorageBoundary(
        str(db_path), key_provider=InMemoryTestKeyProvider(env="test")
    )
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(_mock_external_handler),
        dns_resolver=_pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_repo = SQLCipherDiscoveryRepository(storage)
    disc_svc = DiscoveryService(
        repository=disc_repo,
        adapters={
            "greenhouse": GreenhouseAdapter(http_client),
            "lever": LeverAdapter(http_client),
            "ashby": AshbyAdapter(http_client),
            "career_page": CareerPageAdapter(http_client),
        },
        dns_resolver=_pub_dns,
    )
    emp_repo = SQLCipherEmployerRepository(storage)
    emp_svc = EmployerIntelligenceService(
        repository=emp_repo,
        discovery_service=disc_svc,
        providers=[OfficialWebsiteResearchProvider(http_client)],
        http_client=http_client,
    )
    app = create_app(
        settings=Settings(
            _env_file=None,
            env="test",
            host="127.0.0.1",
            port=api_port,
            db_path=str(db_path),
            cors_origins=[f"http://127.0.0.1:{web_port}"],
        ),
        database=storage,
        discovery_service=disc_svc,
        employer_service=emp_svc,
    )
    @app.post("/__harness_rotate")
    def _harness_rotate() -> dict[str, str]:
        app.state.session_token_manager.rotate()
        rotated = app.state.api_token_store.get_token()
        assert rotated is not None
        return {"token": rotated.get_secret_value()}

    token = app.state.api_token_store.get_token().get_secret_value()
    print(json.dumps({"ready": True, "api_port": api_port, "token": token}), flush=True)
    uvicorn.run(app, host="127.0.0.1", port=api_port, log_level="warning")


if __name__ == "__main__":
    main()
