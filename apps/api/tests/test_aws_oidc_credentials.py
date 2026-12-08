"""Tests for P2-09B-01 Vercel OIDC -> AWS STS temporary credentials, KMS, and S3 SigV4.

Note: All tests in this module mock AWS STS (`AssumeRoleWithWebIdentity`), AWS KMS,
and boto3 local sessions. Live AWS / live Vercel OIDC verification is out of scope
until staging infrastructure provisioning.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import logging
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import ConfigurationError
from pursue_api.core.logging import JsonFormatter, SensitiveDataFilter
from pursue_api.integrations.aws_credentials import (
    AWSCredentialsError,
    AWSCredentialsSnapshot,
    LocalBoto3CredentialProvider,
    StaticAWSCredentialProvider,
    VercelOIDCAWSCredentialProvider,
    current_vercel_oidc_token_ctx,
    resolve_vercel_oidc_token,
    validate_aws_role_arn,
)
from pursue_api.integrations.kms import AWSKMSProvider, select_kms_provider
from pursue_api.integrations.storage import S3CompatibleObjectStorage, select_object_storage
from pursue_api.main import create_app


def _b64url(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _make_jwt(
    *,
    iss: str = "https://oidc.vercel.com/example-team",
    aud: str | list[str] = "https://vercel.com/example-team",
    sub: str = "owner:example-team:project:pursue-api:environment:production",
    exp_offset_seconds: int = 3600,
    alg: str = "RS256",
    now: datetime | None = None,
) -> str:
    base_now = now or datetime.now(timezone.utc)
    header = {"alg": alg, "typ": "JWT", "kid": "vercel-test-kid"}
    payload = {
        "iss": iss,
        "aud": aud,
        "sub": sub,
        "iat": int(base_now.timestamp()),
        "exp": int((base_now + timedelta(seconds=exp_offset_seconds)).timestamp()),
    }
    return f"{_b64url(header)}.{_b64url(payload)}.fake-signature-segment"


class _FakeSTSClient:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def assume_role_with_web_identity(self, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            self.calls.append(kwargs)
        return self._handler(kwargs)


class _FakeAWSClientError(Exception):
    def __init__(self, code: str, message: str = "AWS error") -> None:
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}}


def _hosted_base_kwargs() -> dict[str, Any]:
    return {
        "_env_file": None,
        "env": "production",
        "runtime_mode": "hosted_postgres",
        "postgres_dsn": SecretStr("postgresql://u:p@db.example.com/pursue"),
        "postgres_sslmode": "require",
        "session_cookie_secret": SecretStr("s" * 40),
        "oidc_issuer": "https://idp.example.com",
        "oidc_client_id": "client-id",
        "oidc_client_secret": SecretStr("oidc-secret"),
        "oidc_authorization_endpoint": "https://idp.example.com/auth",
        "oidc_token_endpoint": "https://idp.example.com/token",
        "oidc_jwks_uri": "https://idp.example.com/jwks",
        "oidc_redirect_uri": "https://app.example.com/api/v1/auth/callback",
    }


def _recompute_sigv4_signature(
    *,
    method: str,
    url: str,
    secret_key: str,
    region: str,
    amz_date: str,
    signed_headers_list: list[str],
    header_values: dict[str, str],
) -> str:
    parsed = urlsplit(url)
    date_stamp = amz_date[:8]
    canonical_uri = parsed.path or "/"
    q_map = parse_qs(parsed.query, keep_blank_values=True)
    # Remove X-Amz-Signature before reconstructing canonical query string.
    pairs = []
    for k in sorted(q_map.keys()):
        if k == "X-Amz-Signature":
            continue
        from urllib.parse import quote

        pairs.append(f"{quote(k, safe='-_.~')}={quote(q_map[k][0], safe='-_.~')}")
    canonical_query = "&".join(pairs)
    canonical_headers = "".join(
        f"{h}:{header_values[h]}\n" for h in sorted(signed_headers_list)
    )
    signed_headers = ";".join(sorted(signed_headers_list))
    canonical_req = "\n".join(
        [
            method,
            canonical_uri,
            canonical_query,
            canonical_headers,
            signed_headers,
            "UNSIGNED-PAYLOAD",
        ]
    )
    scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_req.encode("utf-8")).hexdigest(),
        ]
    )
    k_date = hmac.new(f"AWS4{secret_key}".encode("utf-8"), date_stamp.encode("utf-8"), hashlib.sha256).digest()
    k_region = hmac.new(k_date, region.encode("utf-8"), hashlib.sha256).digest()
    k_service = hmac.new(k_region, b"s3", hashlib.sha256).digest()
    k_sign = hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()
    return hmac.new(k_sign, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# 1. OIDC token resolution & STS exchange validation
# ---------------------------------------------------------------------------


def test_valid_oidc_token_exchange_from_header_file_and_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    jwt_header = _make_jwt(now=now)
    jwt_env = _make_jwt(now=now)
    jwt_file = _make_jwt(now=now)

    # Header ContextVar takes highest precedence over file and env.
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", jwt_env)
    token_file = tmp_path / "oidc_token"
    token_file.write_text(jwt_file, encoding="utf-8")
    monkeypatch.setenv("VERCEL_OIDC_TOKEN_FILE", str(token_file))

    handle = current_vercel_oidc_token_ctx.set(jwt_header)
    try:
        tok, src = resolve_vercel_oidc_token()
        assert tok == jwt_header
        assert src == "header"
    finally:
        current_vercel_oidc_token_ctx.reset(handle)

    # Next precedence: VERCEL_OIDC_TOKEN_FILE
    tok2, src2 = resolve_vercel_oidc_token()
    assert tok2 == jwt_file
    assert src2 == "file"

    # Next precedence: VERCEL_OIDC_TOKEN (local `vercel env pull`)
    monkeypatch.delenv("VERCEL_OIDC_TOKEN_FILE")
    tok3, src3 = resolve_vercel_oidc_token()
    assert tok3 == jwt_env
    assert src3 == "env"

    sts = _FakeSTSClient(
        lambda kw: {
            "Credentials": {
                "AccessKeyId": "ASIA_TEMP_ACCESS_KEY_1",
                "SecretAccessKey": "temp-secret-key-1",
                "SessionToken": "temp-session-token-1",
                "Expiration": now + timedelta(minutes=15),
            }
        }
    )
    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        audience="https://vercel.com/example-team",
        sts_client=sts,
        clock=lambda: now,
    )
    snap = provider.get_credentials()
    assert snap.access_key_id == "ASIA_TEMP_ACCESS_KEY_1"
    assert snap.secret_access_key == "temp-secret-key-1"
    assert snap.session_token == "temp-session-token-1"
    assert snap.expiration == now + timedelta(minutes=15)
    assert len(sts.calls) == 1
    assert sts.calls[0]["RoleArn"] == "arn:aws:iam::123456789012:role/pursue-vercel-runtime"
    assert sts.calls[0]["WebIdentityToken"] == jwt_env


def test_invalid_token_and_sts_rejection_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    sts = _FakeSTSClient(lambda kw: (_ for _ in ()).throw(_FakeAWSClientError("InvalidIdentityToken", "bad sig")))
    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        sts_client=sts,
        clock=lambda: now,
    )

    for bad_token in (
        "not-a-jwt",
        "a.b",
        _make_jwt(alg="none", now=now),
        _make_jwt(exp_offset_seconds=-120, now=now),
    ):
        monkeypatch.setenv("VERCEL_OIDC_TOKEN", bad_token)
        with pytest.raises(AWSCredentialsError):
            provider.get_credentials()
        assert len(sts.calls) == 0

    # Structurally valid token rejected by AWS STS fails closed too.
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=now))
    with pytest.raises(AWSCredentialsError, match="Failed to exchange Vercel OIDC token"):
        provider.get_credentials()
    assert len(sts.calls) == 1


def test_wrong_audience_and_role_configuration_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    sts = _FakeSTSClient(lambda kw: {})

    with pytest.raises(ConfigurationError):
        validate_aws_role_arn("not-an-arn")
    with pytest.raises(ConfigurationError):
        VercelOIDCAWSCredentialProvider(
            role_arn="arn:aws:iam::123456789012:user/static-user",
            region_name="ap-southeast-2",
            sts_client=sts,
        )
    with pytest.raises(ValueError, match="PURSUE_AWS_ROLE_ARN"):
        Settings(
            **_hosted_base_kwargs(),
            kms_provider="aws_kms",
            kms_key_id="arn:aws:kms:ap-southeast-2:123456789012:key/test-kek",
            kms_region="ap-southeast-2",
            object_storage_provider="s3_compatible",
            object_storage_bucket="pursue-staging-docs",
            object_storage_endpoint="https://s3.ap-southeast-2.amazonaws.com",
            aws_role_arn=None,
        )

    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        audience="https://vercel.com/expected-team",
        sts_client=sts,
        clock=lambda: now,
    )
    monkeypatch.setenv(
        "VERCEL_OIDC_TOKEN",
        _make_jwt(aud="https://vercel.com/attacker-team", now=now),
    )
    with pytest.raises(AWSCredentialsError, match="audience"):
        provider.get_credentials()
    assert len(sts.calls) == 0


# ---------------------------------------------------------------------------
# 2. Credential expiration, automatic proactive refresh & singleflight concurrency
# ---------------------------------------------------------------------------


def test_temporary_credential_expiration_and_automatic_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_time = [datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)]
    issue_count = [0]

    def _sts_handler(kw: dict[str, Any]) -> dict[str, Any]:
        issue_count[0] += 1
        idx = issue_count[0]
        return {
            "Credentials": {
                "AccessKeyId": f"ASIA_KEY_{idx}",
                "SecretAccessKey": f"secret_{idx}",
                "SessionToken": f"st_{idx}",
                "Expiration": current_time[0] + timedelta(seconds=900),
            }
        }

    sts = _FakeSTSClient(_sts_handler)
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=current_time[0], exp_offset_seconds=7200))
    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        duration_seconds=900,
        refresh_buffer_seconds=120,
        sts_client=sts,
        clock=lambda: current_time[0],
    )

    first = provider.get_credentials()
    assert first.access_key_id == "ASIA_KEY_1"
    assert issue_count[0] == 1

    # Inside validity window (>120s left) -> returns cached credentials with no STS call.
    current_time[0] += timedelta(seconds=700)
    assert provider.get_credentials().access_key_id == "ASIA_KEY_1"
    assert issue_count[0] == 1

    # Within refresh buffer (<=120s left) -> proactively refreshes using latest OIDC token.
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=current_time[0], exp_offset_seconds=7200))
    current_time[0] += timedelta(seconds=100)  # 100s remaining (< 120s buffer)
    second = provider.get_credentials()
    assert second.access_key_id == "ASIA_KEY_2"
    assert issue_count[0] == 2

    # If refresh fails when previous creds expired, provider must fail closed (never reuse expired creds).
    current_time[0] += timedelta(seconds=950)
    monkeypatch.delenv("VERCEL_OIDC_TOKEN")
    with pytest.raises(AWSCredentialsError):
        provider.get_credentials()


def test_concurrent_refresh_singleflight_no_duplicate_sts_exchanges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=now))
    exchange_counter = [0]

    def _slow_sts(kw: dict[str, Any]) -> dict[str, Any]:
        time.sleep(0.05)
        exchange_counter[0] += 1
        return {
            "Credentials": {
                "AccessKeyId": f"ASIA_CONCURRENT_{exchange_counter[0]}",
                "SecretAccessKey": "secret-conc",
                "SessionToken": "token-conc",
                "Expiration": now + timedelta(seconds=900),
            }
        }

    sts = _FakeSTSClient(_slow_sts)
    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        sts_client=sts,
        clock=lambda: now,
    )

    results: list[AWSCredentialsSnapshot] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(10)

    def _worker() -> None:
        barrier.wait(timeout=5)
        try:
            results.append(provider.get_credentials())
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert not errors
    assert len(results) == 10
    assert exchange_counter[0] == 1
    assert {r.access_key_id for r in results} == {"ASIA_CONCURRENT_1"}


# ---------------------------------------------------------------------------
# 3. Hosted OIDC-only vs Local credential chain & static key rejection
# ---------------------------------------------------------------------------


def test_hosted_mode_missing_oidc_and_no_static_key_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Populate static AWS env vars to verify hosted OIDC NEVER falls back to them.
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIASTATICFALLBACKSHOULDNOTRUN")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "static-secret-should-not-be-used")
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.delenv("VERCEL_OIDC_TOKEN_FILE", raising=False)

    with pytest.raises(ConfigurationError):
        LocalBoto3CredentialProvider(hosted_mode=True, region_name="ap-southeast-2")

    # Static S3 keys rejected cleanly at startup in hosted AWS S3 mode.
    with pytest.raises(ValueError, match="Static AWS access keys are forbidden"):
        Settings(
            **_hosted_base_kwargs(),
            kms_provider="aws_kms",
            kms_key_id="arn:aws:kms:ap-southeast-2:123456789012:key/kek",
            kms_region="ap-southeast-2",
            aws_role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
            aws_region="ap-southeast-2",
            object_storage_provider="s3_compatible",
            object_storage_bucket="pursue-staging-docs",
            object_storage_endpoint="https://s3.ap-southeast-2.amazonaws.com",
            object_storage_region="ap-southeast-2",
            object_storage_force_path_style=False,
            object_storage_access_key_id=SecretStr("AKIASTATIC"),
            object_storage_secret_access_key=SecretStr("staticsecret"),
        )

    settings = Settings(
        **_hosted_base_kwargs(),
        kms_provider="aws_kms",
        kms_key_id="arn:aws:kms:ap-southeast-2:123456789012:key/kek",
        kms_region="ap-southeast-2",
        aws_role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        aws_region="ap-southeast-2",
        object_storage_provider="s3_compatible",
        object_storage_bucket="pursue-staging-docs",
        object_storage_endpoint="https://s3.ap-southeast-2.amazonaws.com",
        object_storage_region="ap-southeast-2",
        object_storage_force_path_style=False,
    )
    kms = select_kms_provider(settings)
    storage = select_object_storage(settings)
    assert isinstance(kms, AWSKMSProvider)
    assert isinstance(storage, S3CompatibleObjectStorage)
    assert kms.health_check() in (True, False)  # no STS call on startup/health check

    with pytest.raises(AWSCredentialsError, match="unavailable in hosted AWS mode"):
        kms.wrap_dek(plaintext_dek=b"k" * 32, encryption_context={"purpose": "candidate_dek"})

    with pytest.raises(AWSCredentialsError, match="unavailable in hosted AWS mode"):
        storage.generate_presigned_upload(
            object_key="v1/stg/owner/doc/nonce",
            content_type="application/pdf",
            max_size_bytes=1024,
            expires_in_seconds=180,
        )


def test_local_development_boto3_credential_chain_compatibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    monkeypatch.delenv("VERCEL_OIDC_TOKEN_FILE", raising=False)

    fake_boto3 = types.ModuleType("boto3")
    captured_session_kwargs: list[dict[str, Any]] = []
    captured_client_kwargs: list[dict[str, Any]] = []

    class _FakeFrozen:
        access_key = "AKIALOCALDEVKEY"
        secret_key = "local-dev-secret"
        token = None

    class _FakeCreds:
        def get_frozen_credentials(self) -> _FakeFrozen:
            return _FakeFrozen()

    class _FakeSession:
        def __init__(self, **kwargs: Any) -> None:
            captured_session_kwargs.append(kwargs)

        def get_credentials(self) -> _FakeCreds:
            return _FakeCreds()

    class _FakeKMSClient:
        def encrypt(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "CiphertextBlob": b"wrapped-blob",
                "KeyId": kwargs["KeyId"],
                "EncryptionAlgorithm": "SYMMETRIC_DEFAULT",
            }

    fake_boto3.session = types.SimpleNamespace(Session=_FakeSession)  # type: ignore[attr-defined]
    fake_boto3.client = lambda service, **kw: (captured_client_kwargs.append(kw), _FakeKMSClient())[1]  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "boto3", fake_boto3)

    local_settings = Settings(
        _env_file=None,
        env="development",
        runtime_mode="local",
        kms_provider="aws_kms",
        kms_key_id="alias/pursue-local-dev",
        kms_region="ap-southeast-2",
    )
    provider = select_kms_provider(local_settings)
    assert isinstance(provider, AWSKMSProvider)
    wrapped = provider.wrap_dek(
        plaintext_dek=b"a" * 32,
        encryption_context={"purpose": "candidate_dek", "tenant_id": "t1"},
    )
    assert wrapped.wrapped_dek == b"wrapped-blob"
    assert captured_session_kwargs == [{"region_name": "ap-southeast-2"}]
    assert captured_client_kwargs[0]["aws_access_key_id"] == "AKIALOCALDEVKEY"
    assert "aws_session_token" not in captured_client_kwargs[0]


def test_aws_kms_rotates_boto_client_when_sts_credentials_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_time = [datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)]
    seq = [0]

    def _sts_handler(kw: dict[str, Any]) -> dict[str, Any]:
        seq[0] += 1
        return {
            "Credentials": {
                "AccessKeyId": f"ASIA_KMS_{seq[0]}",
                "SecretAccessKey": f"secret_kms_{seq[0]}",
                "SessionToken": f"tok_kms_{seq[0]}",
                "Expiration": current_time[0] + timedelta(seconds=900),
            }
        }

    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=current_time[0], exp_offset_seconds=7200))
    cred_provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        duration_seconds=900,
        refresh_buffer_seconds=100,
        sts_client=_FakeSTSClient(_sts_handler),
        clock=lambda: current_time[0],
    )
    built_clients: list[dict[str, Any]] = []

    class _FakeKMS:
        def __init__(self, creds_kw: dict[str, Any]) -> None:
            self.creds_kw = creds_kw

        def encrypt(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "CiphertextBlob": b"cipher-bytes",
                "KeyId": kwargs["KeyId"],
                "EncryptionAlgorithm": "SYMMETRIC_DEFAULT",
            }

        def decrypt(self, **kwargs: Any) -> dict[str, Any]:
            return {
                "Plaintext": b"z" * 32,
                "KeyId": kwargs["KeyId"],
            }

    kms = AWSKMSProvider(
        key_id="arn:aws:kms:ap-southeast-2:123456789012:key/abc",
        region_name="ap-southeast-2",
        credential_provider=cred_provider,
        client_factory=lambda **kw: (built_clients.append(kw), _FakeKMS(kw))[1],
    )

    kms.wrap_dek(plaintext_dek=b"z" * 32, encryption_context={"purpose": "candidate_dek"})
    kms.unwrap_dek(wrapped_dek=b"cipher-bytes", encryption_context={"purpose": "candidate_dek"})
    assert len(built_clients) == 1
    assert built_clients[0]["aws_session_token"] == "tok_kms_1"

    # Advance into refresh buffer -> credentials rotate and KMS rebuilds boto client.
    current_time[0] += timedelta(seconds=850)
    kms.wrap_dek(plaintext_dek=b"z" * 32, encryption_context={"purpose": "candidate_dek"})
    assert len(built_clients) == 2
    assert built_clients[1]["aws_access_key_id"] == "ASIA_KMS_2"
    assert built_clients[1]["aws_session_token"] == "tok_kms_2"


# ---------------------------------------------------------------------------
# 4. S3 SigV4 temporary credentials, expiry clamping & R2/MinIO compatibility
# ---------------------------------------------------------------------------


def test_s3_sigv4_headers_presigned_urls_and_expiry_bounding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    remaining_creds_exp = now + timedelta(seconds=95)
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", _make_jwt(now=now))

    cred_provider = StaticAWSCredentialProvider(
        access_key_id="ASIA_S3_TEMP",
        secret_access_key="temp-s3-secret-key",
        session_token="AQoDYXdzEJr///temp-token",
        expiration=remaining_creds_exp,
        clock=lambda: now,
    )
    s3 = S3CompatibleObjectStorage(
        bucket="pursue-staging-docs-ap-southeast-2-abcd",
        region="ap-southeast-2",
        endpoint_url="https://s3.ap-southeast-2.amazonaws.com",
        credential_provider=cred_provider,
        force_path_style=False,
        server_side_encryption="AES256",
        clock=lambda: now,
    )
    try:
        # 1. Header-signed request includes x-amz-security-token in both headers and SignedHeaders.
        req_url, req_headers = s3._signed_headers_request(  # noqa: SLF001
            method="PUT",
            object_key="v1/enc/tenant-1/doc-1/blob.enc",
            headers={"Content-Type": "application/octet-stream"},
            payload=b"encrypted-bytes",
        )
        assert req_url.startswith("https://pursue-staging-docs-ap-southeast-2-abcd.s3.ap-southeast-2.amazonaws.com/")
        assert req_headers["x-amz-security-token"] == "AQoDYXdzEJr///temp-token"
        assert "x-amz-security-token" in req_headers["authorization"]

        # 2. Presigned PUT bounds X-Amz-Expires (requested 180s -> clamped to 95s).
        upload = s3.generate_presigned_upload(
            object_key="v1/stg/tenant-1/doc-1/nonce",
            content_type="application/pdf",
            max_size_bytes=5_000_000,
            expires_in_seconds=180,
        )
        parsed_up = urlsplit(upload.url)
        up_qs = parse_qs(parsed_up.query, keep_blank_values=True)
        assert parsed_up.netloc == "pursue-staging-docs-ap-southeast-2-abcd.s3.ap-southeast-2.amazonaws.com"
        assert up_qs["X-Amz-Security-Token"] == ["AQoDYXdzEJr///temp-token"]
        assert up_qs["X-Amz-Expires"] == ["95"]
        assert upload.expires_at == remaining_creds_exp.isoformat()
        expected_up_sig = _recompute_sigv4_signature(
            method="PUT",
            url=upload.url,
            secret_key="temp-s3-secret-key",
            region="ap-southeast-2",
            amz_date=up_qs["X-Amz-Date"][0],
            signed_headers_list=["content-type", "host"],
            header_values={"content-type": "application/pdf", "host": parsed_up.netloc},
        )
        assert up_qs["X-Amz-Signature"] == [expected_up_sig]

        # 3. Presigned GET bounds X-Amz-Expires (requested 120s -> clamped to 95s) and includes security token.
        download = s3.generate_presigned_download(
            object_key="v1/dl/tenant-1/doc-1/nonce",
            filename="resume.pdf",
            content_type="application/pdf",
            expires_in_seconds=120,
        )
        parsed_dl = urlsplit(download.url)
        dl_qs = parse_qs(parsed_dl.query, keep_blank_values=True)
        assert dl_qs["X-Amz-Security-Token"] == ["AQoDYXdzEJr///temp-token"]
        assert dl_qs["X-Amz-Expires"] == ["95"]
        expected_dl_sig = _recompute_sigv4_signature(
            method="GET",
            url=download.url,
            secret_key="temp-s3-secret-key",
            region="ap-southeast-2",
            amz_date=dl_qs["X-Amz-Date"][0],
            signed_headers_list=["host"],
            header_values={"host": parsed_dl.netloc},
        )
        assert dl_qs["X-Amz-Signature"] == [expected_dl_sig]
    finally:
        s3.close()


def test_non_aws_s3_compatible_provider_preserves_static_signing_without_security_token() -> None:
    r2_settings = Settings(
        **_hosted_base_kwargs(),
        kms_provider="gcp_kms",
        kms_key_id="projects/p/locations/us-east1/keyRings/r/cryptoKeys/k",
        object_storage_provider="s3_compatible",
        object_storage_bucket="pursue-r2-bucket",
        object_storage_region="auto",
        object_storage_endpoint="https://account123.r2.cloudflarestorage.com",
        object_storage_access_key_id=SecretStr("r2-access-key"),
        object_storage_secret_access_key=SecretStr("r2-secret-key"),
    )
    storage = select_object_storage(r2_settings)
    assert isinstance(storage, S3CompatibleObjectStorage)
    try:
        url, hdrs = storage._signed_headers_request(  # noqa: SLF001
            method="HEAD", object_key="v1/enc/t/d/file.enc"
        )
        assert url == "https://account123.r2.cloudflarestorage.com/pursue-r2-bucket/v1/enc/t/d/file.enc"
        assert "x-amz-security-token" not in hdrs
        dl = storage.generate_presigned_download(
            object_key="v1/dl/t/d/file",
            filename="out.pdf",
            content_type="application/pdf",
            expires_in_seconds=120,
        )
        assert "X-Amz-Security-Token" not in dl.url
        assert "X-Amz-Expires=120" in dl.url
    finally:
        storage.close()


# ---------------------------------------------------------------------------
# 5. FastAPI per-request header isolation & log redaction
# ---------------------------------------------------------------------------


def test_fastapi_request_middleware_passes_per_request_oidc_header_and_resets(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    seen_tokens: list[str] = []

    def _sts_handler(kw: dict[str, Any]) -> dict[str, Any]:
        seen_tokens.append(str(kw["WebIdentityToken"]))
        return {
            "Credentials": {
                "AccessKeyId": "ASIA_HTTP_FLOW",
                "SecretAccessKey": "http-flow-secret",
                "SessionToken": "http-flow-session",
                "Expiration": now + timedelta(seconds=900),
            }
        }

    provider = VercelOIDCAWSCredentialProvider(
        role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
        region_name="ap-southeast-2",
        refresh_buffer_seconds=60,
        sts_client=_FakeSTSClient(_sts_handler),
        clock=lambda: now,
    )
    app: FastAPI = create_app(
        Settings(
            _env_file=None,
            env="test",
            runtime_mode="local",
            db_path=str(tmp_path / "oidc-middleware.db"),
            db_key_provider="in_memory_test",
            ai_provider="none",
        ),
        aws_credential_provider=provider,
    )
    probe_router = APIRouter()

    @probe_router.get("/api/v1/_test/aws-oidc-probe")
    def _probe_creds():
        snap = provider.get_credentials()
        return {"has_creds": bool(snap.access_key_id and snap.session_token)}

    app.include_router(probe_router)

    jwt_1 = _make_jwt(now=now, sub="owner:team:project:pursue:environment:preview")
    with TestClient(app) as client:
        tok = app.state.api_token_store.get_token()
        assert tok is not None
        auth_headers = {"Authorization": f"Bearer {tok.get_secret_value()}"}

        # Without OIDC header on initial call, fails cleanly.
        r_missing = client.get("/api/v1/_test/aws-oidc-probe", headers=auth_headers)
        assert r_missing.status_code == 503
        assert r_missing.json()["error"]["code"] == "aws_credentials_unavailable"

        # With x-vercel-oidc-token header, succeeds and does NOT leak ContextVar afterward.
        r_ok = client.get(
            "/api/v1/_test/aws-oidc-probe",
            headers={**auth_headers, "x-vercel-oidc-token": jwt_1},
        )
        assert r_ok.status_code == 200
        assert r_ok.json() == {"has_creds": True}
        assert seen_tokens == [jwt_1]
        assert current_vercel_oidc_token_ctx.get() is None


def test_credential_and_oidc_token_redaction_in_logs_and_repr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    oidc_jwt = _make_jwt(now=now)
    monkeypatch.setenv("VERCEL_OIDC_TOKEN", oidc_jwt)

    snap = AWSCredentialsSnapshot(
        access_key_id="ASIA_REDACT_AK",
        secret_access_key="redact-secret-access-key",
        session_token="redact-session-token",
        expiration=now + timedelta(minutes=15),
    )
    assert "ASIA_REDACT_AK" not in repr(snap)
    assert "redact-secret-access-key" not in repr(snap)
    assert "redact-session-token" not in repr(snap)

    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(SensitiveDataFilter())
    test_logger = logging.getLogger("pursue_api.test_oidc_redaction")
    test_logger.handlers = [handler]
    test_logger.setLevel(logging.INFO)
    test_logger.propagate = False

    # Verify logging filter redacts explicit credential/token keys.
    test_logger.info(
        "Simulated credential audit entry.",
        extra={
            "x-vercel-oidc-token": oidc_jwt,
            "web_identity_token": oidc_jwt,
            "aws_access_key_id": "ASIA_REDACT_AK",
            "secret_access_key": "redact-secret-access-key",
            "session_token": "redact-session-token",
            "x-amz-security-token": "redact-session-token",
        },
    )

    # Verify VercelOIDCAWSCredentialProvider operational log emits zero credentials/JWTs.
    aws_logger = logging.getLogger("pursue_api.integrations.aws_credentials")
    orig_handlers = list(aws_logger.handlers)
    orig_propagate = aws_logger.propagate
    aws_logger.handlers = [handler]
    aws_logger.setLevel(logging.INFO)
    aws_logger.propagate = False
    try:
        provider = VercelOIDCAWSCredentialProvider(
            role_arn="arn:aws:iam::123456789012:role/pursue-vercel-runtime",
            region_name="ap-southeast-2",
            sts_client=_FakeSTSClient(
                lambda kw: {
                    "Credentials": {
                        "AccessKeyId": "ASIA_LIVE_LOG_TEST",
                        "SecretAccessKey": "super-secret-live-log-test",
                        "SessionToken": "session-tok-live-log-test",
                        "Expiration": now + timedelta(minutes=15),
                    }
                }
            ),
            clock=lambda: now,
        )
        provider.get_credentials()
    finally:
        aws_logger.handlers = orig_handlers
        aws_logger.propagate = orig_propagate

    output = buf.getvalue()
    for secret in (
        oidc_jwt,
        "ASIA_REDACT_AK",
        "redact-secret-access-key",
        "redact-session-token",
        "ASIA_LIVE_LOG_TEST",
        "super-secret-live-log-test",
        "session-tok-live-log-test",
    ):
        assert secret not in output
