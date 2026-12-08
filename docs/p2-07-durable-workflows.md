# P2-07 — Durable Workflows & Background Processing

## 1. Purpose & Architectural Summary

P2-07 replaces volatile in-process background orchestration in PURSUE's hosted Vercel + PostgreSQL 16 runtime with a **provider-neutral, restart-safe durable workflow engine** backed directly by PostgreSQL transactional claims (`FOR UPDATE SKIP LOCKED`) and Vercel Cron triggers — without deploying a separate always-on worker service and while preserving local SQLite/SQLCipher `CareerCoordinator` and `DiscoveryScheduler` behavior intact.

No separate Vercel Queue SDK is installed in `apps/api/requirements-hosted.txt`; the hosted modular monolith (`vercel.json`) therefore uses PostgreSQL 16 as the durable queue and checkpoint store via `PostgresWorkflowRepository` (`apps/api/src/pursue_api/persistence/postgres_repos/workflow_repository.py`) behind the provider-neutral `WorkflowRepository` & `WorkflowBackend` contracts.

---

## 2. Failure & Recovery Points Addressed

Prior to P2-07, hosted serverless execution suffered from five in-memory fragility points in `CareerCoordinator` (`domain/coordinator.py`) and `DiscoveryService` / `DiscoveryScheduler` (`domain/discovery_service.py`):

1. **Volatile crawl deduplication (`_processed_crawl_runs: set[str]`)**: Lost on function cold-start/restart; duplicate webhooks or retries could re-run downstream evaluation. Now replaced by partial unique index `uq_workflow_runs_active_or_done_idempotency` on `(tenant_id, idempotency_key)` where `status IN ('pending', 'running', 'retrying', 'completed')`.
2. **Volatile concurrency locks (`_in_flight_sources`, `_crawl_run_locks`, `_profile_locks`, `_employer_locks`)**: Only guarded single-process async memory, not concurrent serverless invocations. Now enforced across processes via `SELECT ... FOR UPDATE SKIP LOCKED`, short transactional lease tokens (`lease_token`), heartbeat extensions, and fencing checks on every checkpoint write.
3. **Volatile scheduler loop (`DiscoveryScheduler._task`)**: Disabled in hosted mode (`main.py`); due discovery sources had no hosted execution path. Now triggered periodically via authenticated Vercel Cron `/api/v1/workflows/cron/tick` querying Zone A + subscription due times through constrained `SECURITY DEFINER` function `pub_list_due_discovery_sources`.
4. **No mid-pipeline crash resume**: A failure during `employer_resolution_research` or `vacancy_verification` forced restarting from crawl/scratch. Now each stage (`discovery_crawl`, `job_observation`, `employer_resolution_research`, `vacancy_verification`, `relevance_evaluation`, `opportunity_decisions`, `action_queue_refresh`) checkpoints to `workflow_steps`; retries and expired-lease recoveries skip `completed`/`skipped` steps cleanly without repeating finished work.
5. **Transient error recovery & dead-lettering**: Transient errors (`SourceFetchError`, `TimeoutError`, `OSError`) now transition to `retrying` with bounded exponential backoff + jitter (`next_retry_at`) and transition to `dead_lettered` when `attempt_count >= max_attempts`; non-retryable errors (`ConsentRequiredError`, `DomainValidationError`, `UnsafeSourceURLError`) fail immediately without retrying.

---

## 3. Database Schema & Tenant Isolation (`0008_durable_workflows`)

### Zone B Tenant-Owned Tables (`ENABLE` + `FORCE ROW LEVEL SECURITY`)
Added in PostgreSQL migration `0008_durable_workflows` (revising `0007_durable_consent`) and mirrored in SQLite migration v11 `0011_durable_workflows`:

- **`workflow_runs`**: Stores workflow run metadata (`id`, `tenant_id`, `profile_id`, `workflow_kind`, `idempotency_key`, `trigger_type`, `status`, `current_step`, `attempt_count`, `max_attempts`, `next_retry_at`, `lease_owner`, `lease_token`, `lease_expires_at`, `heartbeat_at`, `last_error_category`, `last_error_message`, `input_refs_json`, `result_summary_json`, `cancel_requested`, timestamps).
- **`workflow_steps`**: Stores per-step checkpoints (`id`, `tenant_id`, `workflow_id`, `step_name`, `step_order`, `status`, `attempt_count`, `lease_token`, `lease_expires_at`, `last_error_category`, `last_error_message`, `output_summary_json`, timestamps) with composite foreign key `(tenant_id, workflow_id)` referencing `workflow_runs(tenant_id, id)`.

### Payload Hygiene & Redaction
- `validate_workflow_input_refs()` permits only scalar UUID references and boolean/scalar flags (`source_id`, `crawl_run_id`, `profile_id`, `job_id`, `reason`, `verify_vacancies`, `check_vacancy_urls`, `force_refresh`, `require_ai_consent_purpose`). Candidate PII, resume text, prompts, and credentials are strictly rejected.
- `sanitize_workflow_error_message()` strips URLs, Bearer tokens, API keys (`AIza...`, `sk-...`), and stack traces before persisting errors.

### Constrained Cron Dispatchers (`SECURITY DEFINER`)
Because interactive `pursue_app` sessions operate under `FORCE ROW LEVEL SECURITY`, background cron ticks use two strictly scoped, read-only `SECURITY DEFINER` PostgreSQL helper functions (owned by migration role `pursue_admin`, pinned `SET search_path = public, pg_temp`, revoked from `PUBLIC`, granted strictly to `pursue_app`):

