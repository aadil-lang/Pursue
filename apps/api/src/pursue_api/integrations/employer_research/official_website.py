"""Official employer website and public career-page research provider."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

from pursue_api.core.exceptions import SourceFetchError, UnsafeSourceURLError
from pursue_api.integrations.discovery.http_client import HttpClientProtocol
from pursue_api.integrations.discovery.robots import ensure_robots_allowed
from pursue_api.integrations.employer_research.base import (
    EmployerResearchFinding,
    EmployerResearchProviderOutput,
    EmployerResearchQuery,
)

_ALLOWED_TECH_MARKERS: tuple[str, ...] = (
    "Python",
    "FastAPI",
    "TypeScript",
    "React",
    "Next.js",
    "Rust",
    "Go",
    "PostgreSQL",
    "SQLite",
    "SQLCipher",
    "Kubernetes",
    "Docker",
    "Terraform",
    "PyTorch",
)


class _EmployerSiteHTMLParser(HTMLParser):
    """Parse title, meta descriptions, Organization JSON-LD, links, and clean text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_title = False
        self._in_json_ld = False
        self._in_script_or_style = False
        self._title_buf: list[str] = []
        self._json_ld_buf: list[str] = []
        self._text_buf: list[str] = []
        self.title: str | None = None
        self.meta_description: str | None = None
        self.json_ld_blocks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._in_a = False
        self._a_href: str | None = None
        self._a_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if low == "title":
            self._in_title = True
        elif low == "meta":
            name = attr_map.get("name", "").lower() or attr_map.get("property", "").lower()
            if name in {"description", "og:description"} and attr_map.get("content") and not self.meta_description:
                self.meta_description = attr_map["content"].strip()[:600]
        elif low == "script":
            stype = attr_map.get("type", "").split(";", 1)[0].strip().lower()
            if stype == "application/ld+json":
                self._in_json_ld = True
                self._json_ld_buf.clear()
            else:
                self._in_script_or_style = True
        elif low == "style":
            self._in_script_or_style = True
        elif low == "a" and attr_map.get("href"):
            self._in_a = True
            self._a_href = attr_map["href"].strip()
            self._a_buf.clear()

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low == "title" and self._in_title:
            self._in_title = False
            self.title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()[:200]
        elif low == "script":
            if self._in_json_ld:
                self._in_json_ld = False
                raw = "".join(self._json_ld_buf).strip()
                if raw:
                    self.json_ld_blocks.append(raw)
            self._in_script_or_style = False
        elif low == "style":
            self._in_script_or_style = False
        elif low == "a" and self._in_a:
            self._in_a = False
            if self._a_href:
                label = re.sub(r"\s+", " ", "".join(self._a_buf)).strip()
                self.links.append((self._a_href, label))
            self._a_href = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_buf.append(data)
        if self._in_json_ld:
            self._json_ld_buf.append(data)
        elif not self._in_script_or_style:
            self._text_buf.append(data)
        if self._in_a:
            self._a_buf.append(data)

    @property
    def visible_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self._text_buf)).strip()[:12000]


def _extract_org_json_ld(blocks: list[str]) -> dict[str, Any] | None:
    for block in blocks:
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            continue
        candidates = parsed if isinstance(parsed, list) else [parsed]
        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            raw_type = obj.get("@type")
            types = raw_type if isinstance(raw_type, list) else [raw_type]
            if any(str(t).lower() in {"organization", "corporation", "localbusiness"} for t in types if t):
                return obj
    return None


