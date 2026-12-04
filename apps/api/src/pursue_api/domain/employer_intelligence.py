"""Domain models and pure verification logic for Employer Intelligence & Vacancy Verification.

This subsystem operates strictly on public employer/job information and NEVER
accesses candidate profiles, resumes, contact info, or private candidate evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Literal
from urllib.parse import urlparse

from pursue_api.domain.discovery import (
    DiscoveredJobRecord,
    JobObservationRecord,
    RegisteredSource,
)

EmployerKind = Literal[
    "direct_employer",
    "recruitment_agency",
    "staffing_intermediary",
    "unknown",
]
IdentityResolutionStatus = Literal[
    "resolved",
    "ambiguous_review_required",
    "unresolved",
]
AliasResolutionStatus = Literal["confirmed", "ambiguous", "rejected"]
EmployerSourceType = Literal[
    "official_website",
    "official_careers_page",
    "official_ats_board",
    "third_party_public",
    "system_inferred",
]
EvidenceTrustStatus = Literal[
    "verified_official",
    "reported_third_party",
    "system_inferred",
    "conflicting",
    "unknown",
]
VacancyVerificationStatus = Literal[
    "verified",
    "likely_valid",
    "unverified",
    "stale",
    "expired",
    "conflicting_information",
]
DuplicateRelationshipType = Literal[
    "cross_platform_same_vacancy",
    "reposted_new_identifier",
    "updated_description_or_link",
    "ambiguous_similar_distinct_role",
]
ResearchRunStatus = Literal["succeeded", "partial", "failed", "skipped_fresh"]

_RECOGNIZED_ATS_HOSTS: frozenset[str] = frozenset(
    {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards-api.greenhouse.io",
        "jobs.lever.co",
        "api.lever.co",
        "jobs.ashbyhq.com",
        "api.ashbyhq.com",
    }
)

_LEGAL_ENTITY_SUFFIXES: frozenset[str] = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "gmbh",
        "plc",
        "ag",
        "sa",
        "sas",
        "bv",
        "pty",
        "lp",
        "llp",
        "group",
        "holdings",
    }
)

_STAFFING_MARKERS: tuple[str, ...] = (
    "staffing",
    "recruiting",
    "recruitment",
    "talent partners",
    "talent solutions",
    "headhunters",
    "executive search",
    "placement agency",
    "employment agency",
    "manpower",
)

_INTERMEDIARY_JOB_PHRASES: tuple[str, ...] = (
    "on behalf of our client",
    "our client is seeking",
    "our confidential client",
    "direct hire client",
    "staffing firm",
    "recruitment agency",
)

_CLOSED_VACANCY_PHRASES: tuple[str, ...] = (
    "position has been filled",
    "job is no longer available",
    "no longer accepting applications",
    "this job has closed",
    "job not found",
    "listing has expired",
    "sorry, we couldn't find",
)


@dataclass(frozen=True, slots=True)
class EmployerRecord:
    """Persistent resolved employer identity and structured summary."""

    employer_id: str
    owner_id: str
    canonical_name: str
    normalized_name: str
    employer_kind: EmployerKind
    official_website: str | None
    official_domain: str | None
    careers_page_url: str | None
    identity_status: IdentityResolutionStatus
    identity_confidence: float
    industry: str | None
    summary: str | None
    products_services: list[str]
    engineering_focus: list[str]
    locations: list[str]
    public_hiring_notes: str | None
    last_researched_at: str | None
    stale_after_hours: int
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class EmployerAliasRecord:
    """Source-specific name, ATS board, or subsidiary linked to an employer."""

    alias_id: str
    employer_id: str
    owner_id: str
    alias_name: str
    normalized_alias: str
    alias_kind: Literal["legal_variant", "ats_board", "career_site", "subsidiary", "intermediary_reference"]
    source_id: str | None
    board_identifier: str | None
    domain: str | None
    confidence: float
    resolution_status: AliasResolutionStatus
    rationale: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class EmployerEvidenceRecord:
    """Evidence-backed claim about an employer with source URL, trust tier, and timestamp."""

    evidence_id: str
    employer_id: str
    owner_id: str
    field_name: str
    claim: str
    value_text: str | None
    source_url: str
    source_type: EmployerSourceType
    retrieved_at: str
    excerpt: str | None
    confidence: float
    verification_status: EvidenceTrustStatus
    created_at: str


@dataclass(frozen=True, slots=True)
class EmployerIntelligenceSnapshot:
    """Point-in-time structured intelligence compiled from verified & reported evidence."""

    snapshot_id: str
    employer_id: str
    owner_id: str
    overview: str | None
    official_website: str | None
    industry: str | None
    products_and_services: list[str]
    engineering_and_tech: list[str]
    documented_locations: list[str]
    careers_page_url: str | None
    public_hiring_info: str | None
    conflicting_fields: list[str]
    source_urls: list[str]
    retrieved_at: str


@dataclass(frozen=True, slots=True)
class VacancyVerificationRecord:
    """Transparent verification record for a single discovered job listing."""

    verification_id: str
    job_id: str
    employer_id: str | None
    owner_id: str
    status: VacancyVerificationStatus
    confidence: float
    originates_from_official_source: bool
    application_url_valid: bool | None
    application_url_belongs_to_employer: bool | None
    recently_verified: bool
    multi_source_confirmed: bool
    source_conflict_detected: bool
    employer_identity_established: bool
    original_published_at: str | None
    first_seen_at: str
    last_verified_at: str
    checks_performed: list[str]
    conflicting_or_missing_notes: list[str]
    rationale: str
    verified_at: str


@dataclass(frozen=True, slots=True)
class DuplicateRepostRelationRecord:
    """Detected cross-source duplicate, repost, update, or ambiguous similar job."""

    relation_id: str
    owner_id: str
    job_id: str
    related_job_id: str
    employer_id: str | None
    relationship_type: DuplicateRelationshipType
    confidence: float
    auto_merged: bool
    rationale: str
    detected_at: str


@dataclass(frozen=True, slots=True)
class EmployerResearchRunRecord:
    """Execution audit record for public employer research."""

    run_id: str
    employer_id: str
    owner_id: str
    status: ResearchRunStatus
    providers_queried: list[str]
    evidence_added: int
    warnings: list[str]
    error_code: str | None
    error_message: str | None
    started_at: str
    finished_at: str | None


def normalize_employer_name(raw_name: str) -> str:
    """Normalize an employer name by stripping punctuation and common corporate entity suffixes."""
    cleaned = re.sub(r"[^\w\s]", " ", raw_name.strip().lower())
    tokens = [t for t in cleaned.split() if t]
    while len(tokens) > 1 and tokens[-1] in _LEGAL_ENTITY_SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def extract_root_domain(url: str | None) -> str | None:
    """Extract normalized host without leading www., returning None for shared ATS hosts."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return None
    if host.startswith("www."):
        host = host[4:]
    if host in _RECOGNIZED_ATS_HOSTS:
        return None
    return host


