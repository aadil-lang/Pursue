# P2-08 — Live Hosted Integration & Production Readiness Report

> **Assessment Date:** 2026-12-06  
> **Release Recommendation:** **NO-GO (Blocked on Live Cloud Provisioning, Staging Code Deployment, & Live End-to-End Verification)**  
> **Scope Disclosure:** This document strictly separates **live cloud observations**, **Docker-backed integration tests**, and **mocked/emulated tests**. Nothing in this report claims live cloud verification where live services are not yet provisioned or exercised.

---

## 1. Executive Summary & Explicit Decision

| Dimension | Current State | Verdict |
| :--- | :--- | :--- |
| **Application Codebase (`P2-01` – `P2-07`, `Stage F0` – `F2`)** | Implemented locally in working tree (`apps/api`, `apps/web`, `packages/contracts`); passes full local + Docker test suites (`148/148` pytest, `24/24` web unit tests, `tsc --noEmit`, `next build`) | **Ready for Staging Deploy** (subject to `boto3` dependency check if `aws_kms` is selected) |
| **Vercel Staging Deployment (`pursue-staging`)** | Deployed at older `P2-00` baseline commit (`0513948` on `main` / `b6cae83` on `p2-00-preview`) with only `PURSUE_RUNTIME_MODE` & `PURSUE_ENV` configured | **Blocked (Stale Code & Missing Env Vars)** |
| **Managed PostgreSQL + Pooler (Neon)** | Not provisioned or connected on Vercel team (`No databases connected`) | **Blocked (Unprovisioned Live)** |
| **OIDC Identity Provider** | No provider selected/configured (`PURSUE_OIDC_*` and test accounts not provisioned) | **Blocked (Unprovisioned Live)** |
| **Real Cloud KMS (`AWS KMS` / `GCP Cloud KMS`)** | Not provisioned (`PURSUE_KMS_PROVIDER`, `PURSUE_KMS_KEY_ID`, and cloud IAM credentials absent) | **Blocked (Unprovisioned Live)** |
| **Real Private Object Storage (`AWS S3` / `Cloudflare R2`)** | Not provisioned (no bucket, endpoint, bucket policy, CORS rule, or credentials configured) | **Blocked (Unprovisioned Live)** |
| **Live Google Gemini API** | No live key configured on staging (`PURSUE_GEMINI_API_KEY` absent); live requests not yet executed | **Blocked (Unverified Live)** |
| **Vercel Cron & Bounded Execution Limits** | Account on `Hobby` plan (max once-daily cron); no `CRON_SECRET` set and no schedules active in Observability | **Blocked (Plan Limit + Unverified Live)** |

**Go/No-Go Decision:** **NO-GO.** Candidate onboarding must remain disabled until all external providers are provisioned, latest `P2-01`–`P2-07` code is pushed and migrated onto managed PostgreSQL, every live browser/API/failure-injection test passes, and the identified code/operational blockers below are resolved.

---

## 2. Live Infrastructure Inventory vs. Target Topology

### Observed Live Vercel State (Inspected in Signed-In Chrome Session)
- **Account / Team Scope:** `aadil-lang` / `aadil-langs-projects` (**Plan: `Hobby`**)
- **GitHub Repository:** `https://github.com/aadil-lang/Pursue` (latest local commit on disk: `0513948` plus uncommitted `P2-01`–`P2-07` & `Stage F0`–`F2` changes)
- **Existing Vercel Projects Linked to `aadil-lang/Pursue`:**
  1. `pursue-staging` (`prj_aruO40rfJIIw86Rra00DwPs4ZePp`) — `https://pursue-staging.vercel.app/` (`Ready` on `0513948` / `b6cae83`)
  2. `pursue-staging67` (`prj_anTzDSO9hf6AUidQ5oE3qqneSN1Q`) — `https://pursue-staging67.vercel.app/` (`Ready` on `b6cae83`)
  3. `web` (`prj_ZrwnD8tpFiAh89rvZk9FVz3rPen3`) — `https://web-steel-rho-70.vercel.app/` (`Ready` on `0513948`)