1. `pub_list_due_discovery_sources(p_now TIMESTAMPTZ, p_limit INTEGER)` — returns non-PII `(tenant_id, source_id, poll_interval_seconds, last_run_at)` for active tenants whose enabled subscribed sources are due.
2. `pub_list_claimable_workflow_tenants(p_now TIMESTAMPTZ, p_limit INTEGER)` — returns non-PII `(workflow_id, tenant_id)` pairs that are due (`pending`/`retrying` with elapsed `next_retry_at`) or abandoned (`running` with expired `lease_expires_at`).

For each returned `tenant_id`, `DurableWorkflowEngine` constructs a verified `TrustedTenantPrincipal.from_trusted_uuid(tenant_id, actor_id="system:workflow_runner", auth_source="worker_job")` and executes claims and step checkpoints inside `tenant_transaction(principal)` under full `FORCE RLS`.

---

## 4. Transaction Boundaries & Concurrency Guarantees

- **Zero DB locks held across network I/O**: `claim_next_workflow` acquires `FOR UPDATE SKIP LOCKED`, updates `status = 'running'`, assigns a new `lease_token`, sets `lease_expires_at`, and commits immediately. External HTTP fetches (ATS boards, official career pages, employer research, vacancy link checks) run cleanly outside PostgreSQL transactions.
- **Split-brain lease fencing**: Every step update (`mark_step_started`, `mark_step_completed`, `complete_workflow`, `fail_or_schedule_retry`, `renew_lease`) checks `WHERE id = %s AND tenant_id = %s AND lease_token = %s` so an old stalled worker cannot overwrite state after another worker reclaims an expired lease.
- **Runtime P2-06 Consent Enforcement**: When a workflow step declares an AI consent purpose (`require_ai_consent_purpose`), `DurableWorkflowEngine` re-evaluates `AIConsentService.evaluate_operation_consent(...)` right before execution — failing closed (`consent_required`, non-retryable) if consent was revoked or expired between enqueue and execution.

---

## 5. API Surface & Vercel Cron Integration

| Endpoint | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /api/v1/workflows` | User session / local bearer | List tenant's workflow runs & step checkpoints |
| `GET /api/v1/workflows/{id}` | User session / local bearer | Inspect single workflow run & step outputs |
| `POST /api/v1/workflows/discovery/enqueue` | User session / local bearer | Enqueue durable discovery + intelligence workflow with optional `idempotency_key` |
| `POST /api/v1/workflows/{id}/retry` | User session / local bearer | Retry failed/dead-lettered/cancelled workflow without repeating completed steps |
| `POST /api/v1/workflows/{id}/resume` | User session / local bearer | Advance pending, retrying, or lease-expired workflow immediately |
| `POST /api/v1/workflows/{id}/cancel` | User session / local bearer | Cancel pending/retrying run or signal cooperative cancellation on running run |
| `GET` / `POST /api/v1/workflows/cron/tick` | `Authorization: Bearer <CRON_SECRET \| PURSUE_CRON_SECRET>` | Vercel Cron tick (bounded batch & step budget); fails closed `401` when secret is unset/wrong |

`vercel.json` configures Vercel Cron for `/api/v1/workflows/cron/tick` with `"0 6 * * *"` (compatible with Vercel Hobby & Pro; Pro deployments can increase cadence to `"*/15 * * * *"`).

---

## 6. Frontend Visibility & Local Mode Preservation

- **Command Center (`CommandCenterView.tsx`)**: Replaced the deferred P2-07 placeholder notice with live persisted workflow status counts, latest workflow state, and quick Retry controls for failed/dead-lettered runs.
- **Discovery & Sources (`DiscoveryPanel.tsx`)**: Added the **Durable Workflow Pipelines** panel displaying step-by-step progress (`discovery_crawl → job_observation → employer_resolution_research → vacancy_verification → relevance_evaluation → opportunity_decisions`), retry schedules, sanitized error messages, and Retry / Run Now / Cancel actions.
- **Local Mode**: SQLite/SQLCipher deployments retain the existing local `DiscoveryScheduler` background loop and `CareerCoordinator` direct orchestration while also gaining unified `/api/v1/workflows` tracking via `SQLCipherWorkflowRepository`.

---

## 7. Automated Verification Scope & Production Notes

- **Backend & PostgreSQL 16**: Exercised in `tests/test_durable_workflows.py` and `tests/test_postgres_foundation.py` against ephemeral Docker `postgres:16-alpine` (migrations `0001`–`0008` downgrade/upgrade verification, `FORCE RLS` check across all 29 Zone B tables, concurrent `FOR UPDATE SKIP LOCKED` claims, mid-pipeline crash recovery without re-executing completed steps, expired lease takeover, dead-letter & retry, concurrent cron ticks & fail-closed secret auth, cross-tenant RLS isolation, consent revocation between enqueue & execution, and local SQLite regression).
- **Web Tests & Build**: Verified TypeScript contracts, `api-client.ts` workflow endpoints, `tsc --noEmit`, and Next.js production build.
- **Production Vercel Verification Note**: Live Vercel Pro cron cadence (`*/15 * * * *`), managed `CRON_SECRET` environment configuration, and Neon pooler latency should be confirmed in the target Vercel deployment environment.
