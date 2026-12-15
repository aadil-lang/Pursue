"""Provider-neutral OIDC Authorization Code + PKCE boundary.

Validates state, nonce, PKCE S256 challenge, issuer, audience, JWK signature,
expiry, and verified identity claims without coupling to a commercial IdP SDK.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
import jwt

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import OIDCAuthenticationError

logger = logging.getLogger(__name__)

_ALLOWED_JWT_ALGORITHMS: tuple[str, ...] = (
    "RS256",
    "RS384",
    "RS512",
    "ES256",
    "ES384",
    "ES512",
    "PS256",
    "EdDSA",
)
_SUPPORTED_JWK_KTY: frozenset[str] = frozenset({"RSA", "EC", "OKP"})


@dataclass(frozen=True, slots=True)
class OIDCProviderConfig:
    """Validated provider-neutral OIDC endpoints and client metadata."""

    provider_name: str
    issuer: str
    client_id: str
    client_secret: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    redirect_uri: str
    scopes: str = "openid email profile"
    clock_skew_seconds: int = 30

    @classmethod
    def from_settings(cls, settings: Settings) -> "OIDCProviderConfig":
        auth_ep, token_ep, jwks_ep = settings.effective_oidc_endpoints()
        if (
            not settings.oidc_issuer
            or not settings.oidc_client_id
            or settings.oidc_client_secret is None
            or not auth_ep
            or not token_ep
            or not jwks_ep
            or not settings.oidc_redirect_uri
        ):
            raise OIDCAuthenticationError(
                "Hosted OIDC provider configuration is incomplete.",
                code="oidc_not_configured",
                status_code=503,
            )
        return cls(
            provider_name=settings.oidc_provider_name,
            issuer=settings.oidc_issuer.strip().rstrip("/"),
            client_id=settings.oidc_client_id.strip(),
            client_secret=settings.oidc_client_secret.get_secret_value(),
            authorization_endpoint=auth_ep,
            token_endpoint=token_ep,
            jwks_uri=jwks_ep,
            redirect_uri=settings.oidc_redirect_uri.strip(),
            scopes=settings.oidc_scopes.strip(),
            clock_skew_seconds=settings.oidc_clock_skew_seconds,
        )


@dataclass(frozen=True, slots=True)
class OIDCIdentityClaims:
    """Server-verified identity claims extracted from a signed OIDC ID token."""

    issuer: str
    subject: str
    email: str | None
    email_verified: bool
    display_name: str | None
    nonce: str


def generate_pkce_verifier() -> str:
    """Generate a high-entropy PKCE code_verifier (RFC 7636)."""
    return secrets.token_urlsafe(64)


def compute_pkce_challenge(code_verifier: str) -> str:
    """Compute the S256 PKCE code_challenge for the given code_verifier."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def sanitize_post_login_redirect(raw_redirect: str | None) -> str:
    """Allow only safe relative internal application paths; reject open redirects."""
    if raw_redirect is None:
        return "/"
    candidate = raw_redirect.strip()
    if not candidate:
        return "/"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in candidate):
        raise OIDCAuthenticationError("Invalid post-login redirect path.", code="invalid_redirect")
    if "\\" in candidate or not candidate.startswith("/") or candidate.startswith("//"):
        raise OIDCAuthenticationError("External or protocol-relative redirects are not permitted.", code="invalid_redirect")
    parsed = urlparse(candidate)
    if parsed.scheme or parsed.netloc:
        raise OIDCAuthenticationError("External redirect URLs are not permitted.", code="invalid_redirect")
    if candidate.startswith("/api/v1/auth/"):
        raise OIDCAuthenticationError("Auth callback loops are not permitted in redirect paths.", code="invalid_redirect")
    return candidate


