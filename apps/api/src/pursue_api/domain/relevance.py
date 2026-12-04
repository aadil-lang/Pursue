"""Deterministic, local-first candidate-aware job relevance engine.

This module intentionally executes 100% locally without calling Gemini or any
external network service. Discovered job fields are treated as untrusted text.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.candidate import (
    AvailabilityConstraints,
    CandidateProfileData,
    CandidateProfileRecord,
    CareerGoalEntry,
    CertificationEntry,
    CompensationExpectations,
    DomainCapabilityEntry,
    EducationEntry,
    EmploymentPreferences,
    EvidenceRecord,
    ProjectEntry,
    SkillEntry,
    TargetRoleEntry,
    WorkExperienceEntry,
)
from pursue_api.domain.discovery import DiscoveredJobRecord, JobCompensation, WorkArrangement

SearchBreadth = Literal["focused", "balanced", "expanded"]
ExperienceFlexibility = Literal["exact", "adjacent_lower", "entry_or_transition"]
CompensationFlexibility = Literal["non_negotiable_min", "flexible_range", "wider_exploration"]
LocationStrategy = Literal[
    "remote_only", "remote_or_hybrid", "open_to_onsite", "geographic_restricted"
]
CareerDirection = Literal[
    "target_roles_priority", "include_adjacent_technical", "explore_transferable"
]
TemporarySearchMode = Literal[
    "none", "return_to_employment", "stepping_stone", "temporary_broaden"
]
OpportunityCategory = Literal[
    "strong_match",
    "adjacent_opportunity",
    "flexible_opportunity",
    "stretch_opportunity",
    "not_suitable",
]
DimensionStatus = Literal["matched", "partial", "unknown", "mismatch", "not_applicable"]
FeedbackType = Literal[
    "relevant",
    "not_relevant",
    "already_applied",
    "not_interested",
    "incorrectly_matched",
    "save_for_later",
]

EvaluationDimensionName = Literal[
    "eligibility_and_mandatory_constraints",
    "experience_and_seniority",
    "technical_skills",
    "responsibilities_and_projects",
    "domain_knowledge",
    "education_and_certifications",
    "location_and_work_arrangement",
    "compensation_alignment",
    "employment_type_and_availability",
    "career_direction_and_transferable_fit",
]


class HardConstraintFlags(BaseModel):
    """Explicit candidate hard constraints that cannot be silently relaxed."""

    model_config = ConfigDict(extra="forbid")

    enforce_work_arrangement: bool = True
    enforce_location: bool = True
    enforce_compensation_floor: bool = False
    enforce_employment_type: bool = True
    enforce_mandatory_licenses_or_clearances: bool = True


class StrategyCoreSettings(BaseModel):
    """Snapshot of core strategy levers saved when a temporary search mode activates."""

    model_config = ConfigDict(extra="forbid")

    search_breadth: SearchBreadth = "balanced"
    experience_flexibility: ExperienceFlexibility = "exact"
    compensation_flexibility: CompensationFlexibility = "flexible_range"
    compensation_min_override: float | None = Field(default=None, ge=0.0)
    compensation_target_override: float | None = Field(default=None, ge=0.0)
    compensation_currency_override: str | None = None
    location_strategy: LocationStrategy = "remote_or_hybrid"
    allowed_locations: list[str] = Field(default_factory=list)
    career_direction: CareerDirection = "target_roles_priority"
    hard_constraints: HardConstraintFlags = Field(default_factory=HardConstraintFlags)


class OpportunityStrategyInput(BaseModel):
    """Candidate-controlled strategy configuration payload."""

    model_config = ConfigDict(extra="forbid")

    search_breadth: SearchBreadth = "balanced"
    experience_flexibility: ExperienceFlexibility = "exact"
    compensation_flexibility: CompensationFlexibility = "flexible_range"
    compensation_min_override: float | None = Field(default=None, ge=0.0)
    compensation_target_override: float | None = Field(default=None, ge=0.0)
    compensation_currency_override: str | None = Field(default=None, max_length=12)
    location_strategy: LocationStrategy = "remote_or_hybrid"
    allowed_locations: list[str] = Field(default_factory=list)
    career_direction: CareerDirection = "target_roles_priority"
    hard_constraints: HardConstraintFlags = Field(default_factory=HardConstraintFlags)
    temporary_mode: TemporarySearchMode = "none"
    temporary_mode_expires_at: str | None = None
    temporary_mode_reason: str | None = Field(default=None, max_length=400)


@dataclass(frozen=True, slots=True)
class OpportunityStrategyRecord:
    """Persisted candidate opportunity strategy with temporary mode snapshot."""

    strategy_id: str
    profile_id: str
    owner_id: str
    version: int
    search_breadth: SearchBreadth
    experience_flexibility: ExperienceFlexibility
    compensation_flexibility: CompensationFlexibility
    compensation_min_override: float | None
    compensation_target_override: float | None
    compensation_currency_override: str | None
    location_strategy: LocationStrategy
    allowed_locations: list[str]
    career_direction: CareerDirection
    hard_constraints: HardConstraintFlags
    temporary_mode: TemporarySearchMode
    temporary_mode_expires_at: str | None
    temporary_mode_reason: str | None
    previous_settings_snapshot: StrategyCoreSettings | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class StrategyVersionRecord:
    """Immutable version snapshot of an opportunity strategy change."""

    version_id: str
    strategy_id: str
    profile_id: str
    owner_id: str
    version: int
    strategy_snapshot: dict[str, Any]
    change_summary: str
    created_at: str


class SupportingEvidenceRef(BaseModel):
    """Reference linking an evaluation point back to stored candidate evidence."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str
    attribute_path: str
    claim: str
    source_type: str
    verification_status: str
    relevance_note: str


class EvaluationDimensionResult(BaseModel):
    """Result for one of the 10 transparent job evaluation dimensions."""

    model_config = ConfigDict(extra="forbid")

    dimension: EvaluationDimensionName
    status: DimensionStatus
    score: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=1.0)
    rationale: str
    hard_constraint_failed: bool = False
    matched_items: list[str] = Field(default_factory=list)
    missing_items: list[str] = Field(default_factory=list)


class JobEvaluationResult(BaseModel):
    """Structured, explainable local evaluation of a single job against a candidate."""

    model_config = ConfigDict(extra="forbid")

    category: OpportunityCategory
    composite_score: float = Field(ge=0.0, le=100.0)
    base_score: float = Field(ge=0.0, le=100.0)
    feedback_adjustment: float
    category_rationale: str
    why_it_matches: list[str]
    supporting_evidence: list[SupportingEvidenceRef]
    matching_responsibilities_and_projects: list[str]
    missing_required_qualifications: list[str]
    missing_preferred_qualifications: list[str]
    trade_offs: list[str]
    unverified_or_uncertain_requirements: list[str]
    hard_constraint_failures: list[str]
    dimensions: list[EvaluationDimensionResult]
    evidence_ids_used: list[str]
    candidate_context_fingerprint: str


@dataclass(frozen=True, slots=True)
class CandidateSkillSignal:
    """Skill entry annotated with provenance trust level."""

    name: str
    normalized: str
    proficiency: str | None
    years_used: float | None
    trust_tier: Literal["verified", "user_provided", "unverified_ai"]
    evidence_ids: list[str]


@dataclass(frozen=True, slots=True)
class CandidateSearchContext:
    """Purpose-specific local search context derived without candidate contact PII."""

    profile_id: str
    owner_id: str
    profile_version: int
    headline: str | None
    summary: str | None
    seniority_level: str | None
    target_roles: list[TargetRoleEntry]
    career_goals: list[CareerGoalEntry]
    verified_and_user_skills: list[CandidateSkillSignal]
    unverified_ai_skills: list[CandidateSkillSignal]
    work_experiences: list[WorkExperienceEntry]
    projects: list[ProjectEntry]
    domain_capabilities: list[DomainCapabilityEntry]
    education: list[EducationEntry]
    certifications: list[CertificationEntry]
    preferences: EmploymentPreferences
    compensation: CompensationExpectations
    availability: AvailabilityConstraints
    estimated_years_experience: float
    highest_education_rank: int
    usable_evidence: list[EvidenceRecord]
    unverified_evidence: list[EvidenceRecord]
    context_fingerprint: str


