"""Public ATS job-board adapters for Greenhouse, Lever, and Ashby."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from pursue_api.core.exceptions import SourceFetchError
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
from pursue_api.integrations.discovery.http_client import HttpClientProtocol

_BOARD_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def validate_board_identifier(board_identifier: str | None) -> str:
    """Ensure ATS board identifiers contain only safe slug characters."""
    if not board_identifier or not _BOARD_SLUG_RE.fullmatch(board_identifier.strip()):
        raise SourceFetchError(
            "Invalid ATS board identifier.",
            code="invalid_board_identifier",
            status_code=400,
        )
    return board_identifier.strip()


def _parse_json_payload(raw_text: str, provider: str) -> Any:
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise SourceFetchError(
            f"{provider} returned malformed JSON.",
            code="malformed_source_payload",
        ) from exc


def _normalize_arrangement(raw_value: str | None, *other_hints: str | None) -> WorkArrangement:
    inferred = infer_work_arrangement(raw_value, *other_hints)
    if inferred in {"remote", "hybrid", "onsite", "flexible"}:
        return inferred  # type: ignore[return-value]
    return "unknown"


class GreenhouseAdapter:
    """Adapter for Greenhouse's public Job Board API.

    Documented endpoint:
      GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true
    """

    def __init__(self, http_client: HttpClientProtocol) -> None:
        self._http = http_client

    @property
    def adapter_type(self) -> AdapterType:
        return "greenhouse"

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult:
        board_token = validate_board_identifier(source.board_identifier)
        url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
        response = await self._http.get(url, accept="application/json")
        payload = _parse_json_payload(response.text, "Greenhouse")

        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise SourceFetchError(
                "Greenhouse response did not contain a valid 'jobs' list.",
                code="malformed_source_payload",
            )

        listings: list[ExtractedJobListing] = []
        warnings: list[str] = []

        for raw_job in payload["jobs"]:
            if not isinstance(raw_job, dict):
                warnings.append("Skipped non-object Greenhouse job entry.")
                continue
            job_id = raw_job.get("id")
            title = raw_job.get("title")
            abs_url = raw_job.get("absolute_url")
            if job_id is None or not isinstance(title, str) or not title.strip() or not isinstance(abs_url, str) or not abs_url.strip():
                warnings.append("Skipped incomplete Greenhouse job entry.")
                continue

            location_obj = raw_job.get("location")
            location_name = (
                str(location_obj.get("name")).strip()
                if isinstance(location_obj, dict) and location_obj.get("name")
                else None
            )
            description, responsibilities, qualifications = extract_text_and_lists_from_html(
                raw_job.get("content") if isinstance(raw_job.get("content"), str) else None
            )

            published_at = raw_job.get("first_published") or raw_job.get("updated_at")
            departments = [
                str(d.get("name"))
                for d in (raw_job.get("departments") or [])
                if isinstance(d, dict) and d.get("name")
            ]

            listings.append(
                ExtractedJobListing(
                    external_listing_id=str(job_id),
                    employer_name=source.employer_name,
                    title=title.strip(),
                    description=description,
                    responsibilities=responsibilities,
                    qualifications=qualifications,
                    location=location_name,
                    work_arrangement=_normalize_arrangement(location_name),
                    employment_type=None,
                    experience_requirements=None,
                    compensation=None,
                    application_url=abs_url.strip(),
                    source_published_at=(
                        str(published_at).strip() if published_at else None
                    ),
                    raw_metadata={
                        "board_token": board_token,
                        "internal_job_id": raw_job.get("internal_job_id"),
                        "departments": departments,
                        "updated_at": raw_job.get("updated_at"),
                    },
                )
            )

        return AdapterFetchResult(
            listings=listings,
            page_structure_fingerprint="greenhouse-v1-jobs",
            warnings=warnings,
        )


class LeverAdapter:
    """Adapter for Lever's public Postings API.

    Documented endpoint:
      GET https://api.lever.co/v0/postings/{site}?mode=json
    """

    def __init__(self, http_client: HttpClientProtocol) -> None:
        self._http = http_client

    @property
    def adapter_type(self) -> AdapterType:
        return "lever"

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult:
        site = validate_board_identifier(source.board_identifier)
        url = f"https://api.lever.co/v0/postings/{site}?mode=json"
        response = await self._http.get(url, accept="application/json")
        payload = _parse_json_payload(response.text, "Lever")

        if not isinstance(payload, list):
            raise SourceFetchError(
                "Lever response did not return a JSON array of postings.",
                code="malformed_source_payload",
            )

        listings: list[ExtractedJobListing] = []
        warnings: list[str] = []

        for raw_job in payload:
            if not isinstance(raw_job, dict):
                warnings.append("Skipped non-object Lever job entry.")
                continue
            job_id = raw_job.get("id")
            title = raw_job.get("text")
            apply_url = raw_job.get("applyUrl") or raw_job.get("hostedUrl")
            if (
                not isinstance(job_id, str)
                or not job_id.strip()
                or not isinstance(title, str)
                or not title.strip()
                or not isinstance(apply_url, str)
                or not apply_url.strip()
            ):
                warnings.append("Skipped incomplete Lever posting.")
                continue

            categories = raw_job.get("categories") or {}
            if not isinstance(categories, dict):
                categories = {}

            location_name = (
                str(categories.get("location")).strip()
                if categories.get("location")
                else None
            )
            commitment = (
                str(categories.get("commitment")).strip()
                if categories.get("commitment")
                else None
            )
            workplace_type = (
                str(raw_job.get("workplaceType")).strip()
                if raw_job.get("workplaceType")
                else None
            )

            desc_plain = raw_job.get("descriptionPlain")
            if isinstance(desc_plain, str) and desc_plain.strip():
                description = desc_plain.strip()
                _, responsibilities, qualifications = extract_text_and_lists_from_html(
                    raw_job.get("description")
                    if isinstance(raw_job.get("description"), str)
                    else None
                )
            else:
                description, responsibilities, qualifications = (
                    extract_text_and_lists_from_html(
                        raw_job.get("description")
                        if isinstance(raw_job.get("description"), str)
                        else None
                    )
                )

            # Parse Lever `lists` blocks (`Responsibilities`, `Requirements`, etc.)
            for block in raw_job.get("lists") or []:
                if not isinstance(block, dict):
                    continue
                block_title = str(block.get("text") or "").lower()
                block_html = block.get("content")
                if not isinstance(block_html, str):
                    continue
                block_text, _, _ = extract_text_and_lists_from_html(block_html)
                if not block_text:
                    continue
                items = [line.strip() for line in block_text.splitlines() if line.strip()]
                if any(k in block_title for k in ("responsibilit", "what you", "the role")):
                    responsibilities.extend(items)
                elif any(k in block_title for k in ("qualificat", "requirement", "skill", "bring")):
                    qualifications.extend(items)

            created_at_ms = raw_job.get("createdAt")
            source_published_at = None
            if isinstance(created_at_ms, (int, float)) and created_at_ms > 0:
                source_published_at = datetime.fromtimestamp(
                    created_at_ms / 1000.0, tz=timezone.utc
                ).isoformat()

            listings.append(
                ExtractedJobListing(
                    external_listing_id=job_id.strip(),
                    employer_name=source.employer_name,
                    title=title.strip(),
                    description=description,
                    responsibilities=responsibilities,
                    qualifications=qualifications,
                    location=location_name,
                    work_arrangement=_normalize_arrangement(
                        workplace_type, location_name
                    ),
                    employment_type=commitment,
                    experience_requirements=None,
                    compensation=None,
                    application_url=apply_url.strip(),
                    source_published_at=source_published_at,
                    raw_metadata={
                        "site": site,
                        "team": categories.get("team"),
                        "department": categories.get("department"),
                        "hosted_url": raw_job.get("hostedUrl"),
                    },
                )
            )

        return AdapterFetchResult(
            listings=listings,
            page_structure_fingerprint="lever-v0-postings",
            warnings=warnings,
        )


class AshbyAdapter:
    """Adapter for Ashby's public Job Posting API.

    Documented endpoint:
      GET https://api.ashbyhq.com/posting-api/job-board/{board_name}?includeCompensation=true
    """

    def __init__(self, http_client: HttpClientProtocol) -> None:
        self._http = http_client

    @property
    def adapter_type(self) -> AdapterType:
        return "ashby"

    @staticmethod
    def _parse_compensation(raw_comp: Any) -> JobCompensation | None:
        if not isinstance(raw_comp, dict):
            return None
        summary = (
            raw_comp.get("compensationTierSummary")
            or raw_comp.get("scrapeableCompensationSalarySummary")
        )
        currency = None
        min_val = None
        max_val = None
        period = None

        for tier in raw_comp.get("compensationTiers") or []:
            if not isinstance(tier, dict):
                continue
            for comp in tier.get("components") or []:
                if not isinstance(comp, dict):
                    continue
                if comp.get("compensationType") == "Salary":
                    currency = comp.get("currencyCode") or currency
                    if isinstance(comp.get("minValue"), (int, float)):
                        min_val = float(comp["minValue"])
                    if isinstance(comp.get("maxValue"), (int, float)):
                        max_val = float(comp["maxValue"])
                    period = comp.get("interval") or period
                    break
            if min_val is not None:
                break

        if not any([summary, currency, min_val is not None, max_val is not None]):
            return None

        return JobCompensation(
            summary=str(summary).strip() if summary else None,
            currency=str(currency).strip() if currency else None,
            min_amount=min_val,
            max_amount=max_val,
            period=str(period).strip() if period else None,
        )

    async def fetch_listings(self, source: RegisteredSource) -> AdapterFetchResult:
        board_name = validate_board_identifier(source.board_identifier)
        url = (
            f"https://api.ashbyhq.com/posting-api/job-board/{board_name}"
            "?includeCompensation=true"
        )
        response = await self._http.get(url, accept="application/json")
        payload = _parse_json_payload(response.text, "Ashby")

        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise SourceFetchError(
                "Ashby response did not contain a valid 'jobs' list.",
                code="malformed_source_payload",
            )

        listings: list[ExtractedJobListing] = []
        warnings: list[str] = []

        for raw_job in payload["jobs"]:
            if not isinstance(raw_job, dict):
                warnings.append("Skipped non-object Ashby job entry.")
                continue
            job_id = raw_job.get("id")
            title = raw_job.get("title")
            apply_url = raw_job.get("applyUrl") or raw_job.get("jobUrl")
            if (
                not isinstance(job_id, str)
                or not job_id.strip()
                or not isinstance(title, str)
                or not title.strip()
                or not isinstance(apply_url, str)
                or not apply_url.strip()
            ):
                warnings.append("Skipped incomplete Ashby job entry.")
                continue

            location_name = (
                str(raw_job.get("location")).strip()
                if raw_job.get("location")
                else None
            )
            workplace = (
                str(raw_job.get("workplaceType")).strip()
                if raw_job.get("workplaceType")
                else None
            )
            is_remote = raw_job.get("isRemote")
            arrangement = _normalize_arrangement(
                workplace,
                "remote" if is_remote is True else None,
                location_name,
            )

            desc_plain = raw_job.get("descriptionPlain")
            _, responsibilities, qualifications = extract_text_and_lists_from_html(
                raw_job.get("descriptionHtml")
                if isinstance(raw_job.get("descriptionHtml"), str)
                else None
            )
            if isinstance(desc_plain, str) and desc_plain.strip():
                description = desc_plain.strip()
            else:
                description, _, _ = extract_text_and_lists_from_html(
                    raw_job.get("descriptionHtml")
                    if isinstance(raw_job.get("descriptionHtml"), str)
                    else None
                )

            compensation = self._parse_compensation(raw_job.get("compensation"))
            published_at = raw_job.get("publishedAt")

            listings.append(
                ExtractedJobListing(
                    external_listing_id=job_id.strip(),
                    employer_name=source.employer_name,
                    title=title.strip(),
                    description=description,
                    responsibilities=responsibilities,
                    qualifications=qualifications,
                    location=location_name,
                    work_arrangement=arrangement,
                    employment_type=(
                        str(raw_job.get("employmentType")).strip()
                        if raw_job.get("employmentType")
                        else None
                    ),
                    experience_requirements=None,
                    compensation=compensation,
                    application_url=apply_url.strip(),
                    source_published_at=(
                        str(published_at).strip() if published_at else None
                    ),
                    raw_metadata={
                        "board_name": board_name,
                        "department": raw_job.get("department"),
                        "team": raw_job.get("team"),
                        "job_url": raw_job.get("jobUrl"),
                    },
                )
            )

        return AdapterFetchResult(
            listings=listings,
            page_structure_fingerprint="ashby-posting-api-v1",
            warnings=warnings,
        )