def build_authorization_url(
    config: OIDCProviderConfig,
    *,
    state: str,
    nonce: str,
    code_challenge: str,
) -> str:
    """Construct the provider authorization redirect URL with Authorization Code + PKCE S256."""
    query = urlencode(
        {
            "response_type": "code",
            "client_id": config.client_id,
            "redirect_uri": config.redirect_uri,
            "scope": config.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
    )
    sep = "&" if "?" in config.authorization_endpoint else "?"
    return f"{config.authorization_endpoint}{sep}{query}"


class OIDCTokenVerifier:
    """Server-side OIDC token exchanger and cryptographic ID token verifier."""

    def __init__(
        self,
        config: OIDCProviderConfig,
        *,
        http_client: httpx.Client | None = None,
        jwks_cache_ttl_seconds: int = 300,
        jwks_failed_fetch_cooldown_seconds: float = 15.0,
    ) -> None:
        self.config = config
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.Client(timeout=10.0, follow_redirects=False)
        self._jwks_cache_ttl_seconds = jwks_cache_ttl_seconds
        self._jwks_failed_fetch_cooldown_seconds = max(0.0, float(jwks_failed_fetch_cooldown_seconds))
        self._jwks_lock = threading.RLock()
        self._jwks_keys_by_kid: dict[str | None, Any] = {}
        self._jwks_expires_at: float = 0.0
        self._last_failed_jwks_fetch_at: float | None = None

    def close(self) -> None:
        if self._owns_client:
            self._http_client.close()

    def exchange_and_verify(
        self,
        *,
        code: str,
        code_verifier: str,
        expected_nonce_sha256: bytes,
    ) -> OIDCIdentityClaims:
        """Exchange authorization code with PKCE verifier and verify the returned ID token."""
        if not code or not code.strip():
            raise OIDCAuthenticationError("Authorization code is missing.")

        token_payload = self._exchange_code_for_tokens(
            code=code.strip(),
            code_verifier=code_verifier,
        )
        raw_id_token = token_payload.get("id_token")
        if not isinstance(raw_id_token, str) or not raw_id_token.strip():
            raise OIDCAuthenticationError("OIDC token response did not include an id_token.")

        return self.verify_id_token(
            raw_id_token=raw_id_token.strip(),
            expected_nonce_sha256=expected_nonce_sha256,
        )

    def _exchange_code_for_tokens(
        self,
        *,
        code: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        try:
            response = self._http_client.post(
                self.config.token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.config.redirect_uri,
                    "client_id": self.config.client_id,
                    "client_secret": self.config.client_secret,
                    "code_verifier": code_verifier,
                },
                headers={"Accept": "application/json"},
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "OIDC token endpoint request failed.",
                extra={"provider": self.config.provider_name},
            )
            raise OIDCAuthenticationError(
                "Unable to complete token exchange with identity provider.",
                code="oidc_token_exchange_failed",
                status_code=502,
            ) from exc

        if response.status_code != 200:
            logger.warning(
                "OIDC token endpoint rejected authorization code exchange.",
                extra={
                    "provider": self.config.provider_name,
                    "status_code": response.status_code,
                },
            )
            raise OIDCAuthenticationError(
                "Identity provider rejected the authorization code exchange.",
                code="oidc_token_exchange_rejected",
                status_code=401,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise OIDCAuthenticationError(
                "Identity provider returned malformed token JSON.",
                code="oidc_token_exchange_failed",
                status_code=502,
            ) from exc

        if not isinstance(payload, dict):
            raise OIDCAuthenticationError(
                "Identity provider returned unexpected token payload.",
                code="oidc_token_exchange_failed",
                status_code=502,
            )
        return payload

    def verify_id_token(
        self,
        *,
        raw_id_token: str,
        expected_nonce_sha256: bytes,
    ) -> OIDCIdentityClaims:
        """Verify ID token header, asymmetric JWK signature, claims, and nonce."""
        try:
            header = jwt.get_unverified_header(raw_id_token)
        except jwt.PyJWTError as exc:
            raise OIDCAuthenticationError("Malformed OIDC ID token header.") from exc

        alg = header.get("alg")
        if not isinstance(alg, str) or alg not in _ALLOWED_JWT_ALGORITHMS:
            raise OIDCAuthenticationError(
                "OIDC ID token uses an unsupported or insecure signing algorithm."
            )

        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise OIDCAuthenticationError("OIDC ID token kid header is invalid.")

        signing_key = self._resolve_signing_key(kid=kid)

        try:
            claims = jwt.decode(
                raw_id_token,
                key=signing_key.key,
                algorithms=[alg],
                audience=self.config.client_id,
                issuer=self.config.issuer,
                leeway=self.config.clock_skew_seconds,
                options={
                    "require": ["iss", "sub", "aud", "exp", "iat"],
                    "verify_signature": True,
                    "verify_exp": True,
                    "verify_iat": True,
                    "verify_iss": True,
                    "verify_aud": True,
                },
            )
        except jwt.ExpiredSignatureError as exc:
            raise OIDCAuthenticationError("OIDC ID token has expired.") from exc
        except jwt.InvalidIssuerError as exc:
            raise OIDCAuthenticationError("OIDC ID token issuer mismatch.") from exc
        except jwt.InvalidAudienceError as exc:
            raise OIDCAuthenticationError("OIDC ID token audience mismatch.") from exc
        except jwt.PyJWTError as exc:
            raise OIDCAuthenticationError("OIDC ID token verification failed.") from exc

        raw_nonce = claims.get("nonce")
        if not isinstance(raw_nonce, str) or not raw_nonce:
            raise OIDCAuthenticationError("OIDC ID token is missing required nonce.")
        actual_nonce_sha256 = hashlib.sha256(raw_nonce.encode("utf-8")).digest()
        if not hmac.compare_digest(actual_nonce_sha256, expected_nonce_sha256):
            raise OIDCAuthenticationError("OIDC ID token nonce mismatch.")

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip() or len(subject.strip()) > 256:
            raise OIDCAuthenticationError("OIDC ID token subject claim is invalid.")

        raw_email = claims.get("email")
        email_verified = claims.get("email_verified")
        normalized_email: str | None = None
        if raw_email is not None:
            if not isinstance(raw_email, str) or not raw_email.strip():
                raise OIDCAuthenticationError("OIDC ID token email claim is invalid.")
            if email_verified is not True:
                raise OIDCAuthenticationError(
                    "Unverified email claims cannot be used for authentication.",
                    code="oidc_unverified_email",
                )
            normalized_email = raw_email.strip().lower()
        elif email_verified is not None and not isinstance(email_verified, bool):
            raise OIDCAuthenticationError("OIDC email_verified claim has invalid type.")

        raw_name = claims.get("name")
        display_name = (
            raw_name.strip()[:120]
            if isinstance(raw_name, str) and raw_name.strip()
            else None
        )

        issuer = str(claims["iss"]).rstrip("/")
        return OIDCIdentityClaims(
            issuer=issuer,
            subject=subject.strip(),
            email=normalized_email,
            email_verified=bool(normalized_email and email_verified is True),
            display_name=display_name,
            nonce=raw_nonce,
        )

    def _lookup_key(self, kid: str | None) -> Any | None:
        if kid is not None:
            return self._jwks_keys_by_kid.get(kid)
        if len(self._jwks_keys_by_kid) == 1:
            return next(iter(self._jwks_keys_by_kid.values()))
        return None

    def _resolve_signing_key(self, *, kid: str | None) -> Any:
        with self._jwks_lock:
            now = time.monotonic()
            if now < self._jwks_expires_at:
                cached = self._lookup_key(kid)
                if cached is not None:
                    return cached

            if (
                self._last_failed_jwks_fetch_at is not None
                and (now - self._last_failed_jwks_fetch_at) < self._jwks_failed_fetch_cooldown_seconds
            ):
                if self._jwks_keys_by_kid:
                    stale = self._lookup_key(kid)
                    if stale is not None:
                        return stale
                raise OIDCAuthenticationError(
                    "Unable to retrieve identity provider signing keys (cooldown active).",
                    code="oidc_jwks_unavailable",
                    status_code=502,
                )

            try:
                self._refresh_jwks()
                self._last_failed_jwks_fetch_at = None
            except OIDCAuthenticationError:
                self._last_failed_jwks_fetch_at = time.monotonic()
                if self._jwks_keys_by_kid:
                    stale = self._lookup_key(kid)
                    if stale is not None:
                        return stale
                raise

            matched = self._lookup_key(kid)
            if matched is not None:
                return matched
            raise OIDCAuthenticationError("Unable to match OIDC signing key in provider JWKS.")

    def _refresh_jwks(self) -> None:
        try:
            response = self._http_client.get(
                self.config.jwks_uri,
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning(
                "Failed to fetch OIDC JWKS document.",
                extra={"provider": self.config.provider_name},
            )
            raise OIDCAuthenticationError(
                "Unable to retrieve identity provider signing keys.",
                code="oidc_jwks_unavailable",
                status_code=502,
            ) from exc

        keys = payload.get("keys") if isinstance(payload, dict) else None
        if not isinstance(keys, list) or not keys:
            raise OIDCAuthenticationError(
                "Identity provider JWKS document contains no signing keys.",
                code="oidc_jwks_unavailable",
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
                jwk_obj = jwt.PyJWK.from_dict(jwk_dict)
            except jwt.PyJWTError:
                continue
            parsed_by_kid[jwk_dict.get("kid")] = jwk_obj

        if not parsed_by_kid:
            raise OIDCAuthenticationError(
                "Identity provider JWKS contains no valid signature keys.",
                code="oidc_jwks_unavailable",
                status_code=502,
            )

        self._jwks_keys_by_kid = parsed_by_kid
        self._jwks_expires_at = time.monotonic() + self._jwks_cache_ttl_seconds
