"""Application service orchestrating strategy, local evaluation, staleness, and feedback."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.discovery import DiscoveredJobRecord
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.relevance import (
    CandidateSearchContext,
    FeedbackType,
    OpportunityCategory,
    OpportunityFeedbackRecord,
    OpportunityStrategyInput,
    OpportunityStrategyRecord,
    RelevanceEngine,
    StoredJobEvaluationRecord,
    StrategyCoreSettings,
    StrategyVersionRecord,
    apply_temporary_mode_presets,
    build_candidate_search_context,
    default_strategy_input_for_profile,
)
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository

logger = logging.getLogger("pursue_api.domain.relevance")


@dataclass(frozen=True, slots=True)
class EvaluatedOpportunityView:
    """Hydrated opportunity evaluation joined with job source, staleness, and feedback."""

    evaluation: StoredJobEvaluationRecord
    job: DiscoveredJobRecord
    is_stale: bool
    stale_reasons: list[str]
    active_feedback: list[OpportunityFeedbackRecord]
    feedback_history: list[OpportunityFeedbackRecord]


@dataclass(frozen=True, slots=True)
class BatchEvaluationSummary:
    """Summary returned after evaluating jobs for a candidate profile."""

    profile_id: str
    strategy_version: int
    evaluated_count: int
    skipped_fresh_count: int
    category_counts: dict[str, int]
    opportunities: list[EvaluatedOpportunityView]


class RelevanceService:
    """Coordinates strategy versioning, local relevance evaluation, and feedback."""

    def __init__(
        self,
        *,
        repository: SQLCipherRelevanceRepository,
        candidate_service: CandidateProfileService,
        discovery_service: DiscoveryService,
        engine: RelevanceEngine | None = None,
    ) -> None:
        self._repository = repository
        self._candidate_service = candidate_service
        self._discovery_service = discovery_service
        self._engine = engine or RelevanceEngine()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _strategy_to_snapshot_dict(strategy: OpportunityStrategyRecord) -> dict:
        return {
            "strategy_id": strategy.strategy_id,
            "profile_id": strategy.profile_id,
            "version": strategy.version,
            "search_breadth": strategy.search_breadth,
            "experience_flexibility": strategy.experience_flexibility,
            "compensation_flexibility": strategy.compensation_flexibility,
            "compensation_min_override": strategy.compensation_min_override,
            "compensation_target_override": strategy.compensation_target_override,
            "compensation_currency_override": strategy.compensation_currency_override,
            "location_strategy": strategy.location_strategy,
            "allowed_locations": list(strategy.allowed_locations),
            "career_direction": strategy.career_direction,
            "hard_constraints": strategy.hard_constraints.model_dump(mode="json"),
            "temporary_mode": strategy.temporary_mode,
            "temporary_mode_expires_at": strategy.temporary_mode_expires_at,
            "temporary_mode_reason": strategy.temporary_mode_reason,
            "previous_settings_snapshot": (
                strategy.previous_settings_snapshot.model_dump(mode="json")
                if strategy.previous_settings_snapshot is not None
                else None
            ),
        }

    @staticmethod
    def _extract_core_settings(strategy: OpportunityStrategyRecord) -> StrategyCoreSettings:
        return StrategyCoreSettings(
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

    @staticmethod
    def _parse_iso_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except ValueError as exc:
            raise DomainValidationError(
                "temporary_mode_expires_at must be a valid ISO-8601 timestamp."
            ) from exc

    def _restore_if_temporary_expired(
        self, strategy: OpportunityStrategyRecord
    ) -> OpportunityStrategyRecord:
        if strategy.temporary_mode == "none" or not strategy.temporary_mode_expires_at:
            return strategy
        expires_dt = self._parse_iso_datetime(strategy.temporary_mode_expires_at)
        if expires_dt is None or expires_dt > self._now():
            return strategy

        # Expired: restore prior preserved core settings automatically without losing history.
        restored_core = strategy.previous_settings_snapshot or self._extract_core_settings(strategy)
        now_iso = self._now_iso()
        next_version = strategy.version + 1
        restored = OpportunityStrategyRecord(
            strategy_id=strategy.strategy_id,
            profile_id=strategy.profile_id,
            owner_id=strategy.owner_id,
            version=next_version,
            search_breadth=restored_core.search_breadth,
            experience_flexibility=restored_core.experience_flexibility,
            compensation_flexibility=restored_core.compensation_flexibility,
            compensation_min_override=restored_core.compensation_min_override,
            compensation_target_override=restored_core.compensation_target_override,
            compensation_currency_override=restored_core.compensation_currency_override,
            location_strategy=restored_core.location_strategy,
            allowed_locations=list(restored_core.allowed_locations),
            career_direction=restored_core.career_direction,
            hard_constraints=restored_core.hard_constraints.model_copy(deep=True),
            temporary_mode="none",
            temporary_mode_expires_at=None,
            temporary_mode_reason=None,
            previous_settings_snapshot=None,
            created_at=strategy.created_at,
            updated_at=now_iso,
        )
        version_record = StrategyVersionRecord(
            version_id=str(uuid.uuid4()),
            strategy_id=restored.strategy_id,
            profile_id=restored.profile_id,
            owner_id=restored.owner_id,
            version=next_version,
            strategy_snapshot=self._strategy_to_snapshot_dict(restored),
            change_summary=f"Auto-restored prior settings after temporary mode '{strategy.temporary_mode}' expired.",
            created_at=now_iso,
        )
        self._repository.save_strategy(strategy=restored, version_record=version_record)
        logger.info(
            "Temporary strategy mode expired and restored",
            extra={
                "strategy_id": restored.strategy_id,
                "profile_id": restored.profile_id,
                "version": restored.version,
            },
        )
        return restored

    def get_or_init_strategy(
        self, *, profile_id: str, owner_id: str
    ) -> OpportunityStrategyRecord:
        profile = self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        existing = self._repository.get_strategy(profile_id=profile.profile_id, owner_id=owner_id)
        if existing is not None:
            return self._restore_if_temporary_expired(existing)

        defaults = default_strategy_input_for_profile(profile.profile)
        now_iso = self._now_iso()
        strategy = OpportunityStrategyRecord(
            strategy_id=str(uuid.uuid4()),
            profile_id=profile.profile_id,
            owner_id=owner_id,
            version=1,
            search_breadth=defaults.search_breadth,
            experience_flexibility=defaults.experience_flexibility,
            compensation_flexibility=defaults.compensation_flexibility,
            compensation_min_override=defaults.compensation_min_override,
            compensation_target_override=defaults.compensation_target_override,
            compensation_currency_override=defaults.compensation_currency_override,
            location_strategy=defaults.location_strategy,
            allowed_locations=list(defaults.allowed_locations),
            career_direction=defaults.career_direction,
            hard_constraints=defaults.hard_constraints,
            temporary_mode="none",
            temporary_mode_expires_at=None,
            temporary_mode_reason=None,
            previous_settings_snapshot=None,
            created_at=now_iso,
            updated_at=now_iso,
        )
        version_record = StrategyVersionRecord(
            version_id=str(uuid.uuid4()),
            strategy_id=strategy.strategy_id,
            profile_id=strategy.profile_id,
            owner_id=owner_id,
            version=1,
            strategy_snapshot=self._strategy_to_snapshot_dict(strategy),
            change_summary="Initialized default Opportunity Strategy from candidate profile.",
            created_at=now_iso,
        )
        return self._repository.save_strategy(strategy=strategy, version_record=version_record)

    def update_strategy(
        self,
        *,
        profile_id: str,
        owner_id: str,
        payload: OpportunityStrategyInput,
        change_summary: str | None = None,
    ) -> OpportunityStrategyRecord:
        current = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        now_iso = self._now_iso()

        if payload.temporary_mode_expires_at:
            self._parse_iso_datetime(payload.temporary_mode_expires_at)

        prev_snapshot = current.previous_settings_snapshot
        if payload.temporary_mode != "none":
            # Preserve prior permanent core settings if entering temporary mode from normal mode.
            if current.temporary_mode == "none" or prev_snapshot is None:
                prev_snapshot = self._extract_core_settings(current)
            effective_core = apply_temporary_mode_presets(payload)
            temp_expires = payload.temporary_mode_expires_at
            temp_reason = payload.temporary_mode_reason
        else:
            prev_snapshot = None
            effective_core = StrategyCoreSettings(
                search_breadth=payload.search_breadth,
                experience_flexibility=payload.experience_flexibility,
                compensation_flexibility=payload.compensation_flexibility,
                compensation_min_override=payload.compensation_min_override,
                compensation_target_override=payload.compensation_target_override,
                compensation_currency_override=payload.compensation_currency_override,
                location_strategy=payload.location_strategy,
                allowed_locations=list(payload.allowed_locations),
                career_direction=payload.career_direction,
                hard_constraints=payload.hard_constraints,
            )
            temp_expires = None
            temp_reason = None

        next_version = current.version + 1
        updated = OpportunityStrategyRecord(
            strategy_id=current.strategy_id,
            profile_id=current.profile_id,
            owner_id=owner_id,
            version=next_version,
            search_breadth=effective_core.search_breadth,
            experience_flexibility=effective_core.experience_flexibility,
            compensation_flexibility=effective_core.compensation_flexibility,
            compensation_min_override=effective_core.compensation_min_override,
            compensation_target_override=effective_core.compensation_target_override,
            compensation_currency_override=effective_core.compensation_currency_override,
            location_strategy=effective_core.location_strategy,
            allowed_locations=list(effective_core.allowed_locations),
            career_direction=effective_core.career_direction,
            hard_constraints=effective_core.hard_constraints,
            temporary_mode=payload.temporary_mode,
            temporary_mode_expires_at=temp_expires,
            temporary_mode_reason=temp_reason,
            previous_settings_snapshot=prev_snapshot,
            created_at=current.created_at,
            updated_at=now_iso,
        )
        summary = (
            change_summary.strip()
            if change_summary and change_summary.strip()
            else (
                f"Activated temporary mode '{payload.temporary_mode}'."
                if payload.temporary_mode != "none"
                else "Updated Opportunity Strategy settings."
            )
        )
        version_record = StrategyVersionRecord(
            version_id=str(uuid.uuid4()),
            strategy_id=updated.strategy_id,
            profile_id=updated.profile_id,
            owner_id=owner_id,
            version=next_version,
            strategy_snapshot=self._strategy_to_snapshot_dict(updated),
            change_summary=summary,
            created_at=now_iso,
        )
        return self._repository.save_strategy(strategy=updated, version_record=version_record)

    def revert_temporary_mode(
        self, *, profile_id: str, owner_id: str
    ) -> OpportunityStrategyRecord:
        current = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        if current.temporary_mode == "none":
            return current

        restored_core = current.previous_settings_snapshot or self._extract_core_settings(current)
        now_iso = self._now_iso()
        next_version = current.version + 1
        restored = OpportunityStrategyRecord(
            strategy_id=current.strategy_id,
            profile_id=current.profile_id,
            owner_id=owner_id,
            version=next_version,
            search_breadth=restored_core.search_breadth,
            experience_flexibility=restored_core.experience_flexibility,
            compensation_flexibility=restored_core.compensation_flexibility,
            compensation_min_override=restored_core.compensation_min_override,
            compensation_target_override=restored_core.compensation_target_override,
            compensation_currency_override=restored_core.compensation_currency_override,
            location_strategy=restored_core.location_strategy,
            allowed_locations=list(restored_core.allowed_locations),
            career_direction=restored_core.career_direction,
            hard_constraints=restored_core.hard_constraints,
            temporary_mode="none",
            temporary_mode_expires_at=None,
            temporary_mode_reason=None,
            previous_settings_snapshot=None,
            created_at=current.created_at,
            updated_at=now_iso,
        )
        version_record = StrategyVersionRecord(
            version_id=str(uuid.uuid4()),
            strategy_id=restored.strategy_id,
            profile_id=restored.profile_id,
            owner_id=owner_id,
            version=next_version,
            strategy_snapshot=self._strategy_to_snapshot_dict(restored),
            change_summary=f"Candidate manually reverted temporary mode '{current.temporary_mode}'.",
            created_at=now_iso,
        )
        return self._repository.save_strategy(strategy=restored, version_record=version_record)

    def list_strategy_history(
        self, *, profile_id: str, owner_id: str
    ) -> list[StrategyVersionRecord]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        return self._repository.list_strategy_versions(profile_id=profile_id, owner_id=owner_id)

    def _build_context(
        self, *, profile_id: str, owner_id: str
    ) -> CandidateSearchContext:
        profile = self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        ev_summary = self._candidate_service.review_evidence_list(
            profile_id=profile.profile_id,
            owner_id=owner_id,
        )
        return build_candidate_search_context(
            profile_record=profile,
            evidence_records=ev_summary.records,
        )

    @staticmethod
    def compute_staleness(
        *,
        evaluation: StoredJobEvaluationRecord,
        context: CandidateSearchContext,
        strategy: OpportunityStrategyRecord,
        job: DiscoveredJobRecord,
    ) -> tuple[bool, list[str]]:
        reasons: list[str] = []
        if evaluation.profile_version != context.profile_version:
            reasons.append(
                f"Profile updated (evaluated on v{evaluation.profile_version}, current v{context.profile_version})."
            )
        elif evaluation.candidate_context_fingerprint != context.context_fingerprint:
            reasons.append("Candidate evidence trust status changed since last evaluation.")
        if evaluation.strategy_version != strategy.version:
            reasons.append(
                f"Opportunity Strategy changed (evaluated on v{evaluation.strategy_version}, current v{strategy.version})."
            )
        if evaluation.job_content_fingerprint != job.content_fingerprint:
            reasons.append("Discovered job listing content changed since last evaluation.")
        return (bool(reasons), reasons)

    def _hydrate_view(
        self,
        *,
        evaluation: StoredJobEvaluationRecord,
        job: DiscoveredJobRecord,
        context: CandidateSearchContext,
        strategy: OpportunityStrategyRecord,
        all_feedback: list[OpportunityFeedbackRecord],
    ) -> EvaluatedOpportunityView:
        is_stale, stale_reasons = self.compute_staleness(
            evaluation=evaluation,
            context=context,
            strategy=strategy,
            job=job,
        )
        job_feedback = [fb for fb in all_feedback if fb.job_id == job.job_id]
        active_feedback = [fb for fb in job_feedback if fb.is_active]
        return EvaluatedOpportunityView(
            evaluation=evaluation,
            job=job,
            is_stale=is_stale,
            stale_reasons=stale_reasons,
            active_feedback=active_feedback,
            feedback_history=job_feedback,
        )

    def evaluate_single_job(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
    ) -> EvaluatedOpportunityView:
        context = self._build_context(profile_id=profile_id, owner_id=owner_id)
        strategy = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        job, _ = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
        all_feedback = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        existing = self._repository.get_evaluation(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )

        result = self._engine.evaluate_job(
            context=context,
            strategy=strategy,
            job=job,
            feedback_records=[fb for fb in all_feedback if fb.is_active],
        )
        now_iso = self._now_iso()
        stored = StoredJobEvaluationRecord(
            evaluation_id=existing.evaluation_id if existing else str(uuid.uuid4()),
            owner_id=owner_id,
            profile_id=profile_id,
            job_id=job.job_id,
            strategy_id=strategy.strategy_id,
            profile_version=context.profile_version,
            strategy_version=strategy.version,
            job_content_fingerprint=job.content_fingerprint,
            candidate_context_fingerprint=context.context_fingerprint,
            category=result.category,
            composite_score=result.composite_score,
            base_score=result.base_score,
            feedback_adjustment=result.feedback_adjustment,
            result=result,
            evaluated_at=existing.evaluated_at if existing else now_iso,
            updated_at=now_iso,
        )
        self._repository.upsert_evaluation(evaluation=stored)
        return self._hydrate_view(
            evaluation=stored,
            job=job,
            context=context,
            strategy=strategy,
            all_feedback=all_feedback,
        )

    def evaluate_jobs_batch(
        self,
        *,
        profile_id: str,
        owner_id: str,
        stale_only: bool = False,
        job_ids: list[str] | None = None,
    ) -> BatchEvaluationSummary:
        context = self._build_context(profile_id=profile_id, owner_id=owner_id)
        strategy = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        if job_ids is not None:
            requested = set(job_ids)
            jobs = [j for j in jobs if j.job_id in requested]

        existing_map = {
            e.job_id: e
            for e in self._repository.list_evaluations(owner_id=owner_id, profile_id=profile_id)
        }
        all_feedback = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        active_feedback = [fb for fb in all_feedback if fb.is_active]

        evaluated_views: list[EvaluatedOpportunityView] = []
        evaluated_count = 0
        skipped_fresh_count = 0
        counts: dict[str, int] = {
            "strong_match": 0,
            "adjacent_opportunity": 0,
            "flexible_opportunity": 0,
            "stretch_opportunity": 0,
            "not_suitable": 0,
        }

        now_iso = self._now_iso()
        for job in jobs:
            existing = existing_map.get(job.job_id)
            if stale_only and existing is not None:
                is_stale, _ = self.compute_staleness(
                    evaluation=existing, context=context, strategy=strategy, job=job
                )
                if not is_stale:
                    skipped_fresh_count += 1
                    view = self._hydrate_view(
                        evaluation=existing,
                        job=job,
                        context=context,
                        strategy=strategy,
                        all_feedback=all_feedback,
                    )
                    evaluated_views.append(view)
                    counts[existing.category] = counts.get(existing.category, 0) + 1
                    continue

            result = self._engine.evaluate_job(
                context=context,
                strategy=strategy,
                job=job,
                feedback_records=active_feedback,
            )
            stored = StoredJobEvaluationRecord(
                evaluation_id=existing.evaluation_id if existing else str(uuid.uuid4()),
                owner_id=owner_id,
                profile_id=profile_id,
                job_id=job.job_id,
                strategy_id=strategy.strategy_id,
                profile_version=context.profile_version,
                strategy_version=strategy.version,
                job_content_fingerprint=job.content_fingerprint,
                candidate_context_fingerprint=context.context_fingerprint,
                category=result.category,
                composite_score=result.composite_score,
                base_score=result.base_score,
                feedback_adjustment=result.feedback_adjustment,
                result=result,
                evaluated_at=existing.evaluated_at if existing else now_iso,
                updated_at=now_iso,
            )
            self._repository.upsert_evaluation(evaluation=stored)
            evaluated_count += 1
            counts[stored.category] = counts.get(stored.category, 0) + 1
            evaluated_views.append(
                self._hydrate_view(
                    evaluation=stored,
                    job=job,
                    context=context,
                    strategy=strategy,
                    all_feedback=all_feedback,
                )
            )

        evaluated_views.sort(
            key=lambda v: (
                v.evaluation.category == "not_suitable",
                -v.evaluation.composite_score,
                v.job.title,
            )
        )
        return BatchEvaluationSummary(
            profile_id=profile_id,
            strategy_version=strategy.version,
            evaluated_count=evaluated_count,
            skipped_fresh_count=skipped_fresh_count,
            category_counts=counts,
            opportunities=evaluated_views,
        )

    def list_opportunities(
        self,
        *,
        profile_id: str,
        owner_id: str,
        category: OpportunityCategory | None = None,
        include_unsuitable: bool = False,
        stale_only: bool = False,
    ) -> tuple[OpportunityStrategyRecord, dict[str, int], int, list[EvaluatedOpportunityView]]:
        context = self._build_context(profile_id=profile_id, owner_id=owner_id)
        strategy = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        jobs_by_id = {
            j.job_id: j for j in self._discovery_service.list_jobs(owner_id=owner_id)
        }
        evaluations = self._repository.list_evaluations(owner_id=owner_id, profile_id=profile_id)
        all_feedback = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )

        counts: dict[str, int] = {
            "strong_match": 0,
            "adjacent_opportunity": 0,
            "flexible_opportunity": 0,
            "stretch_opportunity": 0,
            "not_suitable": 0,
        }
        stale_count = 0
        views: list[EvaluatedOpportunityView] = []

        for ev in evaluations:
            job = jobs_by_id.get(ev.job_id)
            if job is None:
                continue
            counts[ev.category] = counts.get(ev.category, 0) + 1
            view = self._hydrate_view(
                evaluation=ev,
                job=job,
                context=context,
                strategy=strategy,
                all_feedback=all_feedback,
            )
            if view.is_stale:
                stale_count += 1

            if category is not None and ev.category != category:
                continue
            if category is None and not include_unsuitable and ev.category == "not_suitable":
                continue
            if stale_only and not view.is_stale:
                continue
            views.append(view)

        return (strategy, counts, stale_count, views)

    def get_opportunity_detail(
        self, *, profile_id: str, job_id: str, owner_id: str
    ) -> EvaluatedOpportunityView:
        context = self._build_context(profile_id=profile_id, owner_id=owner_id)
        strategy = self.get_or_init_strategy(profile_id=profile_id, owner_id=owner_id)
        job, _ = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
        ev = self._repository.get_evaluation(
            owner_id=owner_id, profile_id=profile_id, job_id=job_id
        )
        if ev is None:
            raise ResourceNotFoundError(
                f"Evaluation for job '{job_id}' and profile '{profile_id}' was not found."
            )
        all_feedback = self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=False
        )
        return self._hydrate_view(
            evaluation=ev,
            job=job,
            context=context,
            strategy=strategy,
            all_feedback=all_feedback,
        )

    def record_feedback(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        feedback_type: FeedbackType,
        note: str | None = None,
    ) -> tuple[OpportunityFeedbackRecord, EvaluatedOpportunityView]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        job, _ = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
        now_iso = self._now_iso()
        feedback = OpportunityFeedbackRecord(
            feedback_id=str(uuid.uuid4()),
            owner_id=owner_id,
            profile_id=profile_id,
            job_id=job_id,
            feedback_type=feedback_type,
            note=note.strip() if note and note.strip() else None,
            job_title_snapshot=job.title,
            employer_name_snapshot=job.employer_name,
            is_active=True,
            reversed_at=None,
            created_at=now_iso,
            updated_at=now_iso,
        )
        self._repository.create_feedback(feedback=feedback)
        updated_view = self.evaluate_single_job(
            profile_id=profile_id, job_id=job_id, owner_id=owner_id
        )
        return (feedback, updated_view)

    def reverse_feedback(
        self, *, profile_id: str, feedback_id: str, owner_id: str
    ) -> tuple[OpportunityFeedbackRecord, EvaluatedOpportunityView]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        existing = self._repository.get_feedback(owner_id=owner_id, feedback_id=feedback_id)
        if existing is None or existing.profile_id != profile_id:
            raise ResourceNotFoundError(f"Feedback record '{feedback_id}' was not found.")
        updated_fb = self._repository.reverse_feedback(
            owner_id=owner_id, feedback_id=feedback_id, reversed_at=self._now_iso()
        )
        assert updated_fb is not None
        updated_view = self.evaluate_single_job(
            profile_id=profile_id, job_id=existing.job_id, owner_id=owner_id
        )
        return (updated_fb, updated_view)

    def list_profile_feedback(
        self, *, profile_id: str, owner_id: str, active_only: bool = False
    ) -> list[OpportunityFeedbackRecord]:
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        return self._repository.list_feedback(
            owner_id=owner_id, profile_id=profile_id, active_only=active_only
        )
