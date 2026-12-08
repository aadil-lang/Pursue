"""Trusted internal tenant principal boundary (server-verified only).

Tenant identity must originate from an authenticated server session, signed
worker payload, or verified internal system context — never from client-supplied
headers such as `X-Owner-ID` or browser query parameters.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pursue_api.core.exceptions import InvalidTenantPrincipalError, MissingTenantContextError

AuthSource = Literal["server_session", "oidc", "worker_job", "internal_system"]

_DISALLOWED_PARTITION_IDS: frozenset[str] = frozenset({"local-default", "default", "null", "none"})

current_tenant_principal_ctx: ContextVar["TrustedTenantPrincipal | None"] = ContextVar(
    "pursue_current_tenant_principal",
    default=None,
)


@contextmanager
def use_trusted_principal(principal: "TrustedTenantPrincipal") -> Iterator["TrustedTenantPrincipal"]:
    """Bind a verified TrustedTenantPrincipal for the duration of a server request or worker job."""
    if not isinstance(principal, TrustedTenantPrincipal) or not principal.issued_by_trusted_boundary:
        raise InvalidTenantPrincipalError(
            "Only a server-verified TrustedTenantPrincipal can be bound to execution context."
        )
    token = current_tenant_principal_ctx.set(principal)
    try:
        yield principal
    finally:
        current_tenant_principal_ctx.reset(token)


def get_current_trusted_principal() -> "TrustedTenantPrincipal | None":
    """Return the active server-verified TrustedTenantPrincipal from context, if any."""
    return current_tenant_principal_ctx.get()


def require_trusted_principal(
    *,
    principal: "TrustedTenantPrincipal | None" = None,
    expected_owner_id: str | None = None,
) -> "TrustedTenantPrincipal":
    """Resolve and verify the active TrustedTenantPrincipal, rejecting forged owner overrides."""
    resolved = principal if principal is not None else current_tenant_principal_ctx.get()
    if (
        not isinstance(resolved, TrustedTenantPrincipal)
        or not resolved.issued_by_trusted_boundary
    ):
        raise MissingTenantContextError(
            "A server-verified TrustedTenantPrincipal is required for hosted tenant persistence."
        )
    if expected_owner_id is not None and expected_owner_id.strip() != str(resolved.tenant_id):
        raise InvalidTenantPrincipalError(
            "Requested owner identifier does not match the server-verified tenant principal."
        )
    return resolved


@dataclass(frozen=True, slots=True)
class TrustedTenantPrincipal:
    """Immutable server-trusted tenant identity passed to PostgreSQL storage boundaries."""

    tenant_id: UUID
    actor_id: str | None = None
    auth_source: AuthSource = "server_session"
    issued_by_trusted_boundary: bool = True

    def __post_init__(self) -> None:
        if not self.issued_by_trusted_boundary:
            raise InvalidTenantPrincipalError(
                "Tenant principal was not issued by a trusted server boundary."
            )
        if not isinstance(self.tenant_id, UUID):
            raise InvalidTenantPrincipalError("tenant_id must be a valid UUID.")
        if self.tenant_id.int == 0:
            raise InvalidTenantPrincipalError("Nil UUID is not a valid tenant identifier.")
        if self.actor_id is not None and not self.actor_id.strip():
            raise InvalidTenantPrincipalError("actor_id cannot be blank when provided.")

    @classmethod
    def from_trusted_uuid(
        cls,
        raw_tenant_id: str | UUID,
        *,
        actor_id: str | None = None,
        auth_source: AuthSource = "server_session",
    ) -> "TrustedTenantPrincipal":
        """Construct a TrustedTenantPrincipal from a verified UUID or UUID string."""
        if isinstance(raw_tenant_id, UUID):
            parsed = raw_tenant_id
        elif isinstance(raw_tenant_id, str):
            cleaned = raw_tenant_id.strip()
            if not cleaned or cleaned.lower() in _DISALLOWED_PARTITION_IDS:
                raise InvalidTenantPrincipalError(
                    "Client partition identifiers such as 'local-default' cannot act as hosted tenant principals."
                )
            try:
                parsed = UUID(cleaned)
            except ValueError as exc:
                raise InvalidTenantPrincipalError(
                    "Tenant identifier must be a valid UUID."
                ) from exc
        else:
            raise InvalidTenantPrincipalError("Tenant identifier must be a UUID.")

        cleaned_actor = actor_id.strip() if isinstance(actor_id, str) else actor_id
        return cls(
            tenant_id=parsed,
            actor_id=cleaned_actor,
            auth_source=auth_source,
            issued_by_trusted_boundary=True,
        )
