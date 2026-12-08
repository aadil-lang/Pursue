"""Application Intelligence, Evidence-Grounded Tailoring, Validation & Document Export.

All candidate-specific tailoring operates locally by default without modifying the
original resume or verified profile facts. Optional Gemini usage strictly goes
through Task 6's preview + single-use consent-token architecture.
"""

from __future__ import annotations

import io
import re
import uuid
from dataclasses import dataclass
from typing import Any, Literal

import fitz
from docx import Document
from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.candidate import (
    CandidateProfileData,
    CandidateProfileRecord,
    EvidenceRecord,
)
from pursue_api.domain.decisions import StoredOpportunityDecisionRecord
from pursue_api.domain.discovery import DiscoveredJobRecord
from pursue_api.domain.employer_intelligence import (
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
)
from pursue_api.domain.relevance import (
    _CANONICAL_SKILL_ALIASES,
    _extract_canonical_skills,
    _tokenize_meaningful,
)

ApplicationPrepStatus = Literal[
    "draft",
    "preparing",
    "ready_for_review",
    "approved",
    "exported",
    "submitted_externally",
    "archived",
]
ReviewDecisionStatus = Literal["pending", "accepted", "rejected", "edited"]
ApplicationQuestionType = Literal[
    "professional_introduction",
    "relevant_experience",
    "project_description",
    "technical_skills",
    "problem_solving",
    "career_motivation",
    "role_specific",
    "compensation_and_availability",
]
ExportFormat = Literal["pdf", "docx", "markdown"]
GenerationMode = Literal["local_deterministic", "gemini_consented", "candidate_edited"]

_EXAGGERATION_MARKERS: tuple[str, ...] = (
    "world's best",
    "single-handedly",
    "unmatched",
    "10x",
    "revolutionary",
    "guaranteed",
)


