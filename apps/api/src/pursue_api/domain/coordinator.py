"""Minimal in-process Career Coordinator connecting PURSUE career intelligence stages.

Sequences existing local-first domain services cleanly without duplicating business logic
or introducing external queues, multi-agent frameworks, or automatic submissions:

Discovery -> Employer Identity Resolution -> Public Employer Research ->
Vacancy Verification -> Candidate Relevance -> Opportunity Decisions (Action Queue)
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.decision_service import (
    HydratedDecisionView,
    OpportunityDecisionService,
)
from pursue_api.domain.discovery import CrawlRunRecord, DiscoveredJobRecord
from pursue_api.domain.discovery_service import DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.relevance_service import RelevanceService

logger = logging.getLogger("pursue_api.domain.coordinator")


class DiscoveryPipelineSummary(BaseModel):
    """Structured summary of an autonomous post-discovery orchestration run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str | None = None
    owner_id: str
    source_id: str | None = None
    status: Literal[
        "completed",
        "partial_failure",
        "skipped_failed_crawl",
        "skipped_no_changes",
        "skipped_duplicate",
    ]
    affected_job_ids: list[str] = Field(default_factory=list)
    employers_resolved: int = 0
    employers_researched: int = 0
    employers_skipped_fresh: int = 0
    employers_failed: int = 0
    vacancies_verified: int = 0
    vacancies_failed: int = 0
    profiles_processed: int = 0
    decisions_evaluated: int = 0
    decisions_skipped_fresh: int = 0
    profiles_failed: int = 0
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    started_at: str
    finished_at: str


class ProfileWorkflowSummary(BaseModel):
    """Structured summary of a profile/strategy or Action Queue decision refresh."""

    model_config = ConfigDict(extra="forbid")

    owner_id: str
    profile_id: str
    reason: str
    status: Literal["completed", "partial_failure", "skipped_no_jobs", "failed"]
    vacancies_verified: int = 0
    vacancies_failed: int = 0
    decisions_evaluated: int = 0
    decisions_skipped_fresh: int = 0
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    started_at: str
    finished_at: str


class OpportunityRefreshResult(BaseModel):
    """Result returned after explicitly refreshing a single opportunity pipeline."""

    model_config = ConfigDict(extra="forbid")

    profile_id: str
    job_id: str
    owner_id: str
    employer_researched: bool
    vacancy_verified: bool
    decision_recomputed: bool = True
    pursuit_classification: str
    recommended_action: str
    priority_score: float
    warnings: list[str] = Field(default_factory=list)


class CoordinatorStatusSummary(BaseModel):
    """Lightweight diagnostic summary of recent in-process coordinator runs."""

    model_config = ConfigDict(extra="forbid")

    processed_crawl_run_count: int
    recent_discovery_runs: list[DiscoveryPipelineSummary] = Field(default_factory=list)
    recent_profile_runs: list[ProfileWorkflowSummary] = Field(default_factory=list)


