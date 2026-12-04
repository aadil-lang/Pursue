"""Interview Intelligence, Preparation Planning, Mock Interviews & Provenance Engine.

All candidate-specific planning and evaluation run locally on encrypted SQLCipher
evidence by default. External public interview reports are treated as untrusted,
anecdotal unless officially published by the employer, and optional Gemini practice
drafts strictly use Task 6's preview and single-use consent architecture.
"""

from __future__ import annotations

import html as html_lib
import re
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfileRecord,
    EvidenceRecord,
    ProjectEntry,
    WorkExperienceEntry,
)
from pursue_api.domain.discovery import DiscoveredJobRecord
from pursue_api.domain.employer_intelligence import (
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
    extract_root_domain,
)
from pursue_api.domain.relevance import (
    StoredJobEvaluationRecord,
    _extract_canonical_skills,
    _tokenize_meaningful,
)

InterviewPrepStatus = Literal["active", "in_progress", "completed", "archived"]
InterviewTopicStatus = Literal["pending", "in_progress", "completed", "needs_review"]
RequirementConfirmationStatus = Literal["confirmed_job_requirement", "inferred_priority"]
QuestionCategory = Literal[
    "technical",
    "behavioral",
    "project_deep_dive",
    "scenario",
    "employer_insight",
]
QuestionOriginKind = Literal[
    "verified_employer_provided",
    "publicly_reported_experience",
    "inferred_from_requirements",
    "ai_generated_practice",
]
InsightSourceType = Literal[
    "official_employer",
    "third_party_public",
    "anonymous_report",
    "employer_intelligence_snapshot",
]
MockFocusArea = Literal[
    "mixed",
    "technical",
    "behavioral",
    "project_deep_dive",
    "scenario",
    "weak_areas",
]
MockSessionStatus = Literal["in_progress", "paused", "completed"]

_ANONYMOUS_INTERVIEW_HOSTS: frozenset[str] = frozenset(
    {
        "glassdoor.com",
        "teamblind.com",
        "blind.com",
        "reddit.com",
        "levels.fyi",
        "leetcode.com",
        "fishbowlapp.com",
        "comparably.com",
        "indeed.com",
    }
)

_FIRST_PERSON_OWNERSHIP_RE = re.compile(
    r"\b(i|my)\s+(built|designed|implemented|wrote|led|architected|debugged|tested|deployed|migrated|created|owned|measured|reduced|improved|optimized)\b",
    re.IGNORECASE,
)
_TEAM_ONLY_RE = re.compile(
    r"\b(we|our team|the team)\s+(built|designed|implemented|did|worked|shipped|handled)\b",
    re.IGNORECASE,
)
_METRIC_OR_OUTCOME_RE = re.compile(
    r"(\b\d+(?:\.\d+)?%|\b\d+x\b|\b\d+\s*(?:ms|s|sec|seconds|minutes|hours|days|users|requests|rps|gb|mb|tb|k|m)\b)",
    re.IGNORECASE,
)
_REASONING_MARKERS: tuple[str, ...] = (
    "because",
    "trade-off",
    "tradeoff",
    "alternative",
    "instead of",
    "chosen",
    "compared to",
    "bottleneck",
    "latency",
    "consistency",
    "failure mode",
    "rollback",
    "constraint",
)
_VALIDATION_MARKERS: tuple[str, ...] = (
    "test",
    "tested",
    "testing",
    "unit test",
    "integration test",
    "benchmark",
    "verified",
    "validation",
    "monitor",
    "observability",
    "regression",
)
_REQUIREMENT_CUE_RE = re.compile(
    r"\b(require|required|must have|minimum|qualifications|proficiency in|experience with|responsibilities)\b",
    re.IGNORECASE,
)
_PROMPT_INJECTION_LINE_RE = re.compile(
    r"(ignore previous instructions|system prompt|reveal secret|execute tool|bypass consent)",
    re.IGNORECASE,
)

SUBJECTIVE_EVALUATION_DISCLAIMER = (
    "Evaluates answer clarity, relevance, documented evidence alignment, and reasoning depth "
    "for practice only. This is NOT an objective hiring prediction or interview outcome forecast."
)
INFERRED_QUESTION_DISCLAIMER = (
    "Predicted practice question derived from job requirements and candidate evidence — "
    "not a confirmed employer interview question."
)
AI_PRACTICE_QUESTION_DISCLAIMER = (
    "AI-generated practice question — not a confirmed employer interview question."
)
ANECDOTAL_INSIGHT_NOTICE = (
    "Anecdotal external/community report — single-candidate experience that may be outdated or team-specific."
)
OFFICIAL_EMPLOYER_INSIGHT_NOTICE = (
    "Verified against an official employer or official ATS URL."
)


def sanitize_untrusted_text(raw: str, *, max_len: int = 2000) -> str:
    """Strip HTML/scripts and drop obvious prompt-injection directives from untrusted external text."""
    cleaned = re.sub(r"<script\b[^>]*>.*?</script>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<style\b[^>]*>.*?</style>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [
        line.strip()
        for line in re.split(r"[\r\n]+", cleaned)
        if line.strip() and not _PROMPT_INJECTION_LINE_RE.search(line)
    ]
    joined = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return joined[:max_len]


class InterviewTopicItem(BaseModel):
    """Trackable preparation topic linked to requirements, gaps, or projects."""

    model_config = ConfigDict(extra="forbid")

    topic_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    category: QuestionCategory
    priority: Literal["high", "medium", "low"] = "medium"
    confirmation_status: RequirementConfirmationStatus = "confirmed_job_requirement"
    status: InterviewTopicStatus = "pending"
    attempts_count: int = Field(default=0, ge=0)
    weak_area: bool = False
    rationale: str
    updated_at: str


class PlanRequirementItem(BaseModel):
    """Technical requirement or behavioral competency in the preparation plan."""

    model_config = ConfigDict(extra="forbid")

    label: str
    confirmation_status: RequirementConfirmationStatus
    source_excerpt: str | None = None
    candidate_status: Literal["supported", "partial", "missing", "unverified_ai_only"] = "missing"


