"""Cryptographic JWKS signature and sanitized claim verification for Vercel OIDC tokens."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
import jwt

from pursue_api.core.exceptions import HostedAuthenticationError
from pursue_api.integrations.aws_credentials import VERCEL_OIDC_ISSUER_PATTERN

logger = logging.getLogger("pursue_api.integrations.vercel_oidc_verifier")

_ALLOWED_VERCEL_JWT_ALGS: tuple[str, ...] = ("RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "PS256")
_SUPPORTED_JWK_KTY: frozenset[str] = frozenset({"RSA", "EC", "OKP"})
_ALLOWED_PROJECT_CLAIM_KEYS: tuple[str, ...] = (
    "project",
    "project_id",
    "owner",
    "owner_id",
    "team_id",
    "scope",
    "user_id",
)
_ALLOWED_ENV_CLAIM_KEYS: tuple[str, ...] = (
    "environment",
    "deployment_environment",
    "target_env",
)


@dataclass(frozen=True, slots=True)
class VerifiedVercelOIDCReport:
    """Sanitized claim summary extracted after cryptographic JWKS verification."""

    jwks_verified: bool
    signing_alg: str
    signing_kid: str | None
    issuer: str
    issuer_mode: str
    jwks_uri: str
    audience: str | list[str]
    subject: str
    exp: int
    exp_iso: str
    iat: int | None
    iat_iso: str | None
    nbf: int | None
    nbf_iso: str | None
    observed_lifetime_seconds: int | None
    remaining_seconds: int
    project_claims: dict[str, str]
    environment_claims: dict[str, str]
    configured_audience_matches: bool | None


def _iso_utc(ts: int | float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()


def _validate_vercel_issuer(raw_iss: Any) -> str:
    if not isinstance(raw_iss, str):
        raise HostedAuthenticationError(
            "Vercel OIDC token is missing a string 'iss' claim.",
            code="vercel_oidc_invalid_issuer",
        )
    normalized = raw_iss.strip().rstrip("/")
    if not VERCEL_OIDC_ISSUER_PATTERN.fullmatch(normalized):
        raise HostedAuthenticationError(
            "Vercel OIDC token issuer is outside allowed oidc.vercel.com origins.",
            code="vercel_oidc_invalid_issuer",
        )
    return normalized


def _validate_vercel_jwks_uri(uri: str) -> str:
    parsed = urlparse(uri.strip())
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in ("oidc.vercel.com", "vercel.com"):
        raise HostedAuthenticationError(
            "Vercel OIDC JWKS URI must use https on vercel.com.",
            code="vercel_oidc_jwks_invalid",
            status_code=502,
        )
    return uri.strip()


class VercelOIDCJWKSVerifier:
    """Verifies Vercel OIDC JWT signatures against Vercel's published JWKS without logging tokens."""

    def __init__(
        self,
        *,
        http_client: httpx.Client | None = None,
        jwks_cache_ttl_seconds: int = 300,
        clock_skew_seconds: int = 10,
    ) -> None:
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.Client(timeout=10.0, follow_redirects=False)
        self._cache_ttl = max(30, int(jwks_cache_ttl_seconds))
        self._clock_skew = max(0, int(clock_skew_seconds))
        # Cache keyed by issuer -> (expires_monotonic, jwks_uri, {kid: PyJWK})
        self._cache: dict[str, tuple[float, str, dict[str | None, Any]]] = {}

    def close(self) -> None:
        if self._owns_client:
            self._http_client.close()

    def _fetch_jwks(self, issuer: str) -> tuple[str, dict[str | None, Any]]:
        jwks_uri = f"{issuer}/.well-known/jwks"
        discovery_url = f"{issuer}/.well-known/openid-configuration"
        try:
            disc_resp = self._http_client.get(discovery_url, headers={"Accept": "application/json"})
            if disc_resp.status_code == 200:
                disc_json = disc_resp.json()
                raw_jwks_uri = disc_json.get("jwks_uri") if isinstance(disc_json, dict) else None
                if isinstance(raw_jwks_uri, str) and raw_jwks_uri.strip():
                    jwks_uri = _validate_vercel_jwks_uri(raw_jwks_uri)
        except HostedAuthenticationError:
            raise
        except (httpx.HTTPError, ValueError):
            # Fall back cleanly to standard `{issuer}/.well-known/jwks` if discovery endpoint differs.
            jwks_uri = _validate_vercel_jwks_uri(jwks_uri)

        jwks_uri = _validate_vercel_jwks_uri(jwks_uri)
        try:
            jwks_resp = self._http_client.get(jwks_uri, headers={"Accept": "application/json"})
            jwks_resp.raise_for_status()
            payload = jwks_resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "Failed to fetch Vercel OIDC JWKS document.",
                extra={"issuer": issuer, "error_type": type(exc).__name__},
            )
            raise HostedAuthenticationError(
                "Unable to retrieve Vercel OIDC JWKS signing keys.",
                code="vercel_oidc_jwks_unavailable",
                status_code=502,
            ) from exc

        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list) or not keys:
            raise HostedAuthenticationError(
                "Vercel OIDC JWKS document contained no signing keys.",
                code="vercel_oidc_jwks_unavailable",
                status_code=502,
            )

        parsed_by_kid: dict[str | None, Any] = {}
        for jwk_dict in keys:
            if not isinstance(jwk_dict, dict):
                continue
            use = jwk_dict.get("use")
            if use is not None and use != "sig":
                continue
            kty = jwk_dict.get("kty")
            if not isinstance(kty, str) or kty not in _SUPPORTED_JWK_KTY:
                continue
            try:
                parsed_by_kid[jwk_dict.get("kid")] = jwt.PyJWK.from_dict(jwk_dict)
            except jwt.PyJWTError:
                continue

        if not parsed_by_kid:
            raise HostedAuthenticationError(
                "Vercel OIDC JWKS document contained no valid verification keys.",
                code="vercel_oidc_jwks_unavailable",
                status_code=502,
            )

        self._cache[issuer] = (time.monotonic() + self._cache_ttl, jwks_uri, parsed_by_kid)
        return jwks_uri, parsed_by_kid

    def _resolve_signing_key(self, *, issuer: str, kid: str | None) -> tuple[str, Any]:
        now_mono = time.monotonic()
        cached = self._cache.get(issuer)
        if cached is not None and now_mono < cached[0]:
            jwks_uri, keys = cached[1], cached[2]
            if kid in keys:
                return jwks_uri, keys[kid]

        jwks_uri, keys = self._fetch_jwks(issuer)
        if kid in keys:
            return jwks_uri, keys[kid]
        if kid is None and len(keys) == 1:
            return jwks_uri, next(iter(keys.values()))
        raise HostedAuthenticationError(
            "Unable to match Vercel OIDC signing key ID in published JWKS.",
            code="vercel_oidc_unknown_kid",
        )

    def verify_token(
        self,
        raw_token: str,
        *,
        expected_audience: str | None = None,
    ) -> VerifiedVercelOIDCReport:
        """Verify Vercel OIDC token via published JWKS and return only sanitized claims."""
        cleaned = raw_token.strip()
        if not cleaned or len(cleaned.split(".")) != 3:
            raise HostedAuthenticationError(
                "Request-scoped Vercel OIDC token is missing or malformed.",
                code="vercel_oidc_malformed",
            )

        try:
            header = jwt.get_unverified_header(cleaned)
            unverified_claims = jwt.decode(
                cleaned,
                options={"verify_signature": False, "verify_exp": False},
            )
        except jwt.PyJWTError as exc:
            raise HostedAuthenticationError(
                "Vercel OIDC token header or payload is malformed.",
                code="vercel_oidc_malformed",
            ) from exc

        alg = header.get("alg")
        if not isinstance(alg, str) or alg not in _ALLOWED_VERCEL_JWT_ALGS:
            raise HostedAuthenticationError(
                "Vercel OIDC token uses an unsupported or insecure signing algorithm.",
                code="vercel_oidc_invalid_alg",
            )

        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise HostedAuthenticationError(
                "Vercel OIDC token kid header is invalid.",
                code="vercel_oidc_malformed",
            )

        issuer = _validate_vercel_issuer(
            unverified_claims.get("iss") if isinstance(unverified_claims, dict) else None
        )
        jwks_uri, signing_key = self._resolve_signing_key(issuer=issuer, kid=kid)

        try:
            claims = jwt.decode(
                cleaned,
                key=signing_key.key,
                algorithms=[alg],
                issuer=issuer,
                leeway=self._clock_skew,
                options={
                    "require": ["iss", "sub", "aud", "exp"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_nbf": True,
                    "verify_iss": True,
                    "verify_aud": False,  # Reported explicitly below for claim discovery.
                },
            )
        except jwt.ExpiredSignatureError as exc:
            raise HostedAuthenticationError(
                "Vercel OIDC token has expired.",
                code="vercel_oidc_expired",
            ) from exc
        except jwt.InvalidIssuerError as exc:
            raise HostedAuthenticationError(
                "Vercel OIDC token issuer mismatch.",
                code="vercel_oidc_invalid_issuer",
            ) from exc
        except jwt.PyJWTError as exc:
            raise HostedAuthenticationError(
                "Vercel OIDC JWT signature verification failed.",
                code="vercel_oidc_signature_invalid",
            ) from exc

        raw_aud = claims.get("aud")
        if isinstance(raw_aud, str):
            sanitized_aud: str | list[str] = raw_aud.strip()
        elif isinstance(raw_aud, list) and all(isinstance(x, str) for x in raw_aud):
            sanitized_aud = [x.strip() for x in raw_aud if x.strip()]
        else:
            raise HostedAuthenticationError(
                "Vercel OIDC token contains an invalid 'aud' claim.",
                code="vercel_oidc_invalid_claims",
            )

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise HostedAuthenticationError(
                "Vercel OIDC token is missing a valid 'sub' claim.",
                code="vercel_oidc_invalid_claims",
            )
        subject = subject.strip()

        exp_val = int(claims["exp"])
        raw_iat = claims.get("iat")
        iat_val = int(raw_iat) if isinstance(raw_iat, (int, float)) and not isinstance(raw_iat, bool) else None
        raw_nbf = claims.get("nbf")
        nbf_val = int(raw_nbf) if isinstance(raw_nbf, (int, float)) and not isinstance(raw_nbf, bool) else None
        now_ts = int(datetime.now(timezone.utc).timestamp())

        issuer_mode = "global" if issuer == "https://oidc.vercel.com" else "team"
        project_claims: dict[str, str] = {}
        for key in _ALLOWED_PROJECT_CLAIM_KEYS:
            val = claims.get(key)
            if isinstance(val, str) and val.strip():
                project_claims[key] = val.strip()[:256]

        env_claims: dict[str, str] = {}
        for key in _ALLOWED_ENV_CLAIM_KEYS:
            val = claims.get(key)
            if isinstance(val, str) and val.strip():
                env_claims[key] = val.strip()[:128]

        # Also extract owner/project/environment parsed segments if `sub` uses Vercel format, without inventing unverified fields.
        aud_matches: bool | None = None
        if expected_audience and expected_audience.strip():
            target = expected_audience.strip()
            if isinstance(sanitized_aud, str):
                aud_matches = sanitized_aud == target
            else:
                aud_matches = target in sanitized_aud

        return VerifiedVercelOIDCReport(
            jwks_verified=True,
            signing_alg=alg,
            signing_kid=kid,
            issuer=issuer,
            issuer_mode=issuer_mode,
            jwks_uri=jwks_uri,
            audience=sanitized_aud,
            subject=subject,
            exp=exp_val,
            exp_iso=_iso_utc(exp_val) or "",
            iat=iat_val,
            iat_iso=_iso_utc(iat_val),
            nbf=nbf_val,
            nbf_iso=_iso_utc(nbf_val),
            observed_lifetime_seconds=(exp_val - iat_val) if iat_val is not None else None,
            remaining_seconds=max(0, exp_val - now_ts),
            project_claims=project_claims,
            environment_claims=env_claims,
            configured_audience_matches=aud_matches,
        )
