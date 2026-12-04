"""Application service orchestrating Employer Identity, Research, Verification & Deduplication.

Strictly isolated from candidate profiles, resumes, and Gemini APIs.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlparse

from pursue_api.core.exceptions import (
    DomainValidationError,
    ResourceNotFoundError,
    SourceFetchError,
    UnsafeSourceURLError,
)
from pursue_api.domain.discovery import (
    DiscoveredJobRecord,
    JobObservationRecord,
    RegisteredSource,
)
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_intelligence import (
    AliasResolutionStatus,
    DuplicateRepostRelationRecord,
    EmployerAliasRecord,
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
    EmployerResearchRunRecord,
    UrlProbeResult,
    VacancyVerificationRecord,
    classify_employer_kind,
    compare_employer_candidates,
    detect_duplicate_and_repost_relations,
    detect_vacancy_closed_marker,
    evaluate_vacancy_verification,
    extract_root_domain,
    is_recognized_ats_url,
    normalize_employer_name,
)
from pursue_api.integrations.discovery.http_client import HttpClientProtocol
from pursue_api.integrations.discovery.robots import ensure_robots_allowed
from pursue_api.integrations.employer_research.base import (
    EmployerResearchFinding,
    EmployerResearchProvider,
    EmployerResearchQuery,
)
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository

logger = logging.getLogger("pursue_api.domain.employer")


@dataclass(frozen=True, slots=True)
class EmployerDetailView:
    """Hydrated employer profile with aliases, evidence, snapshot, runs, and jobs."""

    employer: EmployerRecord
    aliases: list[EmployerAliasRecord]
    evidence: list[EmployerEvidenceRecord]
    latest_snapshot: EmployerIntelligenceSnapshot | None
    research_runs: list[EmployerResearchRunRecord]
    linked_jobs: list[DiscoveredJobRecord]
    is_stale: bool


@dataclass(frozen=True, slots=True)
class JobCredibilityDetailView:
    """Combined vacancy verification, history, duplicate/repost signals, and employer intel."""

    job: DiscoveredJobRecord
    employer: EmployerRecord | None
    employer_evidence: list[EmployerEvidenceRecord]
    latest_verification: VacancyVerificationRecord
    verification_history: list[VacancyVerificationRecord]
    duplicate_relations: list[DuplicateRepostRelationRecord]
    latest_snapshot: EmployerIntelligenceSnapshot | None = None


class EmployerIntelligenceService:
    """Orchestrates public employer resolution, intelligence, and vacancy verification."""

    def __init__(
        self,
        *,
        repository: SQLCipherEmployerRepository,
        discovery_service: DiscoveryService,
        providers: list[EmployerResearchProvider] | None = None,
        http_client: HttpClientProtocol | None = None,
        stale_threshold_hours: int = 168,
    ) -> None:
        self._repository = repository
        self._discovery_service = discovery_service
        self._providers = providers or []
        self._http = http_client
        self._stale_threshold_hours = stale_threshold_hours

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _is_employer_stale(self, employer: EmployerRecord) -> bool:
        if not employer.last_researched_at:
            return True
        try:
            last_dt = datetime.fromisoformat(employer.last_researched_at.replace("Z", "+00:00"))
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            age_hours = (self._now() - last_dt).total_seconds() / 3600.0
            return age_hours > float(employer.stale_after_hours)
        except ValueError:
            return True

    def _match_job_to_employer(
        self,
        *,
        job: DiscoveredJobRecord,
        source: RegisteredSource | None,
        employers: list[EmployerRecord],
        aliases: list[EmployerAliasRecord],
    ) -> EmployerRecord | None:
        # 1. Exact confirmed alias by source_id or normalized name
        norm_job_emp = normalize_employer_name(job.employer_name)
        by_id = {e.employer_id: e for e in employers}
        for alias in aliases:
            if alias.resolution_status == "confirmed":
                if (source and alias.source_id == source.source_id) or (
                    alias.normalized_alias == norm_job_emp
                ):
                    if alias.employer_id in by_id:
                        return by_id[alias.employer_id]

        # 2. Direct match by normalized canonical name or official root domain
        job_domain = extract_root_domain(job.application_url) or (
            extract_root_domain(source.career_page_url) if source else None
        )
        for emp in employers:
            if job_domain and emp.official_domain and job_domain == emp.official_domain:
                return emp
            if norm_job_emp and emp.normalized_name == norm_job_emp:
                return emp
        return None

    def resolve_employers_from_discovery(
        self, *, owner_id: str
    ) -> tuple[list[EmployerRecord], list[DuplicateRepostRelationRecord]]:
        """Resolve employer identities and duplicate/repost relationships from discovered jobs."""
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        sources = {s.source_id: s for s in self._discovery_service.list_sources(owner_id=owner_id)}
        existing_employers = self._repository.list_employers(owner_id=owner_id)
        existing_aliases = self._repository.list_aliases(owner_id=owner_id)
        now_iso = self._now_iso()

        # Group job descriptions per normalized employer to inspect intermediary markers.
        descs_by_norm: dict[str, list[str]] = {}
        for job in jobs:
            key = normalize_employer_name(job.employer_name)
            if job.description:
                descs_by_norm.setdefault(key, []).append(job.description)

        employer_by_job_id: dict[str, EmployerRecord | None] = {}
        observations_by_job: dict[str, list[JobObservationRecord]] = {}

        for job in jobs:
            _, obs = self._discovery_service.get_job(job_id=job.job_id, owner_id=owner_id)
            observations_by_job[job.job_id] = obs

            src = sources.get(job.source_id)
            matched = self._match_job_to_employer(
                job=job,
                source=src,
                employers=existing_employers,
                aliases=existing_aliases,
            )

            cand_domain = (
                extract_root_domain(src.career_page_url) if src else None
            ) or extract_root_domain(job.application_url)
            careers_url = src.career_page_url if src and src.career_page_url else None
            official_site = f"https://{cand_domain}" if cand_domain else None

            if matched is None:
                # Check ambiguous similarities before creating separate record.
                ambiguous_targets: list[tuple[EmployerRecord, float, str]] = []
                for emp in existing_employers:
                    status, conf, rationale = compare_employer_candidates(
                        candidate_name=job.employer_name,
                        candidate_domain=cand_domain,
                        existing=emp,
                    )
                    if status == "confirmed":
                        matched = emp
                        break
                    if status == "ambiguous":
                        ambiguous_targets.append((emp, conf, rationale))

                if matched is None:
                    kind, _ = classify_employer_kind(
                        employer_name=job.employer_name,
                        job_descriptions=descs_by_norm.get(normalize_employer_name(job.employer_name)),
                    )
                    emp_status = (
                        "ambiguous_review_required" if ambiguous_targets else "resolved"
                    )
                    new_emp = EmployerRecord(
                        employer_id=str(uuid.uuid4()),
                        owner_id=owner_id,
                        canonical_name=job.employer_name.strip(),
                        normalized_name=normalize_employer_name(job.employer_name),
                        employer_kind=kind,
                        official_website=official_site,
                        official_domain=cand_domain,
                        careers_page_url=careers_url,
                        identity_status=emp_status,
                        identity_confidence=0.65 if ambiguous_targets else (0.90 if cand_domain else 0.78),
                        industry=None,
                        summary=None,
                        products_services=[],
                        engineering_focus=[],
                        locations=[job.location] if job.location else [],
                        public_hiring_notes=None,
                        last_researched_at=None,
                        stale_after_hours=self._stale_threshold_hours,
                        created_at=now_iso,
                        updated_at=now_iso,
                    )
                    self._repository.upsert_employer(new_emp)
                    existing_employers.append(new_emp)
                    matched = new_emp

                    # Record ambiguous candidate matches for human review (never auto-merged!)
                    for target_emp, amb_conf, amb_rationale in ambiguous_targets:
                        amb_alias = EmployerAliasRecord(
                            alias_id=str(uuid.uuid4()),
                            employer_id=target_emp.employer_id,
                            owner_id=owner_id,
                            alias_name=job.employer_name.strip(),
                            normalized_alias=normalize_employer_name(job.employer_name),
                            alias_kind="legal_variant",
                            source_id=job.source_id,
                            board_identifier=src.board_identifier if src else None,
                            domain=cand_domain,
                            confidence=amb_conf,
                            resolution_status="ambiguous",
                            rationale=amb_rationale,
                            created_at=now_iso,
                            updated_at=now_iso,
                        )
                        self._repository.upsert_alias(amb_alias)
                        existing_aliases.append(amb_alias)

                    # Record discovery source attribution evidence
                    if src:
                        ev_list: list[EmployerEvidenceRecord] = []
                        src_url = src.career_page_url or job.application_url
                        src_type = (
                            "official_careers_page"
                            if src.adapter_type == "career_page"
                            else "official_ats_board"
                        )
                        ev_list.append(
                            EmployerEvidenceRecord(
                                evidence_id=str(uuid.uuid4()),
                                employer_id=matched.employer_id,
                                owner_id=owner_id,
                                field_name="hiring_source",
                                claim=f"Discovered via {src.adapter_type} source ({src.employer_name})",
                                value_text=src.board_identifier or src.career_page_url,
                                source_url=src_url,
                                source_type=src_type,  # type: ignore[arg-type]
                                retrieved_at=job.last_verified_at,
                                excerpt=job.title,
                                confidence=0.88 if cand_domain else 0.78,
                                verification_status=(
                                    "verified_official" if cand_domain else "system_inferred"
                                ),
                                created_at=now_iso,
                            )
                        )
                        self._repository.add_evidence(ev_list)

            # Register confirmed source alias for this matched employer
            alias_kind = (
                "ats_board"
                if src and src.adapter_type in {"greenhouse", "lever", "ashby"}
                else ("career_site" if src else "legal_variant")
            )
            confirmed_alias = EmployerAliasRecord(
                alias_id=str(uuid.uuid4()),
                employer_id=matched.employer_id,
                owner_id=owner_id,
                alias_name=job.employer_name.strip(),
                normalized_alias=normalize_employer_name(job.employer_name),
                alias_kind=alias_kind,  # type: ignore[arg-type]
                source_id=job.source_id,
                board_identifier=src.board_identifier if src else None,
                domain=cand_domain,
                confidence=0.92,
                resolution_status="confirmed",
                rationale=f"Confirmed employer source association via {job.source_kind}.",
                created_at=now_iso,
                updated_at=now_iso,
            )
            self._repository.upsert_alias(confirmed_alias)

            # Enrich missing website/careers/location only without overwriting established facts
            updated_site = matched.official_website or official_site
            updated_domain = matched.official_domain or cand_domain
            updated_careers = matched.careers_page_url or careers_url
            updated_locs = list(matched.locations)
            if job.location and job.location not in updated_locs:
                updated_locs.append(job.location)
            if (
                updated_site != matched.official_website
                or updated_domain != matched.official_domain
                or updated_careers != matched.careers_page_url
                or updated_locs != matched.locations
            ):
                matched = EmployerRecord(
                    employer_id=matched.employer_id,
                    owner_id=matched.owner_id,
                    canonical_name=matched.canonical_name,
                    normalized_name=matched.normalized_name,
                    employer_kind=matched.employer_kind,
                    official_website=updated_site,
                    official_domain=updated_domain,
                    careers_page_url=updated_careers,
                    identity_status=matched.identity_status,
                    identity_confidence=matched.identity_confidence,
                    industry=matched.industry,
                    summary=matched.summary,
                    products_services=matched.products_services,
                    engineering_focus=matched.engineering_focus,
                    locations=updated_locs,
                    public_hiring_notes=matched.public_hiring_notes,
                    last_researched_at=matched.last_researched_at,
                    stale_after_hours=matched.stale_after_hours,
                    created_at=matched.created_at,
                    updated_at=now_iso,
                )
                self._repository.upsert_employer(matched)

            employer_by_job_id[job.job_id] = matched

        relations = detect_duplicate_and_repost_relations(
            jobs=jobs,
            observations_by_job=observations_by_job,
            employer_by_job_id=employer_by_job_id,
            now_iso=now_iso,
        )
        self._repository.upsert_duplicate_relations(relations)
        return (self._repository.list_employers(owner_id=owner_id), relations)

    def list_employers(self, *, owner_id: str) -> list[EmployerDetailView]:
        employers = self._repository.list_employers(owner_id=owner_id)
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        sources = {s.source_id: s for s in self._discovery_service.list_sources(owner_id=owner_id)}
        all_aliases = self._repository.list_aliases(owner_id=owner_id)

        views: list[EmployerDetailView] = []
        for emp in employers:
            emp_aliases = [a for a in all_aliases if a.employer_id == emp.employer_id]
            linked = [
                j
                for j in jobs
                if self._match_job_to_employer(
                    job=j,
                    source=sources.get(j.source_id),
                    employers=[emp],
                    aliases=emp_aliases,
                )
                is not None
            ]
            views.append(
                EmployerDetailView(
                    employer=emp,
                    aliases=emp_aliases,
                    evidence=self._repository.list_evidence(
                        owner_id=owner_id, employer_id=emp.employer_id
                    ),
                    latest_snapshot=self._repository.get_latest_snapshot(
                        owner_id=owner_id, employer_id=emp.employer_id
                    ),
                    research_runs=self._repository.list_research_runs(
                        owner_id=owner_id, employer_id=emp.employer_id
                    ),
                    linked_jobs=linked,
                    is_stale=self._is_employer_stale(emp),
                )
            )
        return views

    def get_employer_detail(
        self, *, employer_id: str, owner_id: str
    ) -> EmployerDetailView:
        emp = self._repository.get_employer(employer_id=employer_id, owner_id=owner_id)
        if emp is None:
            raise ResourceNotFoundError(f"Employer '{employer_id}' was not found.")
        aliases = self._repository.list_aliases(owner_id=owner_id, employer_id=employer_id)
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        sources = {s.source_id: s for s in self._discovery_service.list_sources(owner_id=owner_id)}
        linked = [
            j
            for j in jobs
            if self._match_job_to_employer(
                job=j,
                source=sources.get(j.source_id),
                employers=[emp],
                aliases=aliases,
            )
            is not None
        ]
        return EmployerDetailView(
            employer=emp,
            aliases=aliases,
            evidence=self._repository.list_evidence(owner_id=owner_id, employer_id=employer_id),
            latest_snapshot=self._repository.get_latest_snapshot(
                owner_id=owner_id, employer_id=employer_id
            ),
            research_runs=self._repository.list_research_runs(
                owner_id=owner_id, employer_id=employer_id
            ),
            linked_jobs=linked,
            is_stale=self._is_employer_stale(emp),
        )

    def review_alias(
        self,
        *,
        employer_id: str,
        alias_id: str,
        owner_id: str,
        decision: AliasResolutionStatus,
        note: str | None = None,
    ) -> EmployerAliasRecord:
        if decision not in {"confirmed", "rejected"}:
            raise DomainValidationError("Alias review decision must be 'confirmed' or 'rejected'.")
        emp = self._repository.get_employer(employer_id=employer_id, owner_id=owner_id)
        if emp is None:
            raise ResourceNotFoundError(f"Employer '{employer_id}' was not found.")
        rationale = note.strip() if note and note.strip() else f"Candidate reviewed alias as {decision}."
        updated = self._repository.update_alias_status(
            owner_id=owner_id,
            employer_id=employer_id,
            alias_id=alias_id,
            status=decision,
            rationale=rationale,
            updated_at=self._now_iso(),
        )
        if updated is None:
            raise ResourceNotFoundError(f"Employer alias '{alias_id}' was not found.")
        return updated

    async def research_employer(
        self,
        *,
        employer_id: str,
        owner_id: str,
        force_refresh: bool = False,
        website_url: str | None = None,
    ) -> EmployerDetailView:
        emp = self._repository.get_employer(employer_id=employer_id, owner_id=owner_id)
        if emp is None:
            raise ResourceNotFoundError(f"Employer '{employer_id}' was not found.")

        is_stale = self._is_employer_stale(emp)
        if not force_refresh and not is_stale and not website_url:
            run_id = str(uuid.uuid4())
            now_iso = self._now_iso()
            self._repository.record_research_run(
                EmployerResearchRunRecord(
                    run_id=run_id,
                    employer_id=employer_id,
                    owner_id=owner_id,
                    status="skipped_fresh",
                    providers_queried=[],
                    evidence_added=0,
                    warnings=["Employer intelligence is still fresh; skipped duplicate research."],
                    error_code=None,
                    error_message=None,
                    started_at=now_iso,
                    finished_at=now_iso,
                )
            )
            return self.get_employer_detail(employer_id=employer_id, owner_id=owner_id)

        target_site = website_url.strip() if website_url and website_url.strip() else emp.official_website
        query = EmployerResearchQuery(
            employer_id=emp.employer_id,
            canonical_name=emp.canonical_name,
            official_website=target_site,
            careers_page_url=emp.careers_page_url,
            known_domain=extract_root_domain(target_site) or emp.official_domain,
        )

        started_at = self._now_iso()
        providers_queried: list[str] = []
        collected_findings: list[EmployerResearchFinding] = []
        warnings: list[str] = []
        all_urls: list[str] = []

        resolved_site = target_site
        resolved_careers = emp.careers_page_url
        resolved_overview = emp.summary
        resolved_industry = emp.industry
        resolved_hiring = emp.public_hiring_notes
        products = list(emp.products_services)
        eng_focus = list(emp.engineering_focus)
        locations = list(emp.locations)

        # Official values take precedence when conflict-checking third-party sources.
        official_fields: dict[str, str] = {}
        conflicting_fields: list[str] = []

        for provider in self._providers:
            providers_queried.append(provider.provider_name)
            try:
                out = await provider.research(query)
            except (SourceFetchError, UnsafeSourceURLError) as exc:
                warnings.append(f"{provider.provider_name}: {exc.message}")
                continue
            warnings.extend(out.warnings)
            all_urls.extend(out.source_urls)
            collected_findings.extend(out.findings)

            is_official_prov = provider.provider_name in {"official_website", "official_careers_page"}
            if is_official_prov:
                if out.official_website:
                    resolved_site = out.official_website
                if out.careers_page_url:
                    resolved_careers = out.careers_page_url
                if out.overview:
                    resolved_overview = out.overview
                    official_fields["overview"] = out.overview
                if out.industry:
                    resolved_industry = out.industry
                    official_fields["industry"] = out.industry
                if out.public_hiring_notes:
                    resolved_hiring = out.public_hiring_notes
            else:
                if out.overview and not resolved_overview:
                    resolved_overview = out.overview
                if out.industry:
                    if "industry" in official_fields and out.industry.lower() != official_fields["industry"].lower():
                        conflicting_fields.append("industry")
                    elif not resolved_industry:
                        resolved_industry = out.industry
                if out.overview and "overview" in official_fields and out.overview.lower() != official_fields["overview"].lower():
                    conflicting_fields.append("overview")

            for p in out.products_services:
                if p not in products:
                    products.append(p)
            for t in out.engineering_focus:
                if t not in eng_focus:
                    eng_focus.append(t)
            for loc in out.locations:
                if loc not in locations:
                    locations.append(loc)

        # Convert findings into persistent EmployerEvidenceRecord items, flagging conflicts explicitly.
        evidence_records: list[EmployerEvidenceRecord] = []
        for f in collected_findings:
            status = f.verification_status
            if (
                f.source_type == "third_party_public"
                and f.field_name in official_fields
                and f.value_text
                and f.value_text.lower() != official_fields[f.field_name].lower()
            ):
                status = "conflicting"
                if f.field_name not in conflicting_fields:
                    conflicting_fields.append(f.field_name)

            evidence_records.append(
                EmployerEvidenceRecord(
                    evidence_id=str(uuid.uuid4()),
                    employer_id=emp.employer_id,
                    owner_id=owner_id,
                    field_name=f.field_name,
                    claim=f.claim,
                    value_text=f.value_text,
                    source_url=f.source_url,
                    source_type=f.source_type,
                    retrieved_at=f.retrieved_at,
                    excerpt=f.excerpt,
                    confidence=f.confidence,
                    verification_status=status,
                    created_at=self._now_iso(),
                )
            )

        added_count = self._repository.add_evidence(evidence_records)
        finished_at = self._now_iso()
        resolved_domain = extract_root_domain(resolved_site) or emp.official_domain

        updated_emp = EmployerRecord(
            employer_id=emp.employer_id,
            owner_id=emp.owner_id,
            canonical_name=emp.canonical_name,
            normalized_name=emp.normalized_name,
            employer_kind=emp.employer_kind,
            official_website=resolved_site,
            official_domain=resolved_domain,
            careers_page_url=resolved_careers,
            identity_status=(
                "resolved"
                if (resolved_domain or emp.identity_status == "resolved")
                else emp.identity_status
            ),
            identity_confidence=(
                max(emp.identity_confidence, 0.92)
                if resolved_domain and added_count > 0
                else emp.identity_confidence
            ),
            industry=resolved_industry,
            summary=resolved_overview,
            products_services=products,
            engineering_focus=eng_focus,
            locations=locations,
            public_hiring_notes=resolved_hiring,
            last_researched_at=finished_at,
            stale_after_hours=emp.stale_after_hours,
            created_at=emp.created_at,
            updated_at=finished_at,
        )
        self._repository.upsert_employer(updated_emp)

        snapshot = EmployerIntelligenceSnapshot(
            snapshot_id=str(uuid.uuid4()),
            employer_id=emp.employer_id,
            owner_id=owner_id,
            overview=resolved_overview,
            official_website=resolved_site,
            industry=resolved_industry,
            products_and_services=products,
            engineering_and_tech=eng_focus,
            documented_locations=locations,
            careers_page_url=resolved_careers,
            public_hiring_info=resolved_hiring,
            conflicting_fields=sorted(set(conflicting_fields)),
            source_urls=sorted(set(all_urls)),
            retrieved_at=finished_at,
        )
        self._repository.save_snapshot(snapshot)

        run_status = "succeeded" if added_count > 0 else ("partial" if warnings else "succeeded")
        self._repository.record_research_run(
            EmployerResearchRunRecord(
                run_id=str(uuid.uuid4()),
                employer_id=emp.employer_id,
                owner_id=owner_id,
                status=run_status,  # type: ignore[arg-type]
                providers_queried=providers_queried,
                evidence_added=added_count,
                warnings=warnings,
                error_code=None,
                error_message=None,
                started_at=started_at,
                finished_at=finished_at,
            )
        )
        logger.info(
            "Employer public research completed.",
            extra={
                "employer_id": emp.employer_id,
                "evidence_added": added_count,
                "status": run_status,
            },
        )
        return self.get_employer_detail(employer_id=emp.employer_id, owner_id=owner_id)

    async def _probe_application_url(
        self,
        *,
        job: DiscoveredJobRecord,
        employer: EmployerRecord | None,
        source: RegisteredSource | None,
    ) -> UrlProbeResult | None:
        if self._http is None:
            return None
        try:
            await ensure_robots_allowed(self._http, job.application_url)
            res = await self._http.get(job.application_url, accept="text/html,application/json")
            closed_marker = detect_vacancy_closed_marker(res.text)
            final_host = (urlparse(res.url).hostname or "").lower().rstrip(".")
            final_root = final_host[4:] if final_host.startswith("www.") else final_host
            belongs: bool | None = None
            if is_recognized_ats_url(res.url):
                belongs = True
            elif employer and employer.official_domain:
                belongs = (
                    final_root == employer.official_domain
                    or final_root.endswith(f".{employer.official_domain}")
                )
            elif source and source.career_page_url:
                src_dom = extract_root_domain(source.career_page_url)
                if src_dom:
                    belongs = final_root == src_dom or final_root.endswith(f".{src_dom}")

            return UrlProbeResult(
                checked=True,
                http_status=res.status_code,
                final_url=res.url,
                reachable=res.status_code < 400,
                closed_marker_found=closed_marker,
                belongs_to_employer=belongs,
                error_code=None,
                error_message=None,
            )
        except UnsafeSourceURLError as exc:
            return UrlProbeResult(
                checked=True,
                http_status=None,
                final_url=None,
                reachable=False,
                closed_marker_found=None,
                belongs_to_employer=False,
                error_code="unsafe_source_url",
                error_message=exc.message,
            )
        except SourceFetchError as exc:
            http_status = (
                404
                if exc.code == "source_not_found"
                else (410 if exc.code == "source_http_410" else None)
            )
            return UrlProbeResult(
                checked=True,
                http_status=http_status,
                final_url=None,
                reachable=False,
                closed_marker_found=None,
                belongs_to_employer=None,
                error_code=exc.code,
                error_message=exc.message,
            )

    async def verify_job_vacancy(
        self,
        *,
        job_id: str,
        owner_id: str,
        check_url: bool = True,
    ) -> JobCredibilityDetailView:
        self.resolve_employers_from_discovery(owner_id=owner_id)
        job, observations = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
        sources = {s.source_id: s for s in self._discovery_service.list_sources(owner_id=owner_id)}
        source = sources.get(job.source_id)
        employers = self._repository.list_employers(owner_id=owner_id)
        aliases = self._repository.list_aliases(owner_id=owner_id)
        employer = self._match_job_to_employer(
            job=job, source=source, employers=employers, aliases=aliases
        )
        dup_relations = self._repository.list_duplicate_relations_for_job(
            owner_id=owner_id, job_id=job_id
        )

        probe = (
            await self._probe_application_url(job=job, employer=employer, source=source)
            if check_url
            else None
        )
        verification = evaluate_vacancy_verification(
            job=job,
            source=source,
            employer=employer,
            duplicate_relations=dup_relations,
            observations=observations,
            url_probe=probe,
            stale_threshold_hours=self._stale_threshold_hours,
            now_iso=self._now_iso(),
        )
        self._repository.save_verification(verification)
        return self.get_job_credibility(job_id=job_id, owner_id=owner_id)

    def get_job_credibility(
        self, *, job_id: str, owner_id: str
    ) -> JobCredibilityDetailView:
        job, observations = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
        sources = {s.source_id: s for s in self._discovery_service.list_sources(owner_id=owner_id)}
        source = sources.get(job.source_id)

        employers = self._repository.list_employers(owner_id=owner_id)
        aliases = self._repository.list_aliases(owner_id=owner_id)
        employer = self._match_job_to_employer(
            job=job, source=source, employers=employers, aliases=aliases
        )
        if employer is None:
            self.resolve_employers_from_discovery(owner_id=owner_id)
            employers = self._repository.list_employers(owner_id=owner_id)
            aliases = self._repository.list_aliases(owner_id=owner_id)
            employer = self._match_job_to_employer(
                job=job, source=source, employers=employers, aliases=aliases
            )

        dup_relations = self._repository.list_duplicate_relations_for_job(
            owner_id=owner_id, job_id=job_id
        )
        history = self._repository.list_verifications_for_job(owner_id=owner_id, job_id=job_id)
        if not history:
            initial_ver = evaluate_vacancy_verification(
                job=job,
                source=source,
                employer=employer,
                duplicate_relations=dup_relations,
                observations=observations,
                url_probe=None,
                stale_threshold_hours=self._stale_threshold_hours,
                now_iso=self._now_iso(),
            )
            self._repository.save_verification(initial_ver)
            history = [initial_ver]

        emp_evidence = (
            self._repository.list_evidence(owner_id=owner_id, employer_id=employer.employer_id)
            if employer
            else []
        )
        latest_snapshot = (
            self._repository.get_latest_snapshot(
                owner_id=owner_id, employer_id=employer.employer_id
            )
            if employer
            else None
        )
        return JobCredibilityDetailView(
            job=job,
            employer=employer,
            employer_evidence=emp_evidence,
            latest_verification=history[0],
            verification_history=history,
            duplicate_relations=dup_relations,
            latest_snapshot=latest_snapshot,
        )