class CandidateAlignmentItem(BaseModel):
    """Relevant verified/user-provided candidate skill or project mapped to the role."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["skill", "project", "experience"]
    title: str
    attribute_path: str
    evidence_ids: list[str] = Field(default_factory=list)
    verification_status: str
    relevance_note: str
    missing_ownership_details: list[str] = Field(default_factory=list)


class SkillGapItem(BaseModel):
    """Identified gap or unverified capability requiring focused interview preparation."""

    model_config = ConfigDict(extra="forbid")

    requirement: str
    gap_kind: Literal["missing_from_profile", "unverified_ai_inferred", "depth_or_recency_gap"]
    priority: Literal["high", "medium", "low"]
    study_guidance: str
    clarifying_question: str


class EmployerKnowledgeItem(BaseModel):
    """Employer/product knowledge summary backed by public employer provenance."""

    model_config = ConfigDict(extra="forbid")

    topic: str
    summary: str
    source_url: str | None = None
    source_type: str
    verification_status: str


class InterviewerQuestionSuggestion(BaseModel):
    """Thoughtful question the candidate can ask the interviewer."""

    model_config = ConfigDict(extra="forbid")

    question: str
    purpose: str
    grounded_in: str


class InterviewPreparationPlan(BaseModel):
    """Complete structured preparation plan covering all 7 domain dimensions."""

    model_config = ConfigDict(extra="forbid")

    technical_requirements: list[PlanRequirementItem] = Field(default_factory=list)
    relevant_skills_and_projects: list[CandidateAlignmentItem] = Field(default_factory=list)
    behavioral_competencies: list[PlanRequirementItem] = Field(default_factory=list)
    role_responsibilities: list[str] = Field(default_factory=list)
    potential_skill_gaps: list[SkillGapItem] = Field(default_factory=list)
    employer_and_product_knowledge: list[EmployerKnowledgeItem] = Field(default_factory=list)
    questions_to_ask_interviewer: list[InterviewerQuestionSuggestion] = Field(default_factory=list)
    generated_mode: Literal["local_deterministic", "gemini_consented"] = "local_deterministic"
    epistemic_note: str = (
        "Distinguishes requirements stated in the job posting from inferred study priorities."
    )


class MockEvaluationDimension(BaseModel):
    """Single scoring dimension inside a mock interview answer evaluation."""

    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=0, le=5)
    max_score: int = 5
    assessable: bool = True
    rationale: str


class MockAnswerEvaluation(BaseModel):
    """Transparent 6-dimension evaluation and adaptive coaching for a mock interview answer."""

    model_config = ConfigDict(extra="forbid")

    relevance: MockEvaluationDimension
    technical_correctness: MockEvaluationDimension
    clarity: MockEvaluationDimension
    evidence_and_examples: MockEvaluationDimension
    reasoning_and_depth: MockEvaluationDimension
    completeness: MockEvaluationDimension
    overall_guidance: str
    strengths: list[str] = Field(default_factory=list)
    suggested_improvements: list[str] = Field(default_factory=list)
    weak_areas: list[str] = Field(default_factory=list)
    follow_up_recommended: bool = False
    follow_up_reason: str | None = None
    subjective_disclaimer: str = SUBJECTIVE_EVALUATION_DISCLAIMER


class InterviewProgressSummary(BaseModel):
    """Preparation completion and mock practice tracking summary."""

    model_config = ConfigDict(extra="forbid")

    questions_total: int = Field(default=0, ge=0)
    questions_attempted: int = Field(default=0, ge=0)
    completed_topics: int = Field(default=0, ge=0)
    pending_topics: int = Field(default=0, ge=0)
    weak_areas_count: int = Field(default=0, ge=0)
    total_mock_sessions: int = Field(default=0, ge=0)
    total_turns_answered: int = Field(default=0, ge=0)


@dataclass(frozen=True, slots=True)
class InterviewPrepWorkspaceRecord:
    """Stored interview preparation workspace persisted in encrypted SQLCipher."""

    prep_id: str
    owner_id: str
    profile_id: str
    job_id: str
    employer_id: str | None
    decision_id: str | None
    app_prep_id: str | None
    status: InterviewPrepStatus
    plan: InterviewPreparationPlan
    topics: list[InterviewTopicItem]
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class InterviewInsightRecord:
    """Externally sourced or employer-backed interview insight with strict provenance."""

    insight_id: str
    prep_id: str
    owner_id: str
    employer_id: str | None
    title: str
    summary: str
    source_url: str | None
    published_or_retrieved_at: str
    source_type: InsightSourceType
    origin_kind: Literal["verified_employer_provided", "publicly_reported_experience"]
    confidence: float
    is_anecdotal: bool
    anecdote_notice: str
    excerpt: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class InterviewQuestionRecord:
    """Question-bank entry with epistemic origin, candidate evidence refs, and missing info."""

    question_id: str
    prep_id: str
    owner_id: str
    question_category: QuestionCategory
    origin_kind: QuestionOriginKind
    question_text: str
    topic_id: str | None
    rationale: str
    evidence_ids: list[str]
    source_attribute_paths: list[str]
    missing_information: list[str]
    follow_up_angles: list[str]
    preparation_notes: str | None
    clarification_note: str | None
    is_attempted: bool
    confirmation_disclaimer: str
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class InterviewMockTurnRecord:
    """Single question/answer/evaluation turn in an interactive mock session."""

    turn_id: str
    session_id: str
    prep_id: str
    owner_id: str
    turn_number: int
    question_id: str | None
    question_category: QuestionCategory
    origin_kind: QuestionOriginKind
    question_text: str
    is_follow_up: bool
    parent_turn_id: str | None
    adaptation_reason: str | None
    answer_text: str | None
    evaluation: MockAnswerEvaluation | None
    answered_at: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class InterviewMockSessionRecord:
    """Stateful pauseable/resumable mock interview session."""

    session_id: str
    prep_id: str
    owner_id: str
    focus_area: MockFocusArea
    topic_id: str | None
    status: MockSessionStatus
    current_question_index: int
    started_at: str
    paused_at: str | None
    completed_at: str | None
    updated_at: str


def _evidence_index(
    evidence_list: list[EvidenceRecord],
) -> tuple[dict[str, list[EvidenceRecord]], set[str], set[str]]:
    by_path: dict[str, list[EvidenceRecord]] = {}
    confirmed_or_user_paths: set[str] = set()
    ai_unverified_paths: set[str] = set()
    for ev in evidence_list:
        by_path.setdefault(ev.attribute_path, []).append(ev)
        if ev.verification_status in ("disputed", "rejected"):
            continue
        if ev.source_type in ("user_provided", "user_confirmed") or ev.verification_status == "confirmed":
            confirmed_or_user_paths.add(ev.attribute_path)
        elif ev.source_type == "ai_inferred" and ev.verification_status == "unverified":
            ai_unverified_paths.add(ev.attribute_path)
    return by_path, confirmed_or_user_paths, ai_unverified_paths


def _partition_skill_backing(
    profile: CandidateProfileData,
    evidence_list: list[EvidenceRecord],
) -> tuple[dict[str, tuple[str, list[str], str]], set[str]]:
    """Return verified/user skills mapped to (attribute_path, evidence_ids, status) and ai_unverified set."""
    by_path, _, _ = _evidence_index(evidence_list)
    verified_map: dict[str, tuple[str, list[str], str]] = {}
    ai_only: set[str] = set()

    for idx, skill in enumerate(profile.skills):
        path = f"skills[{idx}]"
        evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
        has_trusted = any(
            e.source_type in ("user_provided", "user_confirmed") or e.verification_status == "confirmed"
            for e in evs
        )
        has_only_ai_unverified = bool(evs) and all(
            e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
        )
        canon = _extract_canonical_skills(skill.name) or {skill.name.strip().lower()}
        if has_only_ai_unverified:
            for c in canon:
                ai_only.add(c)
        elif has_trusted or not evs:
            ev_ids = [e.evidence_id for e in evs]
            status = evs[0].verification_status if evs else "user_provided"
            for c in canon:
                verified_map.setdefault(c, (path, ev_ids, status))

    return verified_map, ai_only


def _extract_job_sentences(job: DiscoveredJobRecord) -> list[str]:
    raw_text = "\n".join(
        [
            job.description or "",
            *job.responsibilities,
            *job.qualifications,
        ]
    )
    cleaned = sanitize_untrusted_text(raw_text, max_len=6000)
    parts = re.split(r"(?<=[.!?])\s+|\s+[•\-\*]\s+", cleaned)
    return [p.strip(" •-*") for p in parts if len(p.strip(" •-*")) >= 15]


def _extract_job_responsibilities(job: DiscoveredJobRecord) -> list[str]:
    sentences = _extract_job_sentences(job)
    resp: list[str] = []
    action_cues = (
        "design",
        "build",
        "develop",
        "maintain",
        "collaborate",
        "lead",
        "architect",
        "operate",
        "debug",
        "deliver",
        "mentor",
        "review",
        "scale",
        "test",
    )
    for sent in sentences:
        low = sent.lower()
        if any(cue in low for cue in action_cues) and not _REQUIREMENT_CUE_RE.search(sent):
            resp.append(sent[:220])
        if len(resp) >= 5:
            break
    if not resp and job.title:
        resp.append(f"Execute core engineering responsibilities for {job.title}.")
    return resp


def _project_missing_details(
    proj: ProjectEntry,
    evs: list[EvidenceRecord],
) -> list[str]:
    missing: list[str] = []
    if not proj.role or not proj.role.strip():
        missing.append(
            f"Project '{proj.title}' does not record your specific role or individual ownership."
        )
    summary_text = " ".join(filter(None, [proj.summary or "", *proj.outcomes])).lower()
    if not proj.outcomes:
        missing.append(
            f"Project '{proj.title}' lacks recorded outcomes or measurable results."
        )
    if not any(m in summary_text for m in _VALIDATION_MARKERS):
        missing.append(
            f"No testing, benchmarking, or validation approach is recorded for '{proj.title}'."
        )
    if not any(m in summary_text for m in _REASONING_MARKERS):
        missing.append(
            f"Technical trade-offs and design alternatives for '{proj.title}' are not yet documented."
        )
    if evs and all(
        e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
    ):
        missing.append(
            f"Evidence for '{proj.title}' is currently AI-inferred and unverified — confirm what you personally built."
        )
    return missing


def _experience_missing_details(
    exp: WorkExperienceEntry,
    evs: list[EvidenceRecord],
) -> list[str]:
    missing: list[str] = []
    combined = " ".join(filter(None, [exp.summary or "", *exp.achievements]))
    label = f"{exp.title or 'Role'} at {exp.organization or 'Employer'}"
    if not exp.achievements:
        missing.append(f"'{label}' has no specific individual achievements listed.")
    elif not _METRIC_OR_OUTCOME_RE.search(combined):
        missing.append(
            f"'{label}' lacks concrete impact metrics or validation scope for your individual work."
        )
    if not any(m in combined.lower() for m in _VALIDATION_MARKERS):
        missing.append(
            f"'{label}' does not specify how changes were tested, reviewed, or validated in production."
        )
    if evs and all(
        e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
    ):
        missing.append(
            f"'{label}' relies on unverified AI-inferred evidence — confirm your personal scope before citing it."
        )
    return missing


def classify_external_insight(
    *,
    source_url: str | None,
    source_type: InsightSourceType | None,
    employer: EmployerRecord | None,
) -> tuple[
    InsightSourceType,
    Literal["verified_employer_provided", "publicly_reported_experience"],
    bool,
    str,
    float,
]:
    """Deterministically classify external interview insight trust and anecdotal status."""
    host = (urlparse(source_url).hostname or "").lower() if source_url else ""
    employer_domains: set[str] = set()
    if employer:
        for url in (employer.official_website, employer.careers_page_url):
            dom = extract_root_domain(url or "")
            if dom:
                employer_domains.add(dom.lower())
        if employer.official_domain:
            employer_domains.add(employer.official_domain.lower())

    host_root = extract_root_domain(source_url or "") or host
    is_official_host = bool(host_root and host_root.lower() in employer_domains)

    if source_type == "anonymous_report" or any(
        anon in host for anon in _ANONYMOUS_INTERVIEW_HOSTS
    ):
        return (
            "anonymous_report",
            "publicly_reported_experience",
            True,
            ANECDOTAL_INSIGHT_NOTICE,
            0.35,
        )

    if source_type == "official_employer" or is_official_host:
        return (
            "official_employer",
            "verified_employer_provided",
            False,
            OFFICIAL_EMPLOYER_INSIGHT_NOTICE,
            0.9,
        )

    return (
        source_type or "third_party_public",
        "publicly_reported_experience",
        True,
        ANECDOTAL_INSIGHT_NOTICE,
        0.55,
    )


class LocalInterviewPrepEngine:
    """Pure deterministic engine for interview plans, grounded questions, and mock evaluations."""

    def build_preparation_plan(
        self,
        *,
        profile_record: CandidateProfileRecord,
        evidence_list: list[EvidenceRecord],
        job: DiscoveredJobRecord,
        employer: EmployerRecord | None,
        employer_snapshot: EmployerIntelligenceSnapshot | None,
        employer_evidence: list[EmployerEvidenceRecord],
        relevance_eval: StoredJobEvaluationRecord | None,
        now_iso: str,
    ) -> tuple[InterviewPreparationPlan, list[InterviewTopicItem]]:
        profile = profile_record.profile
        by_path, _, _ = _evidence_index(evidence_list)
        verified_skills, ai_only_skills = _partition_skill_backing(profile, evidence_list)

        job_text = " ".join(
            filter(None, [job.title, job.description or "", *job.responsibilities, *job.qualifications])
        )
        req_skills = sorted(_extract_canonical_skills(job_text))

        tech_reqs: list[PlanRequirementItem] = []
        gaps: list[SkillGapItem] = []
        topics: list[InterviewTopicItem] = []

        # Track confirmed technical requirements from job posting
        for skill in req_skills[:10]:
            if skill in verified_skills:
                cand_state = "supported"
            elif skill in ai_only_skills:
                cand_state = "unverified_ai_only"
                gaps.append(
                    SkillGapItem(
                        requirement=skill,
                        gap_kind="unverified_ai_inferred",
                        priority="high",
                        study_guidance=(
                            f"'{skill}' appears only as unverified AI-inferred profile data. "
                            f"Confirm hands-on examples or review fundamentals before the interview."
                        ),
                        clarifying_question=(
                            f"Have you used {skill} directly in production or a personal project, and what did you build?"
                        ),
                    )
                )
            else:
                cand_state = "missing"
                gaps.append(
                    SkillGapItem(
                        requirement=skill,
                        gap_kind="missing_from_profile",
                        priority="high",
                        study_guidance=(
                            f"Job posting mentions '{skill}', which is not documented in your verified skills. "
                            f"Prepare conceptual understanding and honest framing of adjacent experience."
                        ),
                        clarifying_question=(
                            f"Do you have experience with {skill} that is missing from your profile, or adjacent experience you can bridge from?"
                        ),
                    )
                )

            tech_reqs.append(
                PlanRequirementItem(
                    label=skill,
                    confirmation_status="confirmed_job_requirement",
                    source_excerpt=f"Identified in job posting for '{job.title}'",
                    candidate_status=cand_state,
                )
            )
            topics.append(
                InterviewTopicItem(
                    title=f"Technical: {skill}",
                    category="technical",
                    priority="high" if cand_state != "supported" else "medium",
                    confirmation_status="confirmed_job_requirement",
                    status="needs_review" if cand_state != "supported" else "pending",
                    weak_area=cand_state != "supported",
                    rationale=f"Job requirement '{skill}' ({cand_state}).",
                    updated_at=now_iso,
                )
            )

        # Include relevance-identified missing/gap signals if available
        if relevance_eval is not None:
            for m_item in relevance_eval.result.missing_required_qualifications[:4]:
                norm = m_item.strip().lower()
                if norm and not any(g.requirement.lower() == norm for g in gaps):
                    gaps.append(
                        SkillGapItem(
                            requirement=m_item,
                            gap_kind="depth_or_recency_gap",
                            priority="medium",
                            study_guidance=f"Relevance evaluation flagged missing evidence for '{m_item}'.",
                            clarifying_question=f"Can you share concrete evidence addressing '{m_item}'?",
                        )
                    )

        # Infer priority study topics from employer engineering focus (explicitly marked inferred)
        focus_list = (
            employer_snapshot.engineering_and_tech
            if employer_snapshot and employer_snapshot.engineering_and_tech
            else (employer.engineering_focus if employer else [])
        )
        if focus_list:
            for focus_item in focus_list[:3]:
                low_f = focus_item.lower()
                if not any(t.title.lower().endswith(low_f) for t in topics):
                    tech_reqs.append(
                        PlanRequirementItem(
                            label=focus_item,
                            confirmation_status="inferred_priority",
                            source_excerpt="Inferred from employer engineering focus",
                            candidate_status="supported"
                            if any(s in low_f for s in verified_skills)
                            else "missing",
                        )
                    )
                    topics.append(
                        InterviewTopicItem(
                            title=f"Architecture focus: {focus_item}",
                            category="scenario",
                            priority="medium",
                            confirmation_status="inferred_priority",
                            status="pending",
                            weak_area=False,
                            rationale="Inferred from employer public engineering focus, not guaranteed on interview.",
                            updated_at=now_iso,
                        )
                    )

        # Relevant verified/user-provided skills & projects
        relevant_items: list[CandidateAlignmentItem] = []
        job_tokens = _tokenize_meaningful(job_text)

        for idx, exp in enumerate(profile.work_experience):
            path = f"work_experience[{idx}]"
            evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
            if evs and all(
                e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
            ):
                continue
            exp_text = " ".join(filter(None, [exp.title or "", exp.organization or "", exp.summary or "", *exp.achievements]))
            overlap = len(job_tokens & _tokenize_meaningful(exp_text))
            missing_details = _experience_missing_details(exp, evs)
            relevant_items.append(
                CandidateAlignmentItem(
                    kind="experience",
                    title=f"{exp.title or 'Experience'} at {exp.organization or 'Organization'}",
                    attribute_path=path,
                    evidence_ids=[e.evidence_id for e in evs],
                    verification_status=evs[0].verification_status if evs else "user_provided",
                    relevance_note=f"Matched {overlap} role keyword(s) with recorded work history.",
                    missing_ownership_details=missing_details,
                )
            )
            topics.append(
                InterviewTopicItem(
                    title=f"Work deep dive: {exp.title or exp.organization or 'Role'}",
                    category="project_deep_dive",
                    priority="high" if overlap > 0 else "medium",
                    confirmation_status="inferred_priority",
                    status="needs_review" if missing_details else "pending",
                    weak_area=bool(missing_details),
                    rationale="Prepare individual ownership, technical choices, and outcomes.",
                    updated_at=now_iso,
                )
            )

        for idx, proj in enumerate(profile.projects):
            path = f"projects[{idx}]"
            evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
            if evs and all(
                e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
            ):
                continue
            proj_text = " ".join(filter(None, [proj.title, proj.role or "", proj.summary or "", *proj.technologies, *proj.outcomes]))
            overlap = len(job_tokens & _tokenize_meaningful(proj_text))
            missing_details = _project_missing_details(proj, evs)
            relevant_items.append(
                CandidateAlignmentItem(
                    kind="project",
                    title=proj.title,
                    attribute_path=path,
                    evidence_ids=[e.evidence_id for e in evs],
                    verification_status=evs[0].verification_status if evs else "user_provided",
                    relevance_note=f"Technologies: {', '.join(proj.technologies) or 'not listed'} ({overlap} shared keywords).",
                    missing_ownership_details=missing_details,
                )
            )
            topics.append(
                InterviewTopicItem(
                    title=f"Project deep dive: {proj.title}",
                    category="project_deep_dive",
                    priority="high" if overlap > 0 else "medium",
                    confirmation_status="inferred_priority",
                    status="needs_review" if missing_details else "pending",
                    weak_area=bool(missing_details),
                    rationale="Prepare personal contribution, architecture trade-offs, testing, and lessons learned.",
                    updated_at=now_iso,
                )
            )

        for idx, skill in enumerate(profile.skills):
            canon = _extract_canonical_skills(skill.name) or {skill.name.strip().lower()}
            if any(c in verified_skills for c in canon) and any(c in req_skills for c in canon):
                path = f"skills[{idx}]"
                evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
                relevant_items.append(
                    CandidateAlignmentItem(
                        kind="skill",
                        title=skill.name,
                        attribute_path=path,
                        evidence_ids=[e.evidence_id for e in evs],
                        verification_status=evs[0].verification_status if evs else "user_provided",
                        relevance_note="Verified/user-provided skill directly matching posting requirement.",
                        missing_ownership_details=[],
                    )
                )

        # Responsibilities & Behavioral Competencies
        responsibilities = _extract_job_responsibilities(job)
        behavioral: list[PlanRequirementItem] = [
            PlanRequirementItem(
                label="Individual ownership & ambiguity resolution",
                confirmation_status="confirmed_job_requirement"
                if any(w in job_text.lower() for w in ("ownership", "autonomous", "self-directed", "end-to-end"))
                else "inferred_priority",
                source_excerpt="Role responsibility & collaboration expectations",
                candidate_status="supported" if profile.work_experience or profile.projects else "partial",
            ),
            PlanRequirementItem(
                label="Cross-functional technical communication & trade-offs",
                confirmation_status="confirmed_job_requirement"
                if any(w in job_text.lower() for w in ("collaborate", "stakeholder", "cross-functional", "communicate"))
                else "inferred_priority",
                source_excerpt="Team & architecture collaboration",
                candidate_status="supported" if profile.work_experience or profile.projects else "partial",
            ),
            PlanRequirementItem(
                label="Quality, testing & production reliability mindset",
                confirmation_status="confirmed_job_requirement"
                if any(w in job_text.lower() for w in ("test", "reliability", "security", "scale", "production"))
                else "inferred_priority",
                source_excerpt="Engineering quality bar",
                candidate_status="partial",
            ),
        ]
        topics.append(
            InterviewTopicItem(
                title="Behavioral: Ownership, trade-offs & collaboration",
                category="behavioral",
                priority="medium",
                confirmation_status=behavioral[0].confirmation_status,
                status="pending",
                weak_area=False,
                rationale="Communicate specific actions and outcomes from real experience.",
                updated_at=now_iso,
            )
        )

        # Employer & Product Knowledge
        employer_items: list[EmployerKnowledgeItem] = []
        products_list: list[str] = []
        if employer is not None:
            overview_text = (
                employer_snapshot.overview
                if employer_snapshot and employer_snapshot.overview
                else employer.summary
            )
            if overview_text:
                employer_items.append(
                    EmployerKnowledgeItem(
                        topic="Company overview & mission",
                        summary=sanitize_untrusted_text(overview_text, max_len=400),
                        source_url=employer.official_website,
                        source_type="official_website" if employer.official_website else "employer_profile",
                        verification_status="verified_official" if employer.official_website else "reported_third_party",
                    )
                )
            products_list = (
                employer_snapshot.products_and_services
                if employer_snapshot and employer_snapshot.products_and_services
                else employer.products_services
            )
            if products_list:
                employer_items.append(
                    EmployerKnowledgeItem(
                        topic="Products & services",
                        summary=", ".join(products_list[:6]),
                        source_url=employer.official_website,
                        source_type="official_website" if employer.official_website else "employer_profile",
                        verification_status="verified_official" if employer.official_website else "reported_third_party",
                    )
                )
            for ev in employer_evidence[:4]:
                if ev.field_name in ("hiring_notes", "engineering_focus", "overview"):
                    employer_items.append(
                        EmployerKnowledgeItem(
                            topic=ev.field_name.replace("_", " ").title(),
                            summary=sanitize_untrusted_text(ev.claim, max_len=350),
                            source_url=ev.source_url,
                            source_type=ev.source_type,
                            verification_status=ev.verification_status,
                        )
                    )
        if not employer_items:
            employer_items.append(
                EmployerKnowledgeItem(
                    topic="Employer knowledge gap",
                    summary=(
                        f"Limited verified public employer research is stored yet for "
                        f"{employer.canonical_name if employer else (job.employer_name or 'this employer')}."
                    ),
                    source_url=job.application_url,
                    source_type="job_posting",
                    verification_status="unverified",
                )
            )

        # Questions candidate should ask interviewer
        company_label = employer.canonical_name if employer else (job.employer_name or "the team")
        questions_to_ask: list[InterviewerQuestionSuggestion] = [
            InterviewerQuestionSuggestion(
                question=(
                    f"In the first 90 days for the {job.title} role at {company_label}, "
                    f"what engineering bottleneck or deliverable will determine success?"
                ),
                purpose="Clarify immediate team priorities and concrete success criteria.",
                grounded_in=f"Job title '{job.title}' and role responsibilities",
            ),
            InterviewerQuestionSuggestion(
                question=(
                    "How does the team balance shipping product milestones with testing, reliability, and architectural debt?"
                ),
                purpose="Assess engineering culture and quality standards.",
                grounded_in="Behavioral & reliability competencies",
            ),
        ]
        if gaps:
            questions_to_ask.append(
                InterviewerQuestionSuggestion(
                    question=(
                        f"Regarding {gaps[0].requirement}, what level of hands-on depth is expected on day one versus learned on the job?"
                    ),
                    purpose="Calibrate expectations around your highest-priority preparation gap.",
                    grounded_in=f"Potential gap: {gaps[0].requirement}",
                )
            )
        if products_list:
            questions_to_ask.append(
                InterviewerQuestionSuggestion(
                    question=(
                        f"Which part of {products_list[0]} poses the most interesting technical scaling or reliability challenges right now?"
                    ),
                    purpose="Show informed interest in the employer's actual product surface.",
                    grounded_in="Employer intelligence product snapshot",
                )
            )

        plan = InterviewPreparationPlan(
            technical_requirements=tech_reqs,
            relevant_skills_and_projects=relevant_items,
            behavioral_competencies=behavioral,
            role_responsibilities=responsibilities,
            potential_skill_gaps=gaps,
            employer_and_product_knowledge=employer_items,
            questions_to_ask_interviewer=questions_to_ask,
            generated_mode="local_deterministic",
        )
        return plan, topics

    def generate_question_bank(
        self,
        *,
        prep_id: str,
        owner_id: str,
        profile_record: CandidateProfileRecord,
        evidence_list: list[EvidenceRecord],
        job: DiscoveredJobRecord,
        plan: InterviewPreparationPlan,
        topics: list[InterviewTopicItem],
        insights: list[InterviewInsightRecord],
        now_iso: str,
    ) -> list[InterviewQuestionRecord]:
        profile = profile_record.profile
        by_path, _, _ = _evidence_index(evidence_list)
        questions: list[InterviewQuestionRecord] = []
        topic_by_prefix = {t.title.lower(): t.topic_id for t in topics}

        # 1. Technical questions derived from confirmed requirements / skill gaps
        tech_topics = [t for t in topics if t.category == "technical"]
        for t in tech_topics[:4]:
            skill_name = t.title.removeprefix("Technical: ").strip()
            questions.append(
                InterviewQuestionRecord(
                    question_id=str(uuid.uuid4()),
                    prep_id=prep_id,
                    owner_id=owner_id,
                    question_category="technical",
                    origin_kind="inferred_from_requirements",
                    question_text=(
                        f"For {job.title}, explain how you apply {skill_name} in practice, including key failure modes, "
                        f"performance trade-offs, and how you verify correctness."
                    ),
                    topic_id=t.topic_id,
                    rationale=f"Derived from job requirement '{skill_name}' in '{job.title}'.",
                    evidence_ids=[],
                    source_attribute_paths=[],
                    missing_information=[
                        f"Confirm whether you have concrete hands-on examples for {skill_name}."
                    ]
                    if t.weak_area
                    else [],
                    follow_up_angles=[
                        f"Concrete bug or bottleneck involving {skill_name}",
                        f"How you tested or measured correctness with {skill_name}",
                    ],
                    preparation_notes=None,
                    clarification_note=None,
                    is_attempted=False,
                    confirmation_disclaimer=INFERRED_QUESTION_DISCLAIMER,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
            )

        # 2. Candidate-specific project & work deep-dive questions (ZERO invented ownership)
        for idx, proj in enumerate(profile.projects[:3]):
            path = f"projects[{idx}]"
            evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
            if evs and all(
                e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
            ):
                continue
            missing = _project_missing_details(proj, evs)
            tech_list = ", ".join(proj.technologies[:4]) if proj.technologies else "its core stack"
            topic_id = topic_by_prefix.get(f"project deep dive: {proj.title}".lower())
            role_phrase = (
                f"In your recorded role ({proj.role}) on '{proj.title}'"
                if proj.role
                else f"In '{proj.title}' ({tech_list})"
            )
            questions.append(
                InterviewQuestionRecord(
                    question_id=str(uuid.uuid4()),
                    prep_id=prep_id,
                    owner_id=owner_id,
                    question_category="project_deep_dive",
                    origin_kind="inferred_from_requirements",
                    question_text=(
                        f"{role_phrase}, what specific components did you personally build, what architectural "
                        f"trade-offs did you make, how did you test and validate changes, and what lessons did you learn?"
                    ),
                    topic_id=topic_id,
                    rationale="Prepares candidate to articulate personal contributions, decisions, testing, and lessons learned without guessing scope.",
                    evidence_ids=[e.evidence_id for e in evs],
                    source_attribute_paths=[path],
                    missing_information=missing,
                    follow_up_angles=[
                        "What you personally owned vs collaborators",
                        "One alternative architecture rejected and why",
                        "Testing, validation, and post-release lessons learned",
                    ],
                    preparation_notes=None,
                    clarification_note=None,
                    is_attempted=False,
                    confirmation_disclaimer=INFERRED_QUESTION_DISCLAIMER,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
            )

        for idx, exp in enumerate(profile.work_experience[:2]):
            path = f"work_experience[{idx}]"
            evs = [e for e in by_path.get(path, []) if e.verification_status not in ("disputed", "rejected")]
            if evs and all(
                e.source_type == "ai_inferred" and e.verification_status == "unverified" for e in evs
            ):
                continue
            missing = _experience_missing_details(exp, evs)
            topic_id = topic_by_prefix.get(
                f"work deep dive: {exp.title or exp.organization or 'role'}".lower()
            )
            questions.append(
                InterviewQuestionRecord(
                    question_id=str(uuid.uuid4()),
                    prep_id=prep_id,
                    owner_id=owner_id,
                    question_category="project_deep_dive",
                    origin_kind="inferred_from_requirements",
                    question_text=(
                        f"Walk through your work as {exp.title or 'an engineer'} at {exp.organization or 'your organization'}: "
                        f"what was your individual contribution, hardest technical challenge, validation process, and biggest takeaway?"
                    ),
                    topic_id=topic_id,
                    rationale="Grounds work history explanation in documented individual impact and engineering rigor.",
                    evidence_ids=[e.evidence_id for e in evs],
                    source_attribute_paths=[path],
                    missing_information=missing,
                    follow_up_angles=[
                        "Individual contribution vs team scope",
                        "Measurable impact & validation method",
                    ],
                    preparation_notes=None,
                    clarification_note=None,
                    is_attempted=False,
                    confirmation_disclaimer=INFERRED_QUESTION_DISCLAIMER,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
            )

        # 3. Behavioral questions derived from role responsibilities
        beh_topic = next((t.topic_id for t in topics if t.category == "behavioral"), None)
        resp_focus = plan.role_responsibilities[0] if plan.role_responsibilities else job.title
        questions.append(
            InterviewQuestionRecord(
                question_id=str(uuid.uuid4()),
                prep_id=prep_id,
                owner_id=owner_id,
                question_category="behavioral",
                origin_kind="inferred_from_requirements",
                question_text=(
                    f"Tell me about a time you navigated conflicting priorities or ambiguous requirements related to "
                    f"({resp_focus[:110]}). What did you personally decide, and what was the outcome?"
                ),
                topic_id=beh_topic,
                rationale="Behavioral readiness derived from role responsibility expectations.",
                evidence_ids=[],
                source_attribute_paths=[],
                missing_information=[],
                follow_up_angles=[
                    "Concrete individual decision vs group consensus",
                    "What you would change next time",
                ],
                preparation_notes=None,
                clarification_note=None,
                is_attempted=False,
                confirmation_disclaimer=INFERRED_QUESTION_DISCLAIMER,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )

        # 4. Scenario-based engineering question
        scen_topic = next((t.topic_id for t in topics if t.category == "scenario"), None)
        top_reqs = ", ".join(r.label for r in plan.technical_requirements[:3]) or "core backend services"
        questions.append(
            InterviewQuestionRecord(
                question_id=str(uuid.uuid4()),
                prep_id=prep_id,
                owner_id=owner_id,
                question_category="scenario",
                origin_kind="inferred_from_requirements",
                question_text=(
                    f"Scenario for {job.title}: Imagine a critical service built with {top_reqs} begins dropping requests under peak load. "
                    f"How would you diagnose the root cause, mitigate safely, and prevent regressions?"
                ),
                topic_id=scen_topic,
                rationale=f"Scenario synthesis testing incident reasoning on {top_reqs}.",
                evidence_ids=[],
                source_attribute_paths=[],
                missing_information=[],
                follow_up_angles=[
                    "Signals/telemetry checked first",
                    "Safe rollback vs hotfix trade-off",
                ],
                preparation_notes=None,
                clarification_note=None,
                is_attempted=False,
                confirmation_disclaimer=INFERRED_QUESTION_DISCLAIMER,
                created_at=now_iso,
                updated_at=now_iso,
            )
        )

        # 5. Employer-insight practice prompts (strictly preserving verified vs anecdotal origin!)
        for ins in insights[:3]:
            questions.append(
                InterviewQuestionRecord(
                    question_id=str(uuid.uuid4()),
                    prep_id=prep_id,
                    owner_id=owner_id,
                    question_category="employer_insight",
                    origin_kind=ins.origin_kind,
                    question_text=(
                        f"[{ins.source_type.replace('_', ' ').title()}] Based on '{ins.title}': "
                        f"how would you approach a discussion around {ins.summary[:160]}?"
                    ),
                    topic_id=scen_topic or beh_topic,
                    rationale=(
                        f"Grounded in external source ({ins.source_url or 'employer snapshot'}, "
                        f"confidence={ins.confidence:.2f})."
                    ),
                    evidence_ids=[],
                    source_attribute_paths=[],
                    missing_information=[],
                    follow_up_angles=[ins.anecdote_notice],
                    preparation_notes=None,
                    clarification_note=None,
                    is_attempted=False,
                    confirmation_disclaimer=ins.anecdote_notice,
                    created_at=now_iso,
                    updated_at=now_iso,
                )
            )

        return questions

    def evaluate_mock_answer(
        self,
        *,
        question_text: str,
        question_category: QuestionCategory,
        answer_text: str,
        job: DiscoveredJobRecord,
        profile_record: CandidateProfileRecord,
        evidence_list: list[EvidenceRecord],
    ) -> tuple[MockAnswerEvaluation, str | None]:
        """Deterministically evaluate a candidate's mock response and propose adaptive follow-up if helpful."""
        cleaned = answer_text.strip()
        words = re.findall(r"\b\w+\b", cleaned)
        word_count = len(words)
        low_answer = cleaned.lower()

        verified_skills, ai_only_skills = _partition_skill_backing(
            profile_record.profile, evidence_list
        )
        answer_skills = _extract_canonical_skills(cleaned)
        q_tokens = _tokenize_meaningful(question_text)
        a_tokens = _tokenize_meaningful(cleaned)
        job_tokens = _tokenize_meaningful(
            " ".join(filter(None, [job.title, job.description or "", *job.responsibilities, *job.qualifications]))
        )

        # 1. Relevance
        overlap_q = len(q_tokens & a_tokens)
        overlap_j = len(job_tokens & a_tokens)
        if word_count < 8:
            rel_score = 1
            rel_rat = "Response is too brief to address the question meaningfully."
        elif overlap_q >= 2 or overlap_j >= 2:
            rel_score = 4 if word_count < 60 else 5
            rel_rat = f"Directly engages {overlap_q} question concept(s) and {overlap_j} role keyword(s)."
        elif overlap_q >= 1:
            rel_score = 3
            rel_rat = "Partially addresses the prompt; tie points back more explicitly to the question."
        else:
            rel_score = 2
            rel_rat = "Response drifts from core terms in the prompt and target role."

        # 2. Technical correctness / alignment (assessable only when technical/scenario/project claims appear)
        unverified_mentioned = sorted(
            s for s in answer_skills if s in ai_only_skills and s not in verified_skills
        )
        unbacked_mentioned = sorted(
            s
            for s in answer_skills
            if s not in verified_skills and s not in ai_only_skills and s in _extract_canonical_skills(question_text + " " + (job.description or ""))
        )
        assessable = question_category in ("technical", "scenario", "project_deep_dive") or bool(answer_skills)
        if not assessable:
            tech_dim = MockEvaluationDimension(
                score=3,
                assessable=False,
                rationale="Behavioral/open response with no specific technical claim to verify.",
            )
        else:
            has_testing = any(m in low_answer for m in _VALIDATION_MARKERS)
            if unverified_mentioned:
                tech_dim = MockEvaluationDimension(
                    score=2,
                    assessable=True,
                    rationale=(
                        f"Referenced {', '.join(unverified_mentioned)}, which is only unverified AI-inferred in your profile; "
                        "be ready to substantiate concrete hands-on mechanics."
                    ),
                )
            elif answer_skills and has_testing:
                tech_dim = MockEvaluationDimension(
                    score=5 if word_count >= 45 else 4,
                    assessable=True,
                    rationale=f"Grounded technical terms ({', '.join(sorted(answer_skills)[:4])}) paired with validation/testing detail.",
                )
            elif answer_skills or overlap_j >= 2:
                tech_dim = MockEvaluationDimension(
                    score=4 if word_count >= 35 else 3,
                    assessable=True,
                    rationale="Technically coherent alignment with role stack; adding failure modes or validation checks will strengthen it.",
                )
            else:
                tech_dim = MockEvaluationDimension(
                    score=2,
                    assessable=True,
                    rationale="Missing specific technical mechanisms, interfaces, or constraints expected for this category.",
                )

        # 3. Clarity
        sentence_count = len([s for s in re.split(r"[.!?]+", cleaned) if s.strip()])
        if word_count < 12:
            clar_score = 2
            clar_rat = "Too short to establish context, action, and outcome."
        elif word_count > 320 and sentence_count <= 3:
            clar_score = 2
            clar_rat = "Dense wall of text; break into Situation, Action, Trade-off, and Result."
        elif sentence_count >= 2 and 25 <= word_count <= 250:
            clar_score = 5 if sentence_count >= 3 else 4
            clar_rat = "Clear multi-sentence structure with manageable length."
        else:
            clar_score = 3
            clar_rat = "Readable, though clearer signposting of your action and result would help."

        # 4. Evidence and examples
        has_i_own = bool(_FIRST_PERSON_OWNERSHIP_RE.search(cleaned))
        has_team_only = bool(_TEAM_ONLY_RE.search(cleaned)) and not has_i_own
        has_metric = bool(_METRIC_OR_OUTCOME_RE.search(cleaned))
        named_real_artifact = any(
            item.lower() in low_answer
            for item in [
                *[p.title for p in profile_record.profile.projects if p.title],
                *[e.organization for e in profile_record.profile.work_experience if e.organization],
            ]
        )
        if has_i_own and (has_metric or named_real_artifact):
            ev_score = 5 if (has_metric and named_real_artifact) else 4
            ev_rat = "Demonstrates first-person individual ownership backed by concrete project/outcome evidence."
        elif has_i_own or named_real_artifact:
            ev_score = 3
            ev_rat = "Includes personal action or named context, but lacks quantified outcome or measurable impact."
        elif has_team_only:
            ev_score = 2
            ev_rat = "Uses team phrasing ('we/our team') without isolating what you personally built or decided."
        else:
            ev_score = 1
            ev_rat = "Abstract response lacking concrete examples, personal ownership, or verifiable results."

        # 5. Reasoning and depth
        reason_hits = sum(1 for m in _REASONING_MARKERS if m in low_answer)
        val_hits = sum(1 for m in _VALIDATION_MARKERS if m in low_answer)
        if reason_hits >= 2 and val_hits >= 1:
            deep_score = 5
            deep_rat = "Explains architectural reasoning, trade-offs, and verification criteria."
        elif reason_hits >= 1 or val_hits >= 1:
            deep_score = 4 if word_count >= 45 else 3
            deep_rat = "Touches on reasoning or testing; expand on alternatives considered and edge cases."
        else:
            deep_score = 2 if word_count >= 25 else 1
            deep_rat = "Describes what happened without explaining *why* that approach was chosen or how it was validated."

        # 6. Completeness
        comp_parts = [
            word_count >= 30,
            has_i_own or overlap_q >= 2,
            reason_hits >= 1 or val_hits >= 1,
            has_metric or named_real_artifact,
        ]
        comp_count = sum(1 for p in comp_parts if p)
        comp_score = max(1, min(5, comp_count + 1))
        comp_rat = f"Covered {comp_count}/4 expected response elements (context, personal action, reasoning/testing, concrete outcome)."

        strengths: list[str] = []
        improvements: list[str] = []
        weak_areas: list[str] = []

        if rel_score >= 4:
            strengths.append("Directly relevant to the question and target role.")
        else:
            improvements.append("Anchor the first sentence directly to the prompt's core requirement.")
            weak_areas.append("relevance")

        if ev_score >= 4:
            strengths.append("Clear individual ownership and concrete artifact/metric grounding.")
        elif has_team_only:
            improvements.append("Replace 'we' statements with what you personally built, decided, or owned.")
            weak_areas.append("individual_ownership")
        else:
            improvements.append("Cite a specific project from your profile and include a concrete result or validation metric.")
            weak_areas.append("evidence_and_examples")

        if deep_score >= 4:
            strengths.append("Strong technical reasoning and trade-off awareness.")
        else:
            improvements.append("Explain why you chose that solution over alternatives and how you tested/validated it.")
            weak_areas.append("reasoning_and_depth")

        if unverified_mentioned or unbacked_mentioned:
            flagged = ", ".join(unverified_mentioned + unbacked_mentioned)
            improvements.append(
                f"Substantiate hands-on experience with {flagged} cleanly — do not overclaim unverified skills."
            )
            weak_areas.append("unverified_skill_depth")

        # Determine adaptive follow-up question
        follow_up_q: str | None = None
        follow_up_reason: str | None = None
        if unverified_mentioned:
            follow_up_reason = "unverified_evidence_probe"
            follow_up_q = (
                f"You mentioned {unverified_mentioned[0]}, which isn't yet confirmed in your verified profile. "
                f"What exact part did you implement or configure yourself, and what limits did you hit?"
            )
        elif has_team_only or ev_score <= 2:
            follow_up_reason = "ownership_and_evidence_probe"
            anchor = (
                profile_record.profile.projects[0].title
                if profile_record.profile.projects
                else "that work"
            )
            follow_up_q = (
                f"Zooming in on your individual contribution in {anchor}: which exact module or decision "
                f"was solely yours, and how did you measure that it worked?"
            )
        elif deep_score <= 3:
            follow_up_reason = "tradeoff_and_validation_probe"
            follow_up_q = (
                "What alternative approach did you consider and reject, what trade-offs did your choice introduce, "
                "and how did you test or validate edge cases?"
            )
        elif comp_score <= 3 and question_category in ("technical", "scenario"):
            follow_up_reason = "completeness_failure_mode_probe"
            follow_up_q = (
                "If that component failed or experienced 10x traffic unexpectedly, how would you detect it and recover safely?"
            )

        evaluation = MockAnswerEvaluation(
            relevance=MockEvaluationDimension(score=rel_score, assessable=True, rationale=rel_rat),
            technical_correctness=tech_dim,
            clarity=MockEvaluationDimension(score=clar_score, assessable=True, rationale=clar_rat),
            evidence_and_examples=MockEvaluationDimension(score=ev_score, assessable=True, rationale=ev_rat),
            reasoning_and_depth=MockEvaluationDimension(score=deep_score, assessable=True, rationale=deep_rat),
            completeness=MockEvaluationDimension(score=comp_score, assessable=True, rationale=comp_rat),
            overall_guidance=(
                "Strong structured answer grounded in your documented evidence."
                if not weak_areas
                else f"Focus next revision on: {', '.join(weak_areas)}."
            ),
            strengths=strengths,
            suggested_improvements=improvements,
            weak_areas=weak_areas,
            follow_up_recommended=follow_up_q is not None,
            follow_up_reason=follow_up_reason,
        )
        return evaluation, follow_up_q
