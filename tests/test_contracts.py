"""Verify FastAPI HTTP responses match shared JSON Schema contracts."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import fitz
import jsonschema
from docx import Document
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
API_SRC = REPO_ROOT / "apps" / "api" / "src"
SCHEMAS_DIR = REPO_ROOT / "packages" / "contracts" / "schemas"

if str(API_SRC) not in sys.path:
    sys.path.insert(0, str(API_SRC))

from pursue_api.core.config import Settings  # noqa: E402
from pursue_api.main import create_app  # noqa: E402


def _load_schema(filename: str) -> dict:
    return json.loads((SCHEMAS_DIR / filename).read_text(encoding="utf-8"))


def test_health_response_matches_contract(tmp_path: Path) -> None:
    schema = _load_schema("health-response.schema.json")
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "contract_test.db"),
    )
    app = create_app(settings=settings)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.get("/health")

    assert response.status_code == 200
    jsonschema.validate(instance=response.json(), schema=schema)


def test_error_response_matches_contract(tmp_path: Path) -> None:
    schema = _load_schema("error-response.schema.json")
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "contract_test.db"),
    )
    app = create_app(settings=settings)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        response = client.get("/nonexistent-endpoint")

    assert response.status_code == 404
    jsonschema.validate(instance=response.json(), schema=schema)


def test_resume_extract_pdf_and_ocr_responses_match_contract(tmp_path: Path) -> None:
    schema = _load_schema("resume-extract-response.schema.json")
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "contract_test.db"),
    )

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Synthetic Contract Resume")
    pdf_bytes = doc.tobytes()

    ocr_doc = fitz.open()
    ocr_doc.new_page()
    ocr_pdf_bytes = ocr_doc.tobytes()

    docx_doc = Document()
    docx_doc.add_paragraph("Synthetic Contract DOCX")
    docx_buf = io.BytesIO()
    docx_doc.save(docx_buf)

    app = create_app(settings=settings)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        pdf_res = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("synthetic.pdf", pdf_bytes, "application/pdf")},
        )
        ocr_res = client.post(
            "/api/v1/resumes/extract",
            files={"file": ("scanned.pdf", ocr_pdf_bytes, "application/pdf")},
        )
        docx_res = client.post(
            "/api/v1/resumes/extract",
            files={
                "file": (
                    "synthetic.docx",
                    docx_buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )

    assert pdf_res.status_code == 200
    assert ocr_res.status_code == 200
    assert docx_res.status_code == 200

    jsonschema.validate(instance=pdf_res.json(), schema=schema)
    jsonschema.validate(instance=ocr_res.json(), schema=schema)
    jsonschema.validate(instance=docx_res.json(), schema=schema)


def test_candidate_profile_evidence_and_version_responses_match_contracts(
    tmp_path: Path,
) -> None:
    profile_schema = _load_schema("candidate-profile-response.schema.json")
    profile_list_schema = _load_schema("candidate-profile-list-response.schema.json")
    evidence_schema = _load_schema("evidence-list-response.schema.json")
    versions_schema = _load_schema("profile-version-history-response.schema.json")

    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "profile_contract_test.db"),
    )
    app = create_app(settings=settings)
    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        created = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "identity": {"headline": "Contract Verification Engineer"}
                },
                "evidence": [
                    {
                        "attribute_path": "identity.headline",
                        "claim": "Verified headline",
                        "value": "Contract Verification Engineer",
                        "source_type": "user_provided",
                    }
                ],
            },
        )
        assert created.status_code == 201
        profile_id = created.json()["profile_id"]

        listed_res = client.get("/api/v1/profiles")
        evidence_res = client.get(f"/api/v1/profiles/{profile_id}/evidence")
        versions_res = client.get(f"/api/v1/profiles/{profile_id}/versions")

    assert listed_res.status_code == 200
    assert evidence_res.status_code == 200
    assert versions_res.status_code == 200

    jsonschema.validate(instance=created.json(), schema=profile_schema)
    jsonschema.validate(instance=listed_res.json(), schema=profile_list_schema)
    jsonschema.validate(instance=evidence_res.json(), schema=evidence_schema)
    jsonschema.validate(instance=versions_res.json(), schema=versions_schema)


def test_gemini_status_preview_and_extract_responses_match_contracts(
    tmp_path: Path,
) -> None:
    from pydantic import SecretStr
    from pursue_api.integrations.ai.credentials import InMemoryTestAICredentialStore
    from pursue_api.integrations.ai.gemini import GeminiProviderAdapter

    status_schema = _load_schema("gemini-status-response.schema.json")
    preview_schema = _load_schema("suggestion-preview-response.schema.json")
    extract_schema = _load_schema("suggestion-extract-response.schema.json")

    stub_response = json.dumps(
        {
            "suggestions": [
                {
                    "section": "skills",
                    "attribute_path": "skills",
                    "claim": "Python skill",
                    "proposed_value_json": json.dumps(
                        {"name": "Python", "proficiency": "advanced"}
                    ),
                    "claim_kind": "explicit_statement",
                    "supporting_excerpt": "Built services in Python.",
                    "confidence": 0.9,
                }
            ]
        }
    )

    class _ContractModels:
        def generate_content(self, **kwargs):
            return type("Resp", (), {"text": stub_response})()

    cred_store = InMemoryTestAICredentialStore(
        env="test", initial_key=SecretStr("fake-contract-key")
    )
    adapter = GeminiProviderAdapter(
        credential_store=cred_store,
        client_factory=lambda key, timeout: type("C", (), {"models": _ContractModels()})(),
    )
    settings = Settings(
        _env_file=None,
        env="test",
        db_path=str(tmp_path / "ai_contract_test.db"),
    )
    app = create_app(
        settings=settings,
        ai_provider=adapter,
        ai_credential_store=cred_store,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        status_res = client.get("/api/v1/ai/gemini/status")
        preview_res = client.post(
            "/api/v1/ai/resumes/suggestions/preview",
            json={"source_text": "Built services in Python."},
        )
        assert preview_res.status_code == 200
        preview = preview_res.json()
        extract_res = client.post(
            "/api/v1/ai/resumes/suggestions/extract",
            json={
                "consent_granted": True,
                "consent_token": preview["consent_token"],
                "outbound_text": preview["outbound_text"],
                "included_context": preview["included_context"],
            },
        )

    assert status_res.status_code == 200
    assert extract_res.status_code == 200
    jsonschema.validate(instance=status_res.json(), schema=status_schema)
    jsonschema.validate(instance=preview, schema=preview_schema)
    jsonschema.validate(instance=extract_res.json(), schema=extract_schema)


def test_discovery_source_crawl_and_job_responses_match_contracts(
    tmp_path: Path,
) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    source_schema = _load_schema("discovery-source-response.schema.json")
    run_schema = _load_schema("crawl-run-response.schema.json")
    jobs_schema = _load_schema("discovered-job-list-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 77,
                        "title": "Contract Test Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/77",
                        "content": "<p>Synthetic job</p>",
                        "updated_at": "2026-11-20T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "disc_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        src_res = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        assert src_res.status_code == 201
        source_id = src_res.json()["source_id"]

        run_res = client.post(f"/api/v1/discovery/sources/{source_id}/crawl")
        jobs_res = client.get("/api/v1/discovery/jobs")

    assert run_res.status_code == 200
    assert jobs_res.status_code == 200
    jsonschema.validate(instance=src_res.json(), schema=source_schema)
    jsonschema.validate(instance=run_res.json(), schema=run_schema)
    jsonschema.validate(instance=jobs_res.json(), schema=jobs_schema)


def test_relevance_responses_match_contract(tmp_path: Path) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    strategy_schema = _load_schema("opportunity-strategy-response.schema.json")
    opp_list_schema = _load_schema("opportunity-list-response.schema.json")
    opp_detail_schema = _load_schema("opportunity-detail-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 99,
                        "title": "Python Backend Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/99",
                        "content": "<p>Build Python FastAPI APIs</p>",
                        "updated_at": "2026-11-25T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "rel_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        prof_res = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "years_used": 3.0}],
                    "target_roles": [{"title": "Backend Engineer", "priority": "primary"}],
                }
            },
        )
        assert prof_res.status_code == 201
        profile_id = prof_res.json()["profile_id"]

        src_res = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        source_id = src_res.json()["source_id"]
        client.post(f"/api/v1/discovery/sources/{source_id}/crawl")

        strat_res = client.get(f"/api/v1/profiles/{profile_id}/strategy")
        assert strat_res.status_code == 200
        jsonschema.validate(instance=strat_res.json(), schema=strategy_schema)

        eval_res = client.post(f"/api/v1/profiles/{profile_id}/opportunities/evaluate", json={})
        assert eval_res.status_code == 200
        job_id = eval_res.json()["opportunities"][0]["job_id"]

        list_res = client.get(f"/api/v1/profiles/{profile_id}/opportunities")
        detail_res = client.get(f"/api/v1/profiles/{profile_id}/opportunities/{job_id}")
        assert list_res.status_code == 200
        assert detail_res.status_code == 200
        jsonschema.validate(instance=list_res.json(), schema=opp_list_schema)
        jsonschema.validate(instance=detail_res.json(), schema=opp_detail_schema)


def test_employer_and_credibility_responses_match_contract(tmp_path: Path) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    emp_list_schema = _load_schema("employer-list-response.schema.json")
    emp_detail_schema = _load_schema("employer-detail-response.schema.json")
    cred_schema = _load_schema("job-credibility-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 505,
                        "title": "Platform Systems Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/505",
                        "content": "<p>Build encrypted local-first architecture</p>",
                        "updated_at": "2026-11-29T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "emp_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        src_res = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        source_id = src_res.json()["source_id"]
        client.post(f"/api/v1/discovery/sources/{source_id}/crawl")
        job_id = client.get("/api/v1/discovery/jobs").json()["jobs"][0]["job_id"]

        client.post("/api/v1/employers/resolve")
        emp_list = client.get("/api/v1/employers")
        assert emp_list.status_code == 200
        jsonschema.validate(instance=emp_list.json(), schema=emp_list_schema)

        employer_id = emp_list.json()["employers"][0]["employer_id"]
        emp_detail = client.get(f"/api/v1/employers/{employer_id}")
        cred_res = client.get(f"/api/v1/jobs/{job_id}/credibility")
        assert emp_detail.status_code == 200
        assert cred_res.status_code == 200
        jsonschema.validate(instance=emp_detail.json(), schema=emp_detail_schema)
        jsonschema.validate(instance=cred_res.json(), schema=cred_schema)


def test_decision_responses_match_contract(tmp_path: Path) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    dec_list_schema = _load_schema("decision-list-response.schema.json")
    dec_detail_schema = _load_schema("decision-detail-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 707,
                        "title": "Backend Systems Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/707",
                        "content": "<p>Build Python systems</p>",
                        "updated_at": "2026-12-01T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "dec_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        prof = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "years_used": 4.0}],
                    "target_roles": [{"title": "Backend Systems Engineer", "priority": "primary"}],
                }
            },
        ).json()
        pid = prof["profile_id"]
        src_res = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        client.post(f"/api/v1/discovery/sources/{src_res.json()['source_id']}/crawl")
        eval_res = client.post(f"/api/v1/profiles/{pid}/decisions/evaluate", json={})
        assert eval_res.status_code == 200
        job_id = eval_res.json()["decisions"][0]["job_id"]

        list_res = client.get(f"/api/v1/profiles/{pid}/decisions")
        detail_res = client.get(f"/api/v1/profiles/{pid}/decisions/{job_id}")
        assert list_res.status_code == 200
        assert detail_res.status_code == 200
        jsonschema.validate(instance=list_res.json(), schema=dec_list_schema)
        jsonschema.validate(instance=detail_res.json(), schema=dec_detail_schema)


def test_application_prep_responses_match_contract(tmp_path: Path) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    prep_schema = _load_schema("application-prep-response.schema.json")
    prep_list_schema = _load_schema("application-list-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 808,
                        "title": "Systems Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/808",
                        "content": "<p>Build Python services</p>",
                        "updated_at": "2026-12-01T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "app_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        prof = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "years_used": 4.0}],
                    "target_roles": [{"title": "Systems Engineer", "priority": "primary"}],
                }
            },
        ).json()
        pid = prof["profile_id"]
        src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        client.post(f"/api/v1/discovery/sources/{src.json()['source_id']}/crawl")
        job_id = client.get("/api/v1/discovery/jobs").json()["jobs"][0]["job_id"]

        ws = client.post(f"/api/v1/profiles/{pid}/applications", json={"job_id": job_id})
        assert ws.status_code == 201
        jsonschema.validate(instance=ws.json(), schema=prep_schema)

        ws_list = client.get(f"/api/v1/profiles/{pid}/applications")
        assert ws_list.status_code == 200
        jsonschema.validate(instance=ws_list.json(), schema=prep_list_schema)


def test_interview_prep_responses_match_contract(tmp_path: Path) -> None:
    import ipaddress
    import httpx
    from pursue_api.domain.discovery_service import DiscoveryService
    from pursue_api.integrations.discovery.adapters.ats import GreenhouseAdapter
    from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
    from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
    from pursue_api.persistence.keys import InMemoryTestKeyProvider
    from pursue_api.persistence.sqlite import SQLiteStorageBoundary

    int_schema = _load_schema("interview-prep-response.schema.json")
    int_list_schema = _load_schema("interview-list-response.schema.json")

    def gh_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jobs": [
                    {
                        "id": 909,
                        "title": "Platform Systems Engineer",
                        "location": {"name": "Remote"},
                        "absolute_url": "https://boards.greenhouse.io/contract-co/jobs/909",
                        "content": "<p>Build resilient Python services</p>",
                        "updated_at": "2026-12-01T00:00:00Z",
                    }
                ]
            },
        )

    def pub_dns(host: str, port: int):
        return [ipaddress.ip_address("93.184.216.34")]

    storage = SQLiteStorageBoundary(
        str(tmp_path / "interview_contract.db"),
        key_provider=InMemoryTestKeyProvider(env="test"),
    )
    repo = SQLCipherDiscoveryRepository(storage)
    http_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(gh_handler),
        dns_resolver=pub_dns,
        min_request_interval_seconds=0.0,
    )
    disc_service = DiscoveryService(
        repository=repo,
        adapters={"greenhouse": GreenhouseAdapter(http_client)},
        dns_resolver=pub_dns,
    )
    settings = Settings(_env_file=None, env="test")
    app = create_app(
        settings=settings,
        database=storage,
        discovery_service=disc_service,
    )

    with TestClient(app, headers={"Authorization": f"Bearer {app.state.api_token_store.get_token().get_secret_value()}"}) as client:
        prof = client.post(
            "/api/v1/profiles",
            json={
                "profile": {
                    "has_resume": False,
                    "skills": [{"name": "Python", "years_used": 4.0}],
                    "target_roles": [{"title": "Platform Systems Engineer", "priority": "primary"}],
                }
            },
        ).json()
        pid = prof["profile_id"]
        src = client.post(
            "/api/v1/discovery/sources",
            json={
                "adapter_type": "greenhouse",
                "employer_name": "Contract Co",
                "board_identifier": "contract-co",
            },
        )
        client.post(f"/api/v1/discovery/sources/{src.json()['source_id']}/crawl")
        job_id = client.get("/api/v1/discovery/jobs").json()["jobs"][0]["job_id"]

        ws = client.post(f"/api/v1/profiles/{pid}/interviews", json={"job_id": job_id})
        assert ws.status_code == 201
        jsonschema.validate(instance=ws.json(), schema=int_schema)

        ws_list = client.get(f"/api/v1/profiles/{pid}/interviews")
        assert ws_list.status_code == 200
        jsonschema.validate(instance=ws_list.json(), schema=int_list_schema)
