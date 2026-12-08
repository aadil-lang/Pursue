"""Authenticated local and hosted session management routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.auth import (
    HostedLogoutResponseSchema,
    HostedSessionStatusResponseSchema,
    LocalSessionStatusResponseSchema,
    SwitchTenantRequestSchema,
    TenantMembershipSchema,
)
from pursue_api.core.config import Settings
from pursue_api.core.exceptions import HostedAuthenticationError, OIDCAuthenticationError
from pursue_api.core.security import LocalSessionTokenManager
from pursue_api.integrations.auth import (
    OIDCProviderConfig,
    OIDCTokenVerifier,
    build_authorization_url,
    compute_pkce_challenge,
    generate_pkce_verifier,
    sanitize_post_login_redirect,
)
from pursue_api.persistence.auth_repository import HostedSessionContext, PostgresAuthRepository

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def get_session_token_manager(request: Request) -> LocalSessionTokenManager:
    return request.app.state.session_token_manager


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _get_hosted_auth_repo(request: Request) -> PostgresAuthRepository:
    repo = getattr(request.app.state, "auth_repository", None)
    if repo is None:
        raise HostedAuthenticationError(
            "Hosted session authentication is not configured.",
            code="oidc_not_configured",
            status_code=503,
        )
    return repo


def _get_oidc_config(request: Request) -> OIDCProviderConfig:
    cfg = getattr(request.app.state, "oidc_provider_config", None)
    if cfg is None:
        raise OIDCAuthenticationError(
            "Hosted OIDC provider is not configured.",
            code="oidc_not_configured",
            status_code=503,
        )
    return cfg


def _get_oidc_verifier(request: Request) -> OIDCTokenVerifier:
    verifier = getattr(request.app.state, "oidc_token_verifier", None)
    if verifier is None:
        raise OIDCAuthenticationError(
            "Hosted OIDC verifier is not configured.",
            code="oidc_not_configured",
            status_code=503,
        )
    return verifier


def _is_hosted_mode(request: Request) -> bool:
    return _get_settings(request).runtime_mode == "hosted_postgres"


def _apply_no_store_headers(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    response.headers["Pragma"] = "no-cache"


def _set_session_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    cookie_kwargs: dict[str, object] = {
        "key": settings.effective_session_cookie_name(),
        "value": raw_token,
        "httponly": True,
        "secure": settings.effective_session_cookie_secure(),
        "samesite": settings.session_cookie_samesite,
        "path": "/",
        "max_age": settings.session_absolute_timeout_seconds,
    }
    if settings.session_cookie_domain:
        cookie_kwargs["domain"] = settings.session_cookie_domain
    response.set_cookie(**cookie_kwargs)  # type: ignore[arg-type]


def clear_session_cookie(response: Response, settings: Settings) -> None:
    delete_kwargs: dict[str, object] = {
        "key": settings.effective_session_cookie_name(),
        "httponly": True,
        "secure": settings.effective_session_cookie_secure(),
        "samesite": settings.session_cookie_samesite,
        "path": "/",
    }
    if settings.session_cookie_domain:
        delete_kwargs["domain"] = settings.session_cookie_domain
    response.delete_cookie(**delete_kwargs)  # type: ignore[arg-type]


def _build_hosted_session_response(
    *,
    ctx: HostedSessionContext,
    repo: PostgresAuthRepository,
    rotated: bool = False,
    switched: bool = False,
) -> HostedSessionStatusResponseSchema:
    memberships = repo.list_user_memberships(ctx.user_id)
    return HostedSessionStatusResponseSchema(
        authenticated=True,
        user_id=str(ctx.user_id),
        tenant_id=str(ctx.tenant_id),
        role=ctx.membership_role,
        primary_email=ctx.primary_email,
        display_name=ctx.display_name,
        csrf_token=ctx.csrf_token,
        memberships=[
            TenantMembershipSchema(
                tenant_id=str(m.tenant_id),
                role=m.role,
                status=m.membership_status,
            )
            for m in memberships
            if m.membership_status == "active" and m.tenant_status == "active"
        ],
        idle_expires_at=ctx.idle_expires_at.isoformat(),
        absolute_expires_at=ctx.absolute_expires_at.isoformat(),
        rotated=rotated,
        switched=switched,
    )


@router.get(
    "/login",
    summary="Initiate hosted OIDC Authorization Code + PKCE login redirect",
)
def initiate_oidc_login(
    request: Request,
    next: str | None = Query(default=None, max_length=512),
) -> RedirectResponse:
    if not _is_hosted_mode(request):
        raise HostedAuthenticationError(
            "OIDC login is only active in hosted mode.",
            code="hosted_auth_not_active",
            status_code=404,
        )

    redirect_after_login = sanitize_post_login_redirect(next)
    oidc_config = _get_oidc_config(request)
    auth_repo = _get_hosted_auth_repo(request)

    code_verifier = generate_pkce_verifier()
    code_challenge = compute_pkce_challenge(code_verifier)
    state, nonce = auth_repo.create_oidc_auth_state(
        code_verifier=code_verifier,
        redirect_after_login=redirect_after_login,
        issuer=oidc_config.issuer,
    )
    authorize_url = build_authorization_url(
        oidc_config,
        state=state,
        nonce=nonce,
        code_challenge=code_challenge,
    )
    response = RedirectResponse(url=authorize_url, status_code=302)
    _apply_no_store_headers(response)
    return response


@router.get(
    "/callback",
    summary="Handle hosted OIDC Authorization Code + PKCE callback and mint cookie session",
)
def handle_oidc_callback(
    request: Request,
    code: str | None = Query(default=None, max_length=4096),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=128),
) -> RedirectResponse:
    if not _is_hosted_mode(request):
        raise HostedAuthenticationError(
            "OIDC callback is only active in hosted mode.",
            code="hosted_auth_not_active",
            status_code=404,
        )

    if error:
        logger.warning(
            "Identity provider returned an error on OIDC callback.",
            extra={"provider_error": error[:64]},
        )
        raise OIDCAuthenticationError(
            "Identity provider rejected authentication.",
            code="oidc_provider_error",
            status_code=401,
        )

    settings = _get_settings(request)
    oidc_config = _get_oidc_config(request)
    oidc_verifier = _get_oidc_verifier(request)
    auth_repo = _get_hosted_auth_repo(request)

    consumed = auth_repo.consume_oidc_auth_state(
        raw_state=state or "",
        expected_issuer=oidc_config.issuer,
    )
    claims = oidc_verifier.exchange_and_verify(
        code=code or "",
        code_verifier=consumed.code_verifier,
        expected_nonce_sha256=consumed.expected_nonce_sha256,
    )
    bundle = auth_repo.complete_oidc_login(claims=claims)

    safe_redirect = sanitize_post_login_redirect(consumed.redirect_after_login)
    response = RedirectResponse(url=safe_redirect, status_code=302)
    _set_session_cookie(response, settings, bundle.raw_session_token)
    _apply_no_store_headers(response)
    return response


@router.get(
    "/session",
    response_model=HostedSessionStatusResponseSchema | LocalSessionStatusResponseSchema,
    summary="Inspect active session state without exposing secrets or OIDC tokens",
)
def get_session_status(
    request: Request,
    response: Response,
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> HostedSessionStatusResponseSchema | LocalSessionStatusResponseSchema:
    _apply_no_store_headers(response)
    if _is_hosted_mode(request):
        session_ctx = getattr(request.state, "hosted_session", None)
        if not isinstance(session_ctx, HostedSessionContext):
            raise HostedAuthenticationError("Hosted authentication session is required.")
        auth_repo = _get_hosted_auth_repo(request)
        return _build_hosted_session_response(ctx=session_ctx, repo=auth_repo)

    owner_id = get_owner_id(request, request.headers.get("X-Owner-ID"))
    return LocalSessionStatusResponseSchema(
        authenticated=not manager.is_invalidated,
        status="invalidated" if manager.is_invalidated else "active",
        storage=manager.storage_kind,
        owner_partition=owner_id,
    )


@router.post(
    "/session/rotate",
    response_model=HostedSessionStatusResponseSchema | LocalSessionStatusResponseSchema,
    summary="Rotate the active session credential and revoke the previous session token",
)
def rotate_session_token(
    request: Request,
    response: Response,
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> HostedSessionStatusResponseSchema | LocalSessionStatusResponseSchema:
    _apply_no_store_headers(response)
    if _is_hosted_mode(request):
        settings = _get_settings(request)
        auth_repo = _get_hosted_auth_repo(request)
        raw_cookie = request.cookies.get(settings.effective_session_cookie_name(), "")
        bundle = auth_repo.rotate_session(current_raw_session_token=raw_cookie)
        _set_session_cookie(response, settings, bundle.raw_session_token)
        return _build_hosted_session_response(
            ctx=bundle.context,
            repo=auth_repo,
            rotated=True,
        )

    owner_id = get_owner_id(request, request.headers.get("X-Owner-ID"))
    manager.rotate()
    return LocalSessionStatusResponseSchema(
        authenticated=True,
        status="active",
        storage=manager.storage_kind,
        owner_partition=owner_id,
        rotated=True,
    )


@router.post(
    "/switch-tenant",
    response_model=HostedSessionStatusResponseSchema,
    summary="Switch the active hosted tenant after verifying active membership and rotating session",
)
def switch_active_tenant(
    payload: SwitchTenantRequestSchema,
    request: Request,
    response: Response,
) -> HostedSessionStatusResponseSchema:
    if not _is_hosted_mode(request):
        raise HostedAuthenticationError(
            "Tenant switching is only supported in hosted mode.",
            code="hosted_auth_not_active",
            status_code=404,
        )
    _apply_no_store_headers(response)
    settings = _get_settings(request)
    auth_repo = _get_hosted_auth_repo(request)
    raw_cookie = request.cookies.get(settings.effective_session_cookie_name(), "")
    bundle = auth_repo.rotate_session(
        current_raw_session_token=raw_cookie,
        target_tenant_id=payload.tenant_id,
    )
    _set_session_cookie(response, settings, bundle.raw_session_token)
    return _build_hosted_session_response(
        ctx=bundle.context,
        repo=auth_repo,
        rotated=True,
        switched=True,
    )


@router.post(
    "/logout",
    response_model=HostedLogoutResponseSchema,
    summary="Revoke hosted server session and clear session cookie",
)
def logout_hosted_session(
    request: Request,
    response: Response,
) -> HostedLogoutResponseSchema:
    if not _is_hosted_mode(request):
        raise HostedAuthenticationError(
            "Hosted logout is only supported in hosted mode.",
            code="hosted_auth_not_active",
            status_code=404,
        )
    _apply_no_store_headers(response)
    settings = _get_settings(request)
    auth_repo = _get_hosted_auth_repo(request)
    raw_cookie = request.cookies.get(settings.effective_session_cookie_name())
    auth_repo.revoke_session(raw_session_token=raw_cookie, reason="logged_out")
    clear_session_cookie(response, settings)
    return HostedLogoutResponseSchema(authenticated=False, logged_out=True)


@router.post(
    "/session/invalidate",
    response_model=LocalSessionStatusResponseSchema | HostedLogoutResponseSchema,
    summary="Invalidate the active local or hosted API session",
)
def invalidate_session_token(
    request: Request,
    response: Response,
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> LocalSessionStatusResponseSchema | HostedLogoutResponseSchema:
    _apply_no_store_headers(response)
    if _is_hosted_mode(request):
        settings = _get_settings(request)
        auth_repo = _get_hosted_auth_repo(request)
        raw_cookie = request.cookies.get(settings.effective_session_cookie_name())
        auth_repo.revoke_session(raw_session_token=raw_cookie, reason="revoked")
        clear_session_cookie(response, settings)
        return HostedLogoutResponseSchema(authenticated=False, logged_out=True)

    owner_id = get_owner_id(request, request.headers.get("X-Owner-ID"))
    manager.invalidate()
    return LocalSessionStatusResponseSchema(
        authenticated=False,
        status="invalidated",
        storage=manager.storage_kind,
        owner_partition=owner_id,
        invalidated=True,
    )