def is_recognized_ats_url(url: str | None) -> bool:
    """Return True when URL points to a recognized public ATS domain."""
    if not url:
        return False
    host = (urlparse(url.strip()).hostname or "").strip().lower().rstrip(".")
    return host in _RECOGNIZED_ATS_HOSTS


def classify_employer_kind(
    *,
    employer_name: str,
    job_descriptions: list[str] | None = None,
) -> tuple[EmployerKind, list[str]]:
    """Distinguish direct employers vs. recruitment agencies or staffing intermediaries."""
    reasons: list[str] = []
    name_low = employer_name.lower()
    for marker in _STAFFING_MARKERS:
        if marker in name_low:
            kind: EmployerKind = (
                "recruitment_agency"
                if any(k in marker for k in ("recruit", "search", "headhunt"))
                else "staffing_intermediary"
            )
            reasons.append(f"Employer name contains intermediary marker '{marker}'.")
            return (kind, reasons)

    combined_desc = " ".join(job_descriptions or []).lower()
    for phrase in _INTERMEDIARY_JOB_PHRASES:
        if phrase in combined_desc:
            reasons.append(f"Listing text references third-party placement ('{phrase}').")
            return ("staffing_intermediary", reasons)

    return ("direct_employer", reasons)


def compare_employer_candidates(
    *,
    candidate_name: str,
    candidate_domain: str | None,
    existing: EmployerRecord,
) -> tuple[AliasResolutionStatus | None, float, str]:
    """Evaluate whether a candidate employer reference matches an existing employer.

    Returns (status, confidence, rationale) or (None, 0.0, '') if distinct.
    Never auto-confirms uncertain matches.
    """
    norm_cand = normalize_employer_name(candidate_name)
    if candidate_domain and existing.official_domain and candidate_domain == existing.official_domain:
        return (
            "confirmed",
            0.96,
            f"Matches verified official domain '{existing.official_domain}'.",
        )
    if norm_cand and norm_cand == existing.normalized_name:
        return (
            "confirmed",
            0.92,
            f"Exact normalized employer name match ('{norm_cand}').",
        )

    # Check partial overlap or high fuzzy similarity -> ambiguous review required (do not auto-merge)
    if norm_cand and existing.normalized_name:
        ratio = SequenceMatcher(None, norm_cand, existing.normalized_name).ratio()
        toks_a = set(norm_cand.split())
        toks_b = set(existing.normalized_name.split())
        # Distinct short names like "Acme" vs "Beta" won't match; "Acme AI" vs "Acme" or typos will be ambiguous.
        shared_prefix = (
            bool(toks_a & toks_b)
            and min(len(toks_a), len(toks_b)) >= 1
            and ratio >= 0.58
        )
        if ratio >= 0.78 or shared_prefix:
            return (
                "ambiguous",
                round(ratio, 2),
                f"Uncertain similarity between '{candidate_name}' and '{existing.canonical_name}' (score {ratio:.2f}); manual review preserved.",
            )

    return (None, 0.0, "")


