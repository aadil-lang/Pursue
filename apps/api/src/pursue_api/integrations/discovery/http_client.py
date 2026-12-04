"""SSRF-guarded, rate-limited, bounded HTTP client for public job sources."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urljoin, urlparse

import httpx

from pursue_api.core.exceptions import SourceFetchError, UnsafeSourceURLError

logger = logging.getLogger("pursue_api.integrations.discovery.http")

DNSResolver = Callable[[str, int], list[ipaddress.IPv4Address | ipaddress.IPv6Address]]
SleepFn = Callable[[float], Awaitable[None]]

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
    }
)
_BLOCKED_HOST_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".localhost",
    ".internal",
    ".localdomain",
    ".home.arpa",
)
_ALLOWED_SCHEMES: frozenset[str] = frozenset({"https", "http"})
_MAX_REDIRECTS = 3


def _is_disallowed_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_disallowed_ip(ip.ipv4_mapped)
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def default_dns_resolver(
    hostname: str, port: int
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Resolve hostname via OS DNS and return parsed IP addresses."""
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        raw_ip = info[4][0].split("%", 1)[0]
        addresses.append(ipaddress.ip_address(raw_ip))
    return addresses


def validate_public_url(
    raw_url: str,
    *,
    dns_resolver: DNSResolver | None = None,
    require_https: bool = False,
) -> str:
    """Validate that a URL uses HTTP(S) and resolves strictly to public IP addresses."""
    trimmed = raw_url.strip()
    if not trimmed:
        raise UnsafeSourceURLError("Source URL must not be empty.")

    parsed = urlparse(trimmed)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeSourceURLError(
            f"Unsupported URL scheme '{scheme or 'none'}'. Only public HTTP/HTTPS URLs are permitted."
        )
    if require_https and scheme != "https":
        raise UnsafeSourceURLError("Only HTTPS URLs are permitted for this source.")

    if parsed.username is not None or parsed.password is not None:
        raise UnsafeSourceURLError("Embedded credentials in source URLs are not permitted.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise UnsafeSourceURLError("Source URL must specify a valid hostname.")

    if hostname in _BLOCKED_HOSTNAMES or any(
        hostname.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES
    ):
        raise UnsafeSourceURLError(
            "Localhost, internal, and link-local hostnames are not permitted."
        )

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_disallowed_ip(literal_ip):
            raise UnsafeSourceURLError(
                "Private, loopback, link-local, and non-global IP addresses are not permitted."
            )
        return trimmed

    port = parsed.port or (443 if scheme == "https" else 80)
    resolver = dns_resolver or default_dns_resolver
    try:
        resolved_ips = resolver(hostname, port)
    except (socket.gaierror, OSError) as exc:
        raise UnsafeSourceURLError(
            "Unable to resolve source hostname to a public address."
        ) from exc

    if not resolved_ips:
        raise UnsafeSourceURLError("Source hostname did not resolve to any IP address.")

    for ip in resolved_ips:
        if _is_disallowed_ip(ip):
            raise UnsafeSourceURLError(
                "Source hostname resolves to a private, loopback, or non-global IP address."
            )

    return trimmed


@dataclass(frozen=True, slots=True)
class SafeHttpResponse:
    """Bounded HTTP response payload returned by DiscoveryHttpClient."""

    url: str
    status_code: int
    headers: dict[str, str]
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")


class HttpClientProtocol(Protocol):
    """Protocol for SSRF-guarded HTTP fetching."""

    async def get(self, url: str, *, accept: str | None = None) -> SafeHttpResponse: ...


class DiscoveryHttpClient:
    """Async HTTP client enforcing SSRF checks, redirect validation, rate limits,
    timeouts, bounded retries with exponential backoff, and max response size.
    """

    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        max_response_bytes: int = 5 * 1024 * 1024,
        min_request_interval_seconds: float = 1.0,
        transport: httpx.AsyncBaseTransport | None = None,
        dns_resolver: DNSResolver | None = None,
        sleep_fn: SleepFn = asyncio.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._max_response_bytes = max_response_bytes
        self._min_interval = min_request_interval_seconds
        self._transport = transport
        self._dns_resolver = dns_resolver
        self._sleep_fn = sleep_fn
        self._clock_fn = clock_fn
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._last_request_by_host: dict[str, float] = {}

    @property
    def dns_resolver(self) -> DNSResolver | None:
        return self._dns_resolver

    def _lock_for_host(self, host: str) -> asyncio.Lock:
        lock = self._host_locks.get(host)
        if lock is None:
            lock = asyncio.Lock()
            self._host_locks[host] = lock
        return lock

    async def _respect_rate_limit(self, host: str) -> None:
        if self._min_interval <= 0:
            return
        async with self._lock_for_host(host):
            now = self._clock_fn()
            last = self._last_request_by_host.get(host)
            if last is not None:
                elapsed = now - last
                if elapsed < self._min_interval:
                    await self._sleep_fn(self._min_interval - elapsed)
            self._last_request_by_host[host] = self._clock_fn()

    async def _fetch_once_with_redirects(
        self,
        client: httpx.AsyncClient,
        initial_url: str,
        *,
        accept: str | None,
    ) -> SafeHttpResponse:
        current_url = validate_public_url(
            initial_url, dns_resolver=self._dns_resolver
        )
        headers = {
            "User-Agent": "PURSUE-LocalDiscovery/0.1 (+local-first)",
            "Accept": accept or "application/json, application/xml, text/html;q=0.9",
        }

        for _hop in range(_MAX_REDIRECTS + 1):
            host = (urlparse(current_url).hostname or "").lower()
            await self._respect_rate_limit(host)

            async with client.stream(
                "GET",
                current_url,
                headers=headers,
                follow_redirects=False,
            ) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if not location:
                        raise SourceFetchError(
                            "Source returned a redirect without a Location header.",
                            code="invalid_redirect",
                        )
                    next_url = urljoin(current_url, location)
                    current_url = validate_public_url(
                        next_url, dns_resolver=self._dns_resolver
                    )
                    continue

                content_len_header = response.headers.get("content-length")
                if content_len_header and content_len_header.isdigit():
                    if int(content_len_header) > self._max_response_bytes:
                        raise SourceFetchError(
                            f"Source response exceeds {self._max_response_bytes} bytes limit.",
                            code="response_too_large",
                            status_code=502,
                        )

                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > self._max_response_bytes:
                        raise SourceFetchError(
                            f"Source response exceeds {self._max_response_bytes} bytes limit.",
                            code="response_too_large",
                            status_code=502,
                        )
                    chunks.append(chunk)

                normalized_headers = {
                    k.lower(): v for k, v in response.headers.items()
                }
                return SafeHttpResponse(
                    url=current_url,
                    status_code=response.status_code,
                    headers=normalized_headers,
                    content=b"".join(chunks),
                )

        raise SourceFetchError(
            "Source exceeded maximum allowed HTTP redirects.",
            code="too_many_redirects",
        )

    async def get(self, url: str, *, accept: str | None = None) -> SafeHttpResponse:
        """Fetch a public URL safely with bounded retries and rate limiting."""
        validate_public_url(url, dns_resolver=self._dns_resolver)

        client_kwargs: dict = {
            "timeout": httpx.Timeout(self._timeout_seconds),
            "follow_redirects": False,
            "trust_env": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        max_attempts = 1 + self._max_retries
        last_error: Exception | None = None

        async with httpx.AsyncClient(**client_kwargs) as client:
            for attempt in range(1, max_attempts + 1):
                try:
                    res = await self._fetch_once_with_redirects(
                        client, url, accept=accept
                    )
                    if res.status_code in {429, 500, 502, 503, 504}:
                        if attempt < max_attempts:
                            await self._sleep_fn(0.25 * (2 ** (attempt - 1)))
                            continue
                        raise SourceFetchError(
                            f"Source returned transient HTTP {res.status_code} after retries.",
                            code=f"source_http_{res.status_code}",
                        )
                    if res.status_code in {401, 403}:
                        raise SourceFetchError(
                            f"Source denied access (HTTP {res.status_code}).",
                            code="source_access_denied",
                            status_code=502,
                        )
                    if res.status_code == 404:
                        raise SourceFetchError(
                            "Source job board or page was not found (HTTP 404).",
                            code="source_not_found",
                            status_code=502,
                        )
                    if res.status_code >= 400:
                        raise SourceFetchError(
                            f"Source returned HTTP {res.status_code}.",
                            code=f"source_http_{res.status_code}",
                            status_code=502,
                        )
                    return res
                except UnsafeSourceURLError:
                    raise
                except SourceFetchError as exc:
                    if exc.code == "response_too_large" or exc.code in {
                        "source_access_denied",
                        "source_not_found",
                        "too_many_redirects",
                        "invalid_redirect",
                    }:
                        raise
                    last_error = exc
                    if attempt < max_attempts:
                        await self._sleep_fn(0.25 * (2 ** (attempt - 1)))
                        continue
                    raise
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_error = exc
                    if attempt < max_attempts:
                        await self._sleep_fn(0.25 * (2 ** (attempt - 1)))
                        continue
                    raise SourceFetchError(
                        "Source request timed out or failed due to a network error.",
                        code="source_timeout"
                        if isinstance(exc, httpx.TimeoutException)
                        else "source_network_error",
                        status_code=504
                        if isinstance(exc, httpx.TimeoutException)
                        else 502,
                    ) from exc

        assert last_error is not None
        raise SourceFetchError("Source fetch failed.") from last_error
