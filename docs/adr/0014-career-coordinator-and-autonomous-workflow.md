# ADR 0014: In-Process Career Coordinator & Autonomous Workflow Integration

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Tasks 1–13 implemented candidate intelligence, local-first discovery and scheduling, employer identity resolution and public research, vacancy verification, candidate relevance evaluation, opportunity decisions/Action Queue, application preparation, interview preparation, SQLCipher serialization, and local Bearer session security. Previously, however, a candidate had to trigger employer resolution, research, vacancy verification, relevance evaluation, and decision evaluation manually after crawls or profile/strategy updates.

## Decision

1. **Single In-Process `CareerCoordinator` (`apps/api/src/pursue_api/domain/coordinator.py`)**:
   - Sequences existing domain services (`EmployerIntelligenceService`, `RelevanceService`, `OpportunityDecisionService`, `CandidateProfileService`, `DiscoveryService`) without duplicating business logic, introducing LangGraph, or adding external queues/brokers/databases.
2. **Unified Discovery Trigger**:
   - `DiscoveryService.crawl_source` invokes an async post-crawl hook (`_on_crawl_completed`) once after releasing `_in_flight_sources` when `finished.status == "succeeded"`.
   - Both manual `POST /api/v1/discovery/sources/{source_id}/crawl` and `DiscoveryScheduler.run_due_sources_once` run through `crawl_source`, ensuring identical downstream behavior without duplicate execution.
3. **Profile & Strategy Triggers**:
   - Profile creation/update (`POST/PATCH /api/v1/profiles`), evidence add/review, AI suggestion apply (`POST /api/v1/ai/resumes/suggestions/apply`), and strategy / temporary-mode updates (`PUT /strategy`, `POST /strategy/revert-temporary`) immediately invoke `on_profile_or_strategy_updated(...)` for the active profile.
4. **Safety, Concurrency, and Idempotency**:
   - Per-run deduplication (`_processed_crawl_runs` + `_crawl_run_locks`), per-employer and per-profile async locks, and an `asyncio.Semaphore` bounding external public research keep repeated/concurrent triggers idempotent.
   - HTTP calls (`research_employer`, `verify_job_vacancy`) never execute inside SQLCipher transactions/locks (`RLock`).
   - Failed crawls (`status != "succeeded"`) and per-employer/per-job research errors are isolated so valid Action Queue state is preserved.
   - Zero candidate PII leaves the local boundary during discovery or employer research, and zero automatic job submissions or unsolicited Gemini calls occur.
5. **Local-Only Operational Boundary**:
   - Background scheduled crawls and autonomous refreshes run only while the PURSUE backend process is active on the candidate's machine (never on cloud servers while the machine is powered off). When reopened, `DiscoveryScheduler.is_source_due` detects elapsed intervals and recovers/runs due sources on the next scheduler tick.