class CareerCoordinator:
    """In-process coordinator sequencing PURSUE's existing domain services."""

    def __init__(
        self,
        *,
        candidate_service: CandidateProfileService,
        discovery_service: DiscoveryService,
        employer_service: EmployerIntelligenceService,
        relevance_service: RelevanceService,
        decision_service: OpportunityDecisionService,
        max_concurrent_research: int = 3,
    ) -> None:
        self._candidate_service = candidate_service
        self._discovery_service = discovery_service
        self._employer_service = employer_service
        self._relevance_service = relevance_service
        self._decision_service = decision_service
        self._research_semaphore = asyncio.Semaphore(max(1, max_concurrent_research))

        self._state_lock = asyncio.Lock()
        self._processed_crawl_runs: set[str] = set()
        self._crawl_run_locks: dict[str, asyncio.Lock] = {}
        self._profile_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._employer_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._recent_discovery: deque[DiscoveryPipelineSummary] = deque(maxlen=25)
        self._recent_profile: deque[ProfileWorkflowSummary] = deque(maxlen=25)
        self._workflow_engine: Any | None = None
        self._durable_mode: bool = False

    def set_workflow_engine(self, engine: Any, *, durable_mode: bool = True) -> None:
        """Attach durable workflow engine (used in hosted_postgres mode)."""
        self._workflow_engine = engine
        self._durable_mode = durable_mode

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    async def _get_crawl_run_lock(self, run_id: str) -> asyncio.Lock:
        async with self._state_lock:
            lock = self._crawl_run_locks.get(run_id)
            if lock is None:
                lock = asyncio.Lock()
                self._crawl_run_locks[run_id] = lock
            return lock

    async def _get_profile_lock(self, owner_id: str, profile_id: str) -> asyncio.Lock:
        key = (owner_id, profile_id)
        async with self._state_lock:
            lock = self._profile_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._profile_locks[key] = lock
            return lock

    async def _get_employer_lock(self, owner_id: str, employer_id: str) -> asyncio.Lock:
        key = (owner_id, employer_id)
        async with self._state_lock:
            lock = self._employer_locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._employer_locks[key] = lock
            return lock

    async def _record_discovery_summary(
        self, summary: DiscoveryPipelineSummary
    ) -> DiscoveryPipelineSummary:
        async with self._state_lock:
            self._recent_discovery.appendleft(summary)
        return summary

    async def _record_profile_summary(
        self, summary: ProfileWorkflowSummary
    ) -> ProfileWorkflowSummary:
        async with self._state_lock:
            self._recent_profile.appendleft(summary)
        return summary

    def get_status(self, *, owner_id: str) -> CoordinatorStatusSummary:
        """Return owner-scoped diagnostic summaries for recent coordinator runs."""
        return CoordinatorStatusSummary(
            processed_crawl_run_count=len(self._processed_crawl_runs),
            recent_discovery_runs=[
                s for s in self._recent_discovery if s.owner_id == owner_id
            ],
            recent_profile_runs=[
                s for s in self._recent_profile if s.owner_id == owner_id
            ],
        )

    def _find_missing_decision_job_ids(
        self, *, owner_id: str, jobs: list[DiscoveredJobRecord]
    ) -> list[str]:
        """Identify jobs that lack an evaluated decision for any profile of `owner_id`."""
        if not jobs:
            return []
        profiles = self._candidate_service.list_profiles(owner_id=owner_id)
        if not profiles:
            return []
        all_job_ids = [j.job_id for j in jobs]
        missing: set[str] = set()
        for profile in profiles:
            _, _, _, views = self._decision_service.list_decisions(
                profile_id=profile.profile_id,
                owner_id=owner_id,
                include_do_not_pursue=True,
            )
            evaluated_ids = {v.decision.job_id for v in views}
            for jid in all_job_ids:
                if jid not in evaluated_ids:
                    missing.add(jid)
        return [jid for jid in all_job_ids if jid in missing]

    async def _research_stale_employers(
        self,
        *,
        owner_id: str,
        target_job_ids: set[str],
        force_refresh: bool = False,
    ) -> tuple[int, int, int, list[str], list[str]]:
        """Research stale employers linked to `target_job_ids` with failure isolation."""
        employer_views = self._employer_service.list_employers(owner_id=owner_id)
        stale_targets: list[str] = []
        skipped_fresh = 0

        for view in employer_views:
            linked_ids = {j.job_id for j in view.linked_jobs}
            if target_job_ids and not (linked_ids & target_job_ids):
                continue
            if not force_refresh and not view.is_stale:
                skipped_fresh += 1
                continue
            stale_targets.append(view.employer.employer_id)

        if not stale_targets:
            return (0, skipped_fresh, 0, [], [])

        async def _research_one(emp_id: str) -> tuple[str, list[str], str | None]:
            emp_lock = await self._get_employer_lock(owner_id, emp_id)
            async with emp_lock:
                async with self._research_semaphore:
                    try:
                        detail = await self._employer_service.research_employer(
                            employer_id=emp_id,
                            owner_id=owner_id,
                            force_refresh=force_refresh,
                        )
                        latest_run = detail.research_runs[0] if detail.research_runs else None
                        if latest_run and latest_run.status == "skipped_fresh":
                            return ("skipped_fresh", [], None)
                        run_warnings = list(latest_run.warnings) if latest_run else []
                        return ("researched", run_warnings, None)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning(
                            "Employer research failed during coordinated workflow; continuing pipeline.",
                            extra={"employer_id": emp_id, "error_type": type(exc).__name__},
                        )
                        return ("failed", [], f"Employer '{emp_id}' research failed ({type(exc).__name__}).")

        outcomes = await asyncio.gather(*(_research_one(eid) for eid in stale_targets))
        researched = 0
        failed = 0
        warnings: list[str] = []
        errors: list[str] = []
        for outcome, item_warnings, item_error in outcomes:
            if outcome == "researched":
                researched += 1
            elif outcome == "skipped_fresh":
                skipped_fresh += 1
            else:
                failed += 1
            warnings.extend(item_warnings)
            if item_error:
                errors.append(item_error)

        return (researched, skipped_fresh, failed, warnings, errors)

    async def _verify_vacancies(
        self,
        *,
        owner_id: str,
        job_ids: list[str],
        check_urls: bool,
        only_if_unverified_or_expired: bool = False,
    ) -> tuple[int, int, list[str]]:
        """Verify vacancy status/URLs for `job_ids` outside DB locks with failure isolation."""
        if not job_ids:
            return (0, 0, [])

        async def _verify_one(job_id: str) -> tuple[bool, str | None]:
            try:
                job, _ = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)
                is_expired = job.status == "expired"
                if only_if_unverified_or_expired:
                    cred = self._employer_service.get_job_credibility(
                        job_id=job_id, owner_id=owner_id
                    )
                    already_expired_verified = (
                        is_expired and cred.latest_verification.status == "expired"
                    )
                    already_fresh_active = (
                        not is_expired
                        and cred.latest_verification.application_url_valid is not None
                        and cred.latest_verification.status != "stale"
                    )
                    if already_expired_verified or already_fresh_active:
                        return (False, None)

                async with self._research_semaphore:
                    await self._employer_service.verify_job_vacancy(
                        job_id=job_id,
                        owner_id=owner_id,
                        check_url=(check_urls and not is_expired),
                    )
                return (True, None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Vacancy verification failed during coordinated workflow; continuing.",
                    extra={"job_id": job_id, "error_type": type(exc).__name__},
                )
                return (False, f"Vacancy verification failed for job '{job_id}' ({type(exc).__name__}).")

        results = await asyncio.gather(*(_verify_one(jid) for jid in job_ids))
        verified = sum(1 for did_verify, _ in results if did_verify)
        errors = [err for _, err in results if err is not None]
        return (verified, len(errors), errors)

    async def on_discovery_completed(
        self,
        *,
        owner_id: str,
        crawl_run: CrawlRunRecord | None = None,
        source_id: str | None = None,
        check_vacancy_urls: bool = False,
    ) -> DiscoveryPipelineSummary:
        """Run Employer Intelligence -> Vacancy Verification -> Relevance -> Decisions after crawl."""
        started_at = self._now_iso()
        effective_source_id = source_id or (crawl_run.source_id if crawl_run else None)
        run_id = crawl_run.run_id if crawl_run else None

        if crawl_run is not None and crawl_run.status != "succeeded":
            return await self._record_discovery_summary(
                DiscoveryPipelineSummary(
                    run_id=run_id,
                    owner_id=owner_id,
                    source_id=effective_source_id,
                    status="skipped_failed_crawl",
                    warnings=[
                        f"Skipped downstream workflow because crawl status is '{crawl_run.status}'."
                    ],
                    started_at=started_at,
                    finished_at=self._now_iso(),
                )
            )

        if self._durable_mode and self._workflow_engine is not None:
            idem_key = (
                self._workflow_engine.build_post_discovery_idempotency_key(run_id)
                if run_id is not None
                else f"manual_post_discovery:{owner_id}:{effective_source_id or 'all'}:{uuid.uuid4()}"
            )
            wf = self._workflow_engine.enqueue(
                owner_id=owner_id,
                profile_id=None,
                workflow_kind="post_discovery_pipeline",
                idempotency_key=idem_key,
                trigger_type=(
                    "scheduled"
                    if (crawl_run is not None and crawl_run.trigger_type == "scheduled")
                    else "manual"
                ),
                input_refs={
                    "source_id": effective_source_id,
                    "crawl_run_id": run_id,
                    "check_vacancy_urls": check_vacancy_urls,
                },
            )
            if wf.deduplicated:
                return await self._record_discovery_summary(
                    DiscoveryPipelineSummary(
                        run_id=run_id,
                        owner_id=owner_id,
                        source_id=effective_source_id,
                        status="skipped_duplicate",
                        warnings=[
                            f"Durable workflow '{wf.workflow_id}' already handles crawl run '{run_id}'."
                        ],
                        started_at=started_at,
                        finished_at=self._now_iso(),
                    )
                )
            exec_res = await self._workflow_engine.process_workflow_by_id(
                workflow_id=wf.workflow_id, owner_id=owner_id
            )
            wf_final = exec_res.workflow or wf
            rs = wf_final.result_summary or {}
            emp_sum = rs.get("employer_resolution_research", {})
            vac_sum = rs.get("vacancy_verification", {})
            dec_sum = rs.get("opportunity_decisions", {})
            wf_warnings = list(rs.get("warnings", []))
            wf_errors = (
                [wf_final.last_error_message]
                if wf_final.last_error_message
                else []
            )
            return await self._record_discovery_summary(
                DiscoveryPipelineSummary(
                    run_id=run_id,
                    owner_id=owner_id,
                    source_id=effective_source_id,
                    status=(
                        "partial_failure"
                        if (wf_final.status in ("failed", "dead_lettered", "retrying") or rs.get("partial_failure"))
                        else "completed"
                    ),
                    affected_job_ids=[],
                    employers_resolved=int(emp_sum.get("employers_resolved", 0)),
                    employers_researched=int(emp_sum.get("employers_researched", 0)),
                    employers_skipped_fresh=int(emp_sum.get("employers_skipped_fresh", 0)),
                    employers_failed=int(emp_sum.get("employers_failed", 0)),
                    vacancies_verified=int(vac_sum.get("vacancies_verified", 0)),
                    vacancies_failed=int(vac_sum.get("vacancies_failed", 0)),
                    profiles_processed=int(dec_sum.get("profiles_processed", 0)),
                    decisions_evaluated=int(dec_sum.get("decisions_evaluated", 0)),
                    decisions_skipped_fresh=int(dec_sum.get("decisions_skipped_fresh", 0)),
                    profiles_failed=int(dec_sum.get("profiles_failed", 0)),
                    warnings=wf_warnings,
                    errors=wf_errors,
                    started_at=wf_final.started_at or started_at,
                    finished_at=wf_final.completed_at or self._now_iso(),
                )
            )

        run_lock = (
            await self._get_crawl_run_lock(run_id) if run_id is not None else asyncio.Lock()
        )
        async with run_lock:
            if run_id is not None and run_id in self._processed_crawl_runs:
                return await self._record_discovery_summary(
                    DiscoveryPipelineSummary(
                        run_id=run_id,
                        owner_id=owner_id,
                        source_id=effective_source_id,
                        status="skipped_duplicate",
                        warnings=[
                            f"Crawl run '{run_id}' was already processed; skipped duplicate orchestration."
                        ],
                        started_at=started_at,
                        finished_at=self._now_iso(),
                    )
                )

            warnings: list[str] = []
            errors: list[str] = []
            has_delta_changes = True

            if crawl_run is not None:
                affected_job_ids = self._discovery_service.list_changed_job_ids_for_run(
                    crawl_run_id=crawl_run.run_id,
                    owner_id=owner_id,
                )
                if not affected_job_ids:
                    has_delta_changes = False
                    scoped_jobs = self._discovery_service.list_jobs(
                        owner_id=owner_id,
                        source_id=effective_source_id,
                    )
                    missing_ids = self._find_missing_decision_job_ids(
                        owner_id=owner_id, jobs=scoped_jobs
                    )
                    if not missing_ids:
                        self._processed_crawl_runs.add(crawl_run.run_id)
                        return await self._record_discovery_summary(
                            DiscoveryPipelineSummary(
                                run_id=run_id,
                                owner_id=owner_id,
                                source_id=effective_source_id,
                                status="skipped_no_changes",
                                warnings=[
                                    "No new, updated, reposted, or expired jobs detected; preserved fresh intelligence."
                                ],
                                started_at=started_at,
                                finished_at=self._now_iso(),
                            )
                        )
                    affected_job_ids = missing_ids
            else:
                scoped_jobs = self._discovery_service.list_jobs(
                    owner_id=owner_id,
                    source_id=effective_source_id,
                )
                affected_job_ids = [j.job_id for j in scoped_jobs]
                if not affected_job_ids:
                    return await self._record_discovery_summary(
                        DiscoveryPipelineSummary(
                            run_id=None,
                            owner_id=owner_id,
                            source_id=effective_source_id,
                            status="skipped_no_changes",
                            warnings=["No discovered jobs available for owner scope."],
                            started_at=started_at,
                            finished_at=self._now_iso(),
                        )
                    )

            employers_resolved = 0
            try:
                resolved_list, _ = self._employer_service.resolve_employers_from_discovery(
                    owner_id=owner_id
                )
                employers_resolved = len(resolved_list)
            except Exception as exc:
                logger.warning(
                    "Employer identity resolution failed; continuing workflow.",
                    extra={"owner_id": owner_id, "error_type": type(exc).__name__},
                )
                errors.append(f"Employer resolution failed ({type(exc).__name__}).")

            if has_delta_changes or crawl_run is None:
                (
                    employers_researched,
                    employers_skipped_fresh,
                    employers_failed,
                    res_warnings,
                    res_errors,
                ) = await self._research_stale_employers(
                    owner_id=owner_id,
                    target_job_ids=set(affected_job_ids),
                    force_refresh=False,
                )
                warnings.extend(res_warnings)
                errors.extend(res_errors)

                (
                    vacancies_verified,
                    vacancies_failed,
                    vac_errors,
                ) = await self._verify_vacancies(
                    owner_id=owner_id,
                    job_ids=affected_job_ids,
                    check_urls=check_vacancy_urls,
                    only_if_unverified_or_expired=(crawl_run is None),
                )
                errors.extend(vac_errors)
            else:
                # Self-healing recovery when crawl delta was empty but profile decisions were missing.
                employers_researched = 0
                employers_skipped_fresh = 0
                employers_failed = 0
                vacancies_verified = 0
                vacancies_failed = 0

            profiles = self._candidate_service.list_profiles(owner_id=owner_id)
            profiles_processed = 0
            decisions_evaluated = 0
            decisions_skipped_fresh = 0
            profiles_failed = 0

            for profile in profiles:
                prof_lock = await self._get_profile_lock(owner_id, profile.profile_id)
                async with prof_lock:
                    try:
                        batch = self._decision_service.refresh_decisions_batch(
                            profile_id=profile.profile_id,
                            owner_id=owner_id,
                            stale_only=True,
                            force_refresh=False,
                            job_ids=affected_job_ids,
                        )
                        profiles_processed += 1
                        decisions_evaluated += batch.evaluated_count
                        decisions_skipped_fresh += batch.skipped_fresh_count
                    except Exception as exc:
                        profiles_failed += 1
                        logger.warning(
                            "Decision refresh failed for profile during discovery workflow.",
                            extra={
                                "profile_id": profile.profile_id,
                                "error_type": type(exc).__name__,
                            },
                        )
                        errors.append(
                            f"Profile '{profile.profile_id}' decision refresh failed ({type(exc).__name__})."
                        )

            if run_id is not None:
                self._processed_crawl_runs.add(run_id)

            final_status: Literal["completed", "partial_failure"] = (
                "partial_failure" if errors else "completed"
            )
            summary = DiscoveryPipelineSummary(
                run_id=run_id,
                owner_id=owner_id,
                source_id=effective_source_id,
                status=final_status,
                affected_job_ids=affected_job_ids,
                employers_resolved=employers_resolved,
                employers_researched=employers_researched,
                employers_skipped_fresh=employers_skipped_fresh,
                employers_failed=employers_failed,
                vacancies_verified=vacancies_verified,
                vacancies_failed=vacancies_failed,
                profiles_processed=profiles_processed,
                decisions_evaluated=decisions_evaluated,
                decisions_skipped_fresh=decisions_skipped_fresh,
                profiles_failed=profiles_failed,
                warnings=warnings,
                errors=errors,
                started_at=started_at,
                finished_at=self._now_iso(),
            )
            logger.info(
                "Coordinated post-discovery pipeline completed.",
                extra={
                    "owner_id": owner_id,
                    "run_id": run_id,
                    "status": final_status,
                    "affected_jobs": len(affected_job_ids),
                    "decisions_evaluated": decisions_evaluated,
                },
            )
            return await self._record_discovery_summary(summary)

    async def on_profile_or_strategy_updated(
        self,
        *,
        profile_id: str,
        owner_id: str,
        reason: str = "profile_or_strategy_updated",
        force_refresh: bool = False,
    ) -> ProfileWorkflowSummary:
        """Refresh relevance & pursuit decisions immediately after profile/strategy updates."""
        started_at = self._now_iso()
        if self._durable_mode and self._workflow_engine is not None:
            self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
            wf = self._workflow_engine.enqueue(
                owner_id=owner_id,
                profile_id=profile_id,
                workflow_kind="action_queue_refresh",
                idempotency_key=f"action_queue:{profile_id}:{reason}:{uuid.uuid4()}",
                trigger_type="manual",
                input_refs={
                    "profile_id": profile_id,
                    "reason": reason,
                    "force_refresh": force_refresh,
                    "verify_vacancies": False,
                    "check_vacancy_urls": False,
                },
            )
            exec_res = await self._workflow_engine.process_workflow_by_id(
                workflow_id=wf.workflow_id, owner_id=owner_id
            )
            wf_final = exec_res.workflow or wf
            rs = wf_final.result_summary or {}
            aq_sum = rs.get("action_queue_refresh", {})
            return await self._record_profile_summary(
                ProfileWorkflowSummary(
                    owner_id=owner_id,
                    profile_id=profile_id,
                    reason=reason,
                    status="failed" if wf_final.status in ("failed", "dead_lettered") else "completed",
                    decisions_evaluated=int(aq_sum.get("decisions_evaluated", 0)),
                    decisions_skipped_fresh=int(aq_sum.get("decisions_skipped_fresh", 0)),
                    warnings=list(rs.get("warnings", [])),
                    errors=[wf_final.last_error_message] if wf_final.last_error_message else [],
                    started_at=wf_final.started_at or started_at,
                    finished_at=wf_final.completed_at or self._now_iso(),
                )
            )
        prof_lock = await self._get_profile_lock(owner_id, profile_id)
        async with prof_lock:
            self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
            jobs = self._discovery_service.list_jobs(owner_id=owner_id)
            if not jobs:
                return await self._record_profile_summary(
                    ProfileWorkflowSummary(
                        owner_id=owner_id,
                        profile_id=profile_id,
                        reason=reason,
                        status="skipped_no_jobs",
                        started_at=started_at,
                        finished_at=self._now_iso(),
                    )
                )

            try:
                batch = self._decision_service.refresh_decisions_batch(
                    profile_id=profile_id,
                    owner_id=owner_id,
                    stale_only=not force_refresh,
                    force_refresh=force_refresh,
                )
                summary = ProfileWorkflowSummary(
                    owner_id=owner_id,
                    profile_id=profile_id,
                    reason=reason,
                    status="completed",
                    decisions_evaluated=batch.evaluated_count,
                    decisions_skipped_fresh=batch.skipped_fresh_count,
                    started_at=started_at,
                    finished_at=self._now_iso(),
                )
                logger.info(
                    "Refreshed Action Queue after profile/strategy update.",
                    extra={
                        "profile_id": profile_id,
                        "reason": reason,
                        "evaluated": batch.evaluated_count,
                        "skipped_fresh": batch.skipped_fresh_count,
                    },
                )
                return await self._record_profile_summary(summary)
            except Exception as exc:
                logger.warning(
                    "Profile/strategy decision refresh failed.",
                    extra={
                        "profile_id": profile_id,
                        "reason": reason,
                        "error_type": type(exc).__name__,
                    },
                )
                return await self._record_profile_summary(
                    ProfileWorkflowSummary(
                        owner_id=owner_id,
                        profile_id=profile_id,
                        reason=reason,
                        status="failed",
                        errors=[f"Decision refresh failed ({type(exc).__name__})."],
                        started_at=started_at,
                        finished_at=self._now_iso(),
                    )
                )

    async def refresh_action_queue(
        self,
        *,
        profile_id: str,
        owner_id: str,
        force_refresh: bool = False,
        verify_vacancies: bool = True,
        check_vacancy_urls: bool = False,
    ) -> ProfileWorkflowSummary:
        """Explicitly refresh employer resolution, stale vacancies, relevance, and Action Queue."""
        started_at = self._now_iso()
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        jobs = self._discovery_service.list_jobs(owner_id=owner_id)
        if not jobs:
            return await self._record_profile_summary(
                ProfileWorkflowSummary(
                    owner_id=owner_id,
                    profile_id=profile_id,
                    reason="explicit_action_queue_refresh",
                    status="skipped_no_jobs",
                    started_at=started_at,
                    finished_at=self._now_iso(),
                )
            )

        if self._durable_mode and self._workflow_engine is not None:
            wf = self._workflow_engine.enqueue(
                owner_id=owner_id,
                profile_id=profile_id,
                workflow_kind="action_queue_refresh",
                idempotency_key=f"explicit_action_queue:{profile_id}:{uuid.uuid4()}",
                trigger_type="manual",
                input_refs={
                    "profile_id": profile_id,
                    "reason": "explicit_action_queue_refresh",
                    "force_refresh": force_refresh,
                    "verify_vacancies": verify_vacancies,
                    "check_vacancy_urls": check_vacancy_urls,
                },
            )
            exec_res = await self._workflow_engine.process_workflow_by_id(
                workflow_id=wf.workflow_id, owner_id=owner_id
            )
            wf_final = exec_res.workflow or wf
            rs = wf_final.result_summary or {}
            vac_sum = rs.get("vacancy_verification", {})
            aq_sum = rs.get("action_queue_refresh", {})
            wf_warnings = list(rs.get("warnings", []))
            wf_errors = [wf_final.last_error_message] if wf_final.last_error_message else []
            return await self._record_profile_summary(
                ProfileWorkflowSummary(
                    owner_id=owner_id,
                    profile_id=profile_id,
                    reason="explicit_action_queue_refresh",
                    status=(
                        "failed"
                        if wf_final.status in ("failed", "dead_lettered")
                        else ("partial_failure" if rs.get("partial_failure") else "completed")
                    ),
                    vacancies_verified=int(vac_sum.get("vacancies_verified", 0)),
                    vacancies_failed=int(vac_sum.get("vacancies_failed", 0)),
                    decisions_evaluated=int(aq_sum.get("decisions_evaluated", 0)),
                    decisions_skipped_fresh=int(aq_sum.get("decisions_skipped_fresh", 0)),
                    warnings=wf_warnings,
                    errors=wf_errors,
                    started_at=wf_final.started_at or started_at,
                    finished_at=wf_final.completed_at or self._now_iso(),
                )
            )

        warnings: list[str] = []
        errors: list[str] = []
        vacancies_verified = 0
        vacancies_failed = 0

        try:
            self._employer_service.resolve_employers_from_discovery(owner_id=owner_id)
        except Exception as exc:
            errors.append(f"Employer resolution failed ({type(exc).__name__}).")

        if verify_vacancies:
            job_ids = [j.job_id for j in jobs]
            _, _, _, emp_warn, emp_err = await self._research_stale_employers(
                owner_id=owner_id,
                target_job_ids=set(job_ids),
                force_refresh=force_refresh,
            )
            warnings.extend(emp_warn)
            errors.extend(emp_err)

            vacancies_verified, vacancies_failed, vac_errors = await self._verify_vacancies(
                owner_id=owner_id,
                job_ids=job_ids,
                check_urls=check_vacancy_urls,
                only_if_unverified_or_expired=not force_refresh,
            )
            errors.extend(vac_errors)

        prof_lock = await self._get_profile_lock(owner_id, profile_id)
        async with prof_lock:
            batch = self._decision_service.refresh_decisions_batch(
                profile_id=profile_id,
                owner_id=owner_id,
                stale_only=not force_refresh,
                force_refresh=force_refresh,
            )

        status: Literal["completed", "partial_failure"] = (
            "partial_failure" if errors else "completed"
        )
        return await self._record_profile_summary(
            ProfileWorkflowSummary(
                owner_id=owner_id,
                profile_id=profile_id,
                reason="explicit_action_queue_refresh",
                status=status,
                vacancies_verified=vacancies_verified,
                vacancies_failed=vacancies_failed,
                decisions_evaluated=batch.evaluated_count,
                decisions_skipped_fresh=batch.skipped_fresh_count,
                warnings=warnings,
                errors=errors,
                started_at=started_at,
                finished_at=self._now_iso(),
            )
        )

    async def refresh_opportunity(
        self,
        *,
        profile_id: str,
        job_id: str,
        owner_id: str,
        research_employer: bool = True,
        verify_vacancy: bool = True,
        check_vacancy_url: bool = True,
        force_refresh: bool = False,
    ) -> tuple[HydratedDecisionView, OpportunityRefreshResult]:
        """Explicitly refresh one opportunity end-to-end (employer -> vacancy -> relevance -> decision)."""
        self._candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)
        job, _ = self._discovery_service.get_job(job_id=job_id, owner_id=owner_id)

        if self._durable_mode and self._workflow_engine is not None and research_employer:
            wf = self._workflow_engine.enqueue(
                owner_id=owner_id,
                profile_id=profile_id,
                workflow_kind="opportunity_refresh",
                idempotency_key=self._workflow_engine.build_opportunity_refresh_idempotency_key(
                    profile_id, job_id, nonce=str(uuid.uuid4())
                ),
                trigger_type="manual",
                input_refs={
                    "profile_id": profile_id,
                    "job_id": job_id,
                    "verify_vacancies": verify_vacancy,
                    "check_vacancy_urls": check_vacancy_url,
                    "force_refresh": force_refresh,
                },
            )
            exec_res = await self._workflow_engine.process_workflow_by_id(
                workflow_id=wf.workflow_id, owner_id=owner_id
            )
            wf_final = exec_res.workflow or wf
            view = self._decision_service.evaluate_single_decision(
                profile_id=profile_id,
                job_id=job_id,
                owner_id=owner_id,
                force_refresh=False,
            )
            rs = wf_final.result_summary or {}
            vac_sum = rs.get("vacancy_verification", {})
            dec_sum = rs.get("opportunity_decisions", {})
            summary = OpportunityRefreshResult(
                profile_id=profile_id,
                job_id=job_id,
                owner_id=owner_id,
                employer_researched=True,
                vacancy_verified=bool(int(vac_sum.get("vacancies_verified", 0)) > 0),
                decision_recomputed=bool(int(dec_sum.get("decisions_evaluated", 0)) > 0),
                pursuit_classification=view.decision.pursuit_classification,
                recommended_action=view.decision.recommended_action,
                priority_score=view.decision.priority_score,
                warnings=list(rs.get("warnings", [])),
            )
            return (view, summary)

        warnings: list[str] = []
        employer_researched = False
        vacancy_verified = False

        try:
            self._employer_service.resolve_employers_from_discovery(owner_id=owner_id)
        except Exception as exc:
            warnings.append(f"Employer resolution warning ({type(exc).__name__}).")

        cred_view = self._employer_service.get_job_credibility(job_id=job_id, owner_id=owner_id)
        if research_employer and cred_view.employer is not None:
            emp_id = cred_view.employer.employer_id
            emp_lock = await self._get_employer_lock(owner_id, emp_id)
            async with emp_lock:
                try:
                    detail = await self._employer_service.research_employer(
                        employer_id=emp_id,
                        owner_id=owner_id,
                        force_refresh=force_refresh,
                    )
                    latest_run = detail.research_runs[0] if detail.research_runs else None
                    employer_researched = not (latest_run and latest_run.status == "skipped_fresh")
                except Exception as exc:
                    warnings.append(f"Employer research warning ({type(exc).__name__}).")

        if verify_vacancy:
            try:
                async with self._research_semaphore:
                    await self._employer_service.verify_job_vacancy(
                        job_id=job_id,
                        owner_id=owner_id,
                        check_url=(check_vacancy_url and job.status != "expired"),
                    )
                vacancy_verified = True
            except Exception as exc:
                warnings.append(f"Vacancy verification warning ({type(exc).__name__}).")

        prof_lock = await self._get_profile_lock(owner_id, profile_id)
        async with prof_lock:
            view = self._decision_service.evaluate_single_decision(
                profile_id=profile_id,
                job_id=job_id,
                owner_id=owner_id,
                force_refresh=force_refresh,
            )

        summary = OpportunityRefreshResult(
            profile_id=profile_id,
            job_id=job_id,
            owner_id=owner_id,
            employer_researched=employer_researched,
            vacancy_verified=vacancy_verified,
            pursuit_classification=view.decision.pursuit_classification,
            recommended_action=view.decision.recommended_action,
            priority_score=view.decision.priority_score,
            warnings=warnings,
        )
        return (view, summary)