class ClaimTraceRecord(BaseModel):
    """Provenance and integrity record for a single material application claim."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    claim_text: str = Field(min_length=1)
    source_attribute_path: str | None = None
    source_evidence_id: str | None = None
    evidence_verification_status: str = "missing"
    candidate_edited: bool = False
    review_decision: ReviewDecisionStatus = "pending"
    relevant_job_requirement: str | None = None
    partial_support: bool = False
    validation_flags: list[str] = Field(default_factory=list)


class ProposedResumeChange(BaseModel):
    """Granular tailored resume change comparing original vs proposed text."""

    model_config = ConfigDict(extra="forbid")

    change_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    section: str
    title: str
    original_excerpt: str | None = None
    proposed_excerpt: str
    rationale: str
    evidence_ids: list[str] = Field(default_factory=list)
    review_decision: ReviewDecisionStatus = "pending"
    warnings: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class ApplicationPrepWorkspaceRecord:
    """Root application preparation record tying profile, job, employer, and original resume."""

    prep_id: str
    owner_id: str
    profile_id: str
    job_id: str
    employer_id: str | None
    decision_id: str | None
    status: ApplicationPrepStatus
    original_resume_reference: str | None
    original_resume_text: str | None
    candidate_approved_at: str | None
    submitted_confirmed_at: str | None
    submission_note: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class TailoredResumeVersionRecord:
    """Versioned tailored resume draft preserving change diffs, claims, and warnings."""

    version_id: str
    prep_id: str
    owner_id: str
    version_number: int
    generation_mode: GenerationMode
    summary_text: str | None
    rendered_text: str
    proposed_changes: list[ProposedResumeChange]
    claims: list[ClaimTraceRecord]
    warnings: list[str]
    review_status: ReviewDecisionStatus
    created_at: str


@dataclass(frozen=True, slots=True)
class CoverLetterVersionRecord:
    """Versioned cover letter draft grounded in verified candidate and employer evidence."""

    version_id: str
    prep_id: str
    owner_id: str
    version_number: int
    generation_mode: GenerationMode
    letter_text: str
    claims: list[ClaimTraceRecord]
    warnings: list[str]
    candidate_edited: bool
    review_status: ReviewDecisionStatus
    created_at: str


@dataclass(frozen=True, slots=True)
class ApplicationQuestionResponseRecord:
    """Draft response for a specific application question with missing-info prompts."""

    question_id: str
    prep_id: str
    owner_id: str
    question_type: ApplicationQuestionType
    question_prompt: str
    answer_text: str
    concise_alternative: str | None
    claims: list[ClaimTraceRecord]
    missing_information: list[str]
    warnings: list[str]
    candidate_edited: bool
    review_status: ReviewDecisionStatus
    generation_mode: GenerationMode
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ApplicationExportRecord:
    """Audit record of a candidate-approved export (PDF, DOCX, or Markdown)."""

    export_id: str
    prep_id: str
    owner_id: str
    resume_version_id: str | None
    cover_letter_version_id: str | None
    export_format: ExportFormat
    filename: str
    content_sha256: str
    byte_size: int
    exported_at: str
    document_id: str | None = None


def _build_verified_corpus(
    profile: CandidateProfileData,
    evidence_records: list[EvidenceRecord],
    original_resume_text: str | None,
) -> tuple[str, set[str], set[str], list[EvidenceRecord], list[EvidenceRecord]]:
    """Collect confirmed/user-provided evidence separately from unverified/disputed claims."""
    usable: list[EvidenceRecord] = []
    unverified_ai: list[EvidenceRecord] = []
    disputed: list[EvidenceRecord] = []

    for ev in evidence_records:
        if ev.verification_status == "rejected":
            continue
        if ev.verification_status == "disputed":
            disputed.append(ev)
        elif ev.verification_status == "unverified" and ev.source_type == "ai_inferred":
            unverified_ai.append(ev)
        else:
            usable.append(ev)

    parts: list[str] = [
        profile.identity.headline or "",
        profile.identity.summary or "",
        profile.identity.current_title or "",
        profile.identity.seniority_level or "",
        str(profile.identity.years_of_experience) if profile.identity.years_of_experience is not None else "",
        original_resume_text or "",
    ]
    for w in profile.work_experience:
        parts.extend(
            [
                w.organization or "",
                w.title or "",
                w.start_date or "",
                w.end_date or "",
                w.summary or "",
                *w.achievements,
            ]
        )
    for p in profile.projects:
        parts.extend(
            [
                p.title,
                p.role or "",
                p.summary or "",
                *p.outcomes,
                *p.technologies,
                p.start_date or "",
                p.end_date or "",
            ]
        )
    for e in profile.education:
        parts.extend([e.institution or "", e.degree or "", e.field_of_study or "", e.start_date or "", e.end_date or ""])
    for c in profile.certifications:
        parts.extend([c.name, c.issuer or ""])
    for s in profile.skills:
        # Exclude skills that ONLY come from unverified AI evidence
        has_unverified_only = any(
            ev.source_type == "ai_inferred"
            and ev.verification_status == "unverified"
            and s.name.lower() in ev.claim.lower()
            for ev in unverified_ai
        ) and not any(
            s.name.lower() in ev.claim.lower() for ev in usable
        )
        if not has_unverified_only:
            parts.append(s.name)
            if s.years_used is not None:
                parts.append(str(s.years_used))
    for ev in usable:
        parts.extend([ev.claim, str(ev.value or "")])

    corpus = " ".join(p for p in parts if p)
    numbers = set(re.findall(r"\b\d+(?:\.\d+)?%?\b", corpus))
    skills = _extract_canonical_skills(corpus)
    return (corpus, numbers, skills, usable, unverified_ai + disputed)


def validate_material_claims(
    *,
    claims_to_check: list[ClaimTraceRecord],
    profile: CandidateProfileData,
    evidence_records: list[EvidenceRecord],
    original_resume_text: str | None = None,
) -> tuple[list[ClaimTraceRecord], list[str]]:
    """Validate material application claims against verified candidate evidence and facts."""
    corpus, allowed_numbers, allowed_skills, usable_ev, risk_ev = _build_verified_corpus(
        profile, evidence_records, original_resume_text
    )
    corpus_tokens = _tokenize_meaningful(corpus)
    ev_by_id = {e.evidence_id: e for e in evidence_records}

    validated: list[ClaimTraceRecord] = []
    summary_warnings: list[str] = []

    for item in claims_to_check:
        flags = list(item.validation_flags)
        partial_support = item.partial_support
        ev_status = item.evidence_verification_status

        linked = ev_by_id.get(item.source_evidence_id) if item.source_evidence_id else None
        if linked is not None:
            ev_status = linked.verification_status
            if linked.verification_status == "disputed":
                flags.append("conflicts_with_verified_evidence")
            elif linked.verification_status == "unverified" and linked.source_type == "ai_inferred":
                flags.append("unverified_ai_inferred")
            elif linked.verification_status == "rejected":
                flags.append("unsupported_claim")

        claim_lower = item.claim_text.lower()
        claim_numbers = set(re.findall(r"\b\d+(?:\.\d+)?%?\b", item.claim_text))
        novel_numbers = claim_numbers - allowed_numbers
        if novel_numbers:
            flags.append("modified_date_title_or_metric")
            summary_warnings.append(
                f"Unverified date or numeric metric(s) {sorted(novel_numbers)} in claim: '{item.claim_text[:80]}'"
            )

        claim_skills = _extract_canonical_skills(item.claim_text)
        novel_skills = claim_skills - allowed_skills
        if novel_skills:
            # Check whether any alias of the novel skill appears in unverified AI evidence
            if any(
                alias.strip() in ev.claim.lower()
                for ns in novel_skills
                for alias in _CANONICAL_SKILL_ALIASES.get(ns, (ns.replace("_", " "),))
                for ev in risk_ev
            ):
                if "unverified_ai_inferred" not in flags:
                    flags.append("unverified_ai_inferred")
            else:
                if "unsupported_claim" not in flags:
                    flags.append("unsupported_claim")
            summary_warnings.append(
                f"Skill(s) {', '.join(sorted(novel_skills))} lack confirmed profile evidence."
            )

        if any(marker in claim_lower for marker in _EXAGGERATION_MARKERS):
            flags.append("materially_exceeds_source")
            summary_warnings.append(
                f"Potentially exaggerated wording detected in claim: '{item.claim_text[:80]}'"
            )

        claim_tokens = _tokenize_meaningful(item.claim_text)
        if linked is None and not item.source_attribute_path:
            overlap = claim_tokens & corpus_tokens
            if len(overlap) < 2 and not claim_skills & allowed_skills:
                if "unsupported_claim" not in flags:
                    flags.append("unsupported_claim")
                ev_status = "missing"
            elif len(overlap) < len(claim_tokens) * 0.5:
                partial_support = True
                if "partial_support_only" not in flags:
                    flags.append("partial_support_only")
                ev_status = "user_provided"
            else:
                ev_status = "user_provided"
        elif linked is not None and len(claim_tokens) > 4:
            linked_tokens = _tokenize_meaningful(f"{linked.claim} {linked.supporting_excerpt or ''}")
            if len(claim_tokens - linked_tokens) > max(4, int(len(claim_tokens) * 0.6)):
                partial_support = True

        dedup_flags = sorted(set(flags))
        if dedup_flags:
            summary_warnings.append(
                f"Claim flagged ({', '.join(dedup_flags)}): '{item.claim_text[:70]}'"
            )

        validated.append(
            item.model_copy(
                update={
                    "evidence_verification_status": ev_status,
                    "partial_support": partial_support,
                    "validation_flags": dedup_flags,
                }
            )
        )

    return (validated, list(dict.fromkeys(summary_warnings)))


class LocalApplicationPrepEngine:
    """Generates deterministic, strictly evidence-grounded application drafts locally."""

    @staticmethod
    def _relevant_score(text: str, job_tokens: set[str], job_skills: set[str]) -> int:
        tokens = _tokenize_meaningful(text)
        skills = _extract_canonical_skills(text)
        return len(tokens & job_tokens) + 3 * len(skills & job_skills)

    def build_tailored_resume(
        self,
        *,
        profile_record: CandidateProfileRecord,
        evidence_records: list[EvidenceRecord],
        job: DiscoveredJobRecord,
        original_resume_text: str | None,
    ) -> tuple[str | None, str, list[ProposedResumeChange], list[ClaimTraceRecord], list[str]]:
        profile = profile_record.profile
        job_text = f"{job.title} {job.description or ''} {' '.join(job.responsibilities)} {' '.join(job.qualifications)}"
        job_tokens = _tokenize_meaningful(job_text)
        job_skills = _extract_canonical_skills(job_text)

        _, _, _, usable_ev, risk_ev = _build_verified_corpus(
            profile, evidence_records, original_resume_text
        )
        ev_by_path: dict[str, list[EvidenceRecord]] = {}
        for ev in usable_ev:
            ev_by_path.setdefault(ev.attribute_path, []).append(ev)

        proposed_changes: list[ProposedResumeChange] = []
        raw_claims: list[ClaimTraceRecord] = []
        warnings: list[str] = []

        if any(e.verification_status == "unverified" and e.source_type == "ai_inferred" for e in risk_ev):
            warnings.append(
                "Excluded unverified AI-inferred profile skills from confirmed resume sections; confirm them in Candidate Profile before including."
            )

        # 1. Summary tailored around verified focus areas matching job
        verified_skill_names = []
        for idx, s in enumerate(profile.skills):
            matched_risk = any(
                e.verification_status == "unverified"
                and e.source_type == "ai_inferred"
                and s.name.lower() in e.claim.lower()
                for e in risk_ev
            )
            matched_ok = any(s.name.lower() in e.claim.lower() for e in usable_ev)
            if matched_risk and not matched_ok:
                continue
            verified_skill_names.append((idx, s))

        verified_skill_names.sort(
            key=lambda pair: -self._relevant_score(pair[1].name, job_tokens, job_skills)
        )
        top_skills = [s.name for _, s in verified_skill_names[:8]]

        summary_parts: list[str] = []
        if profile.identity.headline:
            summary_parts.append(profile.identity.headline)
        if profile.identity.summary:
            summary_parts.append(profile.identity.summary)
        if top_skills:
            summary_parts.append(f"Verified core focus for {job.title}: {', '.join(top_skills[:5])}.")
        summary_text = " ".join(summary_parts).strip() or None

        if summary_text:
            proposed_changes.append(
                ProposedResumeChange(
                    section="identity",
                    title="Job-Relevant Professional Positioning",
                    original_excerpt=profile.identity.summary or profile.identity.headline,
                    proposed_excerpt=summary_text,
                    rationale=f"Emphasizes verified capabilities relevant to {job.title} at {job.employer_name}.",
                    evidence_ids=[e.evidence_id for e in usable_ev[:2]],
                    review_decision="pending",
                )
            )

        # 2. Prioritized Work Experience (preserving exact titles, companies, dates!)
        ranked_work = sorted(
            enumerate(profile.work_experience),
            key=lambda pair: -self._relevant_score(
                f"{pair[1].title or ''} {pair[1].summary or ''} {' '.join(pair[1].achievements)}",
                job_tokens,
                job_skills,
            ),
        )
        rendered_lines: list[str] = [f"# Tailored Resume Draft — {job.title} ({job.employer_name})"]
        if summary_text:
            rendered_lines.extend(["", "## Summary", summary_text])

        if top_skills:
            rendered_lines.extend(["", "## Verified Skills", ", ".join(top_skills)])

        if ranked_work:
            rendered_lines.extend(["", "## Work Experience"])
            for idx, work in ranked_work:
                date_span = f"{work.start_date or '?'} - {'Present' if work.is_current else (work.end_date or '?')}"
                header = f"- {work.title or 'Role'} | {work.organization or 'Organization'} ({date_span})"
                rendered_lines.append(header)
                ranked_ach = sorted(
                    work.achievements,
                    key=lambda a: -self._relevant_score(a, job_tokens, job_skills),
                )
                matching_ev = ev_by_path.get(f"work_experience[{idx}]", [])
                ev_id = matching_ev[0].evidence_id if matching_ev else None
                for ach in ranked_ach[:4]:
                    rendered_lines.append(f"  * {ach}")
                    raw_claims.append(
                        ClaimTraceRecord(
                            claim_text=f"{work.title or ''} ({date_span}): {ach}",
                            source_attribute_path=f"work_experience[{idx}]",
                            source_evidence_id=ev_id,
                            evidence_verification_status=(
                                matching_ev[0].verification_status if matching_ev else "user_provided"
                            ),
                            relevant_job_requirement=job.title,
                        )
                    )
                if ranked_ach:
                    proposed_changes.append(
                        ProposedResumeChange(
                            section="work_experience",
                            title=f"Prioritized achievements for {work.title or work.organization or 'Experience'}",
                            original_excerpt=" | ".join(work.achievements[:3]),
                            proposed_excerpt=" | ".join(ranked_ach[:3]),
                            rationale="Reordered verified achievements so job-relevant contributions appear first without altering dates or facts.",
                            evidence_ids=[ev_id] if ev_id else [],
                            review_decision="pending",
                        )
                    )

        # 3. Prioritized Projects
        ranked_proj = sorted(
            enumerate(profile.projects),
            key=lambda pair: -self._relevant_score(
                f"{pair[1].title} {pair[1].summary or ''} {' '.join(pair[1].technologies)} {' '.join(pair[1].outcomes)}",
                job_tokens,
                job_skills,
            ),
        )
        if ranked_proj:
            rendered_lines.extend(["", "## Relevant Projects"])
            for idx, proj in ranked_proj[:4]:
                techs = f" [{', '.join(proj.technologies)}]" if proj.technologies else ""
                rendered_lines.append(f"- {proj.title}{techs}")
                if proj.summary:
                    rendered_lines.append(f"  * {proj.summary}")
                matching_ev = ev_by_path.get(f"projects[{idx}]", [])
                ev_id = matching_ev[0].evidence_id if matching_ev else None
                claim_str = f"Project {proj.title}: {proj.summary or ', '.join(proj.outcomes[:2]) or 'completed project'}"
                raw_claims.append(
                    ClaimTraceRecord(
                        claim_text=claim_str,
                        source_attribute_path=f"projects[{idx}]",
                        source_evidence_id=ev_id,
                        evidence_verification_status=(
                            matching_ev[0].verification_status if matching_ev else "user_provided"
                        ),
                        relevant_job_requirement=", ".join(job.qualifications[:2]) or job.title,
                    )
                )

        if profile.education:
            rendered_lines.extend(["", "## Education"])
            for edu in profile.education:
                rendered_lines.append(
                    f"- {edu.degree or 'Study'} {edu.field_of_study or ''} — {edu.institution or 'Institution'}"
                )

        validated_claims, val_warnings = validate_material_claims(
            claims_to_check=raw_claims,
            profile=profile,
            evidence_records=evidence_records,
            original_resume_text=original_resume_text,
        )
        all_warnings = list(dict.fromkeys(warnings + val_warnings))
        return (summary_text, "\n".join(rendered_lines), proposed_changes, validated_claims, all_warnings)

    def build_cover_letter(
        self,
        *,
        profile_record: CandidateProfileRecord,
        evidence_records: list[EvidenceRecord],
        job: DiscoveredJobRecord,
        employer: EmployerRecord | None,
        employer_evidence: list[EmployerEvidenceRecord],
        employer_snapshot: EmployerIntelligenceSnapshot | None,
    ) -> tuple[str, list[ClaimTraceRecord], list[str]]:
        profile = profile_record.profile
        _, _, _, usable_ev, _ = _build_verified_corpus(profile, evidence_records, None)

        raw_claims: list[ClaimTraceRecord] = []
        warnings: list[str] = []
        paragraphs: list[str] = [f"Dear {job.employer_name} Hiring Team,"]

        role_intro = f"I am writing to apply for the {job.title} position at {job.employer_name}."
        if profile.identity.headline:
            role_intro += f" My background centers on {profile.identity.headline}."
        paragraphs.append(role_intro)

        # Evidence-grounded body paragraph from top work experience / project
        if profile.work_experience:
            work = profile.work_experience[0]
            ach_line = work.achievements[0] if work.achievements else (work.summary or "contributing to production engineering systems")
            text = f"In my work as {work.title or 'an engineer'} at {work.organization or 'my prior organization'}, I {ach_line.rstrip('.')}."
            paragraphs.append(text)
            ev_match = next(
                (e for e in usable_ev if e.attribute_path.startswith("work_experience")), None
            )
            raw_claims.append(
                ClaimTraceRecord(
                    claim_text=text,
                    source_attribute_path="work_experience[0]",
                    source_evidence_id=ev_match.evidence_id if ev_match else None,
                    evidence_verification_status=(
                        ev_match.verification_status if ev_match else "user_provided"
                    ),
                    relevant_job_requirement=job.responsibilities[0] if job.responsibilities else job.title,
                )
            )
        elif profile.projects:
            proj = profile.projects[0]
            text = f"In my project '{proj.title}', I worked on {proj.summary or ', '.join(proj.technologies) or 'practical software implementation'}."
            paragraphs.append(text)
            ev_match = next((e for e in usable_ev if e.attribute_path.startswith("projects")), None)
            raw_claims.append(
                ClaimTraceRecord(
                    claim_text=text,
                    source_attribute_path="projects[0]",
                    source_evidence_id=ev_match.evidence_id if ev_match else None,
                    evidence_verification_status=(
                        ev_match.verification_status if ev_match else "user_provided"
                    ),
                    relevant_job_requirement=job.title,
                )
            )
        else:
            warnings.append(
                "Limited work or project records in profile; add concrete experience examples before finalizing cover letter."
            )

        # Employer paragraph ONLY from verified/documented Task 8 evidence (never fabricated praise!)
        official_ev = [e for e in employer_evidence if e.verification_status == "verified_official"]
        if employer_snapshot and employer_snapshot.overview and official_ev:
            paragraphs.append(
                f"From your documented public overview ({employer_snapshot.overview.rstrip('.')}), this role aligns with my documented interest in {profile.career_goals[0].description if profile.career_goals else job.title}."
            )
        else:
            warnings.append(
                "Public employer intelligence snapshot is sparse or unverified; avoided generic employer motivation statements."
            )

        paragraphs.append("Thank you for your consideration.\n\nSincerely,\n[Candidate Name]")
        validated_claims, val_warnings = validate_material_claims(
            claims_to_check=raw_claims,
            profile=profile,
            evidence_records=evidence_records,
        )
        return ("\n\n".join(paragraphs), validated_claims, list(dict.fromkeys(warnings + val_warnings)))

    def build_question_answer(
        self,
        *,
        question_type: ApplicationQuestionType,
        question_prompt: str,
        profile_record: CandidateProfileRecord,
        evidence_records: list[EvidenceRecord],
        job: DiscoveredJobRecord,
        employer: EmployerRecord | None,
    ) -> tuple[str, str | None, list[ClaimTraceRecord], list[str], list[str]]:
        profile = profile_record.profile
        _, _, _, usable_ev, _ = _build_verified_corpus(profile, evidence_records, None)
        raw_claims: list[ClaimTraceRecord] = []
        missing_info: list[str] = []
        warnings: list[str] = []
        concise: str | None = None

        if question_type == "compensation_and_availability":
            parts: list[str] = []
            if profile.compensation.min_amount is not None or profile.compensation.max_amount is not None:
                curr = profile.compensation.currency or "USD"
                low = profile.compensation.min_amount
                high = profile.compensation.max_amount
                comp_str = (
                    f"{curr} {low:g}-{high:g}"
                    if (low is not None and high is not None)
                    else f"{curr} {(low if low is not None else high):g}"
                )
                parts.append(f"Recorded compensation expectation ({profile.compensation.period}): {comp_str}.")
            else:
                missing_info.append(
                    "Compensation expectations are not set in your profile. Please confirm your target salary range."
                )

            if profile.availability.availability_status != "unknown":
                avail = f"Availability status: {profile.availability.availability_status.replace('_', ' ')}."
                if profile.availability.earliest_start_date:
                    avail += f" Earliest start date: {profile.availability.earliest_start_date}."
                if profile.availability.notice_period_days is not None:
                    avail += f" Notice period: {profile.availability.notice_period_days} days."
                parts.append(avail)
            else:
                missing_info.append(
                    "Availability / earliest start date or notice period is unknown. Please provide or confirm before submitting."
                )

            if not parts:
                answer = (
                    "[MISSING PROFILE DETAILS] Candidate compensation and availability are not recorded in PURSUE. "
                    "Do not guess values—confirm them explicitly above before sending."
                )
            else:
                answer = " ".join(parts)
            concise = answer

        elif question_type == "professional_introduction":
            if profile.identity.headline or profile.identity.summary:
                answer = f"{profile.identity.headline or ''} {profile.identity.summary or ''}".strip()
                concise = profile.identity.headline or answer[:160]
            else:
                missing_info.append("Professional headline/summary missing from Candidate Profile.")
                answer = f"Interested in {job.title} at {job.employer_name}; please add a brief verified bio in Candidate Profile."

        elif question_type == "relevant_experience" or question_type == "problem_solving":
            if profile.work_experience:
                w = profile.work_experience[0]
                ach = "; ".join(w.achievements[:2]) if w.achievements else (w.summary or "delivered engineering milestones")
                answer = f"At {w.organization or 'prior role'} as {w.title or 'team member'}, {ach}."
                ev_m = next((e for e in usable_ev if e.attribute_path.startswith("work_experience")), None)
                raw_claims.append(
                    ClaimTraceRecord(
                        claim_text=answer,
                        source_attribute_path="work_experience[0]",
                        source_evidence_id=ev_m.evidence_id if ev_m else None,
                        evidence_verification_status=ev_m.verification_status if ev_m else "user_provided",
                        relevant_job_requirement=job.title,
                    )
                )
                concise = answer
            else:
                missing_info.append("No formal work experience recorded; add relevant project or volunteer examples.")
                answer = "[NEEDS CANDIDATE INPUT] No formal work experience found in profile to cite for this question."

        elif question_type == "project_description":
            if profile.projects:
                p = profile.projects[0]
                answer = f"Project '{p.title}': {p.summary or ''} Technologies: {', '.join(p.technologies) or 'unspecified'}."
                ev_m = next((e for e in usable_ev if e.attribute_path.startswith("projects")), None)
                raw_claims.append(
                    ClaimTraceRecord(
                        claim_text=answer,
                        source_attribute_path="projects[0]",
                        source_evidence_id=ev_m.evidence_id if ev_m else None,
                        evidence_verification_status=ev_m.verification_status if ev_m else "user_provided",
                        relevant_job_requirement=job.title,
                    )
                )
                concise = f"{p.title}: {p.summary or ', '.join(p.technologies)}"
            else:
                missing_info.append("No projects recorded in Candidate Profile.")
                answer = "[NEEDS CANDIDATE INPUT] Add a project record to ground this answer in verified evidence."

        elif question_type == "technical_skills":
            skills_list = [s.name for s in profile.skills]
            if skills_list:
                answer = f"Verified and user-provided skills: {', '.join(skills_list)}."
                concise = ", ".join(skills_list[:6])
            else:
                missing_info.append("No verified technical skills listed in profile.")
                answer = "[NEEDS CANDIDATE INPUT] Please confirm technical skills in Candidate Profile."

        elif question_type == "career_motivation":
            if profile.career_goals:
                answer = f"Career goal alignment: {profile.career_goals[0].description}"
                if employer and employer.summary:
                    answer += f" Documented employer focus: {employer.summary}"
                concise = profile.career_goals[0].description
            else:
                missing_info.append("No career goals recorded in Candidate Profile; avoid generic company flattery.")
                answer = "[NEEDS CANDIDATE INPUT] Specify your genuine career motivation rather than fabricating company enthusiasm."

        else:  # role_specific
            overlap_notes = [s.name for s in profile.skills if s.name.lower() in (job.description or "").lower()]
            if overlap_notes:
                answer = f"Relevant verified capabilities for {job.title}: {', '.join(overlap_notes)}."
                concise = answer
            else:
                missing_info.append("Provide role-specific examples matching the job's specialized question.")
                answer = f"[NEEDS CANDIDATE INPUT] Question '{question_prompt[:80]}' requires specific context not currently documented."

        validated_claims, val_warnings = validate_material_claims(
            claims_to_check=raw_claims, profile=profile, evidence_records=evidence_records
        )
        return (answer, concise, validated_claims, missing_info, list(dict.fromkeys(warnings + val_warnings)))


def render_approved_export_bytes(
    *,
    export_format: ExportFormat,
    job_title: str,
    employer_name: str,
    resume_text: str | None,
    cover_letter_text: str | None,
    question_answers: list[tuple[str, str]],
) -> bytes:
    """Render and validate PDF, DOCX, or Markdown bytes for candidate-approved materials."""
    sections: list[str] = [f"PURSUE Application Package: {job_title} — {employer_name}"]
    if resume_text:
        sections.extend(["", "=== TAILORED RESUME ===", resume_text.strip()])
    if cover_letter_text:
        sections.extend(["", "=== COVER LETTER ===", cover_letter_text.strip()])
    if question_answers:
        sections.extend(["", "=== APPLICATION QUESTION RESPONSES ==="])
        for prompt, ans in question_answers:
            sections.extend([f"Q: {prompt}", f"A: {ans}", ""])

    full_text = "\n".join(sections).strip()

    if export_format == "markdown":
        return full_text.encode("utf-8")

    if export_format == "docx":
        doc = Document()
        doc.add_heading(f"{job_title} — {employer_name}", level=1)
        if resume_text:
            doc.add_heading("Tailored Resume", level=2)
            for line in resume_text.splitlines():
                if line.strip():
                    doc.add_paragraph(line.strip())
        if cover_letter_text:
            doc.add_heading("Cover Letter", level=2)
            for para in cover_letter_text.split("\n\n"):
                if para.strip():
                    doc.add_paragraph(para.strip())
        if question_answers:
            doc.add_heading("Application Question Responses", level=2)
            for prompt, ans in question_answers:
                p_q = doc.add_paragraph()
                p_q.add_run(f"Q: {prompt}").bold = True
                doc.add_paragraph(ans)
        buf = io.BytesIO()
        doc.save(buf)
        data = buf.getvalue()
        # Integrity validation: reopen generated DOCX to verify structure
        check_doc = Document(io.BytesIO(data))
        assert len(check_doc.paragraphs) > 0
        return data

    # PDF via PyMuPDF (fitz) with width-aware wrapping, long-token splitting, and pagination
    max_width = 495.0
    font_name = "helv"
    font_size = 10.0

    def _split_long_token(token: str) -> list[str]:
        parts: list[str] = []
        buf = ""
        for ch in token:
            candidate = buf + ch
            if buf and fitz.get_text_length(candidate, fontname=font_name, fontsize=font_size) > max_width:
                parts.append(buf)
                buf = ch
            else:
                buf = candidate
        if buf:
            parts.append(buf)
        return parts or [""]

    def _wrap_line(raw: str) -> list[str]:
        stripped = raw.rstrip()
        if not stripped.strip():
            return [""]
        leading = len(stripped) - len(stripped.lstrip(" "))
        indent = " " * min(leading, 8)
        words = stripped.strip().split()
        wrapped: list[str] = []
        current = indent
        for word in words:
            prefix = "" if current == indent else " "
            candidate = f"{current}{prefix}{word}"
            if fitz.get_text_length(candidate, fontname=font_name, fontsize=font_size) <= max_width:
                current = candidate
                continue
            if current.strip():
                wrapped.append(current)
                current = indent
            if fitz.get_text_length(f"{indent}{word}", fontname=font_name, fontsize=font_size) <= max_width:
                current = f"{indent}{word}"
            else:
                token_chunks = _split_long_token(word)
                for chunk in token_chunks[:-1]:
                    wrapped.append(f"{indent}{chunk}")
                current = f"{indent}{token_chunks[-1]}"
        if current.strip():
            wrapped.append(current)
        return wrapped or [""]

    pdf = fitz.open()
    page = pdf.new_page()
    y = 54
    for raw_line in full_text.splitlines():
        for line in _wrap_line(raw_line):
            if y > 780:
                page = pdf.new_page()
                y = 54
            if line.strip():
                page.insert_text((50, y), line, fontname=font_name, fontsize=font_size)
                y += 14
            else:
                y += 10
    pdf_bytes = pdf.tobytes()
    pdf.close()
    # Integrity validation: reopen generated PDF to confirm valid pages & extracted text
    check_pdf = fitz.open(stream=pdf_bytes, filetype="pdf")
    assert check_pdf.page_count >= 1
    assert check_pdf[0].get_text().strip()
    check_pdf.close()
    return pdf_bytes