@dataclass(frozen=True, slots=True)
class OpportunityFeedbackRecord:
    """Persisted reversible candidate feedback on a job opportunity."""

    feedback_id: str
    owner_id: str
    profile_id: str
    job_id: str
    feedback_type: FeedbackType
    note: str | None
    job_title_snapshot: str
    employer_name_snapshot: str
    is_active: bool
    reversed_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class StoredJobEvaluationRecord:
    """Persisted candidate-job evaluation with version stamps for staleness checks."""

    evaluation_id: str
    owner_id: str
    profile_id: str
    job_id: str
    strategy_id: str
    profile_version: int
    strategy_version: int
    job_content_fingerprint: str
    candidate_context_fingerprint: str
    category: OpportunityCategory
    composite_score: float
    base_score: float
    feedback_adjustment: float
    result: JobEvaluationResult
    evaluated_at: str
    updated_at: str


_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "into",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "this",
        "to",
        "we",
        "will",
        "with",
        "you",
        "your",
        "using",
        "used",
        "work",
        "working",
        "team",
        "role",
        "position",
        "ability",
        "strong",
        "experience",
        "years",
        "year",
        "skills",
        "skill",
        "including",
        "related",
        "across",
        "within",
        "build",
        "building",
    }
)

# Canonical skill & transferable capability graph (all deterministic & local).
_CANONICAL_SKILL_ALIASES: dict[str, tuple[str, ...]] = {
    "python": ("python", "py", "pytest", "pydantic", "asyncio"),
    "fastapi": ("fastapi", "starlette", "rest api", "restful api", "backend api", "http api"),
    "django": ("django", "drf", "django rest"),
    "flask": ("flask",),
    "sql": ("sql", "sqlite", "sqlcipher", "postgresql", "postgres", "mysql", "tsql", "rdbms"),
    "typescript": ("typescript", "ts", "javascript", "js", "ecmascript"),
    "react": ("react", "reactjs", "next.js", "nextjs", "frontend ui"),
    "node": ("node", "nodejs", "node.js", "express"),
    "rust": ("rust", "tauri", "cargo"),
    "go": ("golang", "go "),
    "java": ("java", "spring", "spring boot"),
    "docker": ("docker", "container", "containers", "kubernetes", "k8s"),
    "cloud": ("aws", "gcp", "google cloud", "azure", "cloud infrastructure", "terraform"),
    "data_engineering": ("etl", "elt", "data pipeline", "airflow", "spark", "bigquery", "dbt", "warehouse"),
    "analytics": ("data analysis", "analytics", "bi", "tableau", "looker", "pandas", "numpy"),
    "llm_integration": ("llm", "gemini", "openai", "generative ai", "rag", "prompt engineering", "ai agent"),
    "machine_learning": ("machine learning", "ml", "scikit-learn", "pytorch", "tensorflow", "deep learning"),
    "computer_vision": ("computer vision", "opencv", "object detection", "image segmentation"),
    "security": ("security", "appsec", "encryption", "sqlcipher", "oauth", "rbac", "privacy"),
    "testing": ("testing", "pytest", "unit test", "integration test", "qa", "playwright", "automated testing"),
    "product_architecture": ("system design", "architecture", "distributed systems", "microservices", "api design"),
}

_TRANSFERABLE_SKILL_EDGES: dict[str, set[str]] = {
    "fastapi": {"python", "django", "flask", "node", "product_architecture"},
    "django": {"python", "fastapi", "flask", "sql"},
    "flask": {"python", "fastapi", "django"},
    "python": {"fastapi", "django", "flask", "data_engineering", "analytics", "llm_integration"},
    "react": {"typescript", "node"},
    "typescript": {"react", "node"},
    "node": {"typescript", "fastapi", "product_architecture"},
    "sql": {"data_engineering", "analytics", "fastapi", "django"},
    "data_engineering": {"sql", "python", "analytics", "cloud"},
    "analytics": {"sql", "python", "data_engineering"},
    "llm_integration": {"python", "product_architecture"},
    "machine_learning": {"python", "analytics", "data_engineering"},
    "security": {"product_architecture", "sql", "fastapi"},
    "testing": {"python", "typescript", "fastapi", "react"},
    "product_architecture": {"fastapi", "cloud", "docker", "security"},
    "docker": {"cloud", "product_architecture"},
    "cloud": {"docker", "data_engineering", "product_architecture"},
}

_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "developer_tools": ("developer tool", "devtools", "cli", "sdk", "ide", "api platform", "desktop app"),
    "fintech": ("fintech", "payments", "banking", "billing", "ledger", "accounting", "financial"),
    "healthcare": ("healthcare", "healthtech", "clinical", "patient", "ehr", "medical", "hipaa"),
    "enterprise_saas": ("saas", "b2b", "enterprise", "workflow", "crm", "productivity"),
    "security_privacy": ("security", "privacy", "local-first", "encryption", "compliance", "iam", "zero trust"),
    "ai_platforms": ("ai platform", "agent", "llm", "genai", "machine learning platform", "copilot"),
    "data_analytics": ("data platform", "analytics", "telemetry", "observability", "bi"),
    "ecommerce": ("ecommerce", "e-commerce", "marketplace", "retail", "checkout", "catalog"),
    "education": ("edtech", "education", "learning platform", "university", "curriculum"),
}

_SENIORITY_RANKS: dict[str, int] = {
    "intern": 0,
    "entry": 1,
    "mid": 2,
    "senior": 3,
    "staff_plus": 4,
    "lead_manager": 4,
}


def _strip_untrusted_text(value: str | None, *, max_len: int = 4000) -> str:
    """Normalize untrusted external text cleanly without markup execution."""
    if not value:
        return ""
    without_tags = re.sub(r"<[^>]+>", " ", value)
    collapsed = re.sub(r"\s+", " ", without_tags).strip()
    return collapsed[:max_len]


