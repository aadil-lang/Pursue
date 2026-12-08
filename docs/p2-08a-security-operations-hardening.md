# P2-08A — Pre-Deployment Security & Operations Hardening

> **Assessment Date:** 2026-12-06  
> **Scope Boundary:** Code-level security, lifecycle, dependency, and operational hardening executed locally & in ephemeral Docker containers (`postgres:16-alpine` + `chrislusf/seaweedfs`). No Vercel account changes, git pushes, live deploys, or paid cloud provisioning were performed.

---

## 1. Hosted Dependency Audit & Bundle Readiness

### Changes Implemented
- Updated [requirements-hosted.txt](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt) to explicitly pin both optional Cloud KMS client SDK dependencies while excluding desktop-only libraries (`sqlcipher3`, `keyring`):
  - Added `boto3>=1.35.0,<2.0.0` (for `AWSKMSProvider` when `PURSUE_KMS_PROVIDER=aws_kms`).
  - Added `google-auth>=2.35.0,<3.0.0` (explicitly pinning `GCPCloudKMSProvider`'s direct auth dependency rather than relying on transitive resolution through `google-genai`).
- Updated [gcp_kms.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/gcp_kms.py) to import `google.auth` lazily inside `_get_access_token()`, raising a structured `ConfigurationError` only if `gcp_kms` is selected without `google-auth` installed (matching [aws_kms.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/aws_kms.py)).
- Unconfigured KMS (`none`) or missing packages no longer risk import-time startup failures for unused providers.

### Verification & Footprint Check (Python 3.12.7)
- **Measured Current Hosted Footprint (excl. `sqlcipher3`, `keyring`, `pytest`, `jsonschema`, `websockets`):** `138.08 MB` across `.venv/Lib/site-packages` (expected total with `boto3` + `botocore` added during Vercel Linux install remains comfortably below Vercel Python's **500 MB** uncompressed limit).
- **Clean Hosted-Mode Startup Check (`PURSUE_RUNTIME_MODE=vercel_staging`, `PURSUE_ENV=production`):** [vercel_app.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/vercel_app.py) and [main.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py) imported and initialized cleanly with zero `sqlcipher3`/`keyring` dependency.

---

## 2. Distributed API Rate Limiting Architecture

Implemented in [rate_limit.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/rate_limit.py), PostgreSQL migration [0009_security_ops_hardening.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_migrations/versions/0009_security_ops_hardening.py), and middleware in [main.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py):

- **Shared Serverless Storage Backend (PostgreSQL Atomic Counters):**
  - `PostgresRateLimitBackend` invokes constrained `SECURITY DEFINER` function `pub_consume_rate_limit(p_bucket_key, p_endpoint_class, p_window_seconds, p_limit, p_now)` operating on `api_rate_limits` (`FORCE ROW LEVEL SECURITY` owned by migration role; direct table access revoked from `PUBLIC` and `pursue_app`).
  - Counter state is shared across all concurrent serverless FastAPI instances without requiring a separate Redis instance initially. When provisioning at higher traffic scale, `RateLimitBackend` supports swapping in Redis/Upstash cleanly without rewriting middleware.
- **Endpoint Classes & Configurable Defaults ([config.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py)):**
  - `auth` (`/api/v1/auth/*` except `/session`, plus `/api/v1/account/*`): default `30` requests / `300s` (`PURSUE_RATE_LIMIT_AUTH_LIMIT`).
  - `ai_generation` (`POST /api/v1/ai/*` and `POST /*/ai/*`): default `20` requests / `600s` (`PURSUE_RATE_LIMIT_AI_LIMIT`).
  - `documents` (`/api/v1/documents`, `/api/v1/documents/*`, `/api/v1/resumes/extract`): default `40` requests / `300s` (`PURSUE_RATE_LIMIT_DOCUMENTS_LIMIT`).
  - `workflows` (`POST /api/v1/workflows*`, manual crawls, discovery/action-queue refresh): default `30` requests / `300s` (`PURSUE_RATE_LIMIT_WORKFLOWS_LIMIT`).
- **Keying & Privacy Safeguards:**
  - Authenticated endpoints key strictly by verified `TrustedTenantPrincipal.tenant_id` (`t:{tenant_id}:{class}`); client-supplied `X-Owner-ID` headers are ignored.
  - Pre-auth endpoints extract leftmost `X-Vercel-Forwarded-For` / `X-Forwarded-For` (when `trust_proxy_headers=True`) and hash IPs via keyed `HMAC-SHA256` (`ip:{hmac_digest}:{class}`). Plaintext client IPs are never stored.
- **Response & Fail-Safe Semantics:**
  - Quota exceedance returns standard HTTP `429 Too Many Requests` (`rate_limit_exceeded`) with `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, and `X-RateLimit-Reset`.
  - Backend outage in `hosted_postgres` fails closed (`503 rate_limit_backend_unavailable`) when `rate_limit_fail_closed_in_hosted=True` and **never silently falls back to process-local memory**.
  - Local SQLite mode uses `InMemoryRateLimitBackend` cleanly.

---

## 3. Authenticated Tenant Account Deletion Lifecycle

Implemented in [account_deletion.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/account_deletion.py), [routes/account.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/api/routes/account.py), [AccountDeletionCard.tsx](file:///c:/Projects/Pursue/apps/web/src/components/AccountDeletionCard.tsx), and [SettingsRouteView.tsx](file:///c:/Projects/Pursue/apps/web/src/components/SettingsRouteView.tsx):

1. **Confirmation & Reauthentication Guard:** Requires exact phrase `"DELETE MY ACCOUNT"` and verifies server-side hosted session age (`<= account_deletion_reauth_max_age_seconds`, default `900s`), failing closed with `401 reauthentication_required` if the OIDC session is stale.
2. **Inventory & Minimal Non-PII Ledger (`account_deletion_jobs`):** Derives `tenant_id` strictly from `TrustedTenantPrincipal`, collects tenant private keys (`v1/stg/{tenant_id}/`, `v1/enc/{tenant_id}/`, `v1/dl/{tenant_id}/` + `document_assets`), and records only opaque deletion state keyed by `SHA-256(tenant_id)`.
3. **Stepwise Durable Execution (`workflow_kind='account_deletion'`):**
   - `revoke_sessions`: Atomically marks `tenants.status = 'deleting'`, revokes active `auth_sessions`, and revokes active `tenant_memberships` via `auth_mark_tenant_deleting`.
   - `revoke_keys`: Calls `TenantKeyManager.revoke_tenant_keys(principal, destroy_wrapped_material=True)` to crypto-shred all DEKs (`wrapped_dek = NULL`).
   - `delete_storage_objects`: Deletes staging, encrypted, and ephemeral keys via `ObjectStorageProvider.delete_object`. On partial/transient failure, persists only remaining failed keys in `pending_object_keys_json` (`status = 'partial_failure'`) and retries safely without purging DB ownership early.
   - `purge_tenant_records`: Runs only after all storage objects succeed. Executes `auth_finalize_tenant_deletion(tenant_id, now)`, removing all `auth_sessions`, `tenant_memberships`, Zone B cascaded tenant tables (profiles, evidence, documents, exports, applications, interviews, consent, workflows), orphaned `users`/`user_external_identities`, and `tenants`, while setting `account_deletion_jobs.tenant_id = NULL` (`records_purged = TRUE`).
4. **Preserved Shared Intelligence:** Zone A `public_discovery_sources`, `public_jobs`, `public_employers`, and related shared catalog tables are never deleted.

### Data Retention & Backup Limitations Disclosure
Deleting active database rows does **not** instantaneously purge managed database point-in-time recovery (PITR) backups/WAL snapshots (e.g., Neon branch history) or audit/safety logs previously retained by external AI providers (`Gemini`). Both the API response (`backup_retention_disclosure`) and Settings UI state this limitation explicitly.

---

## 4. Durable Retention & Cleanup Design

Implemented in [cleanup.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/cleanup.py), PostgreSQL `0009_security_ops_hardening` helpers, and [workflows.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/workflows.py):

- Integrated directly into P2-07 (`maintenance_cleanup` workflow steps + `run_cron_tick` / `POST /api/v1/workflows/cleanup/run` authenticated by `CRON_SECRET`):
  1. `cleanup_expired_sessions`: Batch-deletes expired/revoked `auth_sessions`, expired `oidc_auth_states`, and expired `api_rate_limits` (`retention_session_grace_seconds`, default `86400s`).
  2. `cleanup_preview_tokens`: Purges expired/consumed `ai_preview_tokens` past `retention_preview_token_grace_seconds` (default `3600s`).
  3. `cleanup_abandoned_uploads`: Expires ONLY unverified `upload_state='pending_upload'` rows (`verified_at IS NULL AND encrypted_object_key IS NULL`) past `retention_pending_upload_grace_seconds` (`3600s`) and deletes their staging objects; separately clears expired `ephemeral_download_key` temporary download objects without touching verified/processed documents.
  4. `cleanup_ephemeral_objects`: Scans `v1/stg/` and `v1/dl/` prefixes via `ObjectStorageProvider.list_objects` (`list_objects` added to [base.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/base.py), [s3.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/s3.py), and [local.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/local.py)) to remove true orphan objects older than `retention_staging_orphan_age_seconds` (`7200s`).
  5. `cleanup_deletion_retries`: Advances interrupted `account_deletion_jobs` awaiting external object-storage cleanup via `pub_list_pending_deletion_tenants`.
- Consent and authentication audit tables (`ai_consent_events`, `auth_audit_events`) remain preserved until tenant deletion.

---

## 5. Vercel Scheduling Decision (Hobby Plan Constraint)

Current Vercel team `aadil-langs-projects` operates on the **Hobby** plan, which caps built-in Vercel Cron jobs to once daily (`"0 6 * * *"` in [vercel.json](file:///c:/Projects/Pursue/vercel.json)):

| Option | Operational Cost | Reliability & Ops Overhead | Security Profile | Discovery & Cleanup Latency |
| :--- | :--- | :--- | :--- | :--- |
| **1. Keep Daily Vercel Cron (`0 6 * * *`)** | **\$0** (included in Hobby) | Native Vercel trigger; zero extra external infrastructure | Built-in `CRON_SECRET` Bearer verification | Up to **24h** discovery & retention latency (acceptable only for gated closed pilot) |
| **2. Upgrade to Vercel Pro + `*/15 * * * *` Cron** *(Recommended for Beta / Production)* | Vercel Pro subscription | Native Vercel scheduling, longer Fluid Compute execution budgets, and Vercel WAF/Firewall rate rules | Built-in `CRON_SECRET` Bearer auth + native WAF edge protection | **<= 15m** discovery & cleanup latency |
| **3. External Authenticated Scheduler (e.g., GitHub Actions / Cloud Scheduler) calling `GET/POST /api/v1/workflows/cron/tick`** | Low/Free Tier | Requires external secret rotation & runner uptime monitoring; GitHub cron triggers can jitter | Must safeguard `CRON_SECRET` in external runner + TLS Bearer verification | **5m–15m** configurable polling without Vercel Pro upgrade |

**Recommendation:** Retain Option 1 (`"0 6 * * *"`) safely during un-onboarded staging verification with zero account mutations now; adopt **Option 2 (Vercel Pro + `*/15 * * * *` Cron)** before live user onboarding (or Option 3 temporarily only if Pro is deferred during closed QA). No plan or scheduler changes were made in P2-08A.

---

## 6. Exact Verification Results (All Executed After Final Edits)

- **Backend Full Regression + Real Docker PostgreSQL 16 + Docker SeaweedFS S3 (`apps/api/.venv/Scripts/python.exe -m pytest -c apps/api/pyproject.toml apps/api/tests tests -v`):**
  - **`153 passed, 0 failed, 0 skipped`** (`173.24s`), including [test_security_ops_hardening.py](file:///c:/Projects/Pursue/apps/api/tests/test_security_ops_hardening.py), [test_durable_workflows.py](file:///c:/Projects/Pursue/apps/api/tests/test_durable_workflows.py), [test_postgres_foundation.py](file:///c:/Projects/Pursue/apps/api/tests/test_postgres_foundation.py) (`0001`–`0009` migrations & **30** Zone B `FORCE RLS` tables + `api_rate_limits`), and all Phase 1 / Phase 2 suites.
  - Note: Cloud KMS calls remain exercised against `LocalKMSEmulator` and mocked `AWSKMSProvider`/`GCPCloudKMSProvider` clients; object storage uses real SigV4 HTTP against Docker SeaweedFS S3; Gemini remains stubbed in tests.
- **Hosted-Mode Import Check (`PURSUE_RUNTIME_MODE=vercel_staging`, Python 3.12.7):** Exited **`0`** (`{'python': '3.12.7', 'routes': 20}`); clean `requirements-hosted.txt` audit verified without `sqlcipher3`/`keyring`.
- **Frontend Tests (`npm --workspace=@pursue/web run test`):** **`25 passed, 0 failed`**, including Settings `AccountDeletionCard` and CSRF clearing coverage.
- **TypeScript & Production Build (`npm run typecheck:web` & `npm run build:web`):** Both exited **`0`**.

---

## 7. Remaining Live Cloud Provisioning Gates

Before transitioning P2-08 from **NO-GO** to **GO**:
1. Provision Neon PostgreSQL (`PURSUE_POSTGRES_MIGRATION_DSN` + pooled `PURSUE_POSTGRES_DSN`) and run Alembic head (`0009_security_ops_hardening`).
2. Provision OIDC Identity Provider (`Auth0` / `Clerk` / `Google`) + two synthetic candidate accounts (`PURSUE_OIDC_*`, `PURSUE_SESSION_COOKIE_SECRET`).
3. Provision real AWS KMS or GCP Cloud KMS key + least-privilege credentials (`PURSUE_KMS_PROVIDER`, `PURSUE_KMS_KEY_ID`).
4. Provision private AWS S3 or Cloudflare R2 bucket (`Block Public Access`, TLS-only bucket policy, exact CORS origin, `PURSUE_OBJECT_STORAGE_*`).
5. Set live staging `PURSUE_GEMINI_API_KEY` and `CRON_SECRET`, commit & push changes to GitHub staging branch, and execute all P2-08 live end-to-end & failure-injection checks.
