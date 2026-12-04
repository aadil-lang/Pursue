"""Public company career-page adapter preferring structured data over HTML links."""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

from pursue_api.core.exceptions import SourceFetchError, UnsafeSourceURLError
from pursue_api.domain.discovery import (
    AdapterFetchResult,
    AdapterType,
    ExtractedJobListing,
    JobCompensation,
    RegisteredSource,
    WorkArrangement,
)
from pursue_api.integrations.discovery.adapters.html_utils import (
    extract_text_and_lists_from_html,
    infer_work_arrangement,
)
from pursue_api.integrations.discovery.http_client import (
    HttpClientProtocol,
    validate_public_url,
)
from pursue_api.integrations.discovery.robots import ensure_robots_allowed

_JOB_LINK_PATH_RE = re.compile(
    r"/(?:jobs?|careers?|positions?|openings?|vacancies?|roles?)/[^/?#]+",
    re.IGNORECASE,
)
_KNOWN_ATS_URL_RE = re.compile(
    r"^https://(?:boards\.greenhouse\.io|job-boards\.greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com)/.+",
    re.IGNORECASE,
)
_IGNORED_ANCHOR_TEXT = frozenset(
    {
        "privacy",
        "privacy policy",
        "terms",
        "terms of service",
        "cookie policy",
        "cookies",
        "home",
        "about",
        "about us",
        "contact",
        "login",
        "sign in",
        "learn more",
        "read more",
        "back",
    }
)


