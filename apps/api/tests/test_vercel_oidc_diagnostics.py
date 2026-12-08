"""Unit tests for P2-09B-02 Vercel OIDC JWKS verification and restricted diagnostic endpoint."""

from __future__ import annotations

import base64
import io
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.logging import JsonFormatter, SensitiveDataFilter
from pursue_api.integrations.vercel_oidc_verifier import VercelOIDCJWKSVerifier
from pursue_api.main import create_app


def _b64uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _generate_rsa_jwk_pair(kid: str = "vercel-test-kid-1") -> tuple[Any, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = private_key.public_key().public_numbers()
    jwk_dict = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": _b64uint(pub_nums.n),
        "e": _b64uint(pub_nums.e),
    }
    return private_key, jwk_dict


def _mock_vercel_jwks_transport(
    *,
    issuer: str,
    jwks_uri: str,
    jwk_dict: dict[str, Any],
    requested_urls: list[str],
) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        if url == f"{issuer}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "jwks_uri": jwks_uri,
                },
            )
        if url == jwks_uri:
            return httpx.Response(200, json={"keys": [jwk_dict]})
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(_handler)


def _signed_oidc_jwt(
    private_key: Any,
    *,
    kid: str = "vercel-test-kid-1",
    iss: str = "https://oidc.vercel.com/team-slug",
    aud: str = "https://vercel.com/team-slug",
    sub: str = "owner:team-slug:project:pursue-staging:environment:preview",
    exp_offset_seconds: int = 7200,
    iat_offset_seconds: int = 0,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": int((now + timedelta(seconds=iat_offset_seconds)).timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=exp_offset_seconds)).timestamp()),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})


def test_diagnostic_endpoint_disabled_by_default(tmp_path: Path) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="vercel_staging",
            api_session_token=SecretStr("staging-operator-token-0123456789abcdef"),
            admin_diagnostics_token=SecretStr("admin-diag-secret-0123456789abcdef"),
            db_path=str(tmp_path / "unused.db"),
        )
    )
    with TestClient(app) as client:
        res = client.get(
            "/api/v1/internal/diagnostics/vercel-oidc",
            headers={"Authorization": "Bearer admin-diag-secret-0123456789abcdef"},
        )
        assert res.status_code == 404


def test_diagnostic_endpoint_fails_closed_without_explicit_admin_secret() -> None:
    # Even with diagnostics enabled, random in-memory vercel_staging token must NOT grant access.
    app = create_app(
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="vercel_staging",
            enable_vercel_oidc_diagnostics=True,
        )
    )
    with TestClient(app) as client:
        minted = app.state.api_token_store.get_token()
        assert minted is not None
        res = client.get(
            "/api/v1/internal/diagnostics/vercel-oidc",
            headers={"Authorization": f"Bearer {minted.get_secret_value()}"},
        )
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "admin_access_not_configured"