class OfficialWebsiteResearchProvider:
    """Researches documented public company info from the employer's official domain."""

    def __init__(self, http_client: HttpClientProtocol) -> None:
        self._http = http_client

    @property
    def provider_name(self) -> str:
        return "official_website"

    async def research(
        self, query: EmployerResearchQuery
    ) -> EmployerResearchProviderOutput:
        target_urls: list[tuple[str, str]] = []
        if query.official_website:
            target_urls.append((query.official_website, "official_website"))
        elif query.known_domain:
            target_urls.append((f"https://{query.known_domain}/", "official_website"))
        if query.careers_page_url and query.careers_page_url not in {u for u, _ in target_urls}:
            target_urls.append((query.careers_page_url, "official_careers_page"))

        if not target_urls:
            return EmployerResearchProviderOutput(
                provider_name=self.provider_name,
                warnings=["No verified official website or careers URL available to fetch."],
            )

        now_iso = datetime.now(timezone.utc).isoformat()
        findings: list[EmployerResearchFinding] = []
        warnings: list[str] = []
        source_urls: list[str] = []
        overview: str | None = None
        official_site = query.official_website
        careers_url = query.careers_page_url
        industry: str | None = None
        products: list[str] = []
        eng_focus: list[str] = []
        locations: list[str] = []
        hiring_notes: str | None = None

        for url, src_type in target_urls[:2]:
            try:
                await ensure_robots_allowed(self._http, url)
                res = await self._http.get(url, accept="text/html,application/xhtml+xml")
            except (SourceFetchError, UnsafeSourceURLError) as exc:
                warnings.append(f"Skipped '{url}': {exc.message}")
                continue

            if res.status_code >= 400:
                warnings.append(f"Endpoint '{url}' returned HTTP {res.status_code}.")
                continue

            source_urls.append(res.url)
            parser = _EmployerSiteHTMLParser()
            parser.feed(res.text)
            parser.close()

            if src_type == "official_website" and official_site is None:
                parsed_res = urlparse(res.url)
                official_site = f"{parsed_res.scheme}://{parsed_res.netloc}"

            # 1. Organization JSON-LD (highest reliability on official site)
            org_ld = _extract_org_json_ld(parser.json_ld_blocks)
            if org_ld:
                if org_ld.get("description") and not overview:
                    overview = str(org_ld["description"]).strip()[:600]
                    findings.append(
                        EmployerResearchFinding(
                            field_name="overview",
                            claim=f"Official site Organization description: {overview}",
                            value_text=overview,
                            source_url=res.url,
                            source_type=src_type,  # type: ignore[arg-type]
                            retrieved_at=now_iso,
                            excerpt=overview[:240],
                            confidence=0.95,
                            verification_status="verified_official",
                        )
                    )
                if org_ld.get("industry") and not industry:
                    industry = str(org_ld["industry"]).strip()[:160]
                    findings.append(
                        EmployerResearchFinding(
                            field_name="industry",
                            claim=f"Documented industry: {industry}",
                            value_text=industry,
                            source_url=res.url,
                            source_type=src_type,  # type: ignore[arg-type]
                            retrieved_at=now_iso,
                            excerpt=industry,
                            confidence=0.92,
                            verification_status="verified_official",
                        )
                    )
                addr = org_ld.get("address")
                if isinstance(addr, dict):
                    loc_parts = [
                        str(addr.get(k)).strip()
                        for k in ("addressLocality", "addressRegion", "addressCountry")
                        if addr.get(k)
                    ]
                    if loc_parts:
                        loc_str = ", ".join(loc_parts)
                        if loc_str not in locations:
                            locations.append(loc_str)
                        findings.append(
                            EmployerResearchFinding(
                                field_name="locations",
                                claim=f"Documented organization headquarters/location: {loc_str}",
                                value_text=loc_str,
                                source_url=res.url,
                                source_type=src_type,  # type: ignore[arg-type]
                                retrieved_at=now_iso,
                                excerpt=loc_str,
                                confidence=0.92,
                                verification_status="verified_official",
                            )
                        )
                knows_about = org_ld.get("knowsAbout")
                if isinstance(knows_about, list):
                    for item in knows_about[:8]:
                        val = str(item).strip()
                        if val and val not in products:
                            products.append(val)
                            findings.append(
                                EmployerResearchFinding(
                                    field_name="products_services",
                                    claim=f"Product/focus area: {val}",
                                    value_text=val,
                                    source_url=res.url,
                                    source_type=src_type,  # type: ignore[arg-type]
                                    retrieved_at=now_iso,
                                    excerpt=val,
                                    confidence=0.88,
                                    verification_status="verified_official",
                                )
                            )

            # 2. Meta description fallback
            if parser.meta_description and not overview:
                overview = parser.meta_description
                findings.append(
                    EmployerResearchFinding(
                        field_name="overview",
                        claim=f"Public meta description: {overview}",
                        value_text=overview,
                        source_url=res.url,
                        source_type=src_type,  # type: ignore[arg-type]
                        retrieved_at=now_iso,
                        excerpt=overview[:240],
                        confidence=0.85,
                        verification_status="verified_official",
                    )
                )

            # 3. Official careers link discovery on homepage
            if not careers_url:
                for href, label in parser.links:
                    if re.search(r"/(careers?|jobs?)\b", href.lower()) or "career" in label.lower():
                        careers_url = urljoin(res.url, href)
                        findings.append(
                            EmployerResearchFinding(
                                field_name="careers_page_url",
                                claim=f"Official website links to careers page: {careers_url}",
                                value_text=careers_url,
                                source_url=res.url,
                                source_type="official_website",
                                retrieved_at=now_iso,
                                excerpt=label or href,
                                confidence=0.90,
                                verification_status="verified_official",
                            )
                        )
                        break

            # 4. Engineering / technology stack mentions explicitly present on page
            visible = parser.visible_text
            for tech in _ALLOWED_TECH_MARKERS:
                if re.search(rf"(?<![A-Za-z0-9]){re.escape(tech)}(?![A-Za-z0-9])", visible):
                    if tech not in eng_focus:
                        eng_focus.append(tech)

            if eng_focus and src_type == "official_careers_page":
                findings.append(
                    EmployerResearchFinding(
                        field_name="engineering_focus",
                        claim=f"Official careers page references technologies: {', '.join(eng_focus)}",
                        value_text=", ".join(eng_focus),
                        source_url=res.url,
                        source_type=src_type,  # type: ignore[arg-type]
                        retrieved_at=now_iso,
                        excerpt=", ".join(eng_focus),
                        confidence=0.82,
                        verification_status="verified_official",
                    )
                )

            if src_type == "official_careers_page" and not hiring_notes and parser.title:
                hiring_notes = f"Official careers portal verified at {res.url} ({parser.title})."

        return EmployerResearchProviderOutput(
            provider_name=self.provider_name,
            official_website=official_site,
            careers_page_url=careers_url,
            overview=overview,
            industry=industry,
            products_services=products,
            engineering_focus=eng_focus,
            locations=locations,
            public_hiring_notes=hiring_notes,
            findings=findings,
            source_urls=source_urls,
            warnings=warnings,
        )
