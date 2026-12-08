"""Pydantic schemas for local and hosted API session management."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class LocalSessionStatusResponseSchema(BaseModel):
    """Status of the local API bearer session (never exposes session secret)."""

    model_config = ConfigDict(extra="forbid")

    authenticated: bool
    status: Literal["active", "invalidated"]
    storage: Literal["os_keyring", "in_memory", "env"]
    owner_partition: str
    rotated: bool = False
    invalidated: bool = False


class TenantMembershipSchema(BaseModel):
    """Authorized tenant membership available to the authenticated user."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    role: str
    status: str


class HostedSessionStatusResponseSchema(BaseModel):
    """Hosted server-managed cookie session view (never exposes OIDC tokens or session secret)."""

    model_config = ConfigDict(extra="forbid")

    auth_mode: Literal["hosted_oidc"] = "hosted_oidc"
    authenticated: bool
    user_id: str | None = None
    tenant_id: str | None = None
    role: str | None = None
    primary_email: str | None = None
    display_name: str | None = None
    csrf_token: str | None = None
    memberships: list[TenantMembershipSchema] = Field(default_factory=list)
    idle_expires_at: str | None = None
    absolute_expires_at: str | None = None
    rotated: bool = False
    switched: bool = False


class HostedLogoutResponseSchema(BaseModel):
    """Confirmation of server-side hosted session revocation and cookie clearing."""

    model_config = ConfigDict(extra="forbid")

    authenticated: bool = False
    logged_out: bool = True


class SwitchTenantRequestSchema(BaseModel):
    """Request payload to switch active tenant context after membership verification."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID
