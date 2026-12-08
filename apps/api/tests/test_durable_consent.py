"""P2-06 Durable External AI Consent Tests (Unit, SQLCipher, and Docker PostgreSQL 16).

Note on external AI calls: Gemini network transport is exercised using an explicit
in-memory `_StubGenAIModels` fake attached to `GeminiProviderAdapter`; no live calls
to `generativelanguage.googleapis.com` are performed in automated tests.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConsentRequiredError
from pursue_api.domain.consent import AIConsentService
from pursue_api.integrations.ai.credentials import InMemoryTestAICredentialStore
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
from pursue_api.main import create_app

from tests.test_object_storage import _auth_headers, _seed_job_and_evaluate, _seed_tenant
from tests.test_postgres_foundation import postgres_cluster  # noqa: F401


class _StubGenAIModels:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._responses = list(responses or [])

    def get(self, *, model: str) -> dict[str, str]:
        return {"name": model}

    def generate_content(self, *, model: str, contents: str, config: Any) -> Any:
        self.calls.append({"model": model, "contents": contents, "config": config})
        raw = self._responses.pop(0) if self._responses else '{"suggestions": []}'
        return type("Resp", (), {"text": raw})()


def _make_stub_gemini(responses: list[str] | None = None):
    stub = _StubGenAIModels(responses)
    store = InMemoryTestAICredentialStore(
        env="test",
        initial_key=SecretStr("AIzaP206UnitTestSyntheticKey"),
    )
    adapter = GeminiProviderAdapter(
        credential_store=store,
        default_enabled=True,
        client_factory=lambda key, timeout: type("Client", (), {"models": stub})(),
        sleep_fn=lambda _: None,
    )
    return adapter, stub, store


def _hosted_p206_settings(app_dsn: str) -> Settings:
    return Settings(
        _env_file=None,
        env="test",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        ai_provider="gemini",
        ai_credential_store="in_memory_test",
        gemini_api_key=SecretStr("AIzaHostedSyntheticKeyP206"),
        kms_provider="local_emulator",
        kms_key_id="local-kms-p206-kek",
        kms_emulator_master_secret=SecretStr(
            "p206-test-kms-emulator-master-secret-key-0123456789"
        ),
        session_cookie_secret=SecretStr(
            "p206-hosted-session-cookie-secret-key-0123456789abcd"
        ),
        session_cookie_secure=False,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-p206-client",
        oidc_client_secret=SecretStr("pursue-p206-oidc-secret"),
        oidc_authorization_endpoint="https://idp.example.test/authorize",
        oidc_token_endpoint="https://idp.example.test/oauth/token",
        oidc_jwks_uri="https://idp.example.test/.well-known/jwks.json",
        oidc_redirect_uri="http://127.0.0.1:8000/api/v1/auth/callback",
    )


def _sample_suggestions_json() -> str:
    return json.dumps(
        {
            "suggestions": [
                {
                    "section": "skills",
                    "attribute_path": "skills",
                    "claim": "Experienced with Python backend services",
                    "proposed_value_json": json.dumps(
                        {
                            "name": "Python",
                            "category": "language",
                            "proficiency": "expert",
                            "years_used": 6,
                        }
                    ),
                    "claim_kind": "explicit_statement",
                    "supporting_excerpt": "6 years building Python services.",
                    "confidence": 0.94,
                    "ambiguity_or_missing_info": None,
                }
            ]
        }
    )


def _sample_app_draft_json() -> str:
    return json.dumps(
        {
            "tailored_summary": "Principal Python engineer experienced with FastAPI.",
            "tailored_resume_markdown": "## Summary\nPrincipal Python engineer.",
            "cover_letter_text": "Dear Hiring Team, I build Python systems.",
            "material_claims": ["Python systems"],
        }
    )


def _sample_interview_json() -> str:
    return json.dumps(
        {
            "practice_questions": [
                {
                    "category": "technical",
                    "question_text": "How do you isolate PostgreSQL tenants safely?",
                    "rationale": "Tests multi-tenant architecture depth.",
                    "follow_up_angles": ["RLS verification"],
                }
            ]
        }
    )


# ---------------------------------------------------------------------------
# Unit & SQLCipher Local Lifecycle Tests
# ---------------------------------------------------------------------------


def test_local_sqlcipher_consent_grant_supersession_revoke_expiry_and_enforcement(
    tmp_path: Path,
) -> None:
    adapter, stub, cred_store = _make_stub_gemini(
        [_sample_suggestions_json(), _sample_suggestions_json()]
    )
    settings = Settings(
        _env_file=None,
        env="test",
        runtime_mode="local",
        db_path=str(tmp_path / "consent_local.db"),
        db_key_provider="in_memory_test",
        api_token_store="in_memory",
        ai_credential_store="in_memory_test",
    )
    app = create_app(
        settings=settings,
        ai_provider=adapter,
        ai_credential_store=cred_store,
    )
    with TestClient(app) as client:
        token = app.state.api_token_store.get_token().get_secret_value()
        headers = {"Authorization": f"Bearer {token}"}

        policy = client.get("/api/v1/consent/policy", headers=headers)
        assert policy.status_code == 200
        assert len(policy.json()["purposes"]) == 3
        assert policy.json()["durable_enforcement_enabled"] is False

        # Missing disclosure acknowledgement or invalid data category is rejected (422)
        bad_ack = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "acknowledge_disclosure": False,
                "include_document_content": True,
            },
        )
        assert bad_ack.status_code == 422

        bad_cat = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "data_categories": ["verified_profile_highlights"],
                "include_document_content": True,
                "acknowledge_disclosure": True,
            },
        )
        assert bad_cat.status_code == 422

        # Grant initial consent for resume extraction
        g1 = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "provider": "gemini",
                "model_tiers": ["primary"],
                "data_categories": ["sanitized_resume_text"],
                "include_document_content": True,
                "expires_in_days": 30,
                "acknowledge_disclosure": True,
                "grant_note": "Initial test grant",
            },
        )
        assert g1.status_code == 201
        grant_1_id = g1.json()["grant"]["grant_id"]
        assert g1.json()["grant"]["status"] == "active"

        # Supersede with updated grant including target_role_titles
        g2 = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "provider": "gemini",
                "model_tiers": ["lightweight", "primary"],
                "data_categories": ["sanitized_resume_text", "target_role_titles"],
                "include_document_content": True,
                "expires_in_days": 14,
                "acknowledge_disclosure": True,
            },
        )
        assert g2.status_code == 201
        grant_2_id = g2.json()["grant"]["grant_id"]
        assert g2.json()["superseded_grant"]["grant_id"] == grant_1_id
        assert g2.json()["superseded_grant"]["status"] == "superseded"

        # Preview & extract succeed with valid single-use preview token
        prev = client.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers,
            json={"source_text": "6 years building Python services.", "model_tier": "primary"},
        ).json()
        ext_ok = client.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers,
            json={
                "consent_granted": True,
                "consent_token": prev["consent_token"],
                "outbound_text": prev["outbound_text"],
                "included_context": prev["included_context"],
                "model_tier": "primary",
            },
        )
        assert ext_ok.status_code == 200
        assert len(stub.calls) == 1

        # Revoke grant -> immediately blocks subsequent extraction even with fresh preview token!
        rev = client.post(
            f"/api/v1/consent/grants/{grant_2_id}/revoke",
            headers=headers,
            json={"reason": "No longer needed"},
        )
        assert rev.status_code == 200
        assert rev.json()["status"] == "revoked"

        prev_2 = client.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers,
            json={"source_text": "6 years building Python services.", "model_tier": "primary"},
        ).json()
        ext_blocked = client.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers,
            json={
                "consent_granted": True,
                "consent_token": prev_2["consent_token"],
                "outbound_text": prev_2["outbound_text"],
                "included_context": prev_2["included_context"],
                "model_tier": "primary",
            },
        )
        assert ext_blocked.status_code == 403
        assert ext_blocked.json()["error"]["code"] == "consent_required"
        assert len(stub.calls) == 1

        # Grant short-lived consent then expire it in SQLite -> sweeps to expired and blocks
        g3 = client.post(
            "/api/v1/consent/grants",
            headers=headers,
            json={
                "consent_purpose": "resume_profile_extraction",
                "model_tiers": ["primary"],
                "data_categories": ["sanitized_resume_text"],
                "include_document_content": True,
                "expires_in_days": 1,
                "acknowledge_disclosure": True,
            },
        ).json()
        g3_id = g3["grant"]["grant_id"]
        past = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        with app.state.database.transaction() as conn:
            conn.execute(
                "UPDATE ai_consent_grants SET expires_at = ? WHERE id = ?;",
                (past, g3_id),
            )

        listed = client.get("/api/v1/consent/grants", headers=headers).json()["grants"]
        g3_refreshed = next(item for item in listed if item["grant_id"] == g3_id)
        assert g3_refreshed["status"] == "expired"

        prev_3 = client.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers,
            json={"source_text": "6 years building Python services.", "model_tier": "primary"},
        ).json()
        ext_exp = client.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers,
            json={
                "consent_granted": True,
                "consent_token": prev_3["consent_token"],
                "outbound_text": prev_3["outbound_text"],
                "included_context": prev_3["included_context"],
                "model_tier": "primary",
            },
        )
        assert ext_exp.status_code == 403
        assert len(stub.calls) == 1

        events = client.get("/api/v1/consent/events", headers=headers).json()["events"]
        event_types = {ev["event_type"] for ev in events}
        assert {"granted", "superseded", "revoked", "expired", "transmission_authorized", "transmission_blocked"} <= event_types


def test_unavailable_consent_storage_fails_closed() -> None:
    svc = AIConsentService(repository=None, enforce_durable_grant=True)
    with pytest.raises(ConsentRequiredError):
        svc.list_grants(owner_id=str(uuid.uuid4()))


# ---------------------------------------------------------------------------
# Live Docker PostgreSQL 16 Hosted Multi-Tenant & Persistence Tests
# ---------------------------------------------------------------------------


@pytest.mark.postgres_integration
def test_hosted_postgres_durable_consent_enforcement_isolation_and_restart(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_p206_settings(app_dsn)
    adapter_1, stub_1, cred_store_1 = _make_stub_gemini(
        [_sample_suggestions_json(), _sample_app_draft_json(), _sample_interview_json()]
    )
    app_1 = create_app(
        settings=settings,
        ai_provider=adapter_1,
        ai_credential_store=cred_store_1,
    )

    with TestClient(app_1) as client_1:
        sess_a = _seed_tenant(
            app_1,
            subject="p206-tenant-a",
            email="alpha@example.test",
            name="Tenant Alpha",
        )
        sess_b = _seed_tenant(
            app_1,
            subject="p206-tenant-b",
            email="beta@example.test",
            name="Tenant Beta",
        )
        cookie_name = settings.effective_session_cookie_name()
        headers_a = _auth_headers(client_1, cookie_name, sess_a.raw_session_token)

        # Seed profile, job, application prep, and interview prep for Tenant A
        prof_a = client_1.post(
            "/api/v1/profiles",
            headers=headers_a,
            json={
                "profile": {
                    "identity": {"headline": "Python Engineer", "summary": "Python systems"},
                    "skills": [{"name": "Python", "years_used": 6}],
                    "target_roles": [{"title": "Staff Python Engineer", "priority": "primary"}],
                }
            },
        )
        assert prof_a.status_code == 201
        profile_a_id = prof_a.json()["profile_id"]

        job_id = _seed_job_and_evaluate(
            client_1,
            app_1,
            headers=headers_a,
            owner_id=str(sess_a.context.tenant_id),
            profile_id=profile_a_id,
            board_id="nimbus-p206",
            employer_name="Nimbus AI",
            title="Staff Python Engineer",
            description="Build Python & PostgreSQL systems.",
            principal=sess_a.context.principal,
        )
        app_prep = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications",
            headers=headers_a,
            json={"job_id": job_id, "original_resume_text": "Private Resume Body Text"},
        )
        assert app_prep.status_code == 201
        app_prep_id = app_prep.json()["prep_id"]

        int_prep = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/interviews",
            headers=headers_a,
            json={"job_id": job_id},
        )
        assert int_prep.status_code == 201
        int_prep_id = int_prep.json()["prep_id"]

        # 1. ALL THREE AI paths BLOCKED when NO durable grant exists (even with env ai_provider='gemini' and valid preview token!)
        prev_res = client_1.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers_a,
            json={"source_text": "6 years building Python services."},
        ).json()
        blocked_res = client_1.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_res["consent_token"],
                "outbound_text": prev_res["outbound_text"],
                "included_context": prev_res["included_context"],
            },
        )
        assert blocked_res.status_code == 403
        assert blocked_res.json()["error"]["code"] == "consent_required"

        prev_app = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_original_resume": False},
        ).json()
        blocked_app = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/generate",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_app["consent_token"],
                "outbound_text": prev_app["outbound_text"],
                "included_context": prev_app["included_context"],
            },
        )
        assert blocked_app.status_code == 403

        prev_int = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/interviews/{int_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_verified_highlights": False},
        ).json()
        blocked_int = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/interviews/{int_prep_id}/ai/generate",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_int["consent_token"],
                "outbound_text": prev_int["outbound_text"],
                "included_context": prev_int["included_context"],
            },
        )
        assert blocked_int.status_code == 403
        assert len(stub_1.calls) == 0

        # 2. Narrow grant for resume_profile_extraction authorizes resume extraction ONLY (primary tier), NOT app/interview or stronger tier
        g_res = client_1.post(
            "/api/v1/consent/grants",
            headers=headers_a,
            json={
                "consent_purpose": "resume_profile_extraction",
                "model_tiers": ["primary"],
                "data_categories": ["sanitized_resume_text"],
                "include_document_content": True,
                "expires_in_days": 30,
                "acknowledge_disclosure": True,
            },
        )
        assert g_res.status_code == 201
        grant_res_id = g_res.json()["grant"]["grant_id"]

        # Durable grant MUST NOT bypass single-use preview confirmation!
        no_tok = client_1.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": None,
                "outbound_text": "6 years building Python services.",
                "included_context": {},
            },
        )
        assert no_tok.status_code == 403
        assert len(stub_1.calls) == 0

        # Stronger tier fails model scope check
        prev_strong = client_1.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers_a,
            json={"source_text": "6 years building Python services.", "model_tier": "stronger"},
        ).json()
        bad_tier = client_1.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_strong["consent_token"],
                "outbound_text": prev_strong["outbound_text"],
                "included_context": prev_strong["included_context"],
                "model_tier": "stronger",
            },
        )
        assert bad_tier.status_code == 403
        assert len(stub_1.calls) == 0

        # Matching scope + single-use token succeeds
        prev_res_2 = client_1.post(
            "/api/v1/ai/resumes/suggestions/preview",
            headers=headers_a,
            json={"source_text": "6 years building Python services.", "model_tier": "primary"},
        ).json()
        ok_res = client_1.post(
            "/api/v1/ai/resumes/suggestions/extract",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_res_2["consent_token"],
                "outbound_text": prev_res_2["outbound_text"],
                "included_context": prev_res_2["included_context"],
                "model_tier": "primary",
            },
        )
        assert ok_res.status_code == 200
        assert len(stub_1.calls) == 1

        # Application tailoring still blocked because grant was strictly scoped to resume_profile_extraction!
        prev_app_still_blocked = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_original_resume": False},
        ).json()
        assert (
            client_1.post(
                f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/generate",
                headers=headers_a,
                json={
                    "consent_granted": True,
                    "consent_token": prev_app_still_blocked["consent_token"],
                    "outbound_text": prev_app_still_blocked["outbound_text"],
                    "included_context": prev_app_still_blocked["included_context"],
                },
            ).status_code
            == 403
        )
        assert len(stub_1.calls) == 1

        # 3. Grant application_tailoring WITHOUT document content -> allows summary draft, blocks original resume sharing!
        assert (
            client_1.post(
                "/api/v1/consent/grants",
                headers=headers_a,
                json={
                    "consent_purpose": "application_tailoring",
                    "model_tiers": ["primary"],
                    "data_categories": [
                        "experience_and_project_summaries",
                        "job_posting_context",
                        "employer_public_summary",
                    ],
                    "include_document_content": False,
                    "acknowledge_disclosure": True,
                },
            ).status_code
            == 201
        )
        prev_app_doc = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_original_resume": True},
        ).json()
        blocked_doc = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/generate",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_app_doc["consent_token"],
                "outbound_text": prev_app_doc["outbound_text"],
                "included_context": prev_app_doc["included_context"],
            },
        )
        assert blocked_doc.status_code == 403

        prev_app_min = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_original_resume": False},
        ).json()
        ok_app = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/applications/{app_prep_id}/ai/generate",
            headers=headers_a,
            json={
                "consent_granted": True,
                "consent_token": prev_app_min["consent_token"],
                "outbound_text": prev_app_min["outbound_text"],
                "included_context": prev_app_min["included_context"],
            },
        )
        assert ok_app.status_code == 200
        assert len(stub_1.calls) == 2

        # 4. Grant interview_preparation and prepare preview BEFORE simulated app restart!
        assert (
            client_1.post(
                "/api/v1/consent/grants",
                headers=headers_a,
                json={
                    "consent_purpose": "interview_preparation",
                    "model_tiers": ["primary"],
                    "data_categories": [
                        "job_posting_context",
                        "employer_public_summary",
                        "target_role_titles",
                    ],
                    "include_document_content": False,
                    "acknowledge_disclosure": True,
                },
            ).status_code
            == 201
        )
        pre_restart_int_preview = client_1.post(
            f"/api/v1/profiles/{profile_a_id}/interviews/{int_prep_id}/ai/preview",
            headers=headers_a,
            json={"include_verified_highlights": False},
        ).json()

        # 5. Cross-tenant isolation: Tenant B cannot see or revoke Tenant A's grants/events!
        headers_b = _auth_headers(client_1, cookie_name, sess_b.raw_session_token)
        assert client_1.get("/api/v1/consent/grants", headers=headers_b).json()["grants"] == []
        assert client_1.get("/api/v1/consent/events", headers=headers_b).json()["events"] == []
        assert (
            client_1.post(
                f"/api/v1/consent/grants/{grant_res_id}/revoke",
                headers=headers_b,
                json={},
            ).status_code
            == 404
        )

    # 6. Simulate fresh process restart + new OIDC login session for Tenant A
    adapter_2, stub_2, cred_store_2 = _make_stub_gemini([_sample_interview_json()])
    app_2 = create_app(
        settings=settings,
        ai_provider=adapter_2,
        ai_credential_store=cred_store_2,
    )
    with TestClient(app_2) as client_2:
        sess_a_2 = _seed_tenant(
            app_2,
            subject="p206-tenant-a",
            email="alpha@example.test",
            name="Tenant Alpha",
        )
        headers_a_2 = _auth_headers(client_2, cookie_name, sess_a_2.raw_session_token)

        grants_after_restart = client_2.get("/api/v1/consent/grants", headers=headers_a_2).json()["grants"]
        active_purposes = {g["consent_purpose"] for g in grants_after_restart if g["status"] == "active"}
        assert active_purposes == {
            "resume_profile_extraction",
            "application_tailoring",
            "interview_preparation",
        }

        # Pre-restart durable preview token succeeds seamlessly after restart in new session!
        ok_int_after_restart = client_2.post(
            f"/api/v1/profiles/{profile_a_id}/interviews/{int_prep_id}/ai/generate",
            headers=headers_a_2,
            json={
                "consent_granted": True,
                "consent_token": pre_restart_int_preview["consent_token"],
                "outbound_text": pre_restart_int_preview["outbound_text"],
                "included_context": pre_restart_int_preview["included_context"],
            },
        )
        assert ok_int_after_restart.status_code == 200
        assert len(stub_2.calls) == 1

        # Verify immutable audit log & zero payload/secret persistence at DB level
        with psycopg.connect(app_dsn) as app_conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app_conn.execute("DELETE FROM ai_consent_events;")
            app_conn.rollback()
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                app_conn.execute("UPDATE ai_consent_events SET decision = 'allowed';")
            app_conn.rollback()

        with psycopg.connect(admin_dsn) as admin_conn:
            ev_rows = admin_conn.execute(
                "SELECT event_type, reason_code FROM ai_consent_events WHERE tenant_id = %s;",
                (sess_a.context.tenant_id,),
            ).fetchall()
            assert any(r[0] == "transmission_authorized" for r in ev_rows)
            assert any(r[0] == "transmission_blocked" for r in ev_rows)

            raw_grant_dump = json.dumps(
                [
                    str(c)
                    for row in admin_conn.execute(
                        "SELECT disclosure_text, grant_note FROM ai_consent_grants;"
                    ).fetchall()
                    for c in row
                ]
            )
            assert "AIza" not in raw_grant_dump
            assert "Private Resume Body Text" not in raw_grant_dump
