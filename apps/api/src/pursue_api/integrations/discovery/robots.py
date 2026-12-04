"""Shared robots.txt policy helper for public discovery and employer research."""

from __future__ import annotations

from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from pursue_api.core.exceptions import SourceFetchError
from pursue_api.integrations.discovery.http_client import HttpClientProtocol


async def ensure_robots_allowed(
    http_client: HttpClientProtocol,
    target_url: str,
    *,
    user_agent: str = "PURSUE-LocalDiscovery",
) -> None:
    """Verify target URL is permitted by the origin's robots.txt policy."""
    parsed = urlparse(target_url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        robots_res = await http_client.get(robots_url, accept="text/plain")
    except SourceFetchError as exc:
        if exc.code == "source_not_found":
            return
        if exc.code == "source_access_denied":
            raise SourceFetchError(
                "Target site robots.txt denied access.",
                code="robots_disallowed",
                status_code=502,
            ) from exc
        return

    rp = RobotFileParser()
    rp.parse(robots_res.text.splitlines())
    if not rp.can_fetch(user_agent, target_url):
        raise SourceFetchError(
            "Accessing this public URL is disallowed by the site's robots.txt policy.",
            code="robots_disallowed",
            status_code=502,
        )
