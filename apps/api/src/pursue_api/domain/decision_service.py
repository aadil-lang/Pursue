"""Orchestration service for Opportunity Decisions, Freshness Tracking, History & Feedback."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from pursue_api.core.exceptions import ResourceNotFoundError
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.decisions import (
    DecisionEngine,
    DecisionFeedbackRecord,
    DecisionFeedbackType,
    OpportunityDecisionHistoryRecord,
    PursuitClassification,
    RecommendedAction,
    StoredOpportunityDecisionRecord,
    compute_decision_input_fingerprint,
)
from pursue_api.domain.discovery import DiscoveredJobRecord
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_intelligence import (
    EmployerRecord,
    VacancyVerificationRecord,
)
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.persistence.decision_repository import SQLCipherDecisionRepository

logger = logging.getLogger("pursue_api.domain.decisions")

_CLASSIFICATION_ORDER: dict[PursuitClassification, int] = {
    "high_priority": 0,
    "strategic_opportunity": 1,
    "worth_exploring": 2,
    "insufficient_information": 3,
    "low_priority": 4,
    "do_not_pursue": 5,
}


@dataclass(frozen=True, slots=True)
class HydratedDecisionView:
    """Complete decision joined with job, employer, verification, staleness, and feedback."""

    decision: StoredOpportunityDecisionRecord
    job: DiscoveredJobRecord
    employer: EmployerRecord | None
    verification: VacancyVerificationRecord
    is_stale: bool
    stale_reasons: list[str]
    active_feedback: list[DecisionFeedbackRecord]
    feedback_history: list[DecisionFeedbackRecord]


@dataclass(frozen=True, slots=True)
class DecisionBatchSummary:
    """Summary returned after evaluating or refreshing prioritized opportunity decisions."""

    profile_id: str
    evaluated_count: int
    skipped_fresh_count: int
    classification_counts: dict[str, int]
    action_counts: dict[str, int]
    decisions: list[HydratedDecisionView]


class OpportunityDecisionService:
    """Coordinates local decision synthesis across relevance, verification, and strategy."""

    def __init__(
        self,
        *,
        repository: SQLCipherDecisionRepository,
        candidate_service: CandidateProfileService,
        discovery_service: DiscoveryService,
        relevance_service: RelevanceService,
        employer_service: EmployerIntelligenceService,
        engine: DecisionEngine | None = None,
    ) -> None:
        self._repository = repository
        self._candidate_service = candidate_service
        self._discovery_service = discovery_service
        self._relevance_service = relevance_service
        self._employer_service = employer_service
        self._engine = engine or DecisionEngine()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def compute_staleness(
        *,
        existing: StoredOpportunityDecisionRecord,
        profile_version: int,
        strategy_version: int,
        job_content_fingerprint: str,
        relevance_evaluation_id: str,
        relevance_updated_at: str,
        vacancy_verification_id: str,
        employer_snapshot_id: str | None,
        current_input_fingerprint: str,
    ) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if existing.profile_version != profile_version:
            reasons.append(
                f"Candidate profile changed (v{existing.profile_version} -> v{profile_version})."
            )
        if existing.strategy_version != strategy_version:
            reasons.append(
                f"Opportunity Strategy changed (v{existing.strategy_version} -> v{strategy_version})."
            )
        if existing.job_content_fingerprint != job_content_fingerprint:
            reasons.append("Discovered job listing content changed.")
        if (
            existing.relevance_evaluation_id != relevance_evaluation_id
            or existing.relevance_updated_at != relevance_updated_at
        ):
            reasons.append("Underlying job relevance evaluation updated.")
        if existing.vacancy_verification_id != vacancy_verification_id:
            reasons.append("Vacancy verification status or check updated.")
        if existing.employer_snapshot_id != employer_snapshot_id:
            reasons.append("Employer intelligence snapshot updated.")
        if not reasons and existing.result.decision_input_fingerprint != current_input_fingerprint:
            reasons.append("Decision feedback or auxiliary signals changed.")
        return (bool(reasons), reasons)

    def _hydrate(
        self,
        *,
        decision: StoredOpportunityDecisionRecord,
        job: DiscoveredJobRecord,
        employer: EmployerRecord | None,
        verification: VacancyVerificationRecord,
        is_stale: bool,
        stale_reasons: list[str],
        all_feedback: list[DecisionFeedbackRecord],
    ) -> HydratedDecisionView:
        job_fb = [f for f in all_feedback if f.job_id == job.job_id]
        return HydratedDecisionView(
            decision=decision,
            job=job,
            employer=employer,
            verification=verification,
            is_stale=is_stale,
            stale_reasons=stale_reasons,
            active_feedback=[f for f in job_fb if f.is_active],
            feedback_history=job_fb,
        )

    def _evaluate_or_reuse_one(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        force_refresh: bool = False,
        change_reason_hint: str | None = None,
    ) -> tuple[HydratedDecisionView, bool]:
        """Return (HydratedDecisionView, recomputed: bool). Avoids unnecessary recomputation."""
        profile = self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        strategy = self._relevance_service.get_or_init_strategy(
            profile_id=profile_id, owner_id=owner_id
        )

        # Ensure a fresh local relevance evaluation exists (reuses if fresh, updates if stale)
        try:
            rel_view = self._relevance_service.get_opportunity_detail(
                profile_id=profile_id, job_id=job_id, owner_id=owner_id
            )
            if rel_view.is_stale:
                rel_view = self._relevance_service.evaluate_single_job(
                    profile_id=profile_id, job_id=job_id, owner_id=owner_id
                )
        except ResourceNotFoundError:
            rel_view = self._relevance_service.evaluate_single_job(
                profile_id=profile_id, job_id=job_id, owner_id=owner_id
            )

        cred_view = self._employer_service.get_job_credibility(job_id=job_id, owner_id=owner_id)
        all_dec_fb = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        all_rel_fb = self._relevance_service.list_profile_feedback(
            profile_id=profile_id, owner_id=owner_id, active_only=True
        )

        emp_snapshot_id = cred_view.latest_snapshot.snapshot_id if cred_view.latest_snapshot else None
        current_fp = compute_decision_input_fingerprint(
            profile_version=profile.current_version,
            strategy_version=strategy.version,
            job_content_fingerprint=cred_view.job.content_fingerprint,
            relevance_evaluation_id=rel_view.evaluation.evaluation_id,
            relevance_updated_at=rel_view.evaluation.updated_at,
            vacancy_verification_id=cred_view.latest_verification.verification_id,
            employer_snapshot_id=emp_snapshot_id,
            active_decision_feedback_ids=[f.feedback_id for f in all_dec_fb if f.is_active],
            active_relevance_feedback_ids=[f.feedback_id for f in all_rel_fb if f.is_active],
        )

        existing = self._repository.get_decision(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )
        if existing is not None:
            is_stale, stale_reasons = self.compute_staleness(
                existing=existing,
                profile_version=profile.current_version,
                strategy_version=strategy.version,
                job_content_fingerprint=cred_view.job.content_fingerprint,
                relevance_evaluation_id=rel_view.evaluation.evaluation_id,
                relevance_updated_at=rel_view.evaluation.updated_at,
                vacancy_verification_id=cred_view.latest_verification.verification_id,
                employer_snapshot_id=emp_snapshot_id,
                current_input_fingerprint=current_fp,
            )
            if not is_stale and not force_refresh:
                return (
                    self._hydrate(
                        decision=existing,
                        job=cred_view.job,
                        employer=cred_view.employer,
                        verification=cred_view.latest_verification,
                        is_stale=False,
                        stale_reasons=[],
                        all_feedback=all_dec_fb,
                    ),
                    False,
                )
        else:
            stale_reasons = ["Initial pursuit decision evaluation."]

        result = self._engine.evaluate_decision(
            job=cred_view.job,
            strategy=strategy,
            relevance=rel_view.evaluation,
            verification=cred_view.latest_verification,
            employer=cred_view.employer,
            employer_evidence=cred_view.employer_evidence,
            employer_snapshot=cred_view.latest_snapshot,
            duplicate_relations=cred_view.duplicate_relations,
            decision_feedback=all_dec_fb,
            relevance_feedback=all_rel_fb,
        )

        now_iso = self._now_iso()
        decision_id = existing.decision_id if existing else str(uuid.uuid4())
        stored = StoredOpportunityDecisionRecord(
            decision_id=decision_id,
            owner_id=owner_id,
            profile_id=profile_id,
            job_id=job_id,
            employer_id=cred_view.employer.employer_id if cred_view.employer else None,
            profile_version=profile.current_version,
            strategy_version=strategy.version,
            job_content_fingerprint=cred_view.job.content_fingerprint,
            relevance_evaluation_id=rel_view.evaluation.evaluation_id,
            relevance_updated_at=rel_view.evaluation.updated_at,
            vacancy_verification_id=cred_view.latest_verification.verification_id,
            employer_snapshot_id=emp_snapshot_id,
            pursuit_classification=result.pursuit_classification,
            recommended_action=result.recommended_action,
            priority_score=result.priority_breakdown.weighted_priority_score,
            result=result,
            evaluated_at=existing.evaluated_at if existing else now_iso,
            updated_at=now_iso,
        )
        reason = change_reason_hint or "; ".join(stale_reasons)
        history = OpportunityDecisionHistoryRecord(
            history_id=str(uuid.uuid4()),
            decision_id=decision_id,
            owner_id=owner_id,
            profile_id=profile_id,
            job_id=job_id,
            pursuit_classification=stored.pursuit_classification,
            recommended_action=stored.recommended_action,
            priority_score=stored.priority_score,
            change_reason=reason,
            input_versions={
                "profile_version": stored.profile_version,
                "strategy_version": stored.strategy_version,
                "job_content_fingerprint": stored.job_content_fingerprint,
                "relevance_evaluation_id": stored.relevance_evaluation_id,
                "vacancy_verification_id": stored.vacancy_verification_id,
                "employer_snapshot_id": stored.employer_snapshot_id,
            },
            result=result,
            created_at=now_iso,
        )
        self._repository.save_decision_and_history(decision=stored, history=history)
        return (
            self._hydrate(
                decision=stored,
                job=cred_view.job,
                employer=cred_view.employer,
                verification=cred_view.latest_verification,
                is_stale=False,
                stale_reasons=[],
                all_feedback=all_dec_fb,
            ),
            True,
        )

    def refresh_decisions_batch(
        self,
        *,
        profile_id: str,
        owner_id: str,
        stale_only: bool = True,
        force_refresh: bool = False,
        job_ids: list[str] | None = None,
    ) -> DecisionBatchSummary:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        if job_ids is not None:
            requested = set(job_ids)
            jobs = [j for j in jobs if j.job_id in requested]

        views: list[HydratedDecisionView] = []
        evaluated_count = 0
        skipped_fresh = 0
        class_counts: dict[str, int] = {k: 0 for k in _CLASSIFICATION_ORDER}
        action_counts: dict[str, int] = {}

        for job in jobs:
            view, recomputed = self._evaluate_or_reuse_one(
                profile_id=profile_id,
                job_id=job.job_id,
                owner_id=owner_id,
                force_refresh=(force_refresh or not stale_only),
            )
            if recomputed:
                evaluated_count += 1
            else:
                skipped_fresh += 1
            c = view.decision.pursuit_classification
            a = view.decision.recommended_action
            class_counts[c] = class_counts.get(c, 0) + 1
            action_counts[a] = action_counts.get(a, 0) + 1
            views.append(view)

        views.sort(
            key=lambda v: (
                _CLASSIFICATION_ORDER[v.decision.pursuit_classification],
                -v.decision.priority_score,
                v.job.title,
            )
        )
        return DecisionBatchSummary(
            profile_id=profile_id,
            evaluated_count=evaluated_count,
            skipped_fresh_count=skipped_fresh,
            classification_counts=class_counts,
            action_counts=action_counts,
            decisions=views,
        )

    def evaluate_single_decision(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        force_refresh: bool = False,
    ) -> HydratedDecisionView:
        view, _ = self._evaluate_or_reuse_one(
            profile_id=profile_id,
            job_id=job_id,
            owner_id=owner_id,
            force_refresh=force_refresh,
            change_reason_hint="Manual decision refresh requested by candidate." if force_refresh else None,
        )
        return view

    def list_decisions(
        self,
        *,
        profile_id: str,
        owner_id: str,
        classification: PursuitClassification | None = None,
        action: RecommendedAction | None = None,
        exclude_classifications: list[PursuitClassification] | None = None,
        include_do_not_pursue: bool = False,
        stale_only: bool = False,
    ) -> tuple[dict[str, int], dict[str, int], int, list[HydratedDecisionView]]:
        profile = self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        strategy = self._relevance_service.get_or_init_strategy(
            profile_id=profile_id, owner_id=owner_id
        )
        jobs_by_id = {j.job_id: j for j in self._discovery_service.list_jobs(owner_id=owner_id)}
        stored = self._repository.list_decisions(owner_id=owner_id, profile_id=profile_id)
        all_dec_fb = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        all_rel_fb = self._relevance_service.list_profile_feedback(
            profile_id=profile_id, owner_id=owner_id, active_only=True
        )

        excluded_set = set(exclude_classifications or [])
        if classification != "do_not_pursue" and not include_do_not_pursue:
            excluded_set.add("do_not_pursue")

        class_counts: dict[str, int] = {k: 0 for k in _CLASSIFICATION_ORDER}
        action_counts: dict[str, int] = {}
        stale_count = 0
        views: list[HydratedDecisionView] = []

        for dec in stored:
            job = jobs_by_id.get(dec.job_id)
            if job is None:
                continue
            cred = self._employer_service.get_job_credibility(job_id=job.job_id, owner_id=owner_id)
            try:
                rel = self._relevance_service.get_opportunity_detail(
                    profile_id=profile_id, job_id=job.job_id, owner_id=owner_id
                )
                rel_eval_id = rel.evaluation.evaluation_id
                rel_updated = rel.evaluation.updated_at
                rel_stale = rel.is_stale
            except ResourceNotFoundError:
                rel_eval_id = dec.relevance_evaluation_id
                rel_updated = dec.relevance_updated_at
                rel_stale = True

            snap_id = cred.latest_snapshot.snapshot_id if cred.latest_snapshot else None
            cur_fp = compute_decision_input_fingerprint(
                profile_version=profile.current_version,
                strategy_version=strategy.version,
                job_content_fingerprint=job.content_fingerprint,
                relevance_evaluation_id=rel_eval_id,
                relevance_updated_at=rel_updated,
                vacancy_verification_id=cred.latest_verification.verification_id,
                employer_snapshot_id=snap_id,
                active_decision_feedback_ids=[f.feedback_id for f in all_dec_fb if f.is_active],
                active_relevance_feedback_ids=[f.feedback_id for f in all_rel_fb if f.is_active],
            )
            is_stale, stale_reasons = self.compute_staleness(
                existing=dec,
                profile_version=profile.current_version,
                strategy_version=strategy.version,
                job_content_fingerprint=job.content_fingerprint,
                relevance_evaluation_id=rel_eval_id,
                relevance_updated_at=rel_updated,
                vacancy_verification_id=cred.latest_verification.verification_id,
                employer_snapshot_id=snap_id,
                current_input_fingerprint=cur_fp,
            )
            if rel_stale and not is_stale:
                is_stale = True
                stale_reasons.append("Underlying job relevance evaluation needs refresh.")

            if is_stale:
                stale_count += 1

            class_counts[dec.pursuit_classification] = class_counts.get(dec.pursuit_classification, 0) + 1
            action_counts[dec.recommended_action] = action_counts.get(dec.recommended_action, 0) + 1

            if classification is not None and dec.pursuit_classification != classification:
                continue
            if action is not None and dec.recommended_action != action:
                continue
            if dec.pursuit_classification in excluded_set:
                continue
            if stale_only and not is_stale:
                continue

            views.append(
                self._hydrate(
                    decision=dec,
                    job=job,
                    employer=cred.employer,
                    verification=cred.latest_verification,
                    is_stale=is_stale,
                    stale_reasons=stale_reasons,
                    all_feedback=all_dec_fb,
                )
            )

        views.sort(
            key=lambda v: (
                _CLASSIFICATION_ORDER[v.decision.pursuit_classification],
                -v.decision.priority_score,
                v.job.title,
            )
        )
        return (class_counts, action_counts, stale_count, views)

    def get_decision_detail(
        self, *, profile_id: str, job_id: str, owner_id: str
    ) -> tuple[HydratedDecisionView, list[OpportunityDecisionHistoryRecord]]:
        profile = self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        strategy = self._relevance_service.get_or_init_strategy(
            profile_id=profile_id, owner_id=owner_id
        )
        dec = self._repository.get_decision(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )
        if dec is None:
            # Synthesize deterministically on first inspection
            view, _ = self._evaluate_or_reuse_one(
                profile_id=profile_id, job_id=job_id, owner_id=owner_id
            )
            history = self._repository.list_history(
                owner_id=owner_id, profile_id=profile_id, job_id=job_id
            )
            return (view, history)

        cred = self._employer_service.get_job_credibility(job_id=job_id, owner_id=owner_id)
        rel = self._relevance_service.get_opportunity_detail(
            profile_id=profile_id, job_id=job_id, owner_id=owner_id
        )
        all_dec_fb = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        all_rel_fb = self._relevance_service.list_profile_feedback(
            profile_id=profile_id, owner_id=owner_id, active_only=True
        )
        snap_id = cred.latest_snapshot.snapshot_id if cred.latest_snapshot else None
        cur_fp = compute_decision_input_fingerprint(
            profile_version=profile.current_version,
            strategy_version=strategy.version,
            job_content_fingerprint=cred.job.content_fingerprint,
            relevance_evaluation_id=rel.evaluation.evaluation_id,
            relevance_updated_at=rel.evaluation.updated_at,
            vacancy_verification_id=cred.latest_verification.verification_id,
            employer_snapshot_id=snap_id,
            active_decision_feedback_ids=[f.feedback_id for f in all_dec_fb if f.is_active],
            active_relevance_feedback_ids=[f.feedback_id for f in all_rel_fb if f.is_active],
        )
        is_stale, stale_reasons = self.compute_staleness(
            existing=dec,
            profile_version=profile.current_version,
            strategy_version=strategy.version,
            job_content_fingerprint=cred.job.content_fingerprint,
            relevance_evaluation_id=rel.evaluation.evaluation_id,
            relevance_updated_at=rel.evaluation.updated_at,
            vacancy_verification_id=cred.latest_verification.verification_id,
            employer_snapshot_id=snap_id,
            current_input_fingerprint=cur_fp,
        )
        if rel.is_stale and not is_stale:
            is_stale = True
            stale_reasons.append("Underlying job relevance evaluation needs refresh.")

        history = self._repository.list_history(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )
        return (
            self._hydrate(
                decision=dec,
                job=cred.job,
                employer=cred.employer,
                verification=cred.latest_verification,
                is_stale=is_stale,
                stale_reasons=stale_reasons,
                all_feedback=all_dec_fb,
            ),
            history,
        )

    def get_decision_history(
        self, *, profile_id: str, job_id: str, owner_id: str
    ) -> list[OpportunityDecisionHistoryRecord]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        return self._repository.list_history(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )

    def record_decision_feedback(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        feedback_type: DecisionFeedbackType,
        corrected_classification: PursuitClassification | None = None,
        corrected_action: RecommendedAction | None = None,
        note: str | None = None,
    ) -> tuple[DecisionFeedbackRecord, HydratedDecisionView]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        existing = self._repository.get_decision(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )
        now_iso = self._now_iso()
        fb = DecisionFeedbackRecord(
            feedback_id=str(uuid.uuid4()),
            owner_id=owner_id,
            profile_id=profile_id,
            job_id=job_id,
            decision_id=existing.decision_id if existing else None,
            feedback_type=feedback_type,
            corrected_classification=corrected_classification,
            corrected_action=corrected_action,
            note=note.strip() if note and note.strip() else None,
            is_active=True,
            reversed_at=None,
            created_at=now_iso,
            updated_at=now_iso,
        )
        self._repository.create_feedback(fb)
        updated, _ = self._evaluate_or_reuse_one(
            profile_id=profile_id,
            job_id=job_id,
            owner_id=owner_id,
            force_refresh=True,
            change_reason_hint=f"Recorded decision feedback '{feedback_type}'.",
        )
        return (fb, updated)

    def reverse_decision_feedback(
        self, *, profile_id: str, feedback_id: str, owner_id: str
    ) -> tuple[DecisionFeedbackRecord, HydratedDecisionView]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        existing_fb = self._repository.get_feedback(owner_id=owner_id, feedback_id=feedback_id)
        if existing_fb is None or existing_fb.profile_id != profile_id:
            raise ResourceNotFoundError(
                f"Decision feedback record '{feedback_id}' was not found."
            )
        reversed_fb = self._repository.reverse_feedback(
            owner_id=owner_id, feedback_id=feedback_id, reversed_at=self._now_iso()
        )
        assert reversed_fb is not None
        updated, _ = self._evaluate_or_reuse_one(
            profile_id=profile_id,
            job_id=existing_fb.job_id,
            owner_id=owner_id,
            force_refresh=True,
            change_reason_hint=f"Reversed decision feedback '{existing_fb.feedback_type}'.",
        )
        return (reversed_fb, updated)
