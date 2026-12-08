"""Provider-neutral AWS temporary credentials with Vercel OIDC -> STS exchange."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import threading
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlsplit

from pursue_api.core.exceptions import ConfigurationError, PersistenceError

logger = logging.getLogger("pursue_api.integrations.aws_credentials")

AWS_IAM_ROLE_ARN_PATTERN = re.compile(
    r"^arn:aws(?:-[a-z]+)?:iam::[0-9]{12}:role/[a-zA-Z0-9+=,.@_-]+(?:/[a-zA-Z0-9+=,.@_-]+)*$"
)
VERCEL_OIDC_ISSUER_PATTERN = re.compile(
    r"^https://oidc\.vercel\.com(?:/[a-zA-Z0-9._-]+)?$"
)
_MAX_OIDC_TOKEN_FILE_BYTES = 16 * 1024
_DEFAULT_OIDC_CLOCK_SKEW_SECONDS = 5

# Per-request ContextVar set by FastAPI middleware from Vercel's `x-vercel-oidc-token` header.
# Never cache OIDC tokens at module startup because Vercel rotates them per invocation.
current_vercel_oidc_token_ctx: ContextVar[str | None] = ContextVar(
    "pursue_vercel_oidc_token", default=None
)


class AWSCredentialsError(PersistenceError):
    """Raised when AWS temporary credentials or OIDC exchange fail closed."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "aws_credentials_unavailable",
    ) -> None:
        super().__init__(message, code=code)


@dataclass(frozen=True, slots=True)
class AWSCredentialsSnapshot:
    """Immutable AWS credential tuple used by KMS and S3 SigV4 signers."""

    access_key_id: str
    secret_access_key: str
    session_token: str | None = None
    expiration: datetime | None = None

    def __repr__(self) -> str:
        exp_str = self.expiration.isoformat() if self.expiration is not None else "none"
        return (
            "AWSCredentialsSnapshot("
            f"access_key_id='[REDACTED]', "
            f"secret_access_key='[REDACTED]', "
            f"session_token={'[REDACTED]' if self.session_token else 'None'}, "
            f"expiration='{exp_str}')"
        )

    def __str__(self) -> str:
        return self.__repr__()

    def is_expired(self, *, now: datetime | None = None) -> bool:
        if self.expiration is None:
            return False
        current = now or datetime.now(timezone.utc)
        exp_utc = (
            self.expiration.replace(tzinfo=timezone.utc)
            if self.expiration.tzinfo is None
            else self.expiration.astimezone(timezone.utc)
        )
        return current >= exp_utc

    def needs_refresh(
        self,
        *,
        buffer_seconds: int = 300,
        now: datetime | None = None,
    ) -> bool:
        if self.expiration is None:
            return False
        current = now or datetime.now(timezone.utc)
        exp_utc = (
            self.expiration.replace(tzinfo=timezone.utc)
            if self.expiration.tzinfo is None
            else self.expiration.astimezone(timezone.utc)
        )
        return (current + timedelta(seconds=max(0, int(buffer_seconds)))) >= exp_utc


@runtime_checkable
class AWSCredentialProvider(Protocol):
    """Abstraction providing valid AWS credentials without hardcoding auth mechanism."""

    def get_credentials(self) -> AWSCredentialsSnapshot:
        """Return valid credentials, refreshing temporary credentials if needed."""

    def invalidate(self) -> None:
        """Clear any cached temporary credentials."""


def is_aws_s3_endpoint(endpoint_url: str | None) -> bool:
    """Return True when an S3-compatible endpoint targets AWS S3 rather than R2/MinIO."""
    if not endpoint_url or not endpoint_url.strip():
        return False
    parsed = urlsplit(endpoint_url.strip())
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False
    return (
        host == "amazonaws.com"
        or host.endswith(".amazonaws.com")
        or host.endswith(".amazonaws.com.cn")
    )


