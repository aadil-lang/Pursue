"""Restricted administrative diagnostic endpoint for Vercel OIDC claim verification.

Disabled by default (`PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS=False`) and must remain
disabled in production once staging OIDC claims have been verified.
"""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, Request, Response

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    DomainValidationError,
    HostedAuthenticationError,
    PersistenceError,
    PursueError,
)
from pursue_api.core.security import LocalSessionTokenManager
from pursue_api.integrations.aws_credentials import current_vercel_oidc_token_ctx
from pursue_api.integrations.vercel_oidc_verifier import (
    VercelOIDCJWKSVerifier,
    VerifiedVercelOIDCReport,
)
from pydantic import BaseModel, Field

logger = logging.getLogger("pursue_api.api.routes.internal_diagnostics")

router = APIRouter(prefix="/api/v1/internal/diagnostics", tags=["internal-diagnostics"])


class VercelOIDCDiagnosticResponseSchema(BaseModel):
    """Sanitized Vercel OIDC claims verified against Vercel's published JWKS."""

    jwks_verified: bool
    signing_alg: str
    signing_kid: str | None = None
    issuer: str
    issuer_mode: str
    jwks_uri: str
    audience: str | list[str]
    subject: str
    exp: int
    exp_iso: str
    iat: int | None = None
    iat_iso: str | None = None
    nbf: int | None = None
    nbf_iso: str | None = None
    observed_lifetime_seconds: int | None = None
    remaining_seconds: int
    project_claims: dict[str, str] = Field(default_factory=dict)
    environment_claims: dict[str, str] = Field(default_factory=dict)
    configured_audience_matches: bool | None = None


def _verify_admin_access(request: Request, settings: Settings) -> None:
    """Require explicit authenticated administrative access; fail closed if unconfigured."""
    auth_header = request.headers.get("authorization", "")
    scheme, _, raw_token = auth_header.strip().partition(" ")
    presented = raw_token.strip()

    admin_secret = (
        settings.admin_diagnostics_token.get_secret_value().strip()
        if settings.admin_diagnostics_token is not None
        else ""
    )
    if admin_secret:
        if len(admin_secret) < 24:
            raise PersistenceError(
                "Configured administrative diagnostic secret does not meet minimum strength.",
                code="admin_access_not_configured",
            )
        if scheme.lower() != "bearer" or not presented:
            raise HostedAuthenticationError(
                "Authenticated administrative Bearer token is required.",
                code="unauthorized",
                status_code=401,
            )
        if not hmac.compare_digest(presented.encode("utf-8"), admin_secret.encode("utf-8")):
            raise HostedAuthenticationError(
                "Invalid administrative diagnostic credentials.",
                code="forbidden",
                status_code=403,
            )
        return

    # Fall back ONLY to an explicitly env-configured static operator session token (not random in-memory,
    # and never to regular candidate OIDC user sessions in hosted_postgres mode).
    if settings.runtime_mode in ("vercel_staging", "local"):
        token_manager: LocalSessionTokenManager | None = getattr(
            request.app.state, "session_token_manager", None
        )
        if token_manager is not None and token_manager.storage_kind == "env":
            ok, _ = token_manager.verify_bearer_header(auth_header)
            if ok:
                return
            raise HostedAuthenticationError(
                "Authenticated administrative Bearer token is required.",
                code="unauthorized",
                status_code=401,
            )

    raise PersistenceError(
        "Administrative diagnostic access cannot be established without PURSUE_ADMIN_DIAGNOSTICS_TOKEN or an explicit staging operator token.",
        code="admin_access_not_configured",
    )


def _to_response_schema(report: VerifiedVercelOIDCReport) -> VercelOIDCDiagnosticResponseSchema:
    return VercelOIDCDiagnosticResponseSchema(
        jwks_verified=report.jwks_verified,
        signing_alg=report.signing_alg,
        signing_kid=report.signing_kid,
        issuer=report.issuer,
        issuer_mode=report.issuer_mode,
        jwks_uri=report.jwks_uri,
        audience=report.audience,
        subject=report.subject,
        exp=report.exp,
        exp_iso=report.exp_iso,
        iat=report.iat,
        iat_iso=report.iat_iso,
        nbf=report.nbf,
        nbf_iso=report.nbf_iso,
        observed_lifetime_seconds=report.observed_lifetime_seconds,
        remaining_seconds=report.remaining_seconds,
        project_claims=report.project_claims,
        environment_claims=report.environment_claims,
        configured_audience_matches=report.configured_audience_matches,
    )


@router.get(
    "/vercel-oidc",
    response_model=VercelOIDCDiagnosticResponseSchema,
    summary="Inspect JWKS-verified sanitized Vercel OIDC claims from request header context",
)
async def inspect_vercel_oidc_claims(
    request: Request,
    response: Response,
) -> VercelOIDCDiagnosticResponseSchema:
    settings: Settings = request.app.state.settings
    if not settings.enable_vercel_oidc_diagnostics:
        raise PursueError(
            "not_found",
            "Vercel OIDC diagnostics endpoint is disabled.",
            status_code=404,
        )

    _verify_admin_access(request, settings)

    if request.query_params or await request.body():
        raise PursueError(
            "unsupported_token_input",
            "Tokens or parameters must not be passed in query parameters or request body.",
            status_code=400,
        )

    # Strictly read ONLY the request-scoped Vercel platform header ContextVar (never env vars).
    raw_oidc_token = current_vercel_oidc_token_ctx.get()
    if not raw_oidc_token or not raw_oidc_token.strip():
        raise HostedAuthenticationError(
            "Request-scoped Vercel OIDC header token is absent.",
            code="vercel_oidc_header_missing",
            status_code=401,
        )

    verifier: VercelOIDCJWKSVerifier | None = getattr(
        request.app.state, "vercel_oidc_jwks_verifier", None
    )
    if verifier is None:
        verifier = VercelOIDCJWKSVerifier()
        request.app.state.vercel_oidc_jwks_verifier = verifier

    report = verifier.verify_token(
        raw_oidc_token,
        expected_audience=settings.aws_oidc_audience,
    )
    logger.info(
        "Verified request-scoped Vercel OIDC token claims via JWKS.",
        extra={
            "issuer": report.issuer,
            "issuer_mode": report.issuer_mode,
            "signing_alg": report.signing_alg,
            "signing_kid": report.signing_kid,
            "configured_audience_matches": report.configured_audience_matches,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return _to_response_schema(report)
