"""Shared, serverless-safe distributed API rate limiting without raw IP persistence."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Protocol

from starlette.requests import Request

from pursue_api.core.config import Settings
from pursue_api.persistence.postgres import PostgresStorageBoundary

logger = logging.getLogger("pursue_api.core.rate_limit")

RateLimitClass = Literal["auth", "ai_generation", "documents", "workflows"]


class RateLimitBackendUnavailableError(RuntimeError):
    """Raised when the shared rate-limit backend is unreachable or errors."""


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    endpoint_class: RateLimitClass
    limit: int
    window_seconds: int


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    endpoint_class: RateLimitClass
    limit: int
    current_count: int
    remaining: int
    reset_epoch_seconds: int
    retry_after_seconds: int


class RateLimitBackend(Protocol):
    """Provider-neutral rate-limit counter store."""

    def consume(
        self,
        *,
        bucket_key: str,
        endpoint_class: RateLimitClass,
        window_seconds: int,
        limit: int,
        now: datetime | None = None,
    ) -> RateLimitDecision: ...


class PostgresRateLimitBackend:
    """PostgreSQL-backed fixed-window counter safe across serverless Vercel instances."""

    def __init__(self, storage: PostgresStorageBoundary) -> None:
        self._storage = storage

    def consume(
        self,
        *,
        bucket_key: str,
        endpoint_class: RateLimitClass,
        window_seconds: int,
        limit: int,
        now: datetime | None = None,
    ) -> RateLimitDecision:
        current = now or datetime.now(timezone.utc)
        try:
            with self._storage.public_transaction(read_only=False) as conn:
                row = conn.execute(
                    "SELECT * FROM pub_consume_rate_limit(%s, %s, %s, %s, %s);",
                    (bucket_key, endpoint_class, int(window_seconds), int(limit), current),
                ).fetchone()
        except Exception as exc:
            logger.error(
                "PostgreSQL rate-limit backend unavailable.",
                extra={"endpoint_class": endpoint_class, "error_type": type(exc).__name__},
            )
            raise RateLimitBackendUnavailableError(
                "Shared rate-limit storage is temporarily unavailable."
            ) from exc

        if row is None:
            raise RateLimitBackendUnavailableError(
                "Rate-limit backend returned empty result."
            )

        allowed = bool(row["allowed"])
        count = int(row["current_count"])
        reset_at: datetime = row["reset_at"]
        retry_after = int(row["retry_after_seconds"])
        return RateLimitDecision(
            allowed=allowed,
            endpoint_class=endpoint_class,
            limit=int(limit),
            current_count=count,
            remaining=max(0, int(limit) - count),
            reset_epoch_seconds=int(reset_at.timestamp()),
            retry_after_seconds=retry_after,
        )


class InMemoryRateLimitBackend:
    """Process-local backend strictly for single-machine local SQLite mode."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, tuple[int, datetime]] = {}

    def consume(
        self,
        *,
        bucket_key: str,
        endpoint_class: RateLimitClass,
        window_seconds: int,
        limit: int,
        now: datetime | None = None,
    ) -> RateLimitDecision:
        current = now or datetime.now(timezone.utc)
        with self._lock:
            entry = self._buckets.get(bucket_key)
            if entry is None or entry[1] <= current:
                expires = current + timedelta(seconds=window_seconds)
                count = 1
            else:
                count = entry[0] + 1
                expires = entry[1]
            self._buckets[bucket_key] = (count, expires)
            if len(self._buckets) > 4096:
                expired_keys = [k for k, (_, exp) in self._buckets.items() if exp <= current]
                for k in expired_keys[:1024]:
                    self._buckets.pop(k, None)

        allowed = count <= limit
        retry_after = 0 if allowed else max(1, int((expires - current).total_seconds()))
        return RateLimitDecision(
            allowed=allowed,
            endpoint_class=endpoint_class,
            limit=limit,
            current_count=count,
            remaining=max(0, limit - count),
            reset_epoch_seconds=int(expires.timestamp()),
            retry_after_seconds=retry_after,
        )