def _tokenize_meaningful(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9][a-z0-9\+\.#/_-]{1,}", text.lower()))
    return {t for t in tokens if t not in _STOPWORDS and len(t) >= 2}


def _extract_canonical_skills(text: str) -> set[str]:
    lowered = f" {text.lower()} "
    matched: set[str] = set()
    for canonical, aliases in _CANONICAL_SKILL_ALIASES.items():
        for alias in aliases:
            pattern = rf"(?<![a-z0-9]){re.escape(alias.strip())}(?![a-z0-9])"
            if re.search(pattern, lowered):
                matched.add(canonical)
                break
    return matched


def _extract_domains(text: str) -> set[str]:
    lowered = text.lower()
    matched: set[str] = set()
    for domain, keywords in _DOMAIN_KEYWORDS.items():
        if any(kw in lowered for kw in keywords):
            matched.add(domain)
    return matched


def _infer_seniority_from_text(text: str) -> tuple[str, int | None]:
    lowered = text.lower()
    if re.search(r"\b(intern|internship|co-op)\b", lowered):
        return ("intern", 0)
    if re.search(r"\b(principal|staff|distinguished|architect)\b", lowered):
        return ("staff_plus", 4)
    if re.search(r"\b(engineering manager|director|vp|head of|tech lead|lead engineer)\b", lowered):
        return ("lead_manager", 4)
    if re.search(r"\b(senior|sr\.?|iii|level 3|l5)\b", lowered):
        return ("senior", 3)
    if re.search(r"\b(junior|jr\.?|entry[- ]level|associate|new grad|graduate|level 1|engineer i)\b", lowered):
        return ("entry", 1)
    if re.search(r"\b(mid[- ]level|intermediate|software engineer ii|engineer ii|level 2)\b", lowered):
        return ("mid", 2)
    return ("unknown", None)


def _extract_min_years_required(text: str) -> float | None:
    matches = re.findall(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?years?(?:\s+of)?\s+(?:professional\s+)?experience", text.lower())
    if not matches:
        matches = re.findall(r"minimum\s+of\s+(\d{1,2})\s+years?", text.lower())
    if not matches:
        return None
    years = [float(m) for m in matches if float(m) <= 25]
    return min(years) if years else None


def _estimate_candidate_years(experiences: list[WorkExperienceEntry], skills: list[SkillEntry]) -> float:
    """Estimate experience conservatively using durations when present, or skill years."""
    explicit_years = [s.years_used for s in skills if s.years_used is not None]
    work_spans = 0.0
    for exp in experiences:
        year_nums = re.findall(r"\b(19\d{2}|20\d{2})\b", f"{exp.start_date or ''} {exp.end_date or ''}")
        if len(year_nums) >= 2:
            start_y, end_y = int(year_nums[0]), int(year_nums[1])
            if end_y >= start_y:
                work_spans += max(0.5, float(end_y - start_y))
        elif exp.start_date and (exp.is_current or not exp.end_date):
            start_matches = re.findall(r"\b(19\d{2}|20\d{2})\b", exp.start_date)
            if start_matches:
                work_spans += max(1.0, float(2026 - int(start_matches[0])))
        else:
            work_spans += 1.0
    return max(work_spans, max(explicit_years) if explicit_years else 0.0)


def _education_rank_from_text(text: str) -> int:
    lowered = text.lower()
    if re.search(r"\b(ph\.?d|doctorate)\b", lowered):
        return 4
    if re.search(r"\b(master|m\.s\.?|m\.sc|mba|m\.eng)\b", lowered):
        return 3
    if re.search(r"\b(bachelor|b\.s\.?|b\.sc|b\.a\.?|b\.eng|b\.tech|undergraduate)\b", lowered):
        return 2
    if re.search(r"\b(associate degree|diploma|bootcamp|certificate)\b", lowered):
        return 1
    return 0


def default_strategy_input_for_profile(profile: CandidateProfileData) -> OpportunityStrategyInput:
    """Derive sensible initial strategy defaults from the candidate's profile."""
    rem_pref = profile.preferences.remote_preference
    if rem_pref == "remote_only":
        location_strategy: LocationStrategy = "remote_only"
    elif rem_pref in {"onsite", "flexible"}:
        location_strategy = "open_to_onsite"
    else:
        location_strategy = "remote_or_hybrid"

    comp_flex: CompensationFlexibility = (
        "non_negotiable_min"
        if profile.compensation.min_amount is not None
        and profile.compensation.max_amount is None
        else "flexible_range"
    )
    return OpportunityStrategyInput(
        search_breadth="balanced",
        experience_flexibility="exact",
        compensation_flexibility=comp_flex,
        location_strategy=location_strategy,
        allowed_locations=list(profile.preferences.preferred_locations),
        career_direction="target_roles_priority",
        hard_constraints=HardConstraintFlags(
            enforce_work_arrangement=(rem_pref != "unknown"),
            enforce_location=bool(profile.preferences.preferred_locations),
            enforce_compensation_floor=(comp_flex == "non_negotiable_min"),
            enforce_employment_type=bool(profile.preferences.employment_types),
            enforce_mandatory_licenses_or_clearances=True,
        ),
    )


def apply_temporary_mode_presets(strategy: OpportunityStrategyInput) -> StrategyCoreSettings:
    """Return effective core settings for a temporary mode WITHOUT silently relaxing hard constraints."""
    core = StrategyCoreSettings(
        search_breadth=strategy.search_breadth,
        experience_flexibility=strategy.experience_flexibility,
        compensation_flexibility=strategy.compensation_flexibility,
        compensation_min_override=strategy.compensation_min_override,
        compensation_target_override=strategy.compensation_target_override,
        compensation_currency_override=strategy.compensation_currency_override,
        location_strategy=strategy.location_strategy,
        allowed_locations=list(strategy.allowed_locations),
        career_direction=strategy.career_direction,
        hard_constraints=strategy.hard_constraints.model_copy(deep=True),
    )
    if strategy.temporary_mode == "return_to_employment":
        core.search_breadth = "expanded"
        if core.experience_flexibility == "exact":
            core.experience_flexibility = "adjacent_lower"
        if not core.hard_constraints.enforce_compensation_floor and core.compensation_flexibility == "non_negotiable_min":
            core.compensation_flexibility = "flexible_range"
        if core.career_direction == "target_roles_priority":
            core.career_direction = "include_adjacent_technical"
    elif strategy.temporary_mode == "stepping_stone":
        if core.experience_flexibility == "exact":
            core.experience_flexibility = "adjacent_lower"
        core.career_direction = "include_adjacent_technical"
    elif strategy.temporary_mode == "temporary_broaden":
        core.search_breadth = "expanded"
        core.career_direction = "explore_transferable"
        if core.experience_flexibility == "exact":
            core.experience_flexibility = "adjacent_lower"
    return core


def build_candidate_search_context(
    *,
    profile_record: CandidateProfileRecord,
    evidence_records: list[EvidenceRecord],
) -> CandidateSearchContext:
    """Construct a local-only, PII-free CandidateSearchContext respecting evidence trust tiers."""
    profile = profile_record.profile

    # Group non-rejected evidence by attribute path and section.
    usable_evidence: list[EvidenceRecord] = []
    unverified_evidence: list[EvidenceRecord] = []
    evidence_by_path: dict[str, list[EvidenceRecord]] = {}

    for ev in evidence_records:
        if ev.verification_status in {"rejected", "disputed"}:
            continue
        evidence_by_path.setdefault(ev.attribute_path, []).append(ev)
        if ev.verification_status == "unverified":
            unverified_evidence.append(ev)
        else:
            usable_evidence.append(ev)

    verified_and_user_skills: list[CandidateSkillSignal] = []
    unverified_ai_skills: list[CandidateSkillSignal] = []

    seen_skill_names: set[str] = set()
    for idx, skill in enumerate(profile.skills):
        norm = skill.name.strip().lower()
        if not norm:
            continue
        seen_skill_names.add(norm)
        path_matches = evidence_by_path.get(f"skills[{idx}]", []) + evidence_by_path.get(
            f"skills.{norm}", []
        )
        # Also match evidence claims naming the skill in skills section.
        for ev in usable_evidence + unverified_evidence:
            if ev.attribute_path.startswith("skills") and norm in ev.claim.lower():
                if ev not in path_matches:
                    path_matches.append(ev)

        ev_ids = [e.evidence_id for e in path_matches]
        if any(e.verification_status == "confirmed" for e in path_matches):
            trust_tier: Literal["verified", "user_provided", "unverified_ai"] = "verified"
        elif path_matches and all(e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in path_matches):
            trust_tier = "unverified_ai"
        else:
            trust_tier = "user_provided"

        signal = CandidateSkillSignal(
            name=skill.name.strip(),
            normalized=norm,
            proficiency=skill.proficiency,
            years_used=skill.years_used,
            trust_tier=trust_tier,
            evidence_ids=ev_ids,
        )
        if trust_tier == "unverified_ai":
            unverified_ai_skills.append(signal)
        else:
            verified_and_user_skills.append(signal)

    # Also include unverified AI skill claims present only in EvidenceRecords (not yet promoted into profile.skills)
    for ev in unverified_evidence:
        if ev.attribute_path.startswith("skills") and ev.source_type == "ai_inferred":
            claim_norm = ev.claim.strip().lower()
            if claim_norm and claim_norm not in seen_skill_names:
                seen_skill_names.add(claim_norm)
                unverified_ai_skills.append(
                    CandidateSkillSignal(
                        name=ev.claim.strip(),
                        normalized=claim_norm,
                        proficiency=None,
                        years_used=None,
                        trust_tier="unverified_ai",
                        evidence_ids=[ev.evidence_id],
                    )
                )

    est_years = max(
        profile.identity.years_of_experience or 0.0,
        _estimate_candidate_years(profile.work_experience, profile.skills),
    )
    edu_rank = max(
        (_education_rank_from_text(f"{e.degree or ''} {e.field_of_study or ''}") for e in profile.education),
        default=0,
    )

    fingerprint_payload = {
        "profile_version": profile_record.current_version,
        "skills": [
            (s.normalized, s.trust_tier)
            for s in (verified_and_user_skills + unverified_ai_skills)
        ],
        "target_roles": [r.title.lower() for r in profile.target_roles],
        "prefs": profile.preferences.model_dump(mode="json"),
        "comp": profile.compensation.model_dump(mode="json"),
        "availability": profile.availability.model_dump(mode="json"),
        "evidence_ids": sorted(e.evidence_id for e in usable_evidence + unverified_evidence),
    }
    ctx_fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()

    return CandidateSearchContext(
        profile_id=profile_record.profile_id,
        owner_id=profile_record.owner_id,
        profile_version=profile_record.current_version,
        headline=profile.identity.headline,
        summary=profile.identity.summary,
        seniority_level=profile.identity.seniority_level,
        target_roles=list(profile.target_roles),
        career_goals=list(profile.career_goals),
        verified_and_user_skills=verified_and_user_skills,
        unverified_ai_skills=unverified_ai_skills,
        work_experiences=list(profile.work_experience),
        projects=list(profile.projects),
        domain_capabilities=list(profile.domain_capabilities),
        education=list(profile.education),
        certifications=list(profile.certifications),
        preferences=profile.preferences,
        compensation=profile.compensation,
        availability=profile.availability,
        estimated_years_experience=est_years,
        highest_education_rank=edu_rank,
        usable_evidence=usable_evidence,
        unverified_evidence=unverified_evidence,
        context_fingerprint=ctx_fingerprint,
    )


@dataclass(frozen=True, slots=True)
class ParsedJobRequirements:
    """Structured requirements parsed from untrusted discovered job fields."""

    title: str
    description: str
    mandatory_items: list[str]
    preferred_items: list[str]
    ambiguous_items: list[str]
    responsibilities: list[str]
    mandatory_skills: set[str]
    preferred_skills: set[str]
    all_skills: set[str]
    domains: set[str]
    seniority_label: str
    seniority_rank: int | None
    min_years_required: float | None
    required_education_rank: int
    license_or_clearance_requirements: list[str]


def parse_job_requirements(job: DiscoveredJobRecord) -> ParsedJobRequirements:
    """Distinguish mandatory, preferred, responsibility, and ambiguous job items."""
    title = _strip_untrusted_text(job.title, max_len=300)
    description = _strip_untrusted_text(job.description, max_len=6000)
    exp_req = _strip_untrusted_text(job.experience_requirements, max_len=400)
    responsibilities = [_strip_untrusted_text(r, max_len=400) for r in job.responsibilities if r.strip()]
    qualifications = [_strip_untrusted_text(q, max_len=400) for q in job.qualifications if q.strip()]

    mandatory_items: list[str] = []
    preferred_items: list[str] = []
    ambiguous_items: list[str] = []

    for item in qualifications:
        lowered = item.lower()
        if re.search(r"\b(preferred|nice to have|bonus|plus|desired|ideal|advantageous|familiarity)\b", lowered):
            preferred_items.append(item)
        elif re.search(
            r"\b(required|must|minimum|mandatory|proven experience|at least|bachelor|master|phd|degree|licensed|certification required|security clearance|eligible to work)\b",
            lowered,
        ):
            mandatory_items.append(item)
        else:
            # Treat short crisp skill lines or explicit years lines as mandatory; vague prose as ambiguous.
            if _extract_canonical_skills(item) or _extract_min_years_required(item) is not None:
                mandatory_items.append(item)
            else:
                ambiguous_items.append(item)

    if exp_req:
        mandatory_items.append(exp_req)

    # Fallback sentence inspection if structured qualifications list was empty.
    if not qualifications and description:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", description) if len(s.strip()) > 12]
        for sentence in sentences[:25]:
            lowered = sentence.lower()
            if re.search(r"\b(preferred|nice to have|bonus|plus)\b", lowered):
                preferred_items.append(sentence)
            elif re.search(r"\b(must have|required|requirements:|qualifications:|minimum)\b", lowered):
                mandatory_items.append(sentence)

    license_reqs = [
        item
        for item in mandatory_items
        if re.search(
            r"\b(security clearance|ts/sci|secret clearance|cpa|rn license|medical license|bar admission|pe license|us citizen)\b",
            item.lower(),
        )
    ]

    mandatory_text = " ".join(mandatory_items) or f"{title} {exp_req}"
    preferred_text = " ".join(preferred_items)
    combined_text = " ".join([title, description, exp_req, *responsibilities, *qualifications])

    mandatory_skills = _extract_canonical_skills(mandatory_text)
    preferred_skills = _extract_canonical_skills(preferred_text) - mandatory_skills
    all_skills = _extract_canonical_skills(combined_text)
    if not mandatory_skills and all_skills:
        mandatory_skills = set(all_skills)

    seniority_label, seniority_rank = _infer_seniority_from_text(f"{title} {exp_req}")
    min_years = _extract_min_years_required(f"{exp_req} {' '.join(mandatory_items)} {description}")
    if seniority_rank is None and min_years is not None:
        if min_years >= 8:
            seniority_label, seniority_rank = ("staff_plus", 4)
        elif min_years >= 5:
            seniority_label, seniority_rank = ("senior", 3)
        elif min_years >= 2:
            seniority_label, seniority_rank = ("mid", 2)
        else:
            seniority_label, seniority_rank = ("entry", 1)

    req_edu_rank = max(
        (_education_rank_from_text(item) for item in mandatory_items),
        default=0,
    )

    return ParsedJobRequirements(
        title=title,
        description=description,
        mandatory_items=mandatory_items,
        preferred_items=preferred_items,
        ambiguous_items=ambiguous_items,
        responsibilities=responsibilities,
        mandatory_skills=mandatory_skills,
        preferred_skills=preferred_skills,
        all_skills=all_skills,
        domains=_extract_domains(combined_text),
        seniority_label=seniority_label,
        seniority_rank=seniority_rank,
        min_years_required=min_years,
        required_education_rank=req_edu_rank,
        license_or_clearance_requirements=license_reqs,
    )


def _find_evidence_for_skill(
    skill_canon: str,
    context: CandidateSearchContext,
) -> list[SupportingEvidenceRef]:
    refs: list[SupportingEvidenceRef] = []
    aliases = _CANONICAL_SKILL_ALIASES.get(skill_canon, (skill_canon,))
    for ev in context.usable_evidence:
        lowered = f"{ev.claim} {ev.supporting_excerpt or ''}".lower()
        if any(alias.strip() in lowered for alias in aliases):
            refs.append(
                SupportingEvidenceRef(
                    evidence_id=ev.evidence_id,
                    attribute_path=ev.attribute_path,
                    claim=ev.claim,
                    source_type=ev.source_type,
                    verification_status=ev.verification_status,
                    relevance_note=f"Supports {skill_canon.replace('_', ' ')} requirement",
                )
            )
    return refs[:2]


def compute_feedback_adjustment(
    *,
    job: DiscoveredJobRecord,
    feedback_records: list[OpportunityFeedbackRecord],
) -> tuple[float, bool]:
    """Compute bounded, reversible soft ranking adjustment from active feedback records.

    Never relaxes hard constraints, never alters evidence, and never permanently
    blacklists a whole role family from a single rejection.
    """
    active = [f for f in feedback_records if f.is_active]
    if not active:
        return (0.0, False)

    adjustment = 0.0
    already_applied = False
    job_tokens = _tokenize_meaningful(job.title)
    employer_norm = job.employer_name.strip().lower()

    negative_similar_count = 0
    for fb in active:
        if fb.job_id == job.job_id:
            if fb.feedback_type == "save_for_later":
                adjustment += 8.0
            elif fb.feedback_type == "relevant":
                adjustment += 6.0
            elif fb.feedback_type == "already_applied":
                already_applied = True
                adjustment -= 5.0
            elif fb.feedback_type in {"not_relevant", "not_interested", "incorrectly_matched"}:
                adjustment -= 12.0
        else:
            # Cross-job soft learning: require repeated signals (>= 2) for broader role title penalties.
            fb_tokens = _tokenize_meaningful(fb.job_title_snapshot)
            overlap = len(job_tokens & fb_tokens) >= 2
            same_employer = fb.employer_name_snapshot.strip().lower() == employer_norm
            if fb.feedback_type == "relevant" and overlap:
                adjustment += 3.0
            elif fb.feedback_type in {"not_relevant", "not_interested", "incorrectly_matched"} and (
                overlap or same_employer
            ):
                negative_similar_count += 1

    if negative_similar_count >= 2:
        adjustment -= min(10.0, 3.0 * negative_similar_count)

    return (max(-20.0, min(15.0, adjustment)), already_applied)


class RelevanceEngine:
    """Deterministic multi-dimensional job evaluation engine."""

    def evaluate_job(
        self,
        *,
        context: CandidateSearchContext,
        strategy: OpportunityStrategyRecord,
        job: DiscoveredJobRecord,
        feedback_records: list[OpportunityFeedbackRecord] | None = None,
    ) -> JobEvaluationResult:
        parsed = parse_job_requirements(job)
        hard = strategy.hard_constraints

        why_matches: list[str] = []
        matching_resp_proj: list[str] = []
        missing_required: list[str] = []
        missing_preferred: list[str] = []
        trade_offs: list[str] = []
        uncertain_notes: list[str] = []
        hard_failures: list[str] = []
        evidence_refs: list[SupportingEvidenceRef] = []
        seen_evidence_ids: set[str] = set()

        def add_evidence_ref(ref: SupportingEvidenceRef) -> None:
            if ref.evidence_id not in seen_evidence_ids:
                seen_evidence_ids.add(ref.evidence_id)
                evidence_refs.append(ref)

        # Build verified/user-provided vs unverified AI skill sets.
        trusted_skill_text = " ".join(
            [s.name for s in context.verified_and_user_skills]
            + [
                f"{w.title or ''} {w.summary or ''} {' '.join(w.achievements)}"
                for w in context.work_experiences
            ]
            + [
                f"{p.title} {p.summary or ''} {' '.join(p.outcomes)} {' '.join(p.technologies)}"
                for p in context.projects
            ]
        )
        trusted_canonical = _extract_canonical_skills(trusted_skill_text)
        trusted_tokens = _tokenize_meaningful(trusted_skill_text)

        unverified_skill_text = " ".join(s.name for s in context.unverified_ai_skills)
        unverified_canonical = _extract_canonical_skills(unverified_skill_text) - trusted_canonical

        # ------------------------------------------------------------------
        # Dimension 1: Eligibility & Mandatory Hard Constraints
        # ------------------------------------------------------------------
        elig_score = 100.0
        elig_status: DimensionStatus = "matched"
        elig_failed = False
        elig_missing: list[str] = []

        if job.status == "expired":
            elig_failed = True
            elig_status = "mismatch"
            elig_score = 0.0
            msg = "Job listing is marked expired."
            hard_failures.append(msg)
            elig_missing.append(msg)
        elif parsed.license_or_clearance_requirements and hard.enforce_mandatory_licenses_or_clearances:
            cert_text = " ".join(
                f"{c.name} {c.issuer or ''}" for c in context.certifications
            ).lower()
            avail_text = " ".join(
                context.availability.constraints + context.preferences.work_authorizations
            ).lower()
            for req in parsed.license_or_clearance_requirements:
                req_tokens = _tokenize_meaningful(req)
                if not (req_tokens & _tokenize_meaningful(f"{cert_text} {avail_text}")):
                    elig_failed = True
                    elig_status = "mismatch"
                    elig_score = 15.0
                    msg = f"Missing explicit mandatory credential/clearance: {req}"
                    hard_failures.append(msg)
                    missing_required.append(req)
                    elig_missing.append(req)

        if not elig_failed and parsed.ambiguous_items:
            uncertain_notes.extend(
                [f"Ambiguous/unverified job requirement: {item}" for item in parsed.ambiguous_items[:3]]
            )

        dim_eligibility = EvaluationDimensionResult(
            dimension="eligibility_and_mandatory_constraints",
            status=elig_status,
            score=elig_score,
            weight=0.12,
            rationale=(
                "All known mandatory eligibility constraints pass."
                if not elig_failed
                else "; ".join(hard_failures)
            ),
            hard_constraint_failed=elig_failed,
            missing_items=elig_missing,
        )

        # ------------------------------------------------------------------
        # Dimension 2: Experience & Seniority
        # ------------------------------------------------------------------
        target_ranks = [
            _infer_seniority_from_text(r.title)[1]
            for r in context.target_roles
        ]
        if context.seniority_level:
            _, rk = _infer_seniority_from_text(context.seniority_level)
            if rk is not None:
                target_ranks.append(rk)
        valid_target_ranks = [r for r in target_ranks if r is not None]
        if valid_target_ranks:
            candidate_rank = max(valid_target_ranks)
        elif context.estimated_years_experience >= 7:
            candidate_rank = 4
        elif context.estimated_years_experience >= 4:
            candidate_rank = 3
        elif context.estimated_years_experience >= 1.5:
            candidate_rank = 2
        elif context.work_experiences or context.projects:
            candidate_rank = 1
        else:
            candidate_rank = 1

        exp_score = 78.0
        exp_status: DimensionStatus = "matched"
        exp_notes: list[str] = []
        exp_missing: list[str] = []
        seniority_gap = 0

        if parsed.seniority_rank is None and parsed.min_years_required is None:
            exp_status = "unknown"
            exp_score = 70.0
            exp_rationale = "Seniority and years of experience are not explicitly specified by the job."
            uncertain_notes.append("Job seniority/years requirement is unstated; not penalized as a mismatch.")
        else:
            if parsed.seniority_rank is not None:
                seniority_gap = parsed.seniority_rank - candidate_rank
            years_shortfall = (
                max(0.0, parsed.min_years_required - context.estimated_years_experience)
                if parsed.min_years_required is not None and context.estimated_years_experience > 0
                else (parsed.min_years_required or 0.0) if (parsed.min_years_required and not context.work_experiences) else 0.0
            )

            if seniority_gap < 0:
                # Lower seniority role than candidate's target/history.
                if strategy.experience_flexibility in {"adjacent_lower", "entry_or_transition"} or strategy.temporary_mode in {"return_to_employment", "stepping_stone"}:
                    exp_status = "partial"
                    exp_score = 76.0
                    msg = f"Role seniority ({parsed.seniority_label}) is lower than candidate level; accepted under flexibility/temporary strategy."
                    trade_offs.append(msg)
                    exp_rationale = msg
                else:
                    exp_status = "partial"
                    exp_score = 52.0
                    msg = f"Role seniority ({parsed.seniority_label}) is below candidate's primary level."
                    trade_offs.append(msg)
                    exp_rationale = msg
            elif seniority_gap >= 2 or years_shortfall >= 3.5:
                exp_status = "mismatch"
                exp_score = 32.0
                msg = (
                    f"Job expects {parsed.seniority_label} / {parsed.min_years_required or '?'}y vs "
                    f"candidate ~{context.estimated_years_experience:.1f}y."
                )
                missing_required.append(msg)
                exp_missing.append(msg)
                exp_rationale = msg
            elif seniority_gap == 1 or years_shortfall >= 1.5:
                exp_status = "partial"
                exp_score = 60.0
                msg = f"Stretch seniority/experience requirement ({parsed.seniority_label})."
                trade_offs.append(msg)
                exp_rationale = msg
            else:
                exp_status = "matched"
                exp_score = 92.0
                exp_rationale = f"Experience aligns well with {parsed.seniority_label} expectations."
                exp_notes.append(exp_rationale)

        dim_experience = EvaluationDimensionResult(
            dimension="experience_and_seniority",
            status=exp_status,
            score=exp_score,
            weight=0.14,
            rationale=exp_rationale,
            matched_items=exp_notes,
            missing_items=exp_missing,
        )

        # ------------------------------------------------------------------
        # Dimension 3: Technical Skills (Exact + Semantic + Trust-aware)
        # ------------------------------------------------------------------
        direct_matched_req: list[str] = []
        transferable_matched_req: list[str] = []
        ai_only_matched_req: list[str] = []
        missing_req_skills: list[str] = []

        for req_skill in sorted(parsed.mandatory_skills):
            if req_skill in trusted_canonical:
                direct_matched_req.append(req_skill)
                for ref in _find_evidence_for_skill(req_skill, context):
                    add_evidence_ref(ref)
            elif _TRANSFERABLE_SKILL_EDGES.get(req_skill, set()) & trusted_canonical:
                transferable_matched_req.append(req_skill)
            elif req_skill in unverified_canonical:
                ai_only_matched_req.append(req_skill)
                uncertain_notes.append(
                    f"Skill '{req_skill}' matches only unverified AI-suggested claim; confirm in profile for full credit."
                )
            else:
                missing_req_skills.append(req_skill)
                missing_required.append(f"Required technical capability: {req_skill.replace('_', ' ')}")

        matched_pref = [s for s in sorted(parsed.preferred_skills) if s in trusted_canonical]
        missing_pref_skills = [s for s in sorted(parsed.preferred_skills) if s not in trusted_canonical]
        for s in missing_pref_skills:
            missing_preferred.append(f"Preferred skill: {s.replace('_', ' ')}")

        if not parsed.mandatory_skills and not parsed.all_skills:
            # Token fallback
            job_tokens = _tokenize_meaningful(f"{parsed.title} {' '.join(parsed.mandatory_items)}")
            overlap = sorted(job_tokens & trusted_tokens)
            if overlap:
                skill_score = min(90.0, 55.0 + 10.0 * len(overlap))
                skill_status: DimensionStatus = "matched"
                skill_rationale = f"Matched verified terminology: {', '.join(overlap[:5])}."
                why_matches.append(skill_rationale)
                direct_matched_req.extend(overlap[:5])
            else:
                skill_score = 55.0
                skill_status = "unknown"
                skill_rationale = "Job listing provides minimal explicit technical skill tokens."
        else:
            total_req = max(1, len(parsed.mandatory_skills))
            # Direct match gets full credit, transferable gets 0.65, unverified AI gets 0.25 only!
            raw_ratio = (
                len(direct_matched_req) * 1.0
                + len(transferable_matched_req) * 0.65
                + len(ai_only_matched_req) * 0.25
            ) / total_req
            pref_bonus = (len(matched_pref) / max(1, len(parsed.preferred_skills))) * 10.0 if parsed.preferred_skills else 0.0
            skill_score = min(100.0, round(raw_ratio * 90.0 + pref_bonus, 1))
            if direct_matched_req and not missing_req_skills:
                skill_status = "matched"
            elif direct_matched_req or transferable_matched_req:
                skill_status = "partial"
            elif ai_only_matched_req:
                skill_status = "partial"
            else:
                skill_status = "mismatch"
            parts = []
            if direct_matched_req:
                parts.append(f"Verified matches: {', '.join(direct_matched_req)}")
                why_matches.append(f"Verified technical skills match: {', '.join(direct_matched_req)}")
            if transferable_matched_req:
                parts.append(f"Transferable equivalents: {', '.join(transferable_matched_req)}")
                why_matches.append(f"Transferable technical foundation for: {', '.join(transferable_matched_req)}")
            if missing_req_skills:
                parts.append(f"Missing required: {', '.join(missing_req_skills)}")
            skill_rationale = "; ".join(parts) or "Evaluated against candidate technical skills."

        dim_skills = EvaluationDimensionResult(
            dimension="technical_skills",
            status=skill_status,
            score=skill_score,
            weight=0.22,
            rationale=skill_rationale,
            matched_items=direct_matched_req + [f"{s} (transferable)" for s in transferable_matched_req],
            missing_items=missing_req_skills,
        )

        # ------------------------------------------------------------------
        # Dimension 4: Responsibilities & Project Evidence
        # ------------------------------------------------------------------
        resp_corpus = _tokenize_meaningful(" ".join(parsed.responsibilities) + " " + parsed.description)
        matched_proj_items: list[str] = []
        for work in context.work_experiences:
            work_text = f"{work.title or ''} {work.summary or ''} {' '.join(work.achievements)}"
            work_tokens = _tokenize_meaningful(work_text)
            overlap = work_tokens & resp_corpus
            if len(overlap) >= 2:
                summary_line = f"Past role '{work.title or work.organization or 'Experience'}': demonstrated {', '.join(sorted(overlap)[:4])}"
                matched_proj_items.append(summary_line)
                matching_resp_proj.append(summary_line)

        for proj in context.projects:
            proj_text = f"{proj.title} {proj.summary or ''} {' '.join(proj.outcomes)} {' '.join(proj.technologies)}"
            proj_tokens = _tokenize_meaningful(proj_text)
            overlap = proj_tokens & resp_corpus
            if len(overlap) >= 2:
                summary_line = f"Project '{proj.title}': evidenced {', '.join(sorted(overlap)[:4])}"
                matched_proj_items.append(summary_line)
                matching_resp_proj.append(summary_line)

        if matched_proj_items:
            for ev in context.usable_evidence:
                if ev.attribute_path.startswith(("work_experience", "projects")):
                    add_evidence_ref(
                        SupportingEvidenceRef(
                            evidence_id=ev.evidence_id,
                            attribute_path=ev.attribute_path,
                            claim=ev.claim,
                            source_type=ev.source_type,
                            verification_status=ev.verification_status,
                            relevance_note="Demonstrates hands-on responsibility/project overlap",
                        )
                    )
                    if len(evidence_refs) >= 6:
                        break
            resp_score = min(100.0, 65.0 + 12.0 * len(matched_proj_items))
            resp_status: DimensionStatus = "matched" if resp_score >= 78 else "partial"
            resp_rationale = f"Hands-on overlap across {len(matched_proj_items)} work/project record(s)."
            why_matches.append(resp_rationale)
        elif not parsed.responsibilities and len(parsed.description) < 40:
            resp_score = 65.0
            resp_status = "unknown"
            resp_rationale = "Job listing does not detail day-to-day responsibilities."
        else:
            resp_score = 35.0
            resp_status = "partial" if (direct_matched_req or transferable_matched_req) else "mismatch"
            resp_rationale = "Limited direct overlap with candidate's documented responsibilities or projects."

        dim_resp = EvaluationDimensionResult(
            dimension="responsibilities_and_projects",
            status=resp_status,
            score=resp_score,
            weight=0.14,
            rationale=resp_rationale,
            matched_items=matched_proj_items[:4],
        )

        # ------------------------------------------------------------------
        # Dimension 5: Domain Knowledge
        # ------------------------------------------------------------------
        cand_domain_text = " ".join(
            [f"{d.name} {d.context or ''} {d.notes or ''}" for d in context.domain_capabilities]
            + [
                f"{w.organization or ''} {w.title or ''} {w.summary or ''}"
                for w in context.work_experiences
            ]
            + [f"{p.title} {p.summary or ''}" for p in context.projects]
            + [context.headline or "", context.summary or ""]
        )
        cand_domains = _extract_domains(cand_domain_text)
        job_domains = parsed.domains

        if not job_domains:
            dom_status: DimensionStatus = "unknown"
            dom_score = 72.0
            dom_rationale = "No specialized industry domain constraint detected in listing."
            matched_doms: list[str] = []
        else:
            overlap_doms = sorted(job_domains & cand_domains)
            if overlap_doms:
                dom_status = "matched"
                dom_score = 92.0
                dom_rationale = f"Domain alignment in: {', '.join(d.replace('_', ' ') for d in overlap_doms)}."
                why_matches.append(dom_rationale)
                matched_doms = overlap_doms
            else:
                dom_status = "partial"
                dom_score = 52.0
                dom_rationale = f"Adjacent industry domain ({', '.join(sorted(job_domains))}); transferable capabilities apply."
                matched_doms = []

        dim_domain = EvaluationDimensionResult(
            dimension="domain_knowledge",
            status=dom_status,
            score=dom_score,
            weight=0.07,
            rationale=dom_rationale,
            matched_items=matched_doms,
        )

        # ------------------------------------------------------------------
        # Dimension 6: Education & Certifications (only when genuinely required/helpful)
        # ------------------------------------------------------------------
        if parsed.required_education_rank == 0 and not parsed.license_or_clearance_requirements:
            edu_status: DimensionStatus = "not_applicable"
            edu_score = 80.0
            edu_rationale = "No strict academic degree or certification threshold required."
        elif context.highest_education_rank >= parsed.required_education_rank:
            edu_status = "matched"
            edu_score = 95.0
            edu_rationale = "Candidate education meets stated requirement."
        elif context.highest_education_rank == 0:
            edu_status = "unknown"
            edu_score = 62.0
            edu_rationale = "Education requirement stated, but candidate education history is empty or informal."
            uncertain_notes.append("Formal education not listed; confirm equivalent practical experience if applying.")
        else:
            edu_status = "partial"
            edu_score = 50.0
            edu_rationale = "Stated degree level exceeds recorded education; equivalent experience may satisfy."
            trade_offs.append(edu_rationale)

        dim_education = EvaluationDimensionResult(
            dimension="education_and_certifications",
            status=edu_status,
            score=edu_score,
            weight=0.05,
            rationale=edu_rationale,
        )

        # ------------------------------------------------------------------
        # Dimension 7: Location & Work Arrangement
        # ------------------------------------------------------------------
        loc_score = 85.0
        loc_status: DimensionStatus = "matched"
        loc_failed = False
        loc_rationale = "Location and work arrangement align with strategy."
        job_arr = job.work_arrangement
        job_loc = (job.location or "").strip()

        if job_arr == "unknown" and not job_loc:
            loc_status = "unknown"
            loc_score = 72.0
            loc_rationale = "Job work arrangement and location are not specified."
            uncertain_notes.append("Work arrangement/location unstated by employer.")
        else:
            # Arrangement checks
            if job_arr != "unknown":
                if strategy.location_strategy == "remote_only" and job_arr != "remote":
                    if hard.enforce_work_arrangement:
                        loc_failed = True
                        loc_status = "mismatch"
                        loc_score = 10.0
                        msg = f"Hard work-arrangement mismatch: job is '{job_arr}', strategy enforces remote_only."
                        hard_failures.append(msg)
                        loc_rationale = msg
                    else:
                        loc_status = "partial"
                        loc_score = 45.0
                        msg = f"Job is '{job_arr}' while preferred strategy is remote_only."
                        trade_offs.append(msg)
                        loc_rationale = msg
                elif strategy.location_strategy == "remote_or_hybrid" and job_arr == "onsite":
                    if hard.enforce_work_arrangement:
                        loc_failed = True
                        loc_status = "mismatch"
                        loc_score = 15.0
                        msg = "Hard work-arrangement mismatch: onsite required, strategy restricts to remote_or_hybrid."
                        hard_failures.append(msg)
                        loc_rationale = msg
                    else:
                        loc_status = "partial"
                        loc_score = 48.0
                        msg = "Onsite role differs from preferred remote/hybrid arrangement."
                        trade_offs.append(msg)
                        loc_rationale = msg
                elif job_arr in {"remote", "flexible"}:
                    loc_score = 96.0
                    why_matches.append(f"Work arrangement '{job_arr}' aligns with candidate strategy.")

            # Geographic check when job specifies non-global physical location and candidate restricts geography.
            allowed_locs = [loc.strip().lower() for loc in strategy.allowed_locations if loc.strip()]
            is_global_remote = job_arr == "remote" and (
                not job_loc or any(tok in job_loc.lower() for tok in ("remote", "anywhere", "global", "worldwide"))
            )
            if not loc_failed and allowed_locs and job_loc and not is_global_remote:
                job_loc_low = job_loc.lower()
                if not any(loc in job_loc_low or job_loc_low in loc for loc in allowed_locs):
                    if hard.enforce_location or strategy.location_strategy == "geographic_restricted":
                        loc_failed = True
                        loc_status = "mismatch"
                        loc_score = 10.0
                        msg = f"Location mismatch: job is in '{job_loc}', outside allowed locations ({', '.join(strategy.allowed_locations)})."
                        hard_failures.append(msg)
                        loc_rationale = msg
                    else:
                        loc_status = "partial"
                        loc_score = 50.0
                        msg = f"Location trade-off: '{job_loc}' outside preferred regions."
                        trade_offs.append(msg)
                        loc_rationale = msg

        dim_location = EvaluationDimensionResult(
            dimension="location_and_work_arrangement",
            status=loc_status,
            score=loc_score,
            weight=0.09,
            rationale=loc_rationale,
            hard_constraint_failed=loc_failed,
        )

        # ------------------------------------------------------------------
        # Dimension 8: Compensation Alignment
        # ------------------------------------------------------------------
        cand_min = (
            strategy.compensation_min_override
            if strategy.compensation_min_override is not None
            else context.compensation.min_amount
        )
        cand_target = (
            strategy.compensation_target_override
            if strategy.compensation_target_override is not None
            else context.compensation.max_amount
        )
        comp_score = 75.0
        comp_status: DimensionStatus = "unknown"
        comp_failed = False
        comp_rationale = "Employer did not state compensation details."

        job_comp: JobCompensation | None = job.compensation
        job_ceiling = (
            job_comp.max_amount
            if job_comp and job_comp.max_amount is not None
            else (job_comp.min_amount if job_comp else None)
        )
        job_floor = (
            job_comp.min_amount
            if job_comp and job_comp.min_amount is not None
            else job_ceiling
        )

        if job_comp is None or job_ceiling is None:
            comp_status = "unknown"
            comp_score = 72.0
            uncertain_notes.append("Job compensation not listed; treated as unknown rather than mismatch.")
        elif cand_min is None and cand_target is None:
            comp_status = "not_applicable"
            comp_score = 78.0
            comp_rationale = f"Job lists {job_comp.summary or f'{job_floor}-{job_ceiling}'}; candidate has no stated compensation expectation."
        else:
            effective_floor = cand_min if cand_min is not None else (cand_target * 0.85 if cand_target else 0.0)
            if job_ceiling >= (cand_target or effective_floor):
                comp_status = "matched"
                comp_score = 95.0
                comp_rationale = "Stated compensation meets or exceeds candidate expectations."
                why_matches.append(comp_rationale)
            elif job_ceiling >= effective_floor:
                comp_status = "partial"
                comp_score = 76.0
                comp_rationale = "Stated range meets candidate minimum floor though below target base."
                trade_offs.append(comp_rationale)
            else:
                # Below minimum floor
                enforce_floor = (
                    hard.enforce_compensation_floor
                    or strategy.compensation_flexibility == "non_negotiable_min"
                )
                if enforce_floor:
                    comp_failed = True
                    comp_status = "mismatch"
                    comp_score = 10.0
                    msg = f"Compensation below non-negotiable floor ({job_ceiling:g} < {effective_floor:g})."
                    hard_failures.append(msg)
                    comp_rationale = msg
                elif strategy.compensation_flexibility == "wider_exploration" or (
                    job_ceiling >= effective_floor * 0.82
                ):
                    comp_status = "partial"
                    comp_score = 54.0
                    comp_rationale = f"Compensation ({job_ceiling:g}) is below preferred floor ({effective_floor:g}) but allowed under compensation flexibility."
                    trade_offs.append(comp_rationale)
                else:
                    comp_status = "mismatch"
                    comp_score = 32.0
                    comp_rationale = f"Compensation ({job_ceiling:g}) is noticeably below floor ({effective_floor:g})."
                    trade_offs.append(comp_rationale)

        dim_comp = EvaluationDimensionResult(
            dimension="compensation_alignment",
            status=comp_status,
            score=comp_score,
            weight=0.06,
            rationale=comp_rationale,
            hard_constraint_failed=comp_failed,
        )

        # ------------------------------------------------------------------
        # Dimension 9: Employment Type & Availability
        # ------------------------------------------------------------------
        job_emp_type = (job.employment_type or "").strip().lower()
        cand_emp_types = [t.strip().lower() for t in context.preferences.employment_types if t.strip()]
        emp_failed = False
        if not job_emp_type:
            emp_status: DimensionStatus = "unknown"
            emp_score = 76.0
            emp_rationale = "Employment type not specified by source."
        elif not cand_emp_types:
            emp_status = "matched"
            emp_score = 84.0
            emp_rationale = f"Job offers '{job_emp_type}' employment."
        elif any(t in job_emp_type or job_emp_type in t for t in cand_emp_types):
            emp_status = "matched"
            emp_score = 94.0
            emp_rationale = f"Employment type '{job_emp_type}' matches candidate preferences."
        else:
            if hard.enforce_employment_type:
                emp_failed = True
                emp_status = "mismatch"
                emp_score = 15.0
                msg = f"Employment type mismatch: job is '{job_emp_type}', preferred {', '.join(cand_emp_types)}."
                hard_failures.append(msg)
                emp_rationale = msg
            else:
                emp_status = "partial"
                emp_score = 50.0
                emp_rationale = f"Employment type '{job_emp_type}' differs from preference ({', '.join(cand_emp_types)})."
                trade_offs.append(emp_rationale)

        dim_emp = EvaluationDimensionResult(
            dimension="employment_type_and_availability",
            status=emp_status,
            score=emp_score,
            weight=0.05,
            rationale=emp_rationale,
            hard_constraint_failed=emp_failed,
        )

        # ------------------------------------------------------------------
        # Dimension 10: Career Direction & Transferable Capabilities
        # ------------------------------------------------------------------
        title_tokens = _tokenize_meaningful(parsed.title)
        target_titles = [r.title for r in context.target_roles if r.title.strip()]
        goal_text = " ".join(
            [g.description for g in context.career_goals]
            + [d.name for d in context.domain_capabilities]
            + [context.headline or ""]
        )
        goal_tokens = _tokenize_meaningful(goal_text)

        direct_role_match = any(
            len(_tokenize_meaningful(rt) & title_tokens) >= 1 and (
                rt.lower() in parsed.title.lower()
                or len(_tokenize_meaningful(rt) & title_tokens) >= max(1, len(_tokenize_meaningful(rt)) - 1)
            )
            for rt in target_titles
        )
        goal_overlap = title_tokens & goal_tokens

        if direct_role_match:
            dir_status: DimensionStatus = "matched"
            dir_score = 95.0
            dir_rationale = f"Title '{parsed.title}' aligns directly with candidate's stated target role(s)."
            why_matches.append(dir_rationale)
        elif goal_overlap or (
            strategy.career_direction in {"include_adjacent_technical", "explore_transferable"}
            and (direct_matched_req or transferable_matched_req)
        ):
            dir_status = "partial"
            dir_score = 74.0 if strategy.career_direction != "target_roles_priority" else 64.0
            dir_rationale = "Adjacent career direction supported by candidate skills or career goals."
            why_matches.append(dir_rationale)
        elif not target_titles and not context.career_goals:
            dir_status = "unknown"
            dir_score = 68.0
            dir_rationale = "Candidate profile has no target roles specified yet; evaluated from skills/projects."
        else:
            dir_status = "mismatch"
            dir_score = 32.0
            dir_rationale = f"Role title '{parsed.title}' diverges from target roles ({', '.join(target_titles[:3])})."

        dim_direction = EvaluationDimensionResult(
            dimension="career_direction_and_transferable_fit",
            status=dir_status,
            score=dir_score,
            weight=0.06,
            rationale=dir_rationale,
        )

        # ------------------------------------------------------------------
        # Aggregate Score, Category Decision, & Feedback Learning
        # ------------------------------------------------------------------
        dimensions = [
            dim_eligibility,
            dim_experience,
            dim_skills,
            dim_resp,
            dim_domain,
            dim_education,
            dim_location,
            dim_comp,
            dim_emp,
            dim_direction,
        ]
        total_weight = sum(d.weight for d in dimensions)
        base_score = round(sum(d.score * d.weight for d in dimensions) / total_weight, 1)

        feedback_adj, already_applied = compute_feedback_adjustment(
            job=job,
            feedback_records=feedback_records or [],
        )
        if already_applied:
            trade_offs.append("Marked as already applied by candidate.")

        composite_score = round(max(0.0, min(100.0, base_score + feedback_adj)), 1)

        # Deterministic category rules (not purely score threshold!)
        if hard_failures:
            category: OpportunityCategory = "not_suitable"
            category_rationale = f"Fails hard candidate constraint(s): {'; '.join(hard_failures)}."
        elif (
            dim_skills.score >= 72.0
            and dim_direction.status == "matched"
            and dim_experience.status in {"matched", "unknown"}
            and dim_comp.status != "mismatch"
            and dim_location.status != "mismatch"
            and not missing_req_skills
        ):
            category = "strong_match"
            category_rationale = (
                "Strong alignment with verified candidate skills, responsibilities, career direction, and constraints."
            )
        elif (
            (dim_experience.status == "partial" and seniority_gap < 0)
            or dim_comp.status == "partial"
            or dim_location.status == "partial"
            or strategy.temporary_mode != "none"
        ) and (dim_skills.score >= 55.0 or dim_resp.score >= 60.0):
            category = "flexible_opportunity"
            category_rationale = (
                "Solid capability alignment with deliberate flexibility trade-offs "
                "(e.g., seniority step-down, compensation band, arrangement, or temporary strategy)."
            )
        elif (
            direct_matched_req
            or transferable_matched_req
            or dim_resp.score >= 65.0
            or (dim_skills.score >= 52.0 and dim_direction.status in {"matched", "partial", "unknown"})
        ):
            # Distinguish adjacent vs stretch vs not_suitable
            if (
                len(missing_req_skills) >= 2
                or seniority_gap >= 1
                or (parsed.min_years_required is not None and parsed.min_years_required - context.estimated_years_experience >= 2.0)
            ):
                category = "stretch_opportunity"
                category_rationale = (
                    "Promising capability/project foundation, but includes growth gaps in required skills or experience."
                )
            elif dim_direction.status in {"partial", "unknown"} or transferable_matched_req:
                category = "adjacent_opportunity"
                category_rationale = (
                    "Adjacent role or domain where candidate's verified & transferable experience maps strongly."
                )
            elif dim_skills.score >= 65.0 and not missing_req_skills:
                category = "strong_match"
                category_rationale = (
                    "Passes all known constraints with high technical and practical overlap."
                )
            else:
                category = "stretch_opportunity"
                category_rationale = "Partially matches core capabilities with specific skill/experience gaps to bridge."
        else:
            # Very low relevance overall (e.g., completely unrelated profession) even without hard blocker
            if base_score < 42.0:
                category = "not_suitable"
                category_rationale = (
                    "Substantive skill, responsibility, and career-direction mismatch against candidate profile."
                )
            else:
                category = "stretch_opportunity"
                category_rationale = "Low direct overlap; included as stretch exploration only."

        # Respect focused vs expanded search breadth gently without altering hard constraints.
        if (
            strategy.search_breadth == "focused"
            and category == "stretch_opportunity"
            and base_score < 50.0
        ):
            category = "not_suitable"
            category_rationale = (
                "Excluded under focused search breadth due to major skill/direction gaps."
            )

        if not why_matches and not hard_failures:
            why_matches.append("Passes active hard constraints with no detected blockers.")

        return JobEvaluationResult(
            category=category,
            composite_score=composite_score,
            base_score=base_score,
            feedback_adjustment=feedback_adj,
            category_rationale=category_rationale,
            why_it_matches=why_matches,
            supporting_evidence=evidence_refs,
            matching_responsibilities_and_projects=matching_resp_proj,
            missing_required_qualifications=missing_required,
            missing_preferred_qualifications=missing_preferred,
            trade_offs=trade_offs,
            unverified_or_uncertain_requirements=uncertain_notes,
            hard_constraint_failures=hard_failures,
            dimensions=dimensions,
            evidence_ids_used=[ref.evidence_id for ref in evidence_refs],
            candidate_context_fingerprint=context.context_fingerprint,
        )
