"""P2-03 Hosted OIDC + Server-Managed Cookie Session + Tenant Principal Security Tests.

Note: External OIDC authorization/token/JWKS wire endpoints are exercised via
in-process `httpx.MockTransport` and an ephemeral RS256 keypair (explicitly not
a live third-party IdP smoke check), while session persistence, atomic PKCE state
consumption, tenant membership enforcement, and FORCE RLS run against a real
Docker PostgreSQL 16 instance.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from pursue_api.core.config import Settings
from pursue_api.core.logging import SensitiveDataFilter
from pursue_api.core.security import validate_browser_origin_and_csrf
from pursue_api.integrations.auth import (
    OIDCProviderConfig,
    OIDCTokenVerifier,
    compute_pkce_challenge,
)
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.main import create_app

from tests.test_postgres_foundation import postgres_cluster  # noqa: F401


def _generate_rsa_jwk_pair(kid: str = "test-oidc-kid-1"):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key(), as_dict=True)
    public_jwk["kid"] = kid
    public_jwk["use"] = "sig"
    public_jwk["alg"] = "RS256"
    return private_key, public_jwk


def _make_id_token(
    private_key,
    *,
    issuer: str,
    audience: str,
    subject: str,
    nonce: str,
    email: str | None = "candidate@example.test",
    email_verified: bool | None = True,
    name: str | None = "Candidate Example",
    kid: str = "test-oidc-kid-1",
    exp_offset_seconds: int = 300,
    alg: str = "RS256",
) -> str:
    now = int(datetime.now(timezone.utc).timestamp())
    payload: dict[str, object] = {
        "iss": issuer,
        "sub": subject,
        "aud": audience,
        "nonce": nonce,
        "iat": now,
        "exp": now + exp_offset_seconds,
    }
    if email is not None:
        payload["email"] = email
    if email_verified is not None:
        payload["email_verified"] = email_verified
    if name is not None:
        payload["name"] = name
    return jwt.encode(payload, private_key, algorithm=alg, headers={"kid": kid})


def _hosted_settings(
    app_dsn: str,
    *,
    env: str = "test",
    auto_provision: bool = True,
    idle_seconds: int = 3600,
    abs_seconds: int = 43200,
    redirect_uri: str = "http://127.0.0.1:8000/api/v1/auth/callback",
    cookie_secure: bool | None = False,
) -> Settings:
    return Settings(
        _env_file=None,
        env=env,
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr(app_dsn),
        postgres_sslmode="disable",
        session_cookie_secret=SecretStr("p2-03-hosted-auth-cookie-secret-key-0123456789abcdef"),
        session_cookie_secure=cookie_secure,
        session_idle_timeout_seconds=idle_seconds,
        session_absolute_timeout_seconds=abs_seconds,
        oidc_issuer="https://idp.example.test",
        oidc_client_id="pursue-hosted-client",
        oidc_client_secret=SecretStr("oidc-server-only-client-secret"),
        oidc_authorization_endpoint="https://idp.example.test/authorize",
        oidc_token_endpoint="https://idp.example.test/oauth/token",
        oidc_jwks_uri="https://idp.example.test/.well-known/jwks.json",
        oidc_redirect_uri=redirect_uri,
        oidc_auto_provision_tenants=auto_provision,
    )


def _mock_oidc_verifier(
    settings: Settings,
    *,
    private_key,
    public_jwk: dict,
    issued_tokens_by_code: dict[str, str],
    seen_token_posts: list[dict[str, str]],
) -> OIDCTokenVerifier:
    cfg = OIDCProviderConfig.from_settings(settings)

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == cfg.jwks_uri and request.method == "GET":
            return httpx.Response(200, json={"keys": [public_jwk]})
        if str(request.url) == cfg.token_endpoint and request.method == "POST":
            form = {k: v[0] for k, v in parse_qs(request.content.decode("utf-8")).items()}
            seen_token_posts.append(form)
            code = form.get("code", "")
            if code not in issued_tokens_by_code:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={
                    "token_type": "Bearer",
                    "access_token": "idp-upstream-access-secret-never-exposed",
                    "refresh_token": "idp-upstream-refresh-secret-never-exposed",
                    "id_token": issued_tokens_by_code[code],
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OIDCTokenVerifier(cfg, http_client=client)


def test_hosted_production_settings_fail_closed_without_oidc_and_secure_cookie() -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example.com/pursue"),
            postgres_sslmode="require",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example.com/pursue"),
            postgres_sslmode="require",
            session_cookie_secret=SecretStr("a" * 40),
            session_cookie_secure=False,
            oidc_issuer="https://idp.example.com",
            oidc_client_id="cid",
            oidc_client_secret=SecretStr("secret"),
            oidc_authorization_endpoint="https://idp.example.com/auth",
            oidc_token_endpoint="https://idp.example.com/token",
            oidc_jwks_uri="https://idp.example.com/jwks",
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example.com/pursue"),
            postgres_sslmode="require",
            session_cookie_secret=SecretStr("a" * 40),
            oidc_issuer="http://insecure.example.com",
            oidc_client_id="cid",
            oidc_client_secret=SecretStr("secret"),
            oidc_authorization_endpoint="https://idp.example.com/auth",
            oidc_token_endpoint="https://idp.example.com/token",
            oidc_jwks_uri="https://idp.example.com/jwks",
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            env="production",
            runtime_mode="hosted_postgres",
            postgres_dsn=SecretStr("postgresql://u:p@db.example.com/pursue"),
            postgres_sslmode="require",
            kms_provider="none",
            session_cookie_secret=SecretStr("a" * 40),
            oidc_issuer="https://idp.example.com",
            oidc_client_id="cid",
            oidc_client_secret=SecretStr("secret"),
            oidc_authorization_endpoint="https://idp.example.com/auth",
            oidc_token_endpoint="https://idp.example.com/token",
            oidc_jwks_uri="https://idp.example.com/jwks",
            oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
        )

    prod_settings = Settings(
        _env_file=None,
        env="production",
        runtime_mode="hosted_postgres",
        postgres_dsn=SecretStr("postgresql://u:p@db.example.com/pursue"),
        postgres_sslmode="require",
        kms_provider="gcp_kms",
        kms_key_id="projects/pursue/locations/us-east1/keyRings/main/cryptoKeys/dek-kek",
        aws_role_arn="arn:aws:iam::123456789012:role/pursue-prod-storage",
        aws_region="us-east-1",
        object_storage_provider="s3_compatible",
        object_storage_bucket="pursue-prod-docs",
        object_storage_endpoint="https://s3.us-east-1.amazonaws.com",
        object_storage_region="us-east-1",
        object_storage_force_path_style=False,
        session_cookie_secret=SecretStr("a" * 40),
        oidc_issuer="https://idp.example.com",
        oidc_client_id="cid",
        oidc_client_secret=SecretStr("secret"),
        oidc_authorization_endpoint="https://idp.example.com/auth",
        oidc_token_endpoint="https://idp.example.com/token",
        oidc_jwks_uri="https://idp.example.com/jwks",
        oidc_redirect_uri="https://app.example.com/api/v1/auth/callback",
    )
    assert prod_settings.effective_session_cookie_secure() is True
    assert prod_settings.effective_session_cookie_name() == "__Host-pursue_session"


def test_sensitive_auth_log_redaction_and_cross_site_navigation_rules() -> None:
    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="auth-test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="auth debug",
        args=(),
        exc_info=None,
    )
    for field in (
        "authorization_code",
        "code_verifier",
        "id_token",
        "access_token",
        "refresh_token",
        "client_secret",
        "oidc_client_secret",
        "session_token",
        "session_id",
        "csrf_token",
        "cookie",
        "nonce",
        "state",
    ):
        setattr(record, field, "sensitive-secret-value")
    log_filter.filter(record)
    for field in (
        "authorization_code",
        "code_verifier",
        "id_token",
        "access_token",
        "refresh_token",
        "client_secret",
        "oidc_client_secret",
        "session_token",
        "session_id",
        "csrf_token",
        "cookie",
        "nonce",
        "state",
    ):
        assert getattr(record, field) == "[REDACTED]"

    # Cross-site GET document redirect allowed only when explicitly enabled for OIDC callback/login
    headers = {
        "sec-fetch-site": "cross-site",
        "sec-fetch-mode": "navigate",
        "sec-fetch-dest": "document",
    }
    assert (
        validate_browser_origin_and_csrf(
            method="GET",
            headers=headers,
            allowed_origins=["https://app.example.com"],
            allow_cross_site_get_navigation=True,
        )
        is None
    )
    assert (
        validate_browser_origin_and_csrf(
            method="POST",
            headers=headers,
            allowed_origins=["https://app.example.com"],
            allow_cross_site_get_navigation=True,
        )
        is not None
    )


@pytest.mark.postgres_integration
def test_oidc_pkce_flow_cookie_security_csrf_rotation_and_cross_instance_logout(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_settings(app_dsn)
    private_key, public_jwk = _generate_rsa_jwk_pair()
    issued_codes: dict[str, str] = {}
    token_posts: list[dict[str, str]] = []
    verifier_a = _mock_oidc_verifier(
        settings,
        private_key=private_key,
        public_jwk=public_jwk,
        issued_tokens_by_code=issued_codes,
        seen_token_posts=token_posts,
    )
    verifier_b = _mock_oidc_verifier(
        settings,
        private_key=private_key,
        public_jwk=public_jwk,
        issued_tokens_by_code=issued_codes,
        seen_token_posts=token_posts,
    )

    app_a = create_app(settings=settings, oidc_token_verifier=verifier_a)
    app_b = create_app(settings=settings, oidc_token_verifier=verifier_b)

    with TestClient(app_a) as client_a, TestClient(app_b) as client_b:
        # 1. Open redirect protection on /login
        for bad_next in ("//evil.example/steal", "https://evil.example/", "/\\evil", "/api/v1/auth/callback"):
            bad_login = client_a.get("/api/v1/auth/login", params={"next": bad_next}, follow_redirects=False)
            assert bad_login.status_code == 401
            assert bad_login.json()["error"]["code"] == "invalid_redirect"

        # 2. Initiate PKCE login
        login_res = client_a.get(
            "/api/v1/auth/login",
            params={"next": "/?tab=profile"},
            headers={
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
            follow_redirects=False,
        )
        assert login_res.status_code == 302
        auth_url = urlparse(login_res.headers["location"])
        assert auth_url.scheme == "https"
        assert auth_url.netloc == "idp.example.test"
        qp = parse_qs(auth_url.query)
        state = qp["state"][0]
        nonce = qp["nonce"][0]
        code_challenge = qp["code_challenge"][0]
        assert qp["code_challenge_method"] == ["S256"]
        assert qp["client_id"] == ["pursue-hosted-client"]

        # 3. Simulate IdP callback issuing valid signed ID token + test session fixation replacement
        auth_code = "oidc-auth-code-001"
        issued_codes[auth_code] = _make_id_token(
            private_key,
            issuer="https://idp.example.test",
            audience="pursue-hosted-client",
            subject="oidc-sub-alice-01",
            nonce=nonce,
            email="Alice@Example.test",
            email_verified=True,
            name="Alice Candidate",
        )
        client_a.cookies.set(settings.effective_session_cookie_name(), "planted-attacker-fixation-cookie")

        cb_res = client_a.get(
            "/api/v1/auth/callback",
            params={"code": auth_code, "state": state},
            headers={
                "Sec-Fetch-Site": "cross-site",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Dest": "document",
            },
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        assert cb_res.headers["location"] == "/?tab=profile"
        assert "no-store" in cb_res.headers.get("cache-control", "")

        # Verify PKCE S256 verifier was verified at token endpoint without exposing tokens to redirect/cookies
        assert len(token_posts) == 1
        assert compute_pkce_challenge(token_posts[0]["code_verifier"]) == code_challenge
        assert token_posts[0]["client_secret"] == "oidc-server-only-client-secret"

        set_cookie_header = cb_res.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie_header
        assert "SameSite=lax" in set_cookie_header
        assert "Path=/" in set_cookie_header
        session_cookie_a = cb_res.cookies.get(settings.effective_session_cookie_name())
        assert session_cookie_a is not None
        assert session_cookie_a != "planted-attacker-fixation-cookie"
        assert "idp-upstream" not in set_cookie_header

        # 4. Callback state replay must fail closed
        replay_res = client_a.get(
            "/api/v1/auth/callback",
            params={"code": auth_code, "state": state},
            follow_redirects=False,
        )
        assert replay_res.status_code == 401
        assert replay_res.json()["error"]["code"] == "oidc_invalid_state"

        # 5. Local bearer token is completely rejected in hosted mode
        bearer_only = client_b.get(
            "/api/v1/auth/session",
            headers={"Authorization": "Bearer local-dev-token"},
        )
        assert bearer_only.status_code == 401

        # 6. Cross-instance session check on instance B succeeds using cookie minted on instance A
        client_b.cookies.set(settings.effective_session_cookie_name(), session_cookie_a)
        sess_b = client_b.get("/api/v1/auth/session")
        assert sess_b.status_code == 200
        sess_payload = sess_b.json()
        assert sess_payload["auth_mode"] == "hosted_oidc"
        assert sess_payload["authenticated"] is True
        assert sess_payload["primary_email"] == "alice@example.test"
        assert sess_payload["role"] == "owner"
        assert "id_token" not in sess_payload
        assert "access_token" not in sess_payload
        assert "refresh_token" not in sess_payload
        csrf_token = sess_payload["csrf_token"]
        assert isinstance(csrf_token, str) and len(csrf_token) == 64

        # 7. State-changing POST without X-CSRF-Token or with bad token fails 403
        no_csrf = client_b.post("/api/v1/auth/session/rotate")
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "csrf_validation_failed"

        bad_csrf = client_b.post(
            "/api/v1/auth/session/rotate",
            headers={"X-CSRF-Token": "0" * 64},
        )
        assert bad_csrf.status_code == 403
        assert bad_csrf.json()["error"]["code"] == "csrf_validation_failed"

        # 8. Session rotation mints new cookie and revokes previous cookie across instances
        rot_res = client_b.post(
            "/api/v1/auth/session/rotate",
            headers={"X-CSRF-Token": csrf_token},
        )
        assert rot_res.status_code == 200
        rot_payload = rot_res.json()
        assert rot_payload["rotated"] is True
        new_csrf = rot_payload["csrf_token"]
        assert new_csrf != csrf_token
        rotated_cookie = rot_res.cookies.get(settings.effective_session_cookie_name())
        assert rotated_cookie and rotated_cookie != session_cookie_a

        # Old cookie rejected on instance A immediately
        client_a.cookies.set(settings.effective_session_cookie_name(), session_cookie_a)
        stale_res = client_a.get("/api/v1/auth/session")
        assert stale_res.status_code == 401
        assert stale_res.json()["error"]["code"] == "session_revoked"

        # 9. Cross-instance logout on instance B revokes session on instance A
        client_b.cookies.set(settings.effective_session_cookie_name(), rotated_cookie)
        logout_res = client_b.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": new_csrf},
        )
        assert logout_res.status_code == 200
        assert logout_res.json() == {"authenticated": False, "logged_out": True}

        client_a.cookies.set(settings.effective_session_cookie_name(), rotated_cookie)
        after_logout = client_a.get("/api/v1/auth/session")
        assert after_logout.status_code == 401
        assert after_logout.json()["error"]["code"] == "session_revoked"

    verifier_a.close()
    verifier_b.close()
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("TRUNCATE users CASCADE;")
        conn.commit()


@pytest.mark.postgres_integration
def test_oidc_negative_claims_and_signature_rejections(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_settings(app_dsn)
    private_key, public_jwk = _generate_rsa_jwk_pair("kid-valid")
    wrong_key, _ = _generate_rsa_jwk_pair("kid-valid")
    issued_codes: dict[str, str] = {}
    token_posts: list[dict[str, str]] = []
    verifier = _mock_oidc_verifier(
        settings,
        private_key=private_key,
        public_jwk=public_jwk,
        issued_tokens_by_code=issued_codes,
        seen_token_posts=token_posts,
    )
    app = create_app(settings=settings, oidc_token_verifier=verifier)

    def _run_callback_with_token(token_builder) -> tuple[int, str]:
        with TestClient(app) as client:
            login_res = client.get("/api/v1/auth/login", follow_redirects=False)
            qp = parse_qs(urlparse(login_res.headers["location"]).query)
            state = qp["state"][0]
            nonce = qp["nonce"][0]
            code = f"code-{uuid.uuid4()}"
            issued_codes[code] = token_builder(nonce)
            res = client.get(
                "/api/v1/auth/callback",
                params={"code": code, "state": state},
                follow_redirects=False,
            )
            return res.status_code, res.json()["error"]["code"]

    cases = [
        # Wrong signature key
        lambda n: _make_id_token(
            wrong_key,
            issuer="https://idp.example.test",
            audience="pursue-hosted-client",
            subject="sub-bad-sig",
            nonce=n,
        ),
        # Wrong issuer
        lambda n: _make_id_token(
            private_key,
            issuer="https://rogue-idp.example.test",
            audience="pursue-hosted-client",
            subject="sub-bad-iss",
            nonce=n,
        ),
        # Wrong audience
        lambda n: _make_id_token(
            private_key,
            issuer="https://idp.example.test",
            audience="different-app",
            subject="sub-bad-aud",
            nonce=n,
        ),
        # Expired ID token
        lambda n: _make_id_token(
            private_key,
            issuer="https://idp.example.test",
            audience="pursue-hosted-client",
            subject="sub-expired",
            nonce=n,
            exp_offset_seconds=-120,
        ),
        # Mismatched nonce
        lambda _n: _make_id_token(
            private_key,
            issuer="https://idp.example.test",
            audience="pursue-hosted-client",
            subject="sub-bad-nonce",
            nonce="wrong-nonce-replay",
        ),
        # Unverified email claim rejected fail-closed
        lambda n: _make_id_token(
            private_key,
            issuer="https://idp.example.test",
            audience="pursue-hosted-client",
            subject="sub-unverified-email",
            nonce=n,
            email="victim@corp.example",
            email_verified=False,
        ),
        # Unsigned alg=none rejected
        lambda n: jwt.encode(
            {
                "iss": "https://idp.example.test",
                "sub": "sub-none",
                "aud": "pursue-hosted-client",
                "nonce": n,
                "iat": int(datetime.now(timezone.utc).timestamp()),
                "exp": int(datetime.now(timezone.utc).timestamp()) + 300,
            },
            key=None,
            algorithm="none",
        ),
    ]

    for builder in cases:
        status_code, err_code = _run_callback_with_token(builder)
        assert status_code == 401, f"Expected 401, got {status_code} ({err_code})"

    # Provider error response rejected cleanly
    with TestClient(app) as client:
        err_cb = client.get(
            "/api/v1/auth/callback",
            params={"error": "access_denied", "error_description": "User cancelled"},
            follow_redirects=False,
        )
        assert err_cb.status_code == 401
        assert err_cb.json()["error"]["code"] == "oidc_provider_error"

    verifier.close()
    with psycopg.connect(admin_dsn) as conn:
        conn.execute("TRUNCATE users CASCADE;")
        conn.commit()


@pytest.mark.postgres_integration
def test_trusted_tenant_identity_x_owner_id_ignored_timeouts_revocation_and_rls(
    postgres_cluster: tuple[str, str],
) -> None:
    admin_dsn, app_dsn = postgres_cluster
    settings = _hosted_settings(app_dsn, idle_seconds=60, abs_seconds=300)
    app = create_app(settings=settings)

    from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
    from pursue_api.persistence.auth_repository import PostgresAuthRepository

    with TestClient(app) as client:
        repo: PostgresAuthRepository = app.state.auth_repository
        # Two distinct OIDC subjects sharing corporate email domain never share tenant!
        bundle_alice = repo.complete_oidc_login(
            claims=OIDCIdentityClaims(
                issuer="https://idp.example.test",
                subject="sub-alice-acme",
                email="alice@acme-corp.example",
                email_verified=True,
                display_name="Alice",
                nonce="n-a",
            )
        )
        bundle_bob = repo.complete_oidc_login(
            claims=OIDCIdentityClaims(
                issuer="https://idp.example.test",
                subject="sub-bob-acme",
                email="bob@acme-corp.example",
                email_verified=True,
                display_name="Bob",
                nonce="n-b",
            )
        )
        assert bundle_alice.context.tenant_id != bundle_bob.context.tenant_id
        assert bundle_alice.context.user_id != bundle_bob.context.user_id

        # Client-supplied X-Owner-ID CANNOT spoof Bob's tenant when authenticated as Alice
        cookie_name = settings.effective_session_cookie_name()
        client.cookies.set(cookie_name, bundle_alice.raw_session_token)
        spoofed = client.get(
            "/api/v1/auth/session",
            headers={"X-Owner-ID": str(bundle_bob.context.tenant_id)},
        )
        assert spoofed.status_code == 200
        assert spoofed.json()["tenant_id"] == str(bundle_alice.context.tenant_id)
        alice_csrf = spoofed.json()["csrf_token"]

        # Switching to Bob's unauthorized tenant fails closed 403
        bad_switch = client.post(
            "/api/v1/auth/switch-tenant",
            json={"tenant_id": str(bundle_bob.context.tenant_id)},
            headers={"X-CSRF-Token": alice_csrf},
        )
        assert bad_switch.status_code == 403
        assert bad_switch.json()["error"]["code"] == "tenant_membership_forbidden"

        # Grant Alice explicit active membership in a second tenant -> authorized switch succeeds
        second_tenant_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "INSERT INTO tenants (id, status, created_at, updated_at) VALUES (%s, 'active', %s, %s);",
                (second_tenant_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO tenant_memberships (id, tenant_id, user_id, role, status, created_at, updated_at)
                VALUES (%s, %s, %s, 'member', 'active', %s, %s);
                """,
                (uuid.uuid4(), second_tenant_id, bundle_alice.context.user_id, now, now),
            )
            conn.commit()

        good_switch = client.post(
            "/api/v1/auth/switch-tenant",
            json={"tenant_id": str(second_tenant_id)},
            headers={"X-CSRF-Token": alice_csrf},
        )
        assert good_switch.status_code == 200
        switched_payload = good_switch.json()
        assert switched_payload["switched"] is True
        assert switched_payload["tenant_id"] == str(second_tenant_id)
        assert switched_payload["role"] == "member"
        switched_cookie = good_switch.cookies.get(cookie_name)
        assert switched_cookie and switched_cookie != bundle_alice.raw_session_token

        # Idle timeout rejection
        future_idle = now + timedelta(seconds=120)
        with pytest.raises(Exception, match="expired"):
            repo.authenticate_session_token(switched_cookie, now=future_idle)

        # Revoking tenant membership locks out active cookie immediately
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE tenant_memberships SET status = 'revoked', revoked_at = %s WHERE tenant_id = %s AND user_id = %s;",
                (now, second_tenant_id, bundle_alice.context.user_id),
            )
            conn.commit()

        client.cookies.clear()
        client.cookies.set(cookie_name, switched_cookie)
        revoked_mem_res = client.get("/api/v1/auth/session")
        assert revoked_mem_res.status_code == 403
        assert revoked_mem_res.json()["error"]["code"] == "tenant_membership_forbidden"

        # Disabling Bob's user account locks out Bob's session immediately
        with psycopg.connect(admin_dsn) as conn:
            conn.execute(
                "UPDATE users SET status = 'disabled' WHERE id = %s;",
                (bundle_bob.context.user_id,),
            )
            conn.commit()
        client.cookies.clear()
        client.cookies.set(cookie_name, bundle_bob.raw_session_token)
        disabled_res = client.get("/api/v1/auth/session")
        assert disabled_res.status_code == 403
        assert disabled_res.json()["error"]["code"] == "user_disabled"

        # Absolute timeout rejection even within sliding window
        future_abs = now + timedelta(seconds=360)
        with pytest.raises(Exception, match="expired"):
            repo.authenticate_session_token(bundle_bob.raw_session_token, now=future_abs)

    # Verify FORCE ROW LEVEL SECURITY on all P2-03 auth tables directly as pursue_app
    storage = PostgresStorageBoundary(app_dsn, min_size=1, max_size=3, sslmode="disable")
    storage.initialize()
    try:
        # 1) Direct SELECT without tenant context returns 0 rows on tenant_memberships & auth_sessions
        with storage.public_transaction(read_only=True) as conn:
            assert conn.execute("SELECT COUNT(*) AS cnt FROM tenant_memberships;").fetchone()["cnt"] == 0
            assert conn.execute("SELECT COUNT(*) AS cnt FROM auth_sessions;").fetchone()["cnt"] == 0
            assert conn.execute("SELECT COUNT(*) AS cnt FROM auth_audit_events;").fetchone()["cnt"] == 0

        # 2) Direct SELECT on internal users / oidc_auth_states / user_external_identities is forbidden
        for restricted_table in ("users", "user_external_identities", "oidc_auth_states"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with storage.public_transaction(read_only=True) as conn:
                    conn.execute(f"SELECT COUNT(*) AS cnt FROM {restricted_table};")

        # 3) Alice's tenant transaction sees only Alice's memberships/sessions, never Bob's
        with storage.tenant_transaction(bundle_alice.context.principal) as conn:
            visible_tenants = {
                row["tenant_id"]
                for row in conn.execute("SELECT tenant_id FROM tenant_memberships;").fetchall()
            }
            assert visible_tenants == {bundle_alice.context.tenant_id}
            assert bundle_bob.context.tenant_id not in visible_tenants

        # 4) User with auto-provision disabled and no memberships fails closed
        no_prov_repo = PostgresAuthRepository(
            storage=storage,
            session_cookie_secret="p2-03-hosted-auth-cookie-secret-key-0123456789abcdef",
            oidc_auto_provision_tenants=False,
        )
        with pytest.raises(Exception, match="No active tenant membership"):
            no_prov_repo.complete_oidc_login(
                claims=OIDCIdentityClaims(
                    issuer="https://idp.example.test",
                    subject="sub-orphan-user",
                    email="orphan@example.test",
                    email_verified=True,
                    display_name="Orphan",
                    nonce="n-o",
                )
            )
    finally:
        storage.close()
        with psycopg.connect(admin_dsn) as conn:
            conn.execute("TRUNCATE users CASCADE;")
            conn.commit()