def validate_aws_role_arn(role_arn: str) -> str:
    """Validate an AWS IAM Role ARN format strictly."""
    cleaned = role_arn.strip()
    if not cleaned or not AWS_IAM_ROLE_ARN_PATTERN.fullmatch(cleaned):
        raise ConfigurationError(
            "PURSUE_AWS_ROLE_ARN must be a valid AWS IAM role ARN "
            "(for example 'arn:aws:iam::123456789012:role/pursue-vercel-runtime')."
        )
    return cleaned


def _decode_jwt_segment(segment: str) -> dict[str, Any]:
    if not segment:
        raise AWSCredentialsError("Vercel OIDC token is malformed.")
    padded = segment + ("=" * ((4 - len(segment) % 4) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise AWSCredentialsError("Vercel OIDC token payload is invalid.") from exc
    if not isinstance(parsed, dict):
        raise AWSCredentialsError("Vercel OIDC token payload must be a JSON object.")
    return parsed


def validate_vercel_oidc_jwt(
    token: str,
    *,
    expected_audience: str | None = None,
    now: datetime | None = None,
    clock_skew_seconds: int = _DEFAULT_OIDC_CLOCK_SKEW_SECONDS,
) -> dict[str, Any]:
    """Validate structural claims, expiry, and optional audience of a Vercel OIDC JWT.

    Signature verification is performed server-side by AWS STS `AssumeRoleWithWebIdentity`
    against the configured AWS IAM OIDC Identity Provider JWKS.
    """
    cleaned = token.strip()
    parts = cleaned.split(".")
    if len(parts) != 3 or any(not part for part in parts):
        raise AWSCredentialsError("Vercel OIDC token is not a valid JWT.")

    header = _decode_jwt_segment(parts[0])
    alg = str(header.get("alg") or "").strip()
    if not alg or alg.lower() == "none":
        raise AWSCredentialsError("Vercel OIDC token uses a disallowed signature algorithm.")

    claims = _decode_jwt_segment(parts[1])
    raw_iss = claims.get("iss")
    if not isinstance(raw_iss, str) or not VERCEL_OIDC_ISSUER_PATTERN.fullmatch(
        raw_iss.strip().rstrip("/")
    ):
        raise AWSCredentialsError(
            "Vercel OIDC token issuer is invalid or not an allowed Vercel OIDC issuer."
        )

    raw_exp = claims.get("exp")
    if not isinstance(raw_exp, (int, float)) or isinstance(raw_exp, bool):
        raise AWSCredentialsError("Vercel OIDC token is missing a numeric 'exp' claim.")

    current_ts = (now or datetime.now(timezone.utc)).timestamp()
    if float(raw_exp) <= (current_ts - max(0, int(clock_skew_seconds))):
        raise AWSCredentialsError("Vercel OIDC token has expired.")

    raw_nbf = claims.get("nbf")
    if raw_nbf is not None:
        if not isinstance(raw_nbf, (int, float)) or isinstance(raw_nbf, bool):
            raise AWSCredentialsError("Vercel OIDC token contains an invalid 'nbf' claim.")
        if float(raw_nbf) > (current_ts + max(0, int(clock_skew_seconds))):
            raise AWSCredentialsError("Vercel OIDC token is not yet valid.")

    if expected_audience is not None and expected_audience.strip():
        target_aud = expected_audience.strip()
        raw_aud = claims.get("aud")
        if isinstance(raw_aud, str):
            matched = raw_aud.strip() == target_aud
        elif isinstance(raw_aud, list):
            matched = target_aud in {str(item).strip() for item in raw_aud}
        else:
            matched = False
        if not matched:
            raise AWSCredentialsError(
                "Vercel OIDC token audience does not match configured PURSUE_AWS_OIDC_AUDIENCE."
            )

    return claims


def resolve_vercel_oidc_token(
    *,
    token_header: str = "x-vercel-oidc-token",
    token_env_var: str = "VERCEL_OIDC_TOKEN",
    token_file_env_var: str = "VERCEL_OIDC_TOKEN_FILE",
) -> tuple[str, Literal["header", "file", "env"]]:
    """Resolve the active Vercel OIDC JWT without caching across invocations.

    Resolution follows Vercel's documented precedence:
    1. Active request header (`x-vercel-oidc-token` via ContextVar) for Vercel Functions.
    2. `VERCEL_OIDC_TOKEN_FILE` for Vercel runtime token files.
    3. `VERCEL_OIDC_TOKEN` environment variable (builds / local `vercel env pull`).
    """
    _ = token_header  # Header name is configured on HTTP middleware capturing context.
    ctx_token = current_vercel_oidc_token_ctx.get()
    if isinstance(ctx_token, str) and ctx_token.strip():
        return ctx_token.strip(), "header"

    file_env_name = token_file_env_var.strip() or "VERCEL_OIDC_TOKEN_FILE"
    token_file = os.environ.get(file_env_name, "").strip()
    if token_file:
        path = Path(token_file)
        try:
            if path.is_file() and path.stat().st_size <= _MAX_OIDC_TOKEN_FILE_BYTES:
                content = path.read_text(encoding="utf-8").strip()
                if content:
                    return content, "file"
        except OSError as exc:
            raise AWSCredentialsError(
                "Configured Vercel OIDC token file could not be read."
            ) from exc

    env_name = token_env_var.strip() or "VERCEL_OIDC_TOKEN"
    env_token = os.environ.get(env_name, "").strip()
    if env_token:
        return env_token, "env"

    raise AWSCredentialsError(
        "Vercel OIDC identity token is unavailable in hosted AWS mode."
    )


class StaticAWSCredentialProvider:
    """Static credential adapter for non-AWS S3-compatible providers (R2/MinIO/SeaweedFS)."""

    def __init__(
        self,
        *,
        access_key_id: str,
        secret_access_key: str,
        session_token: str | None = None,
        expiration: datetime | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        ak = access_key_id.strip()
        sk = secret_access_key.strip()
        if not ak or not sk:
            raise ConfigurationError(
                "Static S3-compatible credentials require both access_key_id and secret_access_key."
            )
        st = session_token.strip() if isinstance(session_token, str) and session_token.strip() else None
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._snapshot = AWSCredentialsSnapshot(
            access_key_id=ak,
            secret_access_key=sk,
            session_token=st,
            expiration=expiration,
        )

    def get_credentials(self) -> AWSCredentialsSnapshot:
        if self._snapshot.is_expired(now=self._clock()):
            raise AWSCredentialsError("Configured static AWS session credentials have expired.")
        return self._snapshot

    def invalidate(self) -> None:
        return None


class LocalBoto3CredentialProvider:
    """Local-development AWS credential chain provider (profiles, env vars, SSO).

    Strictly forbidden in hosted deployments so hosted AWS never falls back to static keys.
    """

    def __init__(
        self,
        *,
        hosted_mode: bool,
        region_name: str | None = None,
        profile_name: str | None = None,
    ) -> None:
        if hosted_mode:
            raise ConfigurationError(
                "Local boto3 credential-chain fallback is forbidden in hosted AWS mode."
            )
        self._region_name = (
            region_name.strip() if isinstance(region_name, str) and region_name.strip() else None
        )
        self._profile_name = (
            profile_name.strip()
            if isinstance(profile_name, str) and profile_name.strip()
            else None
        )

    def get_credentials(self) -> AWSCredentialsSnapshot:
        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ConfigurationError(
                "boto3 package is required to resolve local AWS credentials."
            ) from exc

        session_kwargs: dict[str, Any] = {}
        if self._region_name:
            session_kwargs["region_name"] = self._region_name
        if self._profile_name:
            session_kwargs["profile_name"] = self._profile_name

        session = boto3.session.Session(**session_kwargs)
        creds = session.get_credentials()
        if creds is None:
            raise AWSCredentialsError(
                "No local AWS credentials found in standard boto3 credential chain."
            )
        frozen = creds.get_frozen_credentials()
        if not getattr(frozen, "access_key", None) or not getattr(frozen, "secret_key", None):
            raise AWSCredentialsError(
                "Resolved local AWS credentials are incomplete."
            )
        return AWSCredentialsSnapshot(
            access_key_id=str(frozen.access_key),
            secret_access_key=str(frozen.secret_key),
            session_token=str(frozen.token) if getattr(frozen, "token", None) else None,
            expiration=None,
        )

    def invalidate(self) -> None:
        return None


class VercelOIDCAWSCredentialProvider:
    """Thread-safe temporary AWS STS credentials via Vercel OIDC `AssumeRoleWithWebIdentity`."""

    def __init__(
        self,
        *,
        role_arn: str,
        region_name: str,
        audience: str | None = None,
        token_header: str = "x-vercel-oidc-token",
        token_env_var: str = "VERCEL_OIDC_TOKEN",
        duration_seconds: int = 900,
        refresh_buffer_seconds: int = 300,
        sts_client: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        session_name_prefix: str = "pursue-vercel-oidc",
    ) -> None:
        self._role_arn = validate_aws_role_arn(role_arn)
        cleaned_region = region_name.strip() if isinstance(region_name, str) else ""
        if not cleaned_region:
            raise ConfigurationError("PURSUE_AWS_REGION is required for Vercel OIDC AWS STS.")
        self._region_name = cleaned_region
        self._audience = (
            audience.strip() if isinstance(audience, str) and audience.strip() else None
        )
        self._token_header = token_header.strip() or "x-vercel-oidc-token"
        self._token_env_var = token_env_var.strip() or "VERCEL_OIDC_TOKEN"
        duration = int(duration_seconds)
        if duration < 900 or duration > 43200:
            raise ConfigurationError(
                "PURSUE_AWS_STS_DURATION_SECONDS must be between 900 and 43200 seconds."
            )
        buf = int(refresh_buffer_seconds)
        if buf < 0 or buf >= duration:
            raise ConfigurationError(
                "PURSUE_AWS_OIDC_REFRESH_BUFFER_SECONDS must be non-negative and less than STS duration."
            )
        self._duration_seconds = duration
        self._refresh_buffer_seconds = buf
        self._sts_client = sts_client
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        safe_prefix = re.sub(r"[^a-zA-Z0-9+=,.@-]", "-", session_name_prefix).strip("-")
        self._session_name_prefix = (safe_prefix or "pursue-oidc")[:32]
        self._lock = threading.RLock()
        self._cached: AWSCredentialsSnapshot | None = None

    @property
    def role_arn(self) -> str:
        return self._role_arn

    @property
    def region_name(self) -> str:
        return self._region_name

    @property
    def audience(self) -> str | None:
        return self._audience

    def invalidate(self) -> None:
        with self._lock:
            self._cached = None

    def _get_sts_client(self) -> Any:
        if self._sts_client is not None:
            return self._sts_client
        try:
            import boto3  # type: ignore[import-not-found]
            from botocore import UNSIGNED  # type: ignore[import-not-found]
            from botocore.config import Config  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ConfigurationError(
                "boto3 package is required for AWS STS OIDC credential exchange."
            ) from exc

        # Explicitly force UNSIGNED STS client so botocore NEVER looks up static env keys or IMDS.
        self._sts_client = boto3.client(
            "sts",
            region_name=self._region_name,
            config=Config(signature_version=UNSIGNED),
        )
        return self._sts_client

    def _exchange_token(self, now: datetime) -> AWSCredentialsSnapshot:
        oidc_token, token_source = resolve_vercel_oidc_token(
            token_header=self._token_header,
            token_env_var=self._token_env_var,
        )
        validate_vercel_oidc_jwt(
            oidc_token,
            expected_audience=self._audience,
            now=now,
        )
        sts = self._get_sts_client()
        session_name = f"{self._session_name_prefix}-{uuid.uuid4().hex[:12]}"[:64]
        try:
            resp = sts.assume_role_with_web_identity(
                RoleArn=self._role_arn,
                RoleSessionName=session_name,
                WebIdentityToken=oidc_token,
                DurationSeconds=self._duration_seconds,
            )
        except Exception as exc:
            err_code = ""
            raw_resp = getattr(exc, "response", None)
            if isinstance(raw_resp, dict):
                err_code = str(raw_resp.get("Error", {}).get("Code", ""))
            logger.error(
                "AWS STS AssumeRoleWithWebIdentity failed.",
                extra={
                    "region": self._region_name,
                    "token_source": token_source,
                    "error_type": type(exc).__name__,
                    "aws_error_code": err_code or "unknown",
                },
            )
            raise AWSCredentialsError(
                "Failed to exchange Vercel OIDC token for temporary AWS credentials."
            ) from exc

        creds = resp.get("Credentials") if isinstance(resp, dict) else None
        if not isinstance(creds, dict):
            raise AWSCredentialsError(
                "AWS STS AssumeRoleWithWebIdentity response omitted temporary credentials."
            )

        access_key_id = str(creds.get("AccessKeyId") or "").strip()
        secret_access_key = str(creds.get("SecretAccessKey") or "").strip()
        session_token = str(creds.get("SessionToken") or "").strip()
        raw_exp = creds.get("Expiration")
        if not access_key_id or not secret_access_key or not session_token:
            raise AWSCredentialsError(
                "AWS STS returned incomplete temporary credential fields."
            )

        expiration = self._parse_expiration(raw_exp)
        if expiration <= now:
            raise AWSCredentialsError(
                "AWS STS returned already-expired temporary credentials."
            )

        logger.info(
            "Acquired temporary AWS STS credentials via Vercel OIDC.",
            extra={
                "region": self._region_name,
                "token_source": token_source,
                "expires_at": expiration.isoformat(),
            },
        )
        return AWSCredentialsSnapshot(
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            session_token=session_token,
            expiration=expiration,
        )

    @staticmethod
    def _parse_expiration(raw_exp: Any) -> datetime:
        if isinstance(raw_exp, datetime):
            return (
                raw_exp.replace(tzinfo=timezone.utc)
                if raw_exp.tzinfo is None
                else raw_exp.astimezone(timezone.utc)
            )
        if isinstance(raw_exp, str) and raw_exp.strip():
            normalized = raw_exp.strip().replace("Z", "+00:00")
            try:
                parsed = datetime.fromisoformat(normalized)
            except ValueError as exc:
                raise AWSCredentialsError(
                    "AWS STS returned an unparseable credential expiration timestamp."
                ) from exc
            return (
                parsed.replace(tzinfo=timezone.utc)
                if parsed.tzinfo is None
                else parsed.astimezone(timezone.utc)
            )
        raise AWSCredentialsError("AWS STS response omitted credential Expiration.")

    def get_credentials(self) -> AWSCredentialsSnapshot:
        now = self._clock()
        cached = self._cached
        if cached is not None and not cached.needs_refresh(
            buffer_seconds=self._refresh_buffer_seconds, now=now
        ):
            return cached

        with self._lock:
            now_locked = self._clock()
            cached = self._cached
            if cached is not None and not cached.needs_refresh(
                buffer_seconds=self._refresh_buffer_seconds, now=now_locked
            ):
                return cached
            try:
                refreshed = self._exchange_token(now_locked)
            except Exception:
                # Fail closed: never return expired or unrefreshed stale credentials after an auth/STS error.
                self._cached = None
                raise
            self._cached = refreshed
            return refreshed
