"""Configurable provider protocol and models for public employer intelligence research."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from pursue_api.domain.employer_intelligence import (
    EmployerSourceType,
    EvidenceTrustStatus,
)


@dataclass(frozen=True, slots=True)
class EmployerResearchQuery:
    """Strictly public employer query inputs (zero candidate PII allowed)."""

    employer_id: str
    canonical_name: str
    official_website: str | None
    careers_page_url: str | None
    known_domain: str | None


@dataclass(frozen=True, slots=True)
class EmployerResearchFinding:
    """Single source-attributed finding returned by an EmployerResearchProvider."""

    field_name: str
    claim: str
    value_text: str | None
    source_url: str
    source_type: EmployerSourceType
    retrieved_at: str
    excerpt: str | None
    confidence: float
    verification_status: EvidenceTrustStatus


@dataclass(frozen=True, slots=True)
class EmployerResearchProviderOutput:
    """Structured output returned by one configurable employer research provider."""

    provider_name: str
    official_website: str | None = None
    careers_page_url: str | None = None
    overview: str | None = None
    industry: str | None = None
    products_services: list[str] = field(default_factory=list)
    engineering_focus: list[str] = field(default_factory=list)
    locations: list[str] = field(default_factory=list)
    public_hiring_notes: str | None = None
    findings: list[EmployerResearchFinding] = field(default_factory=list)
    source_urls: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class EmployerResearchProvider(Protocol):
    """Abstract configurable provider boundary for public employer research."""

    @property
    def provider_name(self) -> str: ...

    async def research(
        self, query: EmployerResearchQuery
    ) -> EmployerResearchProviderOutput: ...