class _CareerPageHTMLParser(HTMLParser):
    """Collect JSON-LD blocks, anchor links, and structural tag skeleton safely."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_json_ld = False
        self._json_ld_buf: list[str] = []
        self._in_anchor = False
        self._anchor_href: str | None = None
        self._anchor_buf: list[str] = []
        self.json_ld_blocks: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.tag_tokens: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): v for k, v in attrs}
        if lower in {"main", "section", "article", "ul", "ol", "table", "h1", "h2"}:
            self.tag_tokens.append(lower)

        if lower == "script":
            script_type = (attr_map.get("type") or "").split(";", 1)[0].strip().lower()
            if script_type == "application/ld+json":
                self._in_json_ld = True
                self._json_ld_buf.clear()

        if lower == "a":
            href = attr_map.get("href")
            if href:
                self._in_anchor = True
                self._anchor_href = href.strip()
                self._anchor_buf.clear()

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "script" and self._in_json_ld:
            self._in_json_ld = False
            raw = "".join(self._json_ld_buf).strip()
            if raw:
                self.json_ld_blocks.append(raw)
        if lower == "a" and self._in_anchor:
            self._in_anchor = False
            if self._anchor_href:
                label = re.sub(r"\s+", " ", "".join(self._anchor_buf)).strip()
                self.links.append((self._anchor_href, label))
            self._anchor_href = None

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._json_ld_buf.append(data)
        if self._in_anchor:
            self._anchor_buf.append(data)


def _iter_json_ld_job_postings(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_iter_json_ld_job_postings(item))
    elif isinstance(obj, dict):
        raw_type = obj.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(str(t).lower() == "jobposting" for t in types if t):
            found.append(obj)
        if "@graph" in obj:
            found.extend(_iter_json_ld_job_postings(obj["@graph"]))
    return found


def _extract_location_from_json_ld(job_obj: dict[str, Any]) -> str | None:
    loc = job_obj.get("jobLocation")
    if isinstance(loc, list) and loc:
        loc = loc[0]
    if isinstance(loc, dict):
        addr = loc.get("address")
        if isinstance(addr, dict):
            parts = [
                str(addr.get(k)).strip()
                for k in ("addressLocality", "addressRegion", "addressCountry")
                if addr.get(k)
            ]
            if parts:
                return ", ".join(parts)
        if isinstance(addr, str) and addr.strip():
            return addr.strip()
        if loc.get("name"):
            return str(loc["name"]).strip()
    return None


def _extract_compensation_from_json_ld(
    job_obj: dict[str, Any],
) -> JobCompensation | None:
    sal = job_obj.get("baseSalary")
    if not isinstance(sal, dict):
        return None
    currency = str(sal.get("currency")).strip() if sal.get("currency") else None
    val = sal.get("value")
    min_val = None
    max_val = None
    period = None
    if isinstance(val, dict):
        if isinstance(val.get("minValue"), (int, float)):
            min_val = float(val["minValue"])
        if isinstance(val.get("maxValue"), (int, float)):
            max_val = float(val["maxValue"])
        if isinstance(val.get("value"), (int, float)) and min_val is None:
            min_val = float(val["value"])
        if val.get("unitText"):
            period = str(val["unitText"]).strip()
    elif isinstance(val, (int, float)):
        min_val = float(val)

    if not any([currency, min_val is not None, max_val is not None]):
        return None
    return JobCompensation(
        summary=None,
        currency=currency,
        min_amount=min_val,
        max_amount=max_val,
        period=period,
    )


def _is_validated_vacancy_link(abs_url: str, label: str) -> bool:
    if len(label) < 4 or len(label) > 140:
        return False
    if label.lower() in _IGNORED_ANCHOR_TEXT:
        return False
    parsed = urlparse(abs_url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    if _KNOWN_ATS_URL_RE.match(abs_url):
        return True
    return bool(_JOB_LINK_PATH_RE.search(parsed.path))


class CareerPageAdapter:
    """Adapter for explicitly registered public employer career pages."""

    def __init__(self, http_client: HttpClientProtocol) -> None:
        self._http = http_client

    @property
    def adapter_type(self) -> AdapterType:
        return "career_page"

    async def _check_robots_policy(self, page_url: str) -> None:
        await ensure_robots_allowed(self._http, page_url)

    @staticmethod
    def _parse_xml_feed(
        xml_text: str, *, page_url: str, employer_name: str
    ) -> list[ExtractedJobListing]:
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise SourceFetchError(
                "Career-page XML feed is malformed.",
                code="malformed_source_payload",
            ) from exc

        listings: list[ExtractedJobListing] = []
        # Support RSS (<item>) and Atom (<entry>).
        items = root.findall(".//item") or root.findall(
            ".//{http://www.w3.org/2005/Atom}entry"
        )
        for idx, item in enumerate(items):
            title_el = item.find("title") or item.find(
                "{http://www.w3.org/2005/Atom}title"
            )
            link_el = item.find("link") or item.find(
                "{http://www.w3.org/2005/Atom}link"
            )
            desc_el = (
                item.find("description")
                or item.find("{http://www.w3.org/2005/Atom}summary")
                or item.find("{http://www.w3.org/2005/Atom}content")
            )
            pub_el = (
                item.find("pubDate")
                or item.find("{http://www.w3.org/2005/Atom}published")
                or item.find("{http://www.w3.org/2005/Atom}updated")
            )
            guid_el = item.find("guid") or item.find(
                "{http://www.w3.org/2005/Atom}id"
            )

            title = title_el.text.strip() if title_el is not None and title_el.text else ""
            href = ""
            if link_el is not None:
                href = (link_el.attrib.get("href") or link_el.text or "").strip()
            abs_url = urljoin(page_url, href) if href else ""
            if not title or not abs_url:
                continue

            ext_id = (
                guid_el.text.strip()
                if guid_el is not None and guid_el.text
                else hashlib.sha256(abs_url.encode("utf-8")).hexdigest()[:24]
            )
            desc, resp, qual = extract_text_and_lists_from_html(
                desc_el.text if desc_el is not None else None
            )
            listings.append(
                ExtractedJobListing(
                    external_listing_id=ext_id,
                    employer_name=employer_name,
                    title=title,
                    description=desc,
                    responsibilities=resp,
                    qualifications=qual,
                    location=None,
                    work_arrangement="unknown",
                    employment_type=None,
                    experience_requirements=None,
                    compensation=None,
                    application_url=abs_url,
                    source_published_at=(
                        pub_el.text.strip() if pub_el is not None and pub_el.text else None
                    ),
                    raw_metadata={"extraction_mode": "xml_feed", "index": idx},
                )
            )
        return listings

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult:
        if not source.career_page_url:
            raise SourceFetchError(
                "Career-page source is missing career_page_url.",
                code="invalid_source_configuration",
                status_code=400,
            )

        dns_resolver = getattr(self._http, "dns_resolver", None)
        page_url = validate_public_url(
            source.career_page_url, dns_resolver=dns_resolver
        )
        await self._check_robots_policy(page_url)

        response = await self._http.get(
            page_url,
            accept="text/html, application/xhtml+xml, application/xml, application/rss+xml",
        )
        content_type = response.headers.get("content-type", "").lower()
        body_text = response.text
        warnings: list[str] = []

        # 1. XML RSS/Atom feed path
        if "xml" in content_type or body_text.lstrip().startswith(("<?xml", "<rss", "<feed")):
            listings = self._parse_xml_feed(
                body_text, page_url=response.url, employer_name=source.employer_name
            )
            fp = hashlib.sha256(f"xml_feed:{len(listings)}".encode("utf-8")).hexdigest()[:24]
            if (
                source.page_structure_fingerprint
                and source.page_structure_fingerprint != fp
            ):
                warnings.append("Career-page feed structure changed since last crawl.")
            return AdapterFetchResult(
                listings=listings,
                page_structure_fingerprint=fp,
                warnings=warnings,
            )

        # 2. HTML page: prefer JSON-LD JobPosting structured data first
        parser = _CareerPageHTMLParser()
        try:
            parser.feed(body_text)
            parser.close()
        except Exception as exc:
            raise SourceFetchError(
                "Career page HTML is malformed and could not be parsed.",
                code="malformed_source_payload",
            ) from exc

        listings: list[ExtractedJobListing] = []
        extraction_mode = "none"

        for block in parser.json_ld_blocks:
            try:
                parsed_json = json.loads(block)
            except json.JSONDecodeError:
                warnings.append("Skipped malformed JSON-LD block on career page.")
                continue

            for job_obj in _iter_json_ld_job_postings(parsed_json):
                title = job_obj.get("title")
                if not isinstance(title, str) or not title.strip():
                    continue
                raw_url = str(job_obj.get("url") or response.url).strip()
                abs_url = urljoin(response.url, raw_url)
                try:
                    validate_public_url(abs_url, dns_resolver=dns_resolver)
                except UnsafeSourceURLError:
                    warnings.append("Skipped JSON-LD job with unsafe application URL.")
                    continue

                identifier = job_obj.get("identifier")
                ext_id: str
                if isinstance(identifier, dict) and identifier.get("value"):
                    ext_id = str(identifier["value"]).strip()
                elif isinstance(identifier, str) and identifier.strip():
                    ext_id = identifier.strip()
                else:
                    ext_id = hashlib.sha256(
                        f"{abs_url}|{title.strip()}".encode("utf-8")
                    ).hexdigest()[:24]

                org = job_obj.get("hiringOrganization")
                employer = (
                    str(org.get("name")).strip()
                    if isinstance(org, dict) and org.get("name")
                    else source.employer_name
                )
                location = _extract_location_from_json_ld(job_obj)
                job_loc_type = (
                    str(job_obj.get("jobLocationType")).strip()
                    if job_obj.get("jobLocationType")
                    else None
                )
                arrangement = infer_work_arrangement(job_loc_type, location)
                valid_arrangement: WorkArrangement = (
                    arrangement
                    if arrangement in {"remote", "hybrid", "onsite", "flexible"}
                    else "unknown"
                )  # type: ignore[assignment]
                desc, resp, qual = extract_text_and_lists_from_html(
                    job_obj.get("description")
                    if isinstance(job_obj.get("description"), str)
                    else None
                )

                listings.append(
                    ExtractedJobListing(
                        external_listing_id=ext_id,
                        employer_name=employer,
                        title=title.strip(),
                        description=desc,
                        responsibilities=resp,
                        qualifications=qual,
                        location=location,
                        work_arrangement=valid_arrangement,
                        employment_type=(
                            str(job_obj.get("employmentType")).strip()
                            if job_obj.get("employmentType")
                            else None
                        ),
                        experience_requirements=None,
                        compensation=_extract_compensation_from_json_ld(job_obj),
                        application_url=abs_url,
                        source_published_at=(
                            str(job_obj.get("datePosted")).strip()
                            if job_obj.get("datePosted")
                            else None
                        ),
                        raw_metadata={"extraction_mode": "json_ld"},
                    )
                )

        if listings:
            extraction_mode = "json_ld"
        else:
            # 3. Fallback: validated vacancy links only (never arbitrary links)
            seen_urls: set[str] = set()
            for href, label in parser.links:
                abs_url = urljoin(response.url, href)
                if abs_url in seen_urls:
                    continue
                try:
                    validate_public_url(abs_url, dns_resolver=dns_resolver)
                except UnsafeSourceURLError:
                    continue
                if not _is_validated_vacancy_link(abs_url, label):
                    continue
                seen_urls.add(abs_url)
                ext_id = hashlib.sha256(abs_url.encode("utf-8")).hexdigest()[:24]
                listings.append(
                    ExtractedJobListing(
                        external_listing_id=ext_id,
                        employer_name=source.employer_name,
                        title=label,
                        description=None,
                        responsibilities=[],
                        qualifications=[],
                        location=None,
                        work_arrangement="unknown",
                        employment_type=None,
                        experience_requirements=None,
                        compensation=None,
                        application_url=abs_url,
                        source_published_at=None,
                        raw_metadata={"extraction_mode": "validated_html_link"},
                    )
                )
            if listings:
                extraction_mode = "validated_html_link"
                warnings.append(
                    "No structured JobPosting JSON-LD found; extracted validated vacancy links only."
                )
            else:
                warnings.append(
                    "Career page contained no structured JobPosting data or validated vacancy links."
                )

        skeleton = "|".join(parser.tag_tokens[:40])
        structure_fp = hashlib.sha256(
            f"{extraction_mode}:{skeleton}".encode("utf-8")
        ).hexdigest()[:24]

        if (
            source.page_structure_fingerprint
            and source.page_structure_fingerprint != structure_fp
        ):
            warnings.append(
                "Career page format or structure changed since the previous crawl."
            )

        return AdapterFetchResult(
            listings=listings,
            page_structure_fingerprint=structure_fp,
            warnings=warnings,
        )