def test_diagnostic_endpoint_verifies_jwks_signature_and_sanitizes_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    priv_key, jwk_dict = _generate_rsa_jwk_pair(kid="vercel-k1")
    issuer = "https://oidc.vercel.com/aadil-test-team"
    jwks_uri = f"{issuer}/.well-known/jwks"
    requested_urls: list[str] = []

    verifier = VercelOIDCJWKSVerifier(
        http_client=httpx.Client(
            transport=_mock_vercel_jwks_transport(
                issuer=issuer,
                jwks_uri=jwks_uri,
                jwk_dict=jwk_dict,
                requested_urls=requested_urls,
            )
        )
    )
    admin_secret = "admin-diag-secret-0123456789abcdef"
    app = create_app(
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="vercel_staging",
            enable_vercel_oidc_diagnostics=True,
            admin_diagnostics_token=SecretStr(admin_secret),
            aws_oidc_audience="https://vercel.com/aadil-test-team",
        )
    )
    app.state.vercel_oidc_jwks_verifier = verifier

    token = _signed_oidc_jwt(
        priv_key,
        kid="vercel-k1",
        iss=issuer,
        aud="https://vercel.com/aadil-test-team",
        sub="owner:aadil-test-team:project:pursue-staging:environment:preview",
        exp_offset_seconds=3600,
        extra_claims={
            "project_id": "prj_test123",
            "environment": "preview",
            "unexpected_secret_like": "should-not-leak",
        },
    )
    # Env var VERCEL_OIDC_TOKEN must NOT be used when header is absent.
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", token)

    log_buf = io.StringIO()
    log_handler = logging.StreamHandler(log_buf)
    log_handler.setFormatter(JsonFormatter())
    log_handler.addFilter(SensitiveDataFilter())
    diag_logger = logging.getLogger("pursue_api.api.routes.internal_diagnostics")
    orig_handlers = list(diag_logger.handlers)
    orig_prop = diag_logger.propagate
    diag_logger.handlers = [log_handler]
    diag_logger.setLevel(logging.INFO)
    diag_logger.propagate = False

    try:
        with TestClient(app) as client:
            # Missing auth rejected
            unauth = client.get("/api/v1/internal/diagnostics/vercel-oidc")
            assert unauth.status_code == 401

            # Wrong bearer rejected
            wrong_auth = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={"Authorization": "Bearer wrong-admin-token"},
            )
            assert wrong_auth.status_code == 403

            # Query param rejected
            q_reject = client.get(
                f"/api/v1/internal/diagnostics/vercel-oidc?token={token}",
                headers={"Authorization": f"Bearer {admin_secret}"},
            )
            assert q_reject.status_code == 400

            # Request without header fails even though VERCEL_OIDC_TOKEN env var exists
            no_hdr = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={"Authorization": f"Bearer {admin_secret}"},
            )
            assert no_hdr.status_code == 401
            assert no_hdr.json()["error"]["code"] == "vercel_oidc_header_missing"

            # Valid JWKS-signed header token succeeds and returns ONLY sanitized claims
            ok_res = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={
                    "Authorization": f"Bearer {admin_secret}",
                    "x-vercel-oidc-token": token,
                },
            )
            assert ok_res.status_code == 200, ok_res.text
            assert ok_res.headers.get("cache-control") == "no-store"
            body = ok_res.json()
            assert body["jwks_verified"] is True
            assert body["signing_alg"] == "RS256"
            assert body["signing_kid"] == "vercel-k1"
            assert body["issuer"] == issuer
            assert body["issuer_mode"] == "team"
            assert body["audience"] == "https://vercel.com/aadil-test-team"
            assert body["subject"] == "owner:aadil-test-team:project:pursue-staging:environment:preview"
            assert body["observed_lifetime_seconds"] == 3600
            assert body["project_claims"] == {"project_id": "prj_test123"}
            assert body["environment_claims"] == {"environment": "preview"}
            assert body["configured_audience_matches"] is True
            assert token not in ok_res.text
            assert "should-not-leak" not in ok_res.text
            assert f"{issuer}/.well-known/jwks" in requested_urls

            # Tampered token fails JWKS signature verification cleanly
            parts = token.split(".")
            tampered = f"{parts[0]}.{parts[1]}.tamperedSignatureXYZ"
            bad_sig = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={
                    "Authorization": f"Bearer {admin_secret}",
                    "x-vercel-oidc-token": tampered,
                },
            )
            assert bad_sig.status_code == 401
            assert bad_sig.json()["error"]["code"] == "vercel_oidc_signature_invalid"

            # Expired token fails cleanly
            expired_tok = _signed_oidc_jwt(
                priv_key,
                kid="vercel-k1",
                iss=issuer,
                exp_offset_seconds=-120,
                iat_offset_seconds=-3720,
            )
            exp_res = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={
                    "Authorization": f"Bearer {admin_secret}",
                    "x-vercel-oidc-token": expired_tok,
                },
            )
            assert exp_res.status_code == 401
            assert exp_res.json()["error"]["code"] == "vercel_oidc_expired"

            # Non-Vercel issuer rejected BEFORE any HTTP fetch (SSRF guard)
            before_calls = len(requested_urls)
            evil_tok = _signed_oidc_jwt(
                priv_key,
                kid="vercel-k1",
                iss="https://attacker.example.com",
            )
            ssrf_res = client.get(
                "/api/v1/internal/diagnostics/vercel-oidc",
                headers={
                    "Authorization": f"Bearer {admin_secret}",
                    "x-vercel-oidc-token": evil_tok,
                },
            )
            assert ssrf_res.status_code == 401
            assert ssrf_res.json()["error"]["code"] == "vercel_oidc_invalid_issuer"
            assert len(requested_urls) == before_calls

        assert token not in log_buf.getvalue()
        assert admin_secret not in log_buf.getvalue()
    finally:
        diag_logger.handlers = orig_handlers
        diag_logger.propagate = orig_prop
        verifier.close()
