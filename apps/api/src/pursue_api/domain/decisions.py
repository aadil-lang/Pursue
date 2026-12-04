"""Deterministic local-first Opportunity Decision & Pursuit Prioritization Engine.

Combines candidate relevance (Task 7B), employer intelligence & vacancy
credibility (Task 8), and candidate Opportunity Strategy to recommend clear,
evidence-backed next actions. Strictly local: zero external calls or Gemini usage.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.employer_intelligence import (
    DuplicateRepostRelationRecord,
    EmployerEvidenceRecord,
    EmployerIntelligenceSnapshot,
    EmployerRecord,
    VacancyVerificationRecord,
)
from pursue_api.domain.relevance import (
    OpportunityFeedbackRecord,
    OpportunityStrategyRecord,
    StoredJobEvaluationRecord,
)
from pursue_api.domain.discovery import DiscoveredJobRecord

PursuitClassification = Literal[
    "high_priority",
    "worth_exploring",
    "strategic_opportunity",
    "low_priority",
    "do_not_pursue",
    "insufficient_information",
]

RecommendedAction = Literal[
    "investigate_employer",
    "verify_vacancy",
    "prepare_application",
    "apply",
    "save_for_later",
    "monitor",
    "skip",
]

DecisionDimensionName = Literal[
    "candidate_alignment",
    "opportunity_quality",
    "candidate_strategy",
    "career_value",
]

DecisionDimensionStatus = Literal["strong", "acceptable", "caution", "blocker", "unknown"]

DecisionFeedbackType = Literal[
    "useful_recommendation",
    "incorrect_prioritization",
    "interested",
    "not_interested",
    "career_alignment_off",
    "acceptable_tradeoff",
    "unacceptable_tradeoff",
    "wrong_next_action",
    "accept_recommendation",
    "dismiss_recommendation",
    "save_for_later",
    "already_applied",
]


class DecisionDimensionAssessment(BaseModel):
    """Explainable assessment along one of the 4 pursuit decision dimensions."""

    model_config = ConfigDict(extra="forbid")

    dimension: DecisionDimensionName
    status: DecisionDimensionStatus
    score: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=1.0)
    rationale: str
    evidence_notes: list[str] = Field(default_factory=list)


class PriorityScoreBreakdown(BaseModel):
    """Transparent multi-component sorting score with explicit non-probability disclaimer."""

    model_config = ConfigDict(extra="forbid")

    candidate_alignment_score: float = Field(ge=0.0, le=100.0)
    opportunity_quality_score: float = Field(ge=0.0, le=100.0)
    candidate_strategy_score: float = Field(ge=0.0, le=100.0)
    career_value_score: float = Field(ge=0.0, le=100.0)
    uncertainty_penalty: float = Field(ge=0.0)
    feedback_adjustment: float
    weighted_priority_score: float = Field(ge=0.0, le=100.0)
    weights: dict[str, float]
    disclaimer: str = (
        "Deterministic local sorting indicator combining alignment, quality, strategy, and career value. "
        "It does NOT represent a probability of receiving an interview or job offer."
    )


class DecisionEvidenceRef(BaseModel):
    """Provenance link back to candidate, vacancy verification, or employer evidence."""

    model_config = ConfigDict(extra="forbid")

    source_layer: Literal["candidate", "vacancy_verification", "employer"]
    record_id: str
    summary: str
    verification_status: str


class OpportunityDecisionResult(BaseModel):
    """Complete structured pursuit recommendation with transparent explanations."""

    model_config = ConfigDict(extra="forbid")

    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_breakdown: PriorityScoreBreakdown
    dimensions: list[DecisionDimensionAssessment]
    why_it_matters: list[str]
    supporting_reasons: list[str]
    satisfied_requirements: list[str]
    risks_and_uncertainties: list[str]
    trade_offs: list[str]
    skill_gaps: list[str]
    missing_information: list[str]
    career_value_notes: list[str]
    evidence_references: list[DecisionEvidenceRef]
    feedback_influence_notes: list[str]
    decision_input_fingerprint: str


@dataclass(frozen=True, slots=True)
class DecisionFeedbackRecord:
    """Reversible candidate feedback targeting prioritization, trade-offs, or next action."""

    feedback_id: str
    owner_id: str
    profile_id: str
    job_id: str
    decision_id: str | None
    feedback_type: DecisionFeedbackType
    corrected_classification: PursuitClassification | None
    corrected_action: RecommendedAction | None
    note: str | None
    is_active: bool
    reversed_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class StoredOpportunityDecisionRecord:
    """Persisted opportunity pursuit decision with 6-part freshness version stamps."""

    decision_id: str
    owner_id: str
    profile_id: str
    job_id: str
    employer_id: str | None
    profile_version: int
    strategy_version: int
    job_content_fingerprint: str
    relevance_evaluation_id: str
    relevance_updated_at: str
    vacancy_verification_id: str
    employer_snapshot_id: str | None
    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_score: float
    result: OpportunityDecisionResult
    evaluated_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class OpportunityDecisionHistoryRecord:
    """Immutable historical snapshot preserving why a decision changed over time."""

    history_id: str
    decision_id: str
    owner_id: str
    profile_id: str
    job_id: str
    pursuit_classification: PursuitClassification
    recommended_action: RecommendedAction
    priority_score: float
    change_reason: str
    input_versions: dict[str, Any]
    result: OpportunityDecisionResult
    created_at: str


def compute_decision_input_fingerprint(
    *,
    profile_version: int,
    strategy_version: int,
    job_content_fingerprint: str,
    relevance_evaluation_id: str,
    relevance_updated_at: str,
    vacancy_verification_id: str,
    employer_snapshot_id: str | None,
    active_decision_feedback_ids: list[str],
    active_relevance_feedback_ids: list[str],
) -> str:
    payload = {
        "profile_version": profile_version,
        "strategy_version": strategy_version,
        "job_content_fingerprint": job_content_fingerprint,
        "relevance_evaluation_id": relevance_evaluation_id,
        "relevance_updated_at": relevance_updated_at,
        "vacancy_verification_id": vacancy_verification_id,
        "employer_snapshot_id": employer_snapshot_id,
        "decision_feedback": sorted(active_decision_feedback_ids),
        "relevance_feedback": sorted(active_relevance_feedback_ids),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()


def compute_decision_feedback_effects(
    *,
    decision_feedback: list[DecisionFeedbackRecord],
    relevance_feedback: list[OpportunityFeedbackRecord],
    current_job_id: str,
) -> tuple[
    float,
    list[str],
    PursuitClassification | None,
    RecommendedAction | None,
]:
    """Compute bounded, inspectable feedback adjustments without changing hard constraints."""
    adjustment = 0.0
    notes: list[str] = []
    requested_classification: PursuitClassification | None = None
    requested_action: RecommendedAction | None = None

    active_dec = [f for f in decision_feedback if f.is_active]
    active_rel = [f for f in relevance_feedback if f.is_active]

    negative_career_or_priority = 0
    for fb in active_dec:
        if fb.job_id == current_job_id:
            if fb.feedback_type in {"useful_recommendation", "interested", "accept_recommendation"}:
                adjustment += 7.0
                notes.append(f"Positive decision feedback ('{fb.feedback_type}') boosted priority (+7).")
            elif fb.feedback_type == "save_for_later":
                adjustment += 3.0
                requested_action = requested_action or "save_for_later"
                notes.append("Candidate saved opportunity for later (+3).")
            elif fb.feedback_type == "acceptable_tradeoff":
                adjustment += 5.0
                notes.append("Candidate confirmed trade-offs are acceptable (+5).")
            elif fb.feedback_type in {
                "unacceptable_tradeoff",
                "dismiss_recommendation",
                "not_interested",
            }:
                adjustment -= 14.0
                requested_action = requested_action or "skip"
                notes.append(f"Candidate dismissed/flagged unacceptable trade-off ('{fb.feedback_type}', -14).")
            elif fb.feedback_type in {"incorrect_prioritization", "career_alignment_off"}:
                adjustment -= 8.0
                if fb.corrected_classification:
                    requested_classification = fb.corrected_classification
                notes.append(f"Candidate corrected priority/career alignment ('{fb.feedback_type}', -8).")
            elif fb.feedback_type == "wrong_next_action":
                if fb.corrected_action:
                    requested_action = fb.corrected_action
                notes.append("Candidate adjusted recommended next action.")
            elif fb.feedback_type == "already_applied":
                adjustment -= 10.0
                requested_action = requested_action or "monitor"
                notes.append("Marked already applied; shifted immediate priority down (-10) to avoid duplicate effort.")
        else:
            if fb.feedback_type in {"career_alignment_off", "incorrect_prioritization", "not_interested"}:
                negative_career_or_priority += 1

    # Soft repeated signal only (>= 2 other jobs); one rejection never blacklists categories.
    if negative_career_or_priority >= 2:
        penalty = min(6.0, float(negative_career_or_priority) * 2.0)
        adjustment -= penalty
        notes.append(
            f"Repeated negative prioritization signals across {negative_career_or_priority} other listings applied a soft adjustment (-{penalty:g})."
        )

    for rfb in active_rel:
        if rfb.job_id == current_job_id:
            if rfb.feedback_type == "already_applied":
                adjustment -= 8.0
                requested_action = requested_action or "monitor"
                notes.append("Candidate previously marked listing as already applied.")
            elif rfb.feedback_type == "save_for_later":
                adjustment += 4.0
                notes.append("Carried forward candidate's 'save for later' signal (+4).")
            elif rfb.feedback_type in {"not_relevant", "not_interested", "incorrectly_matched"}:
                adjustment -= 10.0
                notes.append(f"Relevance feedback '{rfb.feedback_type}' softly lowered ranking (-10).")

    bounded = max(-18.0, min(15.0, adjustment))
    return (bounded, notes, requested_classification, requested_action)


class DecisionEngine:
    """Deterministic multi-dimensional opportunity decision and prioritization engine."""

    _WEIGHTS: dict[str, float] = {
        "candidate_alignment": 0.35,
        "opportunity_quality": 0.25,
        "candidate_strategy": 0.20,
        "career_value": 0.20,
    }

    def evaluate_decision(
        self,
        *,
        job: DiscoveredJobRecord,
        strategy: OpportunityStrategyRecord,
        relevance: StoredJobEvaluationRecord,
        verification: VacancyVerificationRecord,
        employer: EmployerRecord | None,
        employer_evidence: list[EmployerEvidenceRecord],
        employer_snapshot: EmployerIntelligenceSnapshot | None,
        duplicate_relations: list[DuplicateRepostRelationRecord],
        decision_feedback: list[DecisionFeedbackRecord],
        relevance_feedback: list[OpportunityFeedbackRecord],
    ) -> OpportunityDecisionResult:
        rel_res = relevance.result
        hard_failed = bool(rel_res.hard_constraint_failures)
        is_expired = job.status == "expired" or verification.status == "expired"

        why_matters: list[str] = []
        supporting_reasons: list[str] = []
        satisfied_reqs: list[str] = []
        risks: list[str] = []
        trade_offs: list[str] = list(rel_res.trade_offs)
        skill_gaps: list[str] = list(rel_res.missing_required_qualifications)
        missing_info: list[str] = list(rel_res.unverified_or_uncertain_requirements)
        career_notes: list[str] = []
        evidence_refs: list[DecisionEvidenceRef] = []

        # Link supporting candidate evidence
        for cev in rel_res.supporting_evidence[:5]:
            evidence_refs.append(
                DecisionEvidenceRef(
                    source_layer="candidate",
                    record_id=cev.evidence_id,
                    summary=f"{cev.claim} ({cev.relevance_note})",
                    verification_status=cev.verification_status,
                )
            )
            satisfied_reqs.append(f"{cev.claim} [{cev.verification_status}]")

        for proj_line in rel_res.matching_responsibilities_and_projects[:4]:
            if proj_line not in satisfied_reqs:
                satisfied_reqs.append(proj_line)

        # Link vacancy verification evidence
        evidence_refs.append(
            DecisionEvidenceRef(
                source_layer="vacancy_verification",
                record_id=verification.verification_id,
                summary=f"Vacancy {verification.status}: {verification.rationale}",
                verification_status=verification.status,
            )
        )

        # Link employer evidence (official vs third-party vs conflicting)
        official_emp_ev = [
            e for e in employer_evidence if e.verification_status == "verified_official"
        ]
        conflicting_emp_ev = [
            e for e in employer_evidence if e.verification_status == "conflicting"
        ]
        for eev in employer_evidence[:4]:
            evidence_refs.append(
                DecisionEvidenceRef(
                    source_layer="employer",
                    record_id=eev.evidence_id,
                    summary=f"{eev.claim} ({eev.source_url})",
                    verification_status=eev.verification_status,
                )
            )

        # ------------------------------------------------------------------
        # Dimension 1: Candidate Alignment (from Task 7B)
        # ------------------------------------------------------------------
        align_score = relevance.base_score
        if hard_failed:
            align_status: DecisionDimensionStatus = "blocker"
            align_rationale = (
                f"Violates candidate hard constraint(s): {'; '.join(rel_res.hard_constraint_failures)}"
            )
            risks.extend(rel_res.hard_constraint_failures)
        elif relevance.category == "strong_match":
            align_status = "strong"
            align_rationale = rel_res.category_rationale
            supporting_reasons.extend(rel_res.why_it_matches[:3])
        elif relevance.category in {"adjacent_opportunity", "flexible_opportunity"}:
            align_status = "acceptable"
            align_rationale = rel_res.category_rationale
            supporting_reasons.extend(rel_res.why_it_matches[:2])
        elif relevance.category == "stretch_opportunity":
            align_status = "caution"
            align_rationale = rel_res.category_rationale
            risks.append("Stretch opportunity with meaningful missing requirements to bridge.")
        else:
            align_status = "blocker"
            align_rationale = rel_res.category_rationale

        dim_alignment = DecisionDimensionAssessment(
            dimension="candidate_alignment",
            status=align_status,
            score=round(align_score, 1),
            weight=self._WEIGHTS["candidate_alignment"],
            rationale=align_rationale,
            evidence_notes=satisfied_reqs[:4],
        )

        # ------------------------------------------------------------------
        # Dimension 2: Opportunity Quality (from Task 8)
        # ------------------------------------------------------------------
        quality_notes: list[str] = []
        uncertainty_penalty = 0.0

        if is_expired:
            qual_status: DecisionDimensionStatus = "blocker"
            qual_score = 0.0
            qual_rationale = "Vacancy is expired or explicitly closed at its source."
            risks.append(qual_rationale)
        elif verification.status == "conflicting_information":
            qual_status = "caution"
            qual_score = 35.0
            uncertainty_penalty += 12.0
            qual_rationale = "Conflicting source or application-domain signals require manual verification."
            risks.extend(verification.conflicting_or_missing_notes)
        elif verification.status == "stale":
            qual_status = "caution"
            qual_score = 45.0
            uncertainty_penalty += 10.0
            qual_rationale = "Listing has not been verified recently and may no longer be active."
            missing_info.append("Fresh vacancy verification required (listing marked stale).")
        elif verification.status == "unverified":
            qual_status = "unknown"
            qual_score = 50.0
            uncertainty_penalty += 8.0
            qual_rationale = "Vacancy lacks sufficient official verification or source corroboration."
            missing_info.extend(verification.conflicting_or_missing_notes[:2])
        elif verification.status == "likely_valid":
            qual_status = "acceptable"
            qual_score = 74.0
            uncertainty_penalty += 3.0
            qual_rationale = "Consistent public source evidence; full official ownership is partial."
            quality_notes.append(verification.rationale)
        else:  # verified
            qual_status = "strong"
            qual_score = 92.0
            qual_rationale = "Verified official ATS or employer career-page vacancy with active links."
            quality_notes.append(verification.rationale)

        employer_uncertain = False
        if employer is None or employer.identity_status != "resolved":
            employer_uncertain = True
            qual_score = min(qual_score, 62.0)
            uncertainty_penalty += 7.0
            if qual_status == "strong":
                qual_status = "caution"
            msg = "Employer identity is not yet conclusively resolved across sources."
            risks.append(msg)
            missing_info.append(msg)

        if employer and employer.employer_kind in {"recruitment_agency", "staffing_intermediary"}:
            employer_uncertain = True
            qual_score = min(qual_score, 58.0)
            uncertainty_penalty += 6.0
            if qual_status == "strong":
                qual_status = "caution"
            msg = f"Listed by a '{employer.employer_kind.replace('_', ' ')}' rather than confirmed direct employer."
            risks.append(msg)
            trade_offs.append(msg)

        if not official_emp_ev:
            uncertainty_penalty += 4.0
            missing_info.append("No official employer website intelligence snapshot recorded yet.")
        else:
            qual_score = min(100.0, qual_score + 4.0)
            supporting_reasons.append(
                f"Backed by {len(official_emp_ev)} official employer evidence record(s)."
            )

        if conflicting_emp_ev or (employer_snapshot and employer_snapshot.conflicting_fields):
            uncertainty_penalty += 5.0
            msg = "Third-party employer claims conflict with official documentation."
            risks.append(msg)
            quality_notes.append(msg)

        for rel in duplicate_relations:
            if rel.relationship_type in {"cross_platform_same_vacancy", "reposted_new_identifier", "updated_description_or_link"}:
                quality_notes.append(f"{rel.relationship_type.replace('_', ' ')}: {rel.rationale}")

        dim_quality = DecisionDimensionAssessment(
            dimension="opportunity_quality",
            status=qual_status,
            score=round(max(0.0, qual_score), 1),
            weight=self._WEIGHTS["opportunity_quality"],
            rationale=qual_rationale,
            evidence_notes=quality_notes,
        )

        # ------------------------------------------------------------------
        # Dimension 3: Candidate Strategy Alignment
        # ------------------------------------------------------------------
        strat_notes: list[str] = []
        if hard_failed:
            strat_status: DecisionDimensionStatus = "blocker"
            strat_score = 0.0
            strat_rationale = "Hard candidate constraints reject this opportunity."
        else:
            dim_by_name = {d.dimension: d for d in rel_res.dimensions}
            loc_dim = dim_by_name.get("location_and_work_arrangement")
            comp_dim = dim_by_name.get("compensation_alignment")
            exp_dim = dim_by_name.get("experience_and_seniority")

            strat_score = 88.0
            if loc_dim and loc_dim.status == "partial":
                strat_score -= 10.0
                strat_notes.append(loc_dim.rationale)
            if comp_dim and comp_dim.status == "partial":
                strat_score -= 8.0
                strat_notes.append(comp_dim.rationale)
            if exp_dim and exp_dim.status == "partial":
                strat_score -= 6.0
                strat_notes.append(exp_dim.rationale)

            if strategy.temporary_mode != "none":
                strat_notes.append(
                    f"Evaluated under active temporary mode '{strategy.temporary_mode.replace('_', ' ')}'."
                )
            if relevance.category == "flexible_opportunity":
                strat_status = "acceptable"
                strat_rationale = (
                    "Requires explicit strategy trade-offs allowed by your flexibility settings."
                )
            elif strat_score >= 80.0:
                strat_status = "strong"
                strat_rationale = (
                    f"Respects all hard constraints and aligns with '{strategy.search_breadth}' search breadth."
                )
            else:
                strat_status = "acceptable"
                strat_rationale = "Passes all hard constraints with minor preference trade-offs."

        dim_strategy = DecisionDimensionAssessment(
            dimension="candidate_strategy",
            status=strat_status,
            score=round(max(0.0, strat_score), 1),
            weight=self._WEIGHTS["candidate_strategy"],
            rationale=strat_rationale,
            evidence_notes=strat_notes,
        )

        # ------------------------------------------------------------------
        # Dimension 4: Career Value (strictly evidence/responsibility-grounded)
        # ------------------------------------------------------------------
        dim_map = {d.dimension: d for d in rel_res.dimensions}
        dir_dim = dim_map.get("career_direction_and_transferable_fit")
        dom_dim = dim_map.get("domain_knowledge")
        resp_dim = dim_map.get("responsibilities_and_projects")

        cv_score = 55.0
        if dir_dim and dir_dim.status == "matched":
            cv_score += 25.0
            career_notes.append("Directly advances stated target role direction.")
        elif dir_dim and dir_dim.status == "partial":
            cv_score += 14.0
            if strategy.career_direction in {"include_adjacent_technical", "explore_transferable"}:
                career_notes.append(
                    "Provides documented adjacent technical or transferable capability exposure matching your strategy."
                )

        if dom_dim and dom_dim.status == "matched":
            cv_score += 10.0
            career_notes.append(f"Domain reinforcement: {dom_dim.rationale}")
        if employer and employer.engineering_focus:
            career_notes.append(
                f"Employer public engineering focus documents: {', '.join(employer.engineering_focus[:5])}."
            )
        if resp_dim and resp_dim.status == "matched":
            cv_score += 8.0
            career_notes.append("Documented job responsibilities build directly on proven projects/work.")
        if skill_gaps and relevance.category in {"adjacent_opportunity", "stretch_opportunity"}:
            career_notes.append(
                f"Skill development scope documented in listing requirements ({len(skill_gaps)} gap(s) to bridge)."
            )

        cv_score = min(98.0, max(15.0, cv_score))
        if hard_failed or relevance.category == "not_suitable":
            cv_status: DecisionDimensionStatus = "caution"
            cv_score = min(cv_score, 35.0)
            cv_rationale = "Limited career upside due to alignment or hard-constraint blockers."
        elif cv_score >= 78.0:
            cv_status = "strong"
            cv_rationale = "Strong documented alignment with career goals, responsibilities, and domain focus."
        elif cv_score >= 60.0:
            cv_status = "acceptable"
            cv_rationale = "Constructive adjacent/stepping-stone value grounded in job requirements."
        else:
            cv_status = "unknown"
            cv_rationale = "Insufficient documented responsibilities or employer context to assess long-term career value."
            missing_info.append("Career value cannot be verified from sparse listing details alone.")

        dim_career = DecisionDimensionAssessment(
            dimension="career_value",
            status=cv_status,
            score=round(cv_score, 1),
            weight=self._WEIGHTS["career_value"],
            rationale=cv_rationale,
            evidence_notes=career_notes[:4],
        )

        # ------------------------------------------------------------------
        # Feedback + Aggregate Sorting Breakdown
        # ------------------------------------------------------------------
        fb_adj, fb_notes, fb_class_override, fb_action_override = compute_decision_feedback_effects(
            decision_feedback=decision_feedback,
            relevance_feedback=relevance_feedback,
            current_job_id=job.job_id,
        )

        raw_weighted = (
            dim_alignment.score * dim_alignment.weight
            + dim_quality.score * dim_quality.weight
            + dim_strategy.score * dim_strategy.weight
            + dim_career.score * dim_career.weight
        )
        priority_score = round(
            max(0.0, min(100.0, raw_weighted - min(18.0, uncertainty_penalty * 0.6) + fb_adj)),
            1,
        )

        # ------------------------------------------------------------------
        # Pursuit Classification & Actionable Recommendation Rules
        # ------------------------------------------------------------------
        if hard_failed or is_expired or relevance.category == "not_suitable":
            pursuit_class: PursuitClassification = "do_not_pursue"
            action: RecommendedAction = "skip"
            if is_expired:
                why_matters.append("Vacancy is expired; never recommend applying to closed postings.")
            elif hard_failed:
                why_matters.append("Violates explicit candidate hard constraint(s); safety rules prohibit recommending application.")
            else:
                why_matters.append("Substantive mismatch across required skills and career direction.")

        elif employer_uncertain or verification.status == "conflicting_information":
            # Never certify unverified/conflicting/uncertain employer opportunities as ready to apply!
            pursuit_class = (
                "worth_exploring"
                if relevance.category in {"strong_match", "adjacent_opportunity", "flexible_opportunity"}
                else "insufficient_information"
            )
            action = "investigate_employer"
            why_matters.append(
                "Strong technical/role signal, but employer identity or source ownership requires verification before applying."
            )

        elif verification.status == "stale":
            pursuit_class = (
                "worth_exploring"
                if relevance.category in {"strong_match", "adjacent_opportunity", "flexible_opportunity"}
                else "insufficient_information"
            )
            action = "verify_vacancy"
            why_matters.append(
                "Good candidate match, but the vacancy timestamp is stale; re-verify listing activity first."
            )

        elif verification.status == "unverified":
            pursuit_class = "insufficient_information"
            action = "verify_vacancy" if not official_emp_ev else "monitor"
            why_matters.append(
                "Vacancy verification is currently unverified (for example, temporary source unavailability or missing official domain link)."
            )

        elif relevance.category == "strong_match" and verification.status in {"verified", "likely_valid"}:
            if verification.status == "verified" and official_emp_ev and not employer_uncertain and not skill_gaps:
                pursuit_class = "high_priority"
                action = "apply" if verification.application_url_belongs_to_employer else "prepare_application"
                why_matters.append(
                    "High priority: strong evidence-backed candidate match combined with verified official vacancy and employer."
                )
            elif verification.status == "verified":
                pursuit_class = "high_priority"
                action = "prepare_application"
                why_matters.append(
                    "Strong candidate match on a verified official board; review documented employer info and prepare application."
                )
            else:
                pursuit_class = "worth_exploring"
                action = "investigate_employer" if not official_emp_ev else "prepare_application"
                why_matters.append(
                    "Strong candidate alignment with likely valid listing; corroborate official employer context."
                )

        elif relevance.category in {"adjacent_opportunity", "flexible_opportunity"}:
            if verification.status == "verified" and cv_score >= 70.0 and not skill_gaps:
                pursuit_class = "strategic_opportunity"
                action = "prepare_application" if not trade_offs else "save_for_later"
                why_matters.append(
                    "Strategic adjacent/flexible opportunity offering verified employer quality and documented career value."
                )
            else:
                pursuit_class = "worth_exploring"
                action = "save_for_later" if len(skill_gaps) <= 1 else "monitor"
                why_matters.append(
                    "Worth exploring: reasonable adjacent/flexible fit with explicit trade-offs or skill gaps noted."
                )

        elif relevance.category == "stretch_opportunity":
            if verification.status in {"verified", "likely_valid"} and cv_score >= 72.0:
                pursuit_class = "strategic_opportunity"
                action = "save_for_later"
                why_matters.append(
                    "Strategic stretch role: upside aligns with career direction, but required gaps make it a save/bridge target."
                )
            else:
                pursuit_class = "low_priority"
                action = "monitor"
                why_matters.append("Low immediate priority due to skill/experience gaps or partial verification.")

        else:
            pursuit_class = "low_priority"
            action = "monitor"

        # Apply explicit candidate feedback adjustments carefully without violating hard safety rules!
        if not hard_failed and not is_expired:
            if fb_action_override:
                # Candidate cannot override an unsafe state into apply if verification failed
                if not (
                    fb_action_override in {"apply", "prepare_application"}
                    and verification.status in {"unverified", "conflicting_information", "stale"}
                ):
                    action = fb_action_override
            if fb_class_override:
                pursuit_class = fb_class_override
            elif any(f.is_active and f.feedback_type in {"dismiss_recommendation", "not_interested", "unacceptable_tradeoff"} and f.job_id == job.job_id for f in decision_feedback):
                pursuit_class = "low_priority"

        if not supporting_reasons and not (hard_failed or is_expired):
            supporting_reasons.append(dim_alignment.rationale)

        input_fp = compute_decision_input_fingerprint(
            profile_version=relevance.profile_version,
            strategy_version=relevance.strategy_version,
            job_content_fingerprint=job.content_fingerprint,
            relevance_evaluation_id=relevance.evaluation_id,
            relevance_updated_at=relevance.updated_at,
            vacancy_verification_id=verification.verification_id,
            employer_snapshot_id=employer_snapshot.snapshot_id if employer_snapshot else None,
            active_decision_feedback_ids=[f.feedback_id for f in decision_feedback if f.is_active],
            active_relevance_feedback_ids=[f.feedback_id for f in relevance_feedback if f.is_active],
        )

        return OpportunityDecisionResult(
            pursuit_classification=pursuit_class,
            recommended_action=action,
            priority_breakdown=PriorityScoreBreakdown(
                candidate_alignment_score=dim_alignment.score,
                opportunity_quality_score=dim_quality.score,
                candidate_strategy_score=dim_strategy.score,
                career_value_score=dim_career.score,
                uncertainty_penalty=round(uncertainty_penalty, 1),
                feedback_adjustment=round(fb_adj, 1),
                weighted_priority_score=priority_score,
                weights=dict(self._WEIGHTS),
            ),
            dimensions=[dim_alignment, dim_quality, dim_strategy, dim_career],
            why_it_matters=why_matters,
            supporting_reasons=supporting_reasons[:6],
            satisfied_requirements=satisfied_reqs[:6],
            risks_and_uncertainties=risks[:6],
            trade_offs=trade_offs[:6],
            skill_gaps=skill_gaps[:6],
            missing_information=missing_info[:6],
            career_value_notes=career_notes[:5],
            evidence_references=evidence_refs,
            feedback_influence_notes=fb_notes,
            decision_input_fingerprint=input_fp,
        )
