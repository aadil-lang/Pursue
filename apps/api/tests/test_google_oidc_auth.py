"""Google OIDC + PKCE verification and JWKS cache resilience tests."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from typing import Iterator

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import OIDCAuthenticationError
from pursue_api.integrations.auth import (
    OIDCProviderConfig,
    OIDCTokenVerifier,
    build_authorization_url,
    compute_pkce_challenge,
)
from tests.oidc_test_helpers import (
    generate_rsa_jwk_pair,
    mock_vercel_jwks_transport,
    signed_oidc_jwt,
)

GOOGLE_ISSUER = "https://accounts.google.com"
GOOGLE_CLIENT_ID = "pursue-google-client-id.apps.googleusercontent.com"
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


@contextmanager
def _managed_google_verifier(
    *,
    transport: httpx.BaseTransport,
    jwks_cache_ttl_seconds: int = 300,
    jwks_failed_fetch_cooldown_seconds: float = 15.0,
) -> Iterator[OIDCTokenVerifier]:
    config = OIDCProviderConfig(
        provider_name="google",
        issuer=GOOGLE_ISSUER,
        client_id=GOOGLE_CLIENT_ID,
        client_secret="google-client-secret-synthetic",
        authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        token_endpoint=GOOGLE_TOKEN_URL,
        jwks_uri=GOOGLE_JWKS_URL,
        redirect_uri="https://pursue.example.test/api/v1/auth/callback",
    )
    client = httpx.Client(transport=transport)
    verifier = OIDCTokenVerifier(
        config,
        http_client=client,
        jwks_cache_ttl_seconds=jwks_cache_ttl_seconds,
        jwks_failed_fetch_cooldown_seconds=jwks_failed_fetch_cooldown_seconds,
    )
    try:
        yield verifier
    finally:
        try:
            verifier.close()
        finally:
            client.close()


def test_google_oidc_defaults_resolve_from_issuer_and_fail_closed_when_incomplete() -> None:
    cfg = Settings(
        _env_file=None,
        env="production",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr("postgresql://u:p@ep-example-pooler.us-east-2.aws.neon.tech/pursue"),
        postgres_sslmode="require",
        kms_provider="env_keyring",
        master_encryption_keys=SecretStr("v1:" + ("a" * 64)),
        master_encryption_active_key_version="v1",
        object_storage_provider="vercel_blob",
        blob_read_write_token=SecretStr("vercel_blob_rw_teststore_secret0123"),
        session_cookie_secret=SecretStr("s" * 40),
        oidc_provider_name="google",
        oidc_issuer=GOOGLE_ISSUER,
        oidc_client_id=GOOGLE_CLIENT_ID,
        oidc_client_secret=SecretStr("google-client-secret-synthetic"),
        oidc_redirect_uri="https://pursue.example.test/api/v1/auth/callback",
    )
    auth_ep, token_ep, jwks_ep = cfg.effective_oidc_endpoints()
    assert auth_ep == "https://accounts.google.com/o/oauth2/v2/auth"
    assert token_ep == GOOGLE_TOKEN_URL
    assert jwks_ep == GOOGLE_JWKS_URL

    provider_cfg = OIDCProviderConfig.from_settings(cfg)
    auth_url = build_authorization_url(
        provider_cfg,
        state="state-123",
        nonce="nonce-123",
        code_challenge=compute_pkce_challenge("verifier-1234567890"),
    )
    assert "accounts.google.com/o/oauth2/v2/auth" in auth_url
    assert "code_challenge_method=S256" in auth_url
    assert "google-client-secret-synthetic" not in auth_url

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@ep-example.neon.tech/pursue"),
            postgres_sslmode="require",
            kms_provider="env_keyring",
            master_encryption_keys=SecretStr("v1:" + ("a" * 64)),
            master_encryption_active_key_version="v1",
            object_storage_provider="vercel_blob",
            blob_read_write_token=SecretStr("vercel_blob_rw_teststore_secret0123"),
            session_cookie_secret=SecretStr("s" * 40),
            oidc_issuer=GOOGLE_ISSUER,
            oidc_client_id=GOOGLE_CLIENT_ID,
            oidc_client_secret=None,
            oidc_redirect_uri="https://pursue.example.test/api/v1/auth/callback",
        )


def test_google_oidc_token_exchange_and_claim_enforcement() -> None:
    priv, jwk = generate_rsa_jwk_pair(kid="google-kid-1")
    nonce = "nonce-google-001"
    nonce_hash = hashlib.sha256(nonce.encode("utf-8")).digest()

    valid_id_token = signed_oidc_jwt(
        priv,
        kid="google-kid-1",
        iss=GOOGLE_ISSUER,
        aud=GOOGLE_CLIENT_ID,
        sub="google-sub-12345",
        extra_claims={
            "nonce": nonce,
            "email": "Candidate@Example.COM",
            "email_verified": True,
            "name": "Jordan Candidate",
        },
    )

    requested_urls: list[str] = []
    jwks_base = mock_vercel_jwks_transport(
        issuer=GOOGLE_ISSUER,
        jwks_uri=GOOGLE_JWKS_URL,
        jwk_dict=jwk,
        requested_urls=requested_urls,
    )

    def _combined_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == GOOGLE_TOKEN_URL:
            return httpx.Response(200, json={"id_token": valid_id_token})
        return jwks_base.handle_request(request)

    with _managed_google_verifier(transport=httpx.MockTransport(_combined_handler)) as verifier:
        claims = verifier.exchange_and_verify(
            code="auth-code-123",
            code_verifier="pkce-verifier-abc",
            expected_nonce_sha256=nonce_hash,
        )
        assert claims.issuer == GOOGLE_ISSUER
        assert claims.subject == "google-sub-12345"
        assert claims.email == "candidate@example.com"
        assert claims.email_verified is True

        # Unverified email fails closed
        unverified_token = signed_oidc_jwt(
            priv,
            kid="google-kid-1",
            iss=GOOGLE_ISSUER,
            aud=GOOGLE_CLIENT_ID,
            sub="google-sub-12345",
            extra_claims={"nonce": nonce, "email": "candidate@example.com", "email_verified": False},
        )
        with pytest.raises(OIDCAuthenticationError, match="Unverified email"):
            verifier.verify_id_token(raw_id_token=unverified_token, expected_nonce_sha256=nonce_hash)

        # Wrong issuer, wrong audience, expired, or wrong nonce fail closed
        for bad_kwargs in (
            {"iss": "https://evil.example", "aud": GOOGLE_CLIENT_ID, "exp_offset_seconds": 300},
            {"iss": GOOGLE_ISSUER, "aud": "wrong-client-id", "exp_offset_seconds": 300},
            {"iss": GOOGLE_ISSUER, "aud": GOOGLE_CLIENT_ID, "exp_offset_seconds": -300},
        ):
            bad_tok = signed_oidc_jwt(
                priv,
                kid="google-kid-1",
                sub="google-sub-12345",
                extra_claims={"nonce": nonce, "email": "a@example.com", "email_verified": True},
                **bad_kwargs,  # type: ignore[arg-type]
            )
            with pytest.raises(OIDCAuthenticationError):
                verifier.verify_id_token(raw_id_token=bad_tok, expected_nonce_sha256=nonce_hash)

        wrong_nonce_hash = hashlib.sha256(b"other-nonce").digest()
        with pytest.raises(OIDCAuthenticationError, match="nonce mismatch"):
            verifier.verify_id_token(raw_id_token=valid_id_token, expected_nonce_sha256=wrong_nonce_hash)


def test_google_oidc_jwks_failed_fetch_cooldown_and_concurrency() -> None:
    priv, jwk = generate_rsa_jwk_pair(kid="google-kid-concurrent")
    nonce = "nonce-concurrent"
    nonce_hash = hashlib.sha256(nonce.encode("utf-8")).digest()
    token = signed_oidc_jwt(
        priv,
        kid="google-kid-concurrent",
        iss=GOOGLE_ISSUER,
        aud=GOOGLE_CLIENT_ID,
        sub="google-sub-999",
        extra_claims={"nonce": nonce, "email": "user@example.com", "email_verified": True},
    )

    # 1. Cold-cache concurrent failures hit endpoint once and trip cooldown for subsequent callers
    fail_calls = 0

    def _failing_handler(request: httpx.Request) -> httpx.Response:
        nonlocal fail_calls
        fail_calls += 1
        return httpx.Response(503, json={"error": "upstream_unavailable"})

    with _managed_google_verifier(
        transport=httpx.MockTransport(_failing_handler),
        jwks_failed_fetch_cooldown_seconds=15.0,
    ) as fail_verifier:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [
                pool.submit(
                    fail_verifier.verify_id_token,
                    raw_id_token=token,
                    expected_nonce_sha256=nonce_hash,
                )
                for _ in range(4)
            ]
            for fut in futs:
                with pytest.raises(OIDCAuthenticationError):
                    fut.result()
        assert fail_calls == 1

    # 2. Warm cache only fetches once across concurrent verifiers
    fetch_count = 0

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal fetch_count
        fetch_count += 1
        return httpx.Response(200, json={"keys": [jwk]})

    with _managed_google_verifier(transport=httpx.MockTransport(_ok_handler)) as ok_verifier:
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(
                pool.map(
                    lambda _: ok_verifier.verify_id_token(
                        raw_id_token=token,
                        expected_nonce_sha256=nonce_hash,
                    ),
                    range(6),
                )
            )
        assert len(results) == 6
        assert fetch_count == 1
