"""Unit tests for VercelOIDCJWKSVerifier and removal of the temporary P2-09B-02 diagnostic endpoint."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import HostedAuthenticationError
from pursue_api.integrations.vercel_oidc_verifier import VercelOIDCJWKSVerifier
from pursue_api.main import create_app


def _b64uint(value: int) -> str:
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _generate_rsa_jwk_pair(kid: str = "mrk-test-kid") -> tuple[Any, dict[str, Any]]:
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
            return httpx.Response(200, json={"issuer": issuer, "jwks_uri": jwks_uri})
        if url == jwks_uri:
            return httpx.Response(200, json={"keys": [jwk_dict]})
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(_handler)


def _signed_oidc_jwt(
    private_key: Any,
    *,
    kid: str = "mrk-test-kid",
    iss: str = "https://oidc.vercel.com/aadil-langs-projects",
    aud: str = "https://vercel.com/aadil-langs-projects",
    sub: str = "owner:aadil-langs-projects:project:pursue-staging:environment:preview",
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


def test_temporary_diagnostic_route_is_removed() -> None:
    app = create_app(
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="vercel_staging",
            api_session_token=SecretStr("staging-operator-token-0123456789abcdef"),
        )
    )
    with TestClient(app) as client:
        res = client.get(
            "/api/v1/internal/diagnostics/vercel-oidc",
            headers={"Authorization": "Bearer staging-operator-token-0123456789abcdef"},
        )
        assert res.status_code == 404


def test_vercel_oidc_jwks_verifier_verifies_team_claims_and_rejects_invalid_tokens() -> None:
    priv_key, jwk_dict = _generate_rsa_jwk_pair(kid="mrk-test-kid")
    issuer = "https://oidc.vercel.com/aadil-langs-projects"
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
    try:
        token = _signed_oidc_jwt(
            priv_key,
            kid="mrk-test-kid",
            iss=issuer,
            aud="https://vercel.com/aadil-langs-projects",
            sub="owner:aadil-langs-projects:project:pursue-staging:environment:preview",
            exp_offset_seconds=7200,
            extra_claims={
                "project": "pursue-staging",
                "project_id": "prj_aruO40rfJIIw86Rra00DwPs4ZePp",
                "owner": "aadil-langs-projects",
                "owner_id": "team_EKquyI5JFFGRIzuQ9RYZYIdD",
                "scope": "owner:aadil-langs-projects:project:pursue-staging:environment:preview",
                "environment": "preview",
            },
        )
        report = verifier.verify_token(
            token,
            expected_audience="https://vercel.com/aadil-langs-projects",
        )
        assert report.jwks_verified is True
        assert report.signing_alg == "RS256"
        assert report.signing_kid == "mrk-test-kid"
        assert report.issuer == issuer
        assert report.issuer_mode == "team"
        assert report.audience == "https://vercel.com/aadil-langs-projects"
        assert report.subject == "owner:aadil-langs-projects:project:pursue-staging:environment:preview"
        assert report.observed_lifetime_seconds == 7200
        assert report.configured_audience_matches is True
        assert report.project_claims["project_id"] == "prj_aruO40rfJIIw86Rra00DwPs4ZePp"
        assert report.environment_claims == {"environment": "preview"}
        assert f"{issuer}/.well-known/jwks" in requested_urls

        parts = token.split(".")
        with pytest.raises(HostedAuthenticationError, match="signature verification failed"):
            verifier.verify_token(f"{parts[0]}.{parts[1]}.tamperedSignatureXYZ")

        expired_tok = _signed_oidc_jwt(
            priv_key,
            kid="mrk-test-kid",
            iss=issuer,
            exp_offset_seconds=-120,
            iat_offset_seconds=-7320,
        )
        with pytest.raises(HostedAuthenticationError, match="expired"):
            verifier.verify_token(expired_tok)

        before_calls = len(requested_urls)
        evil_tok = _signed_oidc_jwt(
            priv_key,
            kid="mrk-test-kid",
            iss="https://attacker.example.com",
        )
        with pytest.raises(HostedAuthenticationError, match="oidc.vercel.com"):
            verifier.verify_token(evil_tok)
        assert len(requested_urls) == before_calls
    finally:
        verifier.close()
