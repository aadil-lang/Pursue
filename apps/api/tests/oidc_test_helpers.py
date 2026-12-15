"""Shared deterministic JWT/JWKS test fixtures for OIDC verification tests."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa


def b64uint(value: int) -> str:
    """Encode a positive integer as unpadded base64url bytes for JWK fields."""
    raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def generate_rsa_jwk_pair(kid: str = "mrk-test-kid") -> tuple[Any, dict[str, Any]]:
    """Generate an ephemeral 2048-bit RSA keypair and matching public JWK dict for mocked tests."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_nums = private_key.public_key().public_numbers()
    jwk_dict = {
        "kty": "RSA",
        "use": "sig",
        "alg": "RS256",
        "kid": kid,
        "n": b64uint(pub_nums.n),
        "e": b64uint(pub_nums.e),
    }
    return private_key, jwk_dict


def mock_vercel_jwks_transport(
    *,
    issuer: str,
    jwks_uri: str,
    jwk_dict: dict[str, Any],
    requested_urls: list[str],
) -> httpx.MockTransport:
    """Create a deterministic httpx.MockTransport serving mocked discovery and JWKS documents."""

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        requested_urls.append(url)
        if url == f"{issuer}/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": issuer, "jwks_uri": jwks_uri})
        if url == jwks_uri:
            return httpx.Response(200, json={"keys": [jwk_dict]})
        return httpx.Response(404, json={"error": "not_found"})

    return httpx.MockTransport(_handler)


def signed_oidc_jwt(
    private_key: Any,
    *,
    kid: str = "mrk-test-kid",
    iss: str = "https://oidc.vercel.com/aadil-langs-projects",
    aud: str = "https://vercel.com/aadil-langs-projects",
    sub: str = "owner:aadil-langs-projects:project:pursue-staging:environment:preview",
    exp_offset_seconds: int = 7200,
    iat_offset_seconds: int = 0,
    nbf_offset_seconds: int = 0,
    include_iat: bool = True,
    include_nbf: bool = True,
    now: datetime | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """Sign a test Vercel OIDC JWT with configurable timestamps and extra claims."""
    base_now = now or datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "exp": int((base_now + timedelta(seconds=exp_offset_seconds)).timestamp()),
    }
    if include_iat:
        payload["iat"] = int((base_now + timedelta(seconds=iat_offset_seconds)).timestamp())
    if include_nbf:
        payload["nbf"] = int((base_now + timedelta(seconds=nbf_offset_seconds)).timestamp())
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": kid})