- **Configured Env Vars (`pursue-staging`):** Only `PURSUE_RUNTIME_MODE` and `PURSUE_ENV` (`Production and Preview`).
- **Vercel Integrations & Storage:** `No Integrations Installed`; zero databases or object stores attached to any project or team store.
- **Vercel Schedules / Cron:** `Observability -> Schedules` is unconfigured/onboarding only; **Hobby plan** enforces once-daily cron maximum (`vercel.json` specifies `"0 6 * * *"` on `/api/v1/workflows/cron/tick`).

### Recommended Production Topology (Target)
- **Hosting:** Single Vercel Project (`Vercel Services` per [vercel.json](file:///c:/Projects/Pursue/vercel.json)) routing `/health` & `/api/(.*)` to FastAPI (`apps/api/src/pursue_api/vercel_app.py`) and `/(.*)` to Next.js (`apps/web`), upgraded to **Vercel Pro** if >1/day discovery cron frequency (`*/15 * * * *`) or Vercel Firewall rate limiting is required.
- **PostgreSQL:** Neon (via Vercel Marketplace or standalone Neon) with two distinct DSNs:
  - `PURSUE_POSTGRES_MIGRATION_DSN`: Direct (unpooled) admin/migration connection running Alembic `0001`–`0008` as table owner (`pursue_admin`).
  - `PURSUE_POSTGRES_DSN`: Pooled TLS (`sslmode=require`) runtime connection using least-privilege `pursue_app` (`NOSUPERUSER`, `NOBYPASSRLS`) with `PURSUE_POSTGRES_PREPARE_STATEMENTS=false`.
- **OIDC:** Dedicated Auth0 / Clerk / Google OIDC tenant with distinct Preview/Staging vs. Production applications and exact callback URLs.
- **KMS:** Dedicated AWS KMS symmetric KEK (`aws_kms`) or GCP Cloud KMS symmetric key (`gcp_kms`) with IAM scoped strictly to encrypt/decrypt using `tenant_id` AAD context.
- **Private Object Storage:** Private AWS S3 bucket or Cloudflare R2 bucket (`Block Public Access` enabled, `AES256`/`aws:kms` SSE enabled, tightly scoped browser CORS `PUT` origin).
- **External AI:** Server-managed staging/production `PURSUE_GEMINI_API_KEY` invoked strictly after P2-06 consent + P2-04 PII minimization.

---

## 3. Verification Evidence Matrix (Separated by Environment Fidelity)

### A. Verified via Real Ephemeral Docker Infrastructure (Local Host)
These tests exercised real network/protocol behavior inside ephemeral local Docker containers (`postgres:16-alpine` and `chrislusf/seaweedfs`):

| Capability Area | Test Suite / Scope | Observed Result | Notes / Distinction from Live Cloud |
| :--- | :--- | :--- | :--- |
| **PostgreSQL Schema, Roles & FORCE RLS** | [test_postgres_foundation.py](file:///c:/Projects/Pursue/apps/api/tests/test_postgres_foundation.py) (`postgres:16-alpine`) | **Passed**: Full Alembic `0001`–`0008` upgrade/downgrade cycle; `pursue_app` confirmed non-superuser & non-owner; `ENABLE` + `FORCE ROW LEVEL SECURITY` verified on **29** Zone B tables | Real PostgreSQL 16 TCP connection; does **not** test Neon serverless pooler (`PgBouncer`) transaction-mode edge cases or Neon cold-start latency |
| **Envelope Encryption & Cross-Tenant Isolation** | [test_envelope_encryption.py](file:///c:/Projects/Pursue/apps/api/tests/test_envelope_encryption.py) & [test_postgres_repositories.py](file:///c:/Projects/Pursue/apps/api/tests/test_postgres_repositories.py) | **Passed**: Tenant DEK wrap/unwrap, rotation, wrong-AAD rejection, tampering detection, key revocation fail-closed, pooled connection isolation | Real PostgreSQL 16 + `LocalKMSEmulator`; **not** real AWS KMS or GCP Cloud KMS IAM/API latency |
| **Presigned Private Uploads & Encrypted Blobs** | [test_object_storage.py](file:///c:/Projects/Pursue/apps/api/tests/test_object_storage.py) (`postgres:16-alpine` + `seaweedfs`) | **Passed**: >4.5 MB (`~4.8 MB`) presigned PUT upload, private staging verify, resume extraction, encrypted blob persistence, presigned export download, cross-tenant denial, failed validation staging cleanup | Real SigV4 HTTP PUT/GET against SeaweedFS S3 in Docker; **not** real AWS S3 / Cloudflare R2 IAM, SSE-KMS, or browser CORS enforcement |
| **Durable Consent Enforcement** | [test_durable_consent.py](file:///c:/Projects/Pursue/apps/api/tests/test_durable_consent.py) | **Passed**: Default-deny without grant, narrow purpose/tier/category scope checks, single-use preview token non-replay, grant supersession/revocation/expiry, cross-tenant RLS | Real PostgreSQL 16 + mocked `_StubGenAIModels` fake (zero real `generativelanguage.googleapis.com` requests) |
| **Durable Workflows & Cron Locking** | [test_durable_workflows.py](file:///c:/Projects/Pursue/apps/api/tests/test_durable_workflows.py) | **Passed**: 6-thread concurrent `FOR UPDATE SKIP LOCKED` claim race (single winner), lease-token fencing, mid-pipeline crash resume skipping finished steps, expired lease takeover, dead-letter + retry, cron bearer `401` fail-closed + dedup, consent revocation between enqueue & execution, cross-tenant RLS | Real PostgreSQL 16 + in-memory fake ATS adapter (`_CountingFakeAdapter`); **not** real Vercel Serverless timeout boundaries or Vercel Cron invocation |

### B. Verified via Mocked / Emulated Units & Build Tooling
- **Hosted OIDC & Sessions:** [test_hosted_auth.py](file:///c:/Projects/Pursue/apps/api/tests/test_hosted_auth.py) verified PKCE login/callback, signed `__Host-` cookie flags, CSRF double-submit + Fetch Metadata Origin checks, rotation, and revocation against mocked JWKS/token endpoints + real Docker PostgreSQL `auth_sessions` / `auth_audit_events`.
- **Full Backend Regression (`pytest -c apps/api/pyproject.toml apps/api/tests tests -v`):** **`148 passed, 0 failed, 0 skipped`** (executed 2026-12-06).
- **Web Unit Tests (`npm --workspace=@pursue/web run test`), `tsc --noEmit`, & `next build`:** **`24 passed, 0 failed`**, `typecheck:web` & `build:web` exited **`0`** (executed 2026-12-06).

### C. Genuinely Live Cloud Results (Current Status)
- **Live Cloud End-to-End Tests Executed:** **0** (aside from inspecting `aadil-lang` Vercel project state).
  - **Authentication & Tenant Isolation (Section 2):** **Not verified live** — OIDC provider and two test accounts not provisioned.
  - **Encryption & Document Storage (Section 3):** **Not verified live** — Cloud KMS & S3/R2 buckets not provisioned.
  - **Durable Consent & Gemini (Section 4):** **Not verified live** — Live Gemini API key not configured on staging.
  - **Durable Workflows & Vercel Cron (Section 5):** **Not verified live** — Latest `P2-07` commit not deployed; Cron not configured; `CRON_SECRET` unset.
  - **Complete Candidate Browser Journey (Section 6):** **Not verified live** on deployed staging (`pursue-staging` is still running `P2-00` baseline without `P2-01`–`P2-07` or `Stage F0`–`F2`).
  - **Failure Injection on Live Cloud (Section 7):** **Not verified live**.

---

## 4. Security Findings, Code Audit Gaps & Remediation Plan

Auditing the codebase and Vercel project state uncovered the following **concrete production findings** that must be tracked before go-live:

### P0 / High Severity Blockers

1. **Missing `boto3` Dependency for `aws_kms` in [requirements-hosted.txt](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt)** *(Code Finding — Observed directly)*
   - **Finding:** [aws_kms.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/aws_kms.py#L48-L57) imports `boto3` dynamically (`PURSUE_KMS_PROVIDER='aws_kms'`), yet `apps/api/requirements-hosted.txt` does **not** include `boto3` (nor `google-auth` explicitly pinned for `gcp_kms`). Selecting `aws_kms` on Vercel currently fails with `ConfigurationError("boto3 package is required...")`.
   - **Remediation:** If using AWS KMS, either implement a lightweight pure-Python AWS KMS SigV4 client using `httpx` (matching [storage/s3.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/s3.py) and keeping bundle size small) OR add `boto3` to `requirements-hosted.txt` and verify Vercel Python bundle limits. If using GCP KMS, pin `google-auth` explicitly in `requirements-hosted.txt`.

2. **Stale Staging Deployment (`0513948`) & Complete Absence of Hosted Secret Configuration** *(Live Infra Finding)*
   - **Finding:** `pursue-staging` only has `PURSUE_RUNTIME_MODE` and `PURSUE_ENV` defined (`b6cae83` / `0513948`), missing all required secrets (`PURSUE_POSTGRES_DSN`, `PURSUE_SESSION_COOKIE_SECRET`, `PURSUE_OIDC_*`, `PURSUE_KMS_*`, `PURSUE_OBJECT_STORAGE_*`, `PURSUE_GEMINI_API_KEY`, `CRON_SECRET`). Note [config.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py#L199-L333) properly fails closed at startup when these are missing in `hosted_postgres` + `production` mode.
   - **Remediation:** Push `P2-01`–`P2-07` changes to GitHub (`staging` branch), provision external providers, populate strictly separated Preview/Staging vs. Production Vercel env vars, run Alembic migrations via direct DSN (`pursue_admin`), and verify startup `/api/v1/health`.

3. **No Application-Level API Rate Limiting or Abuse Throttling** *(Code Finding — Observed via codebase scan)*
   - **Finding:** Aside from crawl adapter per-host pacing ([http_client.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/discovery/http_client.py)), FastAPI exposes no request rate-limiting middleware or per-user/IP quota protection on `/api/v1/auth/*`, `/api/v1/ai/*`, `/api/v1/documents/*`, or `/api/v1/workflows/discovery/enqueue`.
   - **Remediation:** Enable **Vercel WAF Rate Limiting rules** at the edge plus server-side sliding-window throttling (e.g., backed by Upstash Redis or DB window counters) before opening public signup.

4. **Missing Automated Account Deletion & Retention Purge Jobs** *(Code Finding — Observed via codebase scan)*
   - **Finding:** Users can delete individual profiles or documents, and validation failures clean up staging objects immediately, **but** there is no end-to-end self-service account/tenant deletion endpoint (`DELETE /api/v1/account`) or scheduled orphan staging-object / expired upload-intent / expired `auth_sessions` / old `workflow_runs` purge task.
   - **Remediation:** Implement a verified tenant cascade deletion workflow (including KMS key revocation + S3/R2 prefix purge + `tenants` cascade delete) and attach retention sweeps (`auth_sessions`, abandoned `upload_pending` `document_assets` + S3/R2 objects, expired `ai_preview_tokens`) to `/api/v1/workflows/cron/tick`.

### P1 / Operational & Platform Findings

5. **Vercel Hobby Plan Cron Cadence Restriction (`Once Daily Maximum`)** *(Live Infra Finding)*
   - **Finding:** Team `aadil-langs-projects` is currently on Vercel **Hobby**, restricting `vercel.json` `"crons"` to `"0 6 * * *"` (once per day). Automated discovery sources configured with 15-minute to 1-hour polling intervals will wait up to 24 hours on Hobby.
   - **Remediation:** Upgrade to **Vercel Pro** (enabling `*/15 * * * *` cron cadence, larger function timeouts, and Firewall rules) OR configure a trusted external authenticated cron caller with `CRON_SECRET` for staging testing.

6. **Cross-Service Secret & Preview Environment Isolation Checklist (Unverified Until Configured)**
   - Ensure separate Neon branches/databases, separate S3/R2 buckets (`pursue-staging-*` vs. `pursue-prod-*`), separate KMS keys, separate OIDC client IDs/secrets + exact redirect URIs, and separate `PURSUE_SESSION_COOKIE_SECRET` / `CRON_SECRET` values between Preview and Production scopes in Vercel Settings.
   - Ensure S3/R2 bucket policies enforce **deny non-TLS (`aws:SecureTransport=false`)**, block all public access/ACLs, restrict CORS `AllowedOrigins` to exact deployed HTTPS origins (`https://pursue-staging.vercel.app`, production domain), and restrict `AllowedMethods` to `PUT` & `GET` with minimal exposed headers.

---

## 5. Pre-Go-Live Verification Playbook (Next Actions Required)

To turn P2-08 from **NO-GO** into **GO**, execute the following sequence once staging infrastructure is provisioned:

1. **Dependency & Code Readiness:**
   - Resolve KMS dependency (`httpx` SigV4 AWS KMS client or pinned `boto3` / `google-auth` in `apps/api/requirements-hosted.txt`).
   - Add API rate-limiting protections and tenant deletion / orphan cleanup hooks.
   - Commit & push repository changes (`P2-01`–`P2-07` + `Stage F0`–`F2`) to GitHub (`staging` branch / `main`).
2. **Infrastructure Provisioning:**
   - Provision Neon Postgres (`pursue_admin` direct DSN + `pursue_app` pooled DSN); run `upgrade_postgres_head` (`0008_durable_workflows`).
   - Provision OIDC provider (with two separate synthetic candidate test accounts) and set `PURSUE_OIDC_*` + `PURSUE_SESSION_COOKIE_SECRET`.
   - Provision AWS KMS / GCP Cloud KMS KEK + least-privilege runtime credentials.
   - Provision private S3 / R2 bucket (public access blocked, SSE enabled, exact staging origin CORS) + `PURSUE_OBJECT_STORAGE_*`.
   - Set `PURSUE_GEMINI_API_KEY` and `CRON_SECRET` on Vercel Preview/Staging.
3. **Live Cloud Validation Runs (Zero Real PII):**
   - Run **Section 2** (two-account OIDC PKCE login, cookie flags, CSRF, cross-tenant denial, IdP outage error handling).
   - Run **Section 3** (>4.5 MB presigned resume upload, extraction, encrypted DB + object download, DEK rotation, key revocation, expired upload cleanup, KMS outage).
   - Run **Section 4** (live Gemini fail-closed without consent -> scoped grant -> mismatch rejection -> single-use token replay denial -> revoke blocking).
   - Run **Section 5** (manual discovery + Vercel Cron tick + dedup + checkpoint resume + dead-letter/retry + Dashboard/Discovery UI inspection).
   - Run **Section 6** (full 13-step synthetic candidate journey in desktop `1440px` and mobile `390px` viewports on live staging URL).
   - Run **Section 7** (live failure injection: Neon pool exhaustion, temporary KMS denial, S3 403/outage, Gemini 429/outage, invalid `CRON_SECRET`, workflow budget exhaustion, Vercel log inspection for PII/secret redaction).

---

## 6. Final Readiness Verdict

**Current Status:** **NO-GO for Production Candidate Onboarding.**  
Core application security controls, PostgreSQL RLS architecture, envelope encryption, durable AI consent, private object storage workflows, and durable PostgreSQL workflow orchestration are verified locally and via Docker PostgreSQL 16 + SeaweedFS (`148/148` backend tests, `24/24` web tests), **but zero live cloud integrations or live hosted end-to-end journeys have been executed yet** because staging cloud providers (`Neon`, `OIDC`, `AWS/GCP KMS`, `S3/R2`, live `Gemini`, and current `P2-07` Vercel deploy) are not yet provisioned.
