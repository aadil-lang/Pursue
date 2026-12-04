"""Authenticated local session management routes (status, rotation, invalidation)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from pursue_api.api.routes.profiles import get_owner_id
from pursue_api.api.schemas.auth import LocalSessionStatusResponseSchema
from pursue_api.core.security import LocalSessionTokenManager

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def get_session_token_manager(request: Request) -> LocalSessionTokenManager:
    return request.app.state.session_token_manager


@router.get(
    "/session",
    response_model=LocalSessionStatusResponseSchema,
    summary="Verify local session authentication status without exposing secrets",
)
def get_session_status(
    owner_id: str = Depends(get_owner_id),
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> LocalSessionStatusResponseSchema:
    return LocalSessionStatusResponseSchema(
        authenticated=not manager.is_invalidated,
        status="invalidated" if manager.is_invalidated else "active",
        storage=manager.storage_kind,
        owner_partition=owner_id,
    )


@router.post(
    "/session/rotate",
    response_model=LocalSessionStatusResponseSchema,
    summary="Rotate the local API session token and revoke the previous token",
)
def rotate_local_session_token(
    owner_id: str = Depends(get_owner_id),
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> LocalSessionStatusResponseSchema:
    manager.rotate()
    return LocalSessionStatusResponseSchema(
        authenticated=True,
        status="active",
        storage=manager.storage_kind,
        owner_partition=owner_id,
        rotated=True,
    )


@router.post(
    "/session/invalidate",
    response_model=LocalSessionStatusResponseSchema,
    summary="Invalidate the active local API session token",
)
def invalidate_local_session_token(
    owner_id: str = Depends(get_owner_id),
    manager: LocalSessionTokenManager = Depends(get_session_token_manager),
) -> LocalSessionStatusResponseSchema:
    manager.invalidate()
    return LocalSessionStatusResponseSchema(
        authenticated=False,
        status="invalidated",
        storage=manager.storage_kind,
        owner_partition=owner_id,
        invalidated=True,
    )