def classify_rate_limited_request(method: str, path: str) -> RateLimitClass | None:
    """Classify protected endpoints needing distributed rate limiting."""
    upper_method = method.upper()
    if upper_method == "OPTIONS":
        return None
    if path in ("/health", "/api/v1/health", "/api/v1/workflows/cron/tick"):
        return None
    if path.startswith("/api/v1/auth/") and path != "/api/v1/auth/session":
        return "auth"
    if path.startswith("/api/v1/account/"):
        return "auth"
    if path.startswith("/api/v1/internal/diagnostics/"):
        return "auth"
    if upper_method == "POST" and (
        path.startswith("/api/v1/ai/")
        or "/ai/" in path
    ):
        return "ai_generation"
    if (
        path == "/api/v1/documents"
        or path.startswith("/api/v1/documents/")
        or path == "/api/v1/resumes/extract"
    ):
        return "documents"
    if upper_method == "POST" and (
        path.startswith("/api/v1/workflows")
        or (path.startswith("/api/v1/discovery/sources/") and path.endswith("/crawl"))
        or path == "/api/v1/coordinator/discovery/run"
        or (
            path.startswith("/api/v1/coordinator/profiles/")
            and path.endswith("/action-queue/refresh")
        )
    ):
        return "workflows"
    return None


def extract_client_ip(request: Request, *, trust_proxy_headers: bool) -> str:
    """Extract client IP cleanly for hashed rate-limit keying without trusting X-Owner-ID."""
    if trust_proxy_headers:
        vercel_ip = (request.headers.get("x-vercel-forwarded-for") or "").strip()
        if vercel_ip:
            return vercel_ip.split(",")[0].strip()
        forwarded = (request.headers.get("x-forwarded-for") or "").strip()
        if forwarded:
            return forwarded.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class DistributedRateLimiter:
    """Coordinates endpoint-class rules and hashed key derivation across instances."""

    def __init__(
        self,
        *,
        backend: RateLimitBackend,
        settings: Settings,
        hmac_secret: bytes | None = None,
    ) -> None:
        self._backend = backend
        self._enabled = settings.rate_limit_enabled
        self._is_hosted = settings.runtime_mode == "hosted_postgres"
        self._fail_closed_in_hosted = settings.rate_limit_fail_closed_in_hosted
        self._trust_proxy = settings.trust_proxy_headers
        if hmac_secret is not None:
            self._hmac_secret = hmac_secret
        elif settings.rate_limit_hmac_secret is not None:
            self._hmac_secret = settings.rate_limit_hmac_secret.get_secret_value().encode("utf-8")
        elif settings.session_cookie_secret is not None:
            self._hmac_secret = settings.session_cookie_secret.get_secret_value().encode("utf-8")
        else:
            self._hmac_secret = secrets.token_bytes(32)

        self._rules: dict[RateLimitClass, RateLimitRule] = {
            "auth": RateLimitRule(
                endpoint_class="auth",
                limit=settings.rate_limit_auth_limit,
                window_seconds=settings.rate_limit_auth_window_seconds,
            ),
            "ai_generation": RateLimitRule(
                endpoint_class="ai_generation",
                limit=settings.rate_limit_ai_limit,
                window_seconds=settings.rate_limit_ai_window_seconds,
            ),
            "documents": RateLimitRule(
                endpoint_class="documents",
                limit=settings.rate_limit_documents_limit,
                window_seconds=settings.rate_limit_documents_window_seconds,
            ),
            "workflows": RateLimitRule(
                endpoint_class="workflows",
                limit=settings.rate_limit_workflows_limit,
                window_seconds=settings.rate_limit_workflows_window_seconds,
            ),
        }

    @property
    def fail_closed_in_hosted(self) -> bool:
        return self._fail_closed_in_hosted

    def build_bucket_key(
        self,
        *,
        endpoint_class: RateLimitClass,
        request: Request,
        authenticated_tenant_id: str | None,
    ) -> str:
        if authenticated_tenant_id:
            return f"t:{authenticated_tenant_id}:{endpoint_class}"
        client_ip = extract_client_ip(request, trust_proxy_headers=self._trust_proxy)
        digest = hmac.new(self._hmac_secret, client_ip.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        return f"ip:{digest}:{endpoint_class}"

    def check_request(
        self,
        *,
        request: Request,
        authenticated_tenant_id: str | None,
        now: datetime | None = None,
    ) -> RateLimitDecision | None:
        if not self._enabled:
            return None
        endpoint_class = classify_rate_limited_request(request.method, request.url.path)
        if endpoint_class is None:
            return None
        rule = self._rules[endpoint_class]
        bucket_key = self.build_bucket_key(
            endpoint_class=endpoint_class,
            request=request,
            authenticated_tenant_id=authenticated_tenant_id,
        )
        return self._backend.consume(
            bucket_key=bucket_key,
            endpoint_class=endpoint_class,
            window_seconds=rule.window_seconds,
            limit=rule.limit,
            now=now,
        )