def detect_vacancy_closed_marker(response_text: str) -> str | None:
    """Check untrusted HTML/text response for explicit closed/removed vacancy messages."""
    lowered = response_text[:20000].lower()
    for phrase in _CLOSED_VACANCY_PHRASES:
        if phrase in lowered:
            return phrase
    return None


@dataclass(frozen=True, slots=True)
class UrlProbeResult:
    """Outcome of SSRF-safe live URL verification for an application link."""

    checked: bool
    http_status: int | None
    final_url: str | None
    reachable: bool
    closed_marker_found: str | None
    belongs_to_employer: bool | None
    error_code: str | None
    error_message: str | None


def check_application_url_ownership(
    *,
    application_url: str,
    employer: EmployerRecord | None,
    source: RegisteredSource | None,
) -> tuple[bool, bool | None, list[str]]:
    """Validate structural URL hygiene and domain alignment with employer or recognized ATS."""
    notes: list[str] = []
    parsed = urlparse(application_url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        notes.append("Application URL lacks valid public HTTP(S) scheme or hostname.")
        return (False, False, notes)

    host = parsed.hostname.lower().rstrip(".")
    app_root = host[4:] if host.startswith("www.") else host

    if is_recognized_ats_url(application_url):
        if source and source.board_identifier:
            board = source.board_identifier.strip().lower()
            if board and board in application_url.lower():
                return (True, True, notes)
            notes.append("ATS URL does not visibly include the registered board slug.")
            return (True, None, notes)
        return (True, True, notes)

    if employer and employer.official_domain:
        if app_root == employer.official_domain or app_root.endswith(f".{employer.official_domain}"):
            return (True, True, notes)
        notes.append(
            f"Application domain '{app_root}' differs from employer's official domain '{employer.official_domain}'."
        )
        return (True, False, notes)

    if source and source.career_page_url:
        src_host = extract_root_domain(source.career_page_url)
        if src_host and (app_root == src_host or app_root.endswith(f".{src_host}")):
            return (True, True, notes)

    notes.append(
        f"Application host '{app_root}' is neither a recognized ATS nor a verified official employer domain."
    )
    return (True, None, notes)


def evaluate_vacancy_verification(
    *,
    job: DiscoveredJobRecord,
    source: RegisteredSource | None,
    employer: EmployerRecord | None,
    duplicate_relations: list[DuplicateRepostRelationRecord],
    observations: list[JobObservationRecord],
    url_probe: UrlProbeResult | None = None,
    stale_threshold_hours: int = 168,
    now_iso: str | None = None,
) -> VacancyVerificationRecord:
    """Compute a transparent, evidence-backed VacancyVerificationRecord."""
    import uuid

    resolved_now = now_iso or datetime.now(timezone.utc).isoformat()
    checks: list[str] = []
    notes: list[str] = []

    is_recognized_ats = job.source_kind in {"greenhouse", "lever", "ashby"}
    is_official_career = job.source_kind == "career_page" and bool(source and source.career_page_url)
    originates_official = bool(
        is_recognized_ats
        or (
            is_official_career
            and employer is not None
            and employer.official_domain is not None
            and extract_root_domain(source.career_page_url if source else None) == employer.official_domain
        )
    )
    if is_recognized_ats:
        checks.append(f"Source adapter '{job.source_kind}' is a recognized ATS platform.")
    elif is_official_career:
        checks.append("Originates from a registered employer career page.")
    else:
        notes.append("Originating source is not yet confirmed as an official employer domain.")

    # Application URL structural & ownership evaluation
    struct_valid, struct_belongs, url_notes = check_application_url_ownership(
        application_url=job.application_url,
        employer=employer,
        source=source,
    )
    notes.extend(url_notes)
    app_url_valid: bool | None = struct_valid
    app_url_belongs: bool | None = struct_belongs

    probe_closed = False
    probe_transient_failure = False
    if url_probe is not None and url_probe.checked:
        checks.append("Checked live application URL safely via SSRF-guarded HTTP client.")
        if url_probe.belongs_to_employer is not None:
            app_url_belongs = url_probe.belongs_to_employer
        if url_probe.closed_marker_found:
            probe_closed = True
            app_url_valid = False
            notes.append(
                f"Application page explicitly indicates vacancy closed ('{url_probe.closed_marker_found}')."
            )
        elif url_probe.http_status in {404, 410}:
            probe_closed = True
            app_url_valid = False
            notes.append(f"Application URL returned HTTP {url_probe.http_status} (removed/gone).")
        elif url_probe.error_code in {"unsafe_source_url"}:
            app_url_valid = False
            notes.append("Application URL failed SSRF/safety validation.")
        elif not url_probe.reachable:
            # Transient error / rate limit / timeout must NEVER mark vacancy expired.
            probe_transient_failure = True
            app_url_valid = None
            notes.append(
                f"Temporary unavailability checking application URL ({url_probe.error_code or 'unreachable'}); vacancy not assumed expired."
            )

    # Freshness evaluation using latest verification timestamp
    try:
        verified_dt = datetime.fromisoformat(job.last_verified_at.replace("Z", "+00:00"))
        if verified_dt.tzinfo is None:
            verified_dt = verified_dt.replace(tzinfo=timezone.utc)
        now_dt = datetime.fromisoformat(resolved_now.replace("Z", "+00:00"))
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=timezone.utc)
        age_hours = max(0.0, (now_dt - verified_dt).total_seconds() / 3600.0)
    except ValueError:
        age_hours = 0.0

    recently_verified = age_hours <= float(stale_threshold_hours)
    if recently_verified:
        checks.append(f"Verified within the last {stale_threshold_hours} hours.")
    else:
        notes.append(f"Last verified {age_hours:.1f}h ago (exceeds {stale_threshold_hours}h freshness window).")

    if source and source.health_status == "failing":
        notes.append(
            "Discovery source experienced recent fetch failures; temporary source failure does not mark vacancy expired."
        )

    multi_source = any(
        r.relationship_type == "cross_platform_same_vacancy" for r in duplicate_relations
    )
    if multi_source:
        checks.append("Corroborated across multiple discovered job sources.")

    reposted_or_updated = any(
        o.event_type in {"updated", "reposted"} for o in observations
    )
    if reposted_or_updated:
        checks.append("Observation history records updates or repost transitions.")

    employer_established = bool(
        employer is not None
        and employer.identity_status == "resolved"
        and employer.employer_kind == "direct_employer"
    )
    if employer and employer.employer_kind != "direct_employer":
        notes.append(f"Identified as '{employer.employer_kind}' rather than direct employer.")
    elif employer and employer.identity_status != "resolved":
        notes.append("Employer identity resolution still requires review or corroboration.")

    # Source / link conflicts
    source_conflict = bool(
        app_url_belongs is False
        or any(r.relationship_type == "updated_description_or_link" for r in duplicate_relations)
    )
    if app_url_belongs is False:
        notes.append("Application URL host conflicts with expected employer domain.")

    # Final status decision (strictly faithful to Section 4)
    if job.status == "expired" or probe_closed:
        status: VacancyVerificationStatus = "expired"
        confidence = 0.90 if job.status == "expired" else 0.85
        rationale = "Vacancy marked expired from verified clean crawl removal or closed application page."
    elif source_conflict:
        status = "conflicting_information"
        confidence = 0.40
        rationale = "Conflicting employer/source domain or changed application details detected."
    elif not recently_verified:
        status = "stale"
        confidence = 0.45
        rationale = "Vacancy verification timestamp is older than freshness threshold."
    elif probe_transient_failure or (source and source.health_status == "failing"):
        status = "unverified"
        confidence = 0.40
        rationale = "Source or link temporarily unreachable; kept unverified without assuming expiration."
    elif (
        originates_official
        and employer_established
        and (app_url_valid is not False)
        and (app_url_belongs is True)
        and recently_verified
    ):
        status = "verified"
        confidence = 0.92 if (url_probe and url_probe.reachable) or multi_source else 0.86
        rationale = "Verified official ATS or career-page vacancy with consistent employer identity and application URL."
    elif (is_recognized_ats or is_official_career or multi_source) and (app_url_valid is not False):
        status = "likely_valid"
        confidence = 0.70
        rationale = "Consistent public source evidence, though full official domain corroboration or direct ownership is partial."
    else:
        status = "unverified"
        confidence = 0.45
        rationale = "Insufficient official employer corroboration; HTTP reachability alone does not certify vacancy validity."

    return VacancyVerificationRecord(
        verification_id=str(uuid.uuid4()),
        job_id=job.job_id,
        employer_id=employer.employer_id if employer else None,
        owner_id=job.owner_id,
        status=status,
        confidence=round(confidence, 2),
        originates_from_official_source=originates_official,
        application_url_valid=app_url_valid,
        application_url_belongs_to_employer=app_url_belongs,
        recently_verified=recently_verified,
        multi_source_confirmed=multi_source,
        source_conflict_detected=source_conflict,
        employer_identity_established=employer_established,
        original_published_at=job.source_published_at,
        first_seen_at=job.first_seen_at,
        last_verified_at=job.last_verified_at,
        checks_performed=checks,
        conflicting_or_missing_notes=notes,
        rationale=rationale,
        verified_at=resolved_now,
    )


