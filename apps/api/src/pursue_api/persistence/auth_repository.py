"""PostgreSQL persistence boundary for hosted OIDC states, users, memberships, and sessions."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    ConfigurationError,
    HostedAuthenticationError,
    OIDCAuthenticationError,
    TenantMembershipError,
)
from pursue_api.core.principal import TrustedTenantPrincipal
from pursue_api.integrations.auth.oidc import OIDCIdentityClaims
from pursue_api.persistence.postgres import PostgresStorageBoundary


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _derive_key(master_secret: bytes, info: bytes) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=info,
    )
    return hkdf.derive(master_secret)


@dataclass(frozen=True, slots=True)
class TenantMembershipView:
    tenant_id: UUID
    role: str
    membership_status: str
    tenant_status: str


@dataclass(frozen=True, slots=True)
class HostedSessionContext:
    """Server-verified active session bound to TrustedTenantPrincipal."""

    principal: TrustedTenantPrincipal
    session_id: UUID
    user_id: UUID
    tenant_id: UUID
    membership_role: str
    primary_email: str | None
    display_name: str | None
    csrf_token_sha256: bytes
    csrf_token: str
    idle_expires_at: datetime
    absolute_expires_at: datetime


@dataclass(frozen=True, slots=True)
class IssuedSessionBundle:
    """Returned to HTTP boundary strictly for setting HttpOnly cookie & in-memory CSRF token."""

    raw_session_token: str
    context: HostedSessionContext


@dataclass(frozen=True, slots=True)
class ConsumedOIDCState:
    expected_nonce_sha256: bytes
    code_verifier: str
    redirect_after_login: str
    issuer: str


class PostgresAuthRepository:
    """Stateless PostgreSQL auth repository safe across horizontally scaled Vercel instances."""

    def __init__(
        self,
        *,
        storage: PostgresStorageBoundary,
        session_cookie_secret: str,
        oidc_state_ttl_seconds: int = 600,
        session_idle_timeout_seconds: int = 3600,
        session_absolute_timeout_seconds: int = 43200,
        oidc_auto_provision_tenants: bool = True,
    ) -> None:
        secret_bytes = session_cookie_secret.strip().encode("utf-8")
        if len(secret_bytes) < 32:
            raise ConfigurationError(
                "PURSUE_SESSION_COOKIE_SECRET must be at least 32 characters."
            )
        self._storage = storage
        self._session_hmac_key = _derive_key(secret_bytes, b"pursue-session-token-hmac-v1")
        self._csrf_hmac_key = _derive_key(secret_bytes, b"pursue-csrf-token-hmac-v1")
        self._pkce_aead_key = _derive_key(secret_bytes, b"pursue-oidc-pkce-aead-v1")
        self._oidc_state_ttl_seconds = oidc_state_ttl_seconds
        self._session_idle_timeout_seconds = session_idle_timeout_seconds
        self._session_absolute_timeout_seconds = session_absolute_timeout_seconds
        self._oidc_auto_provision_tenants = oidc_auto_provision_tenants

    @classmethod
    def from_settings(
        cls,
        *,
        storage: PostgresStorageBoundary,
        settings: Settings,
    ) -> "PostgresAuthRepository":
        if settings.session_cookie_secret is None:
            raise ConfigurationError("PURSUE_SESSION_COOKIE_SECRET is not configured.")
        return cls(
            storage=storage,
            session_cookie_secret=settings.session_cookie_secret.get_secret_value(),
            oidc_state_ttl_seconds=settings.oidc_state_ttl_seconds,
            session_idle_timeout_seconds=settings.session_idle_timeout_seconds,
            session_absolute_timeout_seconds=settings.session_absolute_timeout_seconds,
            oidc_auto_provision_tenants=settings.oidc_auto_provision_tenants,
        )

    def _hash_session_token(self, raw_session_token: str) -> bytes:
        return hmac.new(
            self._session_hmac_key,
            raw_session_token.encode("utf-8"),
            hashlib.sha256,
        ).digest()

    def _hash_state_token(self, raw_state: str) -> bytes:
        return hmac.new(
            self._session_hmac_key,
            f"state:{raw_state}".encode("utf-8"),
            hashlib.sha256,
        ).digest()

    def _derive_csrf_token_pair(
        self,
        *,
        session_id: UUID,
        raw_session_token: str,
    ) -> tuple[str, bytes]:
        csrf_token = hmac.new(
            self._csrf_hmac_key,
            f"{session_id}:{raw_session_token}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        csrf_sha256 = hashlib.sha256(csrf_token.encode("ascii")).digest()
        return csrf_token, csrf_sha256

    def verify_csrf_token(self, context: HostedSessionContext, supplied_token: str | None) -> bool:
        if not supplied_token or not supplied_token.strip():
            return False
        candidate_digest = hashlib.sha256(supplied_token.strip().encode("utf-8")).digest()
        return hmac.compare_digest(candidate_digest, context.csrf_token_sha256)

    def create_oidc_auth_state(
        self,
        *,
        code_verifier: str,
        redirect_after_login: str,
        issuer: str,
        now: datetime | None = None,
    ) -> tuple[str, str]:
        """Persist single-use encrypted PKCE state in Postgres; return (raw_state, raw_nonce)."""
        current_time = now or _utc_now()
        expires_at = current_time + timedelta(seconds=self._oidc_state_ttl_seconds)
        raw_state = secrets.token_urlsafe(32)
        raw_nonce = secrets.token_urlsafe(32)
        state_sha256 = self._hash_state_token(raw_state)
        nonce_sha256 = hashlib.sha256(raw_nonce.encode("utf-8")).digest()

        pkce_nonce = os.urandom(12)
        aad = state_sha256 + issuer.encode("utf-8")
        ciphertext = AESGCM(self._pkce_aead_key).encrypt(
            pkce_nonce,
            code_verifier.encode("ascii"),
            aad,
        )

        with self._storage.public_transaction(read_only=False) as conn:
            conn.execute(
                """
                SELECT auth_store_oidc_state(
                    %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    state_sha256,
                    nonce_sha256,
                    ciphertext,
                    pkce_nonce,
                    redirect_after_login,
                    issuer,
                    current_time,
                    expires_at,
                ),
            )
        return raw_state, raw_nonce

    def consume_oidc_auth_state(
        self,
        *,
        raw_state: str,
        expected_issuer: str,
        now: datetime | None = None,
    ) -> ConsumedOIDCState:
        """Atomically consume single-use OIDC state; reject missing, expired, or replayed state."""
        if not raw_state or not raw_state.strip():
            raise OIDCAuthenticationError("Missing OIDC state parameter.")
        current_time = now or _utc_now()
        state_sha256 = self._hash_state_token(raw_state.strip())

        with self._storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM auth_consume_oidc_state(%s, %s)",
                (state_sha256, current_time),
            ).fetchone()

        if row is None:
            raise OIDCAuthenticationError(
                "OIDC authorization state is invalid, expired, or already used.",
                code="oidc_invalid_state",
            )

        nonce_sha256 = row["nonce_sha256"]
        ciphertext = row["code_verifier_ciphertext"]
        pkce_nonce = row["code_verifier_nonce"]
        redirect_after_login = row["redirect_after_login"]
        stored_issuer = row["issuer"]
        if stored_issuer != expected_issuer:
            raise OIDCAuthenticationError("OIDC state issuer mismatch.", code="oidc_invalid_state")

        aad = state_sha256 + stored_issuer.encode("utf-8")
        try:
            code_verifier = AESGCM(self._pkce_aead_key).decrypt(
                bytes(pkce_nonce),
                bytes(ciphertext),
                aad,
            ).decode("ascii")
        except (InvalidTag, UnicodeDecodeError) as exc:
            raise OIDCAuthenticationError("Corrupted PKCE verifier state.") from exc

        return ConsumedOIDCState(
            expected_nonce_sha256=bytes(nonce_sha256),
            code_verifier=code_verifier,
            redirect_after_login=str(redirect_after_login),
            issuer=str(stored_issuer),
        )

    def complete_oidc_login(
        self,
        *,
        claims: OIDCIdentityClaims,
        now: datetime | None = None,
    ) -> IssuedSessionBundle:
        """Resolve OIDC subject -> internal user -> authorized active tenant -> minted server session."""
        current_time = now or _utc_now()
        candidate_user_id = uuid.uuid4()
        candidate_identity_id = uuid.uuid4()
        candidate_tenant_id = uuid.uuid4()
        candidate_membership_id = uuid.uuid4()

        with self._storage.public_transaction(read_only=False) as conn:
            user_row = conn.execute(
                """
                SELECT * FROM auth_resolve_or_provision_oidc_user(
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    candidate_user_id,
                    candidate_identity_id,
                    claims.issuer,
                    claims.subject,
                    claims.email,
                    claims.email_verified,
                    claims.display_name,
                    self._oidc_auto_provision_tenants,
                    candidate_tenant_id,
                    candidate_membership_id,
                    current_time,
                ),
            ).fetchone()
            assert user_row is not None
            user_id = user_row["user_id"]
            user_status = user_row["user_status"]

            if user_status != "active":
                conn.execute(
                    "SELECT auth_record_audit_event(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                    (
                        uuid.uuid4(),
                        None,
                        user_id,
                        None,
                        "oidc_login",
                        "rejected",
                        json.dumps({"reason": "user_disabled"}),
                        current_time,
                    ),
                )
                raise TenantMembershipError(
                    "User account is disabled.",
                    code="user_disabled",
                    status_code=403,
                )

            memberships = self._fetch_memberships_in_conn(conn, user_id)
            active_memberships = [
                m
                for m in memberships
                if m.membership_status == "active" and m.tenant_status == "active"
            ]
            if not active_memberships:
                conn.execute(
                    "SELECT auth_record_audit_event(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                    (
                        uuid.uuid4(),
                        None,
                        user_id,
                        None,
                        "oidc_login",
                        "rejected",
                        json.dumps({"reason": "no_active_tenant_membership"}),
                        current_time,
                    ),
                )
                raise TenantMembershipError(
                    "No active tenant membership is assigned to this account.",
                    code="tenant_membership_required",
                    status_code=403,
                )

            chosen = active_memberships[0]
            bundle = self._mint_session_in_conn(
                conn=conn,
                user_id=user_id,
                tenant_id=chosen.tenant_id,
                membership_role=chosen.role,
                primary_email=claims.email,
                display_name=claims.display_name,
                auth_source="oidc",
                now=current_time,
            )
            conn.execute(
                "SELECT auth_record_audit_event(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                (
                    uuid.uuid4(),
                    chosen.tenant_id,
                    user_id,
                    bundle.context.session_id,
                    "oidc_login",
                    "success",
                    json.dumps({"auth_source": "oidc"}),
                    current_time,
                ),
            )
            return bundle

    def _fetch_memberships_in_conn(self, conn: Any, user_id: UUID) -> list[TenantMembershipView]:
        rows = conn.execute(
            "SELECT * FROM auth_list_user_memberships(%s)",
            (user_id,),
        ).fetchall()
        return [
            TenantMembershipView(
                tenant_id=row["tenant_id"],
                role=row["role"],
                membership_status=row["membership_status"],
                tenant_status=row["tenant_status"],
            )
            for row in rows
        ]

    def list_user_memberships(self, user_id: UUID) -> list[TenantMembershipView]:
        with self._storage.public_transaction(read_only=True) as conn:
            return self._fetch_memberships_in_conn(conn, user_id)

    def _mint_session_in_conn(
        self,
        *,
        conn: Any,
        user_id: UUID,
        tenant_id: UUID,
        membership_role: str,
        primary_email: str | None,
        display_name: str | None,
        auth_source: str,
        now: datetime,
    ) -> IssuedSessionBundle:
        session_id = uuid.uuid4()
        raw_session_token = secrets.token_urlsafe(32)
        session_token_sha256 = self._hash_session_token(raw_session_token)
        csrf_token, csrf_token_sha256 = self._derive_csrf_token_pair(
            session_id=session_id,
            raw_session_token=raw_session_token,
        )
        idle_expires_at = now + timedelta(seconds=self._session_idle_timeout_seconds)
        absolute_expires_at = now + timedelta(seconds=self._session_absolute_timeout_seconds)
        created = conn.execute(
            "SELECT auth_create_session(%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                session_id,
                tenant_id,
                user_id,
                session_token_sha256,
                csrf_token_sha256,
                auth_source,
                now,
                idle_expires_at,
                absolute_expires_at,
            ),
        ).fetchone()
        if not created or not created["auth_create_session"]:
            raise TenantMembershipError(
                "Active tenant membership and user status are required to create a session.",
                code="tenant_membership_forbidden",
                status_code=403,
            )

        effective_idle = min(idle_expires_at, absolute_expires_at)
        principal = TrustedTenantPrincipal.from_trusted_uuid(
            tenant_id,
            actor_id=str(user_id),
            auth_source="oidc" if auth_source == "oidc" else "server_session",
        )
        context = HostedSessionContext(
            principal=principal,
            session_id=session_id,
            user_id=user_id,
            tenant_id=tenant_id,
            membership_role=membership_role,
            primary_email=primary_email,
            display_name=display_name,
            csrf_token_sha256=csrf_token_sha256,
            csrf_token=csrf_token,
            idle_expires_at=effective_idle,
            absolute_expires_at=absolute_expires_at,
        )
        return IssuedSessionBundle(raw_session_token=raw_session_token, context=context)

    def authenticate_session_token(
        self,
        raw_session_token: str | None,
        *,
        now: datetime | None = None,
    ) -> HostedSessionContext:
        """Resolve an opaque cookie session token to an active TrustedTenantPrincipal."""
        if not raw_session_token or not raw_session_token.strip():
            raise HostedAuthenticationError(
                "Hosted authentication cookie is missing.",
                code="authentication_required",
                status_code=401,
            )

        cleaned = raw_session_token.strip()
        current_time = now or _utc_now()
        new_idle = current_time + timedelta(seconds=self._session_idle_timeout_seconds)
        token_sha256 = self._hash_session_token(cleaned)

        with self._storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM auth_resolve_session(%s, %s, %s)",
                (token_sha256, current_time, new_idle),
            ).fetchone()

        if row is None:
            raise HostedAuthenticationError(
                "Hosted session is invalid or unrecognized.",
                code="authentication_required",
                status_code=401,
            )

        session_id = row["session_id"]
        tenant_id = row["tenant_id"]
        user_id = row["user_id"]
        user_status = row["user_status"]
        primary_email = row["primary_email"]
        display_name = row["display_name"]
        membership_role = row["membership_role"]
        membership_status = row["membership_status"]
        tenant_status = row["tenant_status"]
        csrf_token_sha256 = row["csrf_token_sha256"]
        auth_source = row["auth_source"]
        session_status = row["session_status"]
        idle_expires_at = row["idle_expires_at"]
        absolute_expires_at = row["absolute_expires_at"]

        if session_status != "active":
            raise HostedAuthenticationError(
                "Hosted session has been revoked or replaced.",
                code="session_revoked",
                status_code=401,
            )
        if idle_expires_at <= current_time or absolute_expires_at <= current_time:
            raise HostedAuthenticationError(
                "Hosted session has expired.",
                code="session_expired",
                status_code=401,
            )
        if user_status != "active":
            raise TenantMembershipError(
                "Authenticated user account is disabled.",
                code="user_disabled",
                status_code=403,
            )
        if membership_status != "active" or tenant_status != "active":
            raise TenantMembershipError(
                "Active tenant membership is required.",
                code="tenant_membership_forbidden",
                status_code=403,
            )

        csrf_token, _ = self._derive_csrf_token_pair(
            session_id=session_id,
            raw_session_token=cleaned,
        )
        principal = TrustedTenantPrincipal.from_trusted_uuid(
            tenant_id,
            actor_id=str(user_id),
            auth_source="oidc" if auth_source == "oidc" else "server_session",
        )
        return HostedSessionContext(
            principal=principal,
            session_id=session_id,
            user_id=user_id,
            tenant_id=tenant_id,
            membership_role=str(membership_role),
            primary_email=str(primary_email) if primary_email is not None else None,
            display_name=str(display_name) if display_name is not None else None,
            csrf_token_sha256=bytes(csrf_token_sha256),
            csrf_token=csrf_token,
            idle_expires_at=idle_expires_at,
            absolute_expires_at=absolute_expires_at,
        )

    def rotate_session(
        self,
        *,
        current_raw_session_token: str,
        target_tenant_id: UUID | None = None,
        now: datetime | None = None,
    ) -> IssuedSessionBundle:
        """Rotate session token and optionally switch active tenant after verified membership check."""
        current_time = now or _utc_now()
        old_sha256 = self._hash_session_token(current_raw_session_token.strip())
        new_session_id = uuid.uuid4()
        new_raw_token = secrets.token_urlsafe(32)
        new_sha256 = self._hash_session_token(new_raw_token)
        new_csrf_token, new_csrf_sha256 = self._derive_csrf_token_pair(
            session_id=new_session_id,
            raw_session_token=new_raw_token,
        )
        new_idle = current_time + timedelta(seconds=self._session_idle_timeout_seconds)
        new_abs = current_time + timedelta(seconds=self._session_absolute_timeout_seconds)

        with self._storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM auth_rotate_session(%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    old_sha256,
                    new_session_id,
                    new_sha256,
                    new_csrf_sha256,
                    target_tenant_id,
                    current_time,
                    new_idle,
                    new_abs,
                ),
            ).fetchone()

            if row is None or not row["rotated"]:
                reason = row["failure_reason"] if row is not None else "session_not_found"
                if reason == "tenant_membership_forbidden":
                    raise TenantMembershipError(
                        "You do not have active membership in the requested tenant.",
                        code="tenant_membership_forbidden",
                        status_code=403,
                    )
                if reason == "user_disabled":
                    raise TenantMembershipError(
                        "Authenticated user account is disabled.",
                        code="user_disabled",
                        status_code=403,
                    )
                if reason == "session_expired":
                    raise HostedAuthenticationError(
                        "Hosted session has expired.",
                        code="session_expired",
                        status_code=401,
                    )
                raise HostedAuthenticationError(
                    "Hosted session could not be rotated.",
                    code="session_revoked" if reason == "session_revoked" else "authentication_required",
                    status_code=401,
                )

            resolved_session_id = row["session_id"]
            resolved_tenant_id = row["tenant_id"]
            resolved_user_id = row["user_id"]
            conn.execute(
                "SELECT auth_record_audit_event(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                (
                    uuid.uuid4(),
                    resolved_tenant_id,
                    resolved_user_id,
                    resolved_session_id,
                    "tenant_switch" if target_tenant_id is not None else "session_rotate",
                    "success",
                    json.dumps({"switched": target_tenant_id is not None}),
                    current_time,
                ),
            )

        context = self.authenticate_session_token(new_raw_token, now=current_time)
        return IssuedSessionBundle(raw_session_token=new_raw_token, context=context)

    def revoke_session(
        self,
        *,
        raw_session_token: str | None,
        reason: str = "logged_out",
        now: datetime | None = None,
    ) -> bool:
        """Revoke an active server session across all instances."""
        if not raw_session_token or not raw_session_token.strip():
            return False
        current_time = now or _utc_now()
        token_sha256 = self._hash_session_token(raw_session_token.strip())
        with self._storage.public_transaction(read_only=False) as conn:
            row = conn.execute(
                "SELECT * FROM auth_revoke_session(%s, %s, %s)",
                (token_sha256, reason, current_time),
            ).fetchone()
            if row is not None and row["revoked"]:
                session_id = row["session_id"]
                tenant_id = row["tenant_id"]
                user_id = row["user_id"]
                conn.execute(
                    "SELECT auth_record_audit_event(%s, %s, %s, %s, %s, %s, %s::jsonb, %s)",
                    (
                        uuid.uuid4(),
                        tenant_id,
                        user_id,
                        session_id,
                        "logout" if reason == "logged_out" else "session_revoke",
                        "success",
                        "{}",
                        current_time,
                    ),
                )
                return True
        return False