def detect_duplicate_and_repost_relations(
    *,
    jobs: list[DiscoveredJobRecord],
    observations_by_job: dict[str, list[JobObservationRecord]],
    employer_by_job_id: dict[str, EmployerRecord | None],
    now_iso: str,
) -> list[DuplicateRepostRelationRecord]:
    """Detect duplicates, reposts with new IDs, updated links, and ambiguous similar roles."""
    import uuid

    relations: list[DuplicateRepostRelationRecord] = []
    seen_pairs: set[tuple[str, str, str]] = set()

    for i, job_a in enumerate(jobs):
        obs_a = observations_by_job.get(job_a.job_id, [])
        # Single-job update/repost history inspection
        app_urls = {
            str(o.snapshot.get("application_url", "")).strip()
            for o in obs_a
            if isinstance(o.snapshot, dict) and o.snapshot.get("application_url")
        }
        has_update_obs = any(o.event_type == "updated" for o in obs_a)
        if len(app_urls) > 1 or has_update_obs:
            pair_key = (job_a.job_id, job_a.job_id, "updated_description_or_link")
            if pair_key not in seen_pairs:
                seen_pairs.add(pair_key)
                relations.append(
                    DuplicateRepostRelationRecord(
                        relation_id=str(uuid.uuid4()),
                        owner_id=job_a.owner_id,
                        job_id=job_a.job_id,
                        related_job_id=job_a.job_id,
                        employer_id=(
                            emp.employer_id if (emp := employer_by_job_id.get(job_a.job_id)) else None
                        ),
                        relationship_type="updated_description_or_link",
                        confidence=0.95,
                        auto_merged=False,
                        rationale=(
                            "Changed application URL across observations."
                            if len(app_urls) > 1
                            else "Updated listing content fingerprint recorded in observation history."
                        ),
                        detected_at=now_iso,
                    )
                )

        emp_a = employer_by_job_id.get(job_a.job_id)
        norm_emp_a = emp_a.normalized_name if emp_a else normalize_employer_name(job_a.employer_name)
        title_a = re.sub(r"\s+", " ", job_a.title.strip().lower())
        desc_a = (job_a.description or "")[:1500].lower()

        for job_b in jobs[i + 1 :]:
            emp_b = employer_by_job_id.get(job_b.job_id)
            norm_emp_b = emp_b.normalized_name if emp_b else normalize_employer_name(job_b.employer_name)
            same_employer_id = bool(
                emp_a is not None and emp_b is not None and emp_a.employer_id == emp_b.employer_id
            )
            if not same_employer_id and norm_emp_a != norm_emp_b:
                continue

            title_b = re.sub(r"\s+", " ", job_b.title.strip().lower())
            desc_b = (job_b.description or "")[:1500].lower()
            title_ratio = SequenceMatcher(None, title_a, title_b).ratio()
            desc_ratio = SequenceMatcher(None, desc_a, desc_b).ratio() if (desc_a and desc_b) else 0.0

            rel_type: DuplicateRelationshipType | None = None
            conf = 0.0
            rationale = ""

            loc_a = (job_a.location or "").strip().lower()
            loc_b = (job_b.location or "").strip().lower()
            same_cross_platform = job_a.source_id != job_b.source_id and (
                job_a.canonical_dedup_key == job_b.canonical_dedup_key
                or (title_a == title_b and (loc_a == loc_b or not loc_a or not loc_b))
            )
            if same_cross_platform:
                rel_type = "cross_platform_same_vacancy"
                conf = 0.94
                rationale = f"Same normalized employer, title, and location across different sources ('{job_a.source_kind}' vs '{job_b.source_kind}')."
            elif (
                job_a.external_listing_id != job_b.external_listing_id
                and (title_a == title_b or title_ratio >= 0.9)
                and (desc_ratio >= 0.72 or job_a.status == "expired" or job_b.status == "expired")
            ):
                rel_type = "reposted_new_identifier"
                conf = 0.84
                rationale = (
                    f"Same employer and matching title/description with different external IDs "
                    f"('{job_a.external_listing_id}' vs '{job_b.external_listing_id}')."
                )
            elif title_ratio >= 0.52 and title_a != title_b:
                rel_type = "ambiguous_similar_distinct_role"
                conf = round(title_ratio, 2)
                rationale = (
                    f"Same employer with partially similar titles ('{job_a.title}' vs '{job_b.title}'); "
                    "preserved separately as likely distinct positions."
                )

            if rel_type is None:
                continue

            emp_id = emp_a.employer_id if emp_a else (emp_b.employer_id if emp_b else None)
            for src_id, dst_id in ((job_a.job_id, job_b.job_id), (job_b.job_id, job_a.job_id)):
                pair_key = (src_id, dst_id, rel_type)
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    relations.append(
                        DuplicateRepostRelationRecord(
                            relation_id=str(uuid.uuid4()),
                            owner_id=job_a.owner_id,
                            job_id=src_id,
                            related_job_id=dst_id,
                            employer_id=emp_id,
                            relationship_type=rel_type,
                            confidence=conf,
                            auto_merged=False,
                            rationale=rationale,
                            detected_at=now_iso,
                        )
                    )

    return relations
