# PURSUE — Phase 2 Migration Plan (Vercel-First Hosted SaaS)

- **Scope:** Phase 1 (`Tasks 1–16`) -> Phase 2 browser-only hosted SaaS on Vercel
- **Companion Documents:**
  - [ADR-0015: Vercel-First Hosted SaaS Architecture](adr/0015-vercel-first-hosted-saas-architecture.md)
  - [Hosted System Architecture](hosted-architecture.md)
  - [Vercel Compatibility Report](vercel-compatibility-report.md)
  - [Phase 2 Infrastructure Risk & Decision Register](phase2-risk-register.md)

---

## 1. Phase 1 -> Phase 2 Component Classification

Classification reflects direct repository inspection of `apps/`, `packages/`, and `core/` modules.

| Module / Component | Classification | Rationale & Phase 2 Action |
| :--- | :--- | :--- |
| `apps/api/src/pursue_api/domain/relevance.py` | **Reusable without changes** | Pure scoring, hard-constraint checks, and relevance evaluation logic; zero SQLite/OS coupling. |
| `apps/api/src/pursue_api/domain/decisions.py` | **Reusable without changes** | Pure opportunity decision and queue ranking rules. |
| `apps/api/src/pursue_api/domain/employer_intelligence.py` | **Reusable without changes** | Pure employer dossier synthesis and confidence rules. |
| `apps/api/src/pursue_api/domain/applications.py` | **Reusable without changes** | Claim traceability validation and PDF/DOCX/Markdown renderers (`fitz`, `python-docx`). Persist generated outputs via object-storage adapter rather than local disk. |
| `apps/api/src/pursue_api/domain/interviews.py` | **Reusable without changes** | Pure interview preparation models and structuring logic. |
| `apps/api/src/pursue_api/domain/candidate.py` | **Reusable without changes** | Pydantic schemas and evidence traceability helpers (distinct from persistence-backed `CandidateProfileService`). |
| `apps/api/src/pursue_api/domain/discovery.py` | **Reusable without changes** | Discovery domain models, canonicalization rules, and `DiscoveryRepository` protocol. |
| `apps/api/src/pursue_api/integrations/discovery/adapters/ats.py`, `career_page.py`, `html_utils.py` | **Reusable without changes** | Pure HTML/JSON ATS (Greenhouse, Lever, Ashby) and career-page extraction adapters. |
| `apps/api/src/pursue_api/integrations/discovery/http_client.py`, `robots.py`, `integrations/employer_research/official_website.py` | **Reusable without changes** | Stateless SSRF-safe HTTP fetchers and `robots.txt` policy checks; optionally route outbound requests via static egress proxy if ATS IP blocking occurs. |
| `packages/contracts/src/index.ts`, `packages/contracts/schemas/*.json` | **Reusable without changes** | Shared TypeScript types and JSON schemas consumed via `transpilePackages: ["@pursue/contracts"]`. |
| `apps/api/src/pursue_api/core/exceptions.py`, `core/logging.py` (`SensitiveDataFilter`) | **Reusable without changes** | Domain exception taxonomy and JSON log redaction (`SENSITIVE_KEYS`). Add OTel/Vercel log drain export alongside existing filter. |
| `apps/api/src/pursue_api/domain/resumes.py` | **Reusable with infrastructure adapters** | Keep `pymupdf`/`python-docx` parsing and `tempfile.mkstemp()` pattern (`/tmp` works in serverless). Add object-storage download/stream intake for files >4.5 MB uploaded via presigned URLs. |
| `CandidateProfileService` (`domain/candidate.py`), `RelevanceService` (`domain/relevance_service.py`), `EmployerIntelligenceService` (`domain/employer_service.py`), `OpportunityDecisionService` (`domain/decision_service.py`), `ApplicationPreparationService` (`domain/application_service.py`), `InterviewPreparationService` (`domain/interview_service.py`) | **Reusable with infrastructure adapters** | Swap injected `SQLCipher*Repository` implementations for async PostgreSQL + KMS-encrypted repository implementations behind existing repository interfaces/protocols. |
| `apps/api/src/pursue_api/persistence/database.py` | **Reusable with infrastructure adapters** | Keep `DatabaseHealth`, `StorageKeyProvider`, and boundary abstractions; introduce `PostgresStorageBoundary` + `EnvelopeKeyProvider` implementations. |
| `apps/api/src/pursue_api/core/config.py` | **Reusable with infrastructure adapters** | Keep `PURSUE_*` settings pattern; add Postgres DSN, KMS key URI, object storage bucket/endpoint, OIDC/cookie auth issuer, Vercel Cron/Queue signing secrets, and platform Gemini API key settings. |
| `apps/api/src/pursue_api/domain/ai_suggestions.py` & `integrations/ai/*` (`AISuggestionService`, `_ConsentGrant`, `GeminiProviderAdapter`) | **Requires refactoring** | Move volatile in-memory `_ConsentGrant` tracking to durable PostgreSQL consent ledger (`ai_consent_grants`) so consent survives stateless serverless invocations; switch from OS keyring BYOK to platform Gemini key (or KMS-wrapped tenant key). |
| `apps/api/src/pursue_api/domain/coordinator.py` (`CareerCoordinator`) | **Requires refactoring** | Replace in-process locks and in-memory processed-run sets with durable Postgres idempotency markers and Vercel Workflows/Queues fan-out steps (`max 1,800s` per step). |
| `apps/api/src/pursue_api/domain/discovery_service.py` (`DiscoveryService`) | **Requires refactoring** | Separate shared/public source catalog from tenant subscriptions; change `POST .../crawl` from synchronous inline HTTP execution to enqueuing a durable crawl task (`202 Accepted`) + polling crawl status. |
| `apps/api/src/pursue_api/main.py` | **Requires refactoring** | Expose module-level `app = create_app()` for Vercel Python ASGI adapter; remove blocking startup `recover_stale_runs()` and `DiscoveryScheduler` initialization from web function `lifespan`. |
| `apps/web/src/lib/api-client.ts`, `ProfileWorkspace.tsx`, `DiscoveryPanel.tsx` | **Requires refactoring** | Remove `DEFAULT_API_BASE_URL = "http://127.0.0.1:8000"` and manual Bearer token paste UX; use relative same-origin `/api/v1/...` routes with `HttpOnly` session cookies, direct-to-object-storage presigned upload flow for resumes, async crawl polling UI, notification opt-in settings, and self-service data export/delete UI. |
| `apps/web/next.config.ts` | **Minimal refactor** | Keep `transpilePackages` and `poweredByHeader: false`; drop `NEXT_STATIC_EXPORT=true` branch (`output: "export"`) for hosted Vercel server/SSR deployment. |
| `apps/desktop/` (`src-tauri/`, `package.json`) | **Retire** | Browser-only hosted SaaS eliminates desktop shell, Tauri IPC, and local installers. |
| `apps/api/src/pursue_api/persistence/sqlite.py` (`SQLiteStorageBoundary`) & all 7 `SQLCipher*Repository` classes | **Retire** | Single-writer local SQLCipher connection + `RLock` replaced by PostgreSQL pool + Row-Level Security (RLS) + KMS envelope encryption. |
| `apps/api/src/pursue_api/persistence/keys.py` (`OSKeyringStorageKeyProvider`) | **Retire** | Local OS keyring storage key replaced by Cloud KMS DEK/KEK envelope encryption. |
| `apps/api/src/pursue_api/core/security.py` (`OSKeyringAPITokenStore`, `LocalSessionTokenManager`), `integrations/ai/credentials.py` (`OSKeyringAICredentialStore`) | **Retire** | Local bearer token and desktop keyring replaced by hosted OIDC/JWT session verification (`HttpOnly` cookies). Keep `validate_browser_origin_and_csrf` pattern adapted for hosted origins. |
| `apps/api/src/pursue_api/api/routes/profiles.py:get_owner_id` (`X-Owner-ID`) | **Retire** | Unauthenticated `X-Owner-ID` header resolution must be removed entirely; `candidate_id` derives strictly from verified server session + Postgres RLS `app.current_candidate_id`. |
| `DiscoveryScheduler` (`asyncio` in-process background loop) | **Retire** | In-process scheduler replaced by Vercel Cron dispatcher -> Vercel Queues / Workflows. |

---

## 2. Dependency-Ordered Phase 2 Migration Sequence

Each milestone is gated by strict entry/exit verification criteria and preserves Phase 1 tests during coexistence until Phase 1 SQLCipher modules are retired.

### Step P2-00: Vercel Staging Compatibility Spike (No Production Data)
- **Objective:** Prove the `apps/web` + `apps/api` monorepo builds, routes `/api/v1/*`, imports `fitz` (`pymupdf`), `docx`, `google-genai`, and `cryptography`, and passes `/health` inside a real Vercel Preview deployment before refactoring persistence.
- **Components Affected:** Root `vercel.json` (new), `apps/api/src/pursue_api/main.py` (module-level `app` export + conditional hosted mode), `apps/web/next.config.ts`, `apps/api/requirements-hosted.txt` (generated without `sqlcipher3`/dev packages).
- **Reused Code:** Existing FastAPI router assembly (`create_app`), Next.js `app/` pages, `@pursue/contracts`.
- **New Code:** `vercel.json` (`services` or two-project rewrite config), minimal `main.py` ASGI export `app = create_app()` guarded by explicit config so local Phase 1 startup stays testable.
- **Security Implications:** Staging uses disposable synthetic data only; verify `SensitiveDataFilter`, `Origin`/CSRF guards, and absence of secrets in build logs.
- **Acceptance Criteria:** Vercel Preview builds cleanly under 500 MB Python bundle ceiling; Next.js `/` loads; `/api/v1/health` returns `200 OK`; smoke test verifies `fitz` & `docx` execution in Vercel `/tmp`.
- **Tests Required:** Automated smoke script verifying `/`, `/api/v1/health`, and multipart PDF extract (<4.5 MB) on Vercel Preview URL.
- **Dependencies / Blockers:** Requires Vercel project linkage + `vercel` CLI/GitHub integration (cannot run offline).

### Step P2-01: PostgreSQL Schema, Migrations & RLS Foundation
- **Objective:** Provision Marketplace PostgreSQL (`Neon` / equivalent) and translate Phase 1's 8 SQLite migrations (`0001`–`0008`, ~34 tables) into normalized, tenant-isolated PostgreSQL DDL with Row-Level Security (RLS).
- **Components Affected:** New `apps/api/src/pursue_api/persistence/postgres/` (or Alembic migrations), `persistence/database.py`.
- **Reused Code:** Domain relational design, unique constraints, foreign keys, and audit/provenance columns from `persistence/migrations.py`.
- **New Code:** Postgres DDL migrations (`UUID`/`TEXT` PKs, `TIMESTAMPTZ`, `BYTEA` ciphertext columns, `JSONB` for non-sensitive structural metadata), RLS policies (`ENABLE ROW LEVEL SECURITY`, `FORCE ROW LEVEL SECURITY` scoped by `current_setting('app.current_candidate_id', true)`), and async Postgres connection helper (`psycopg` v3 async pool / PgBouncer transaction-mode compatible).
- **Security Implications:** RLS acts as defense-in-depth behind FastAPI auth; application DB role MUST NOT have `BYPASSRLS`.
- **Acceptance Criteria:** Clean migration from empty database; cross-tenant read/write blocked at Postgres engine level even if application `WHERE` clause is omitted.
- **Tests Required:** Postgres integration tests (using ephemeral Postgres / testcontainers) proving RLS blocks tenant B from reading/updating/deleting tenant A rows across all candidate-owned tables.
- **Dependencies / Blockers:** `P2-00` verified; Marketplace Postgres provisioned.

### Step P2-02: Cloud KMS & Per-Candidate Envelope Encryption
- **Objective:** Implement envelope encryption (`KEK` in AWS/GCP Cloud KMS, per-candidate `DEK` encrypted at rest in `candidate_keys`) using `cryptography` AES-256-GCM.
- **Components Affected:** New `apps/api/src/pursue_api/persistence/encryption.py`, `candidate_keys` table, key-rotation helper.
- **Reused Code:** `cryptography` dependency already verified in `apps/api`; `StorageKeyProvider` abstraction pattern.
- **New Code:** `EnvelopeCipher` (`encrypt_field(candidate_id, aad, plaintext)` / `decrypt_field(...)` binding `candidate_id || table || column` in AEAD Associated Authenticated Data), Cloud KMS client wrapper + local deterministic KMS emulator for CI tests, crypto-shredding helper (`revoke/destroy DEK` on account deletion).
- **Security Implications:** Prevents ciphertext swapping across candidates/rows via AAD; isolates sensitive PII/resume/draft/interview text even from DB admins or backups.
- **Acceptance Criteria:** Plaintext fields (resume text, evidence descriptions, cover letters, interview transcripts, notes) stored solely as ciphertext (`BYTEA`); crypto-shredding renders all candidate ciphertext permanently unreadable.
- **Tests Required:** Unit + Postgres roundtrip tests for AEAD tamper rejection, cross-candidate AAD mismatch failure, DEK rotation, and crypto-shredding verification.
- **Dependencies / Blockers:** `P2-01` (`candidate_keys` table); Cloud KMS IAM key policy provisioned.

### Step P2-03: Hosted OIDC/Cookie Auth & Elimination of `X-Owner-ID`
- **Objective:** Replace local bearer tokens, OS keyring auth, and `X-Owner-ID` with hosted authentication issuing signed/verified server-side `HttpOnly; Secure; SameSite=Lax` sessions.
- **Components Affected:** `apps/api/src/pursue_api/api/deps.py`, `api/routes/profiles.py`, `core/security.py`, auth middleware/routes.
- **Reused Code:** `validate_browser_origin_and_csrf` pattern from `core/security.py` updated for exact hosted domain allowlist.
- **New Code:** Hosted Auth verification dependency (`get_authenticated_candidate`) extracting `sub` -> internal immutable `candidate_id` (`UUID`), DB request context middleware setting `SET LOCAL app.current_candidate_id` per transaction, CSRF double-submit or custom-header/Origin enforcement on state-changing routes.
- **Security Implications:** Closes Phase 1 `X-Owner-ID` spoof risk completely; prevents `localStorage`/`sessionStorage` token theft.
- **Acceptance Criteria:** Requests missing valid session fail `401 Unauthorized`; forged `X-Owner-ID` header is ignored/rejected; every DB query inside request scope runs under transaction-scoped `SET LOCAL`.
- **Tests Required:** Auth matrix tests across all protected routes (`401` unauthenticated, `403` CSRF mismatch, tenant A vs tenant B isolation `404`/`403`).
- **Dependencies / Blockers:** `P2-01`, hosted IdP/Auth provider chosen (Clerk / Auth.js / Supabase Auth / WorkOS).

### Step P2-04: Postgres Repositories & Encrypted Service Adapters
- **Objective:** Implement async PostgreSQL repositories for all 7 Phase 1 domain areas (`candidate`, `discovery`, `employer`, `relevance`, `decision`, `application`, `interview`) + `ai_consent_grants`, applying envelope encryption on PII/sensitive fields while preserving existing domain service behavior.
- **Components Affected:** `apps/api/src/pursue_api/persistence/postgres/*_repository.py`, FastAPI dependency injection, `domain/*_service.py` (minimal/async adjustments if needed).
- **Reused Code:** Domain validation, scoring, claim-traceability, and state-transition logic across all `domain/*.py` files.
- **New Code:** 7 Postgres repository classes + shared base transaction/encryption helper, plus split of `discovery_sources` (shared public source catalog vs tenant `candidate_source_subscriptions` if shared catalog is adopted — see Risk Register R7).
- **Security Implications:** Metadata columns used for SQL filtering/sorting (e.g., `decision_status`, `overall_score`, `discovered_at`) remain unencrypted strictly as non-PII enums/timestamps; text payloads remain AES-256-GCM encrypted.
- **Acceptance Criteria:** Existing FastAPI API contract (`OpenAPI` schemas and `@pursue/contracts`) passes integration suite identically against Postgres + Envelope Encryption.
- **Tests Required:** Repository parity suite comparing Phase 1 expected behaviors across all 7 domain lifecycles on Postgres + encrypted columns.
- **Dependencies / Blockers:** `P2-01`, `P2-02`, `P2-03`.

### Step P2-05: Private Object Storage & Presigned Resume/Export Pipeline
- **Objective:** Replace local filesystem upload buffers and local PDF/DOCX storage paths with private encrypted object storage (Vercel Blob Private / Cloudflare R2 / S3) using short-lived presigned URLs so uploads >4.5 MB bypass Vercel's `4.5 MB` function payload ceiling.
- **Components Affected:** `apps/api/src/pursue_api/api/routes/resumes.py`, `api/routes/applications.py`, `domain/resumes.py`, `domain/applications.py`.
- **Reused Code:** `pymupdf` (`fitz`) and `python-docx` parsing/export engines (`tempfile.mkstemp()` in `/tmp`).
- **New Code:** Presigned upload initiation endpoint (`POST /api/v1/resumes/upload-url`), upload completion endpoint (`POST /api/v1/resumes/{id}/ingest` enforcing MIME magic bytes + 10 MB size check), and presigned download endpoint (`GET /api/v1/applications/{id}/export-url`) with `Content-Disposition: attachment` and 60s–300s TTL. Optionally KMS-encrypt object bytes at application layer before storage if bucket uses shared tenant keys.
- **Security Implications:** Prevents public blob URL guessing (`private` bucket only + short-TTL signed URLs), preserves magic-byte verification, cleans `/tmp` in `finally:` blocks.
- **Acceptance Criteria:** Upload & parsing of 8 MB PDF succeeds cleanly on Vercel Functions without triggering `413: FUNCTION_PAYLOAD_TOO_LARGE`.
- **Tests Required:** Mocked + staging object-storage tests for >4.5 MB upload, MIME spoofing rejection, cross-tenant object access denial, and `/tmp` cleanup.
- **Dependencies / Blockers:** `P2-00`, `P2-03`, `P2-04`.

### Step P2-06: Durable AI Consent Ledger & Controlled Gemini Boundary
- **Objective:** Replace in-memory `_ConsentGrant` dict and OS keyring Gemini API key with a durable PostgreSQL `ai_consent_grants` table, server-managed Gemini secret (plus tenant quota controls), and zero-plaintext-leakage audit logging.
- **Components Affected:** `apps/api/src/pursue_api/integrations/ai/*`, `api/routes/ai.py` (or consent routes), `core/config.py`.
- **Reused Code:** Prompt construction, consent-purpose scoping, and `SensitiveDataFilter` log scrubbing.
- **New Code:** Postgres consent repository (`grant`, `verify`, `consume`, `revoke`), server-side rate/token quota enforcement per candidate, outbound prompt minimization check before `google-genai` call.
- **Security Implications:** Ensures explicit, purpose-bound consent survives cold starts and scaling across multiple function instances; prevents cross-instance consent bypass.
- **Acceptance Criteria:** Granting consent in invocation A permits Gemini call in invocation B; revoking consent immediately blocks subsequent calls; zero raw resume/API keys appear in logs.
- **Tests Required:** Multi-request stateless consent lifecycle test; quota exhaustion `429` test; redaction assertion on error logs.
- **Dependencies / Blockers:** `P2-03`, `P2-04`.

### Step P2-07: Durable Background Execution (Vercel Queues/Workflows + Cron)
- **Objective:** Replace in-process `DiscoveryScheduler` and synchronous `CareerCoordinator` triggers with Vercel Cron + Vercel Queues (`vercel.queue`) + Vercel Workflows (`vercel-workflow`), enabling autonomous discovery and evaluation while candidates are offline.
- **Components Affected:** `CareerCoordinator`, `DiscoveryService`, new worker endpoints/workflows (`apps/api/src/pursue_api/workers/`), `vercel.json` `crons`.
- **Reused Code:** ATS/career-page crawlers (`http_client.py`, `robots.py`, `adapters/*`), `EmployerIntelligenceService`, `RelevanceService`, `OpportunityDecisionService`.
- **New Code:** Cron dispatcher endpoint (`CRON_SECRET` HMAC/bearer verified) fanning out due source batches; idempotent queue consumers (`crawl-source`, `coordinate-opportunity`, `send-notification`); durable run-state tracking (`pending`, `running`, `succeeded`, `failed`) in Postgres with heartbeat/stale recovery; dead-letter retry policy.
- **Security Implications:** Cron/Queue endpoints must verify Vercel OIDC/signing secret (`CRON_SECRET` / queue signature) so arbitrary HTTP callers cannot trigger crawls or exhaust outbound quotas; worker decrypts candidate data strictly for the scoped `candidate_id` of each job.
- **Acceptance Criteria:** Candidate logs out -> scheduled cron dispatches crawl -> jobs persist -> workflow triggers Employer Intelligence -> Relevance -> Decision -> Action Queue updates automatically before candidate logs back in.
- **Tests Required:** Offline end-to-end workflow test (queued crawl -> coordinator chain -> idempotent duplicate delivery test -> failure retry/DLQ test).
- **Dependencies / Blockers:** `P2-04`, `P2-06`; Vercel Pro/Fluid Compute plan decision for >1x/day cron cadence (see Risk Register R3).

### Step P2-08: Next.js Hosted UI, Async UX, Notifications & Data Lifecycle
- **Objective:** Update the Next.js frontend for browser-only multi-tenant SaaS, remove Phase 1 local-token/localhost coupling, add async crawl feedback, opt-in notifications, and self-service data export/deletion.
- **Components Affected:** `apps/web/src/lib/api-client.ts`, `ProfileWorkspace.tsx`, `DiscoveryPanel.tsx`, auth login/callback pages, settings/privacy panel, new email/notification adapter (`integrations/notifications/`).
- **Reused Code:** Existing workspace panels, component styling, `@pursue/contracts` validation.
- **New Code:** Cookie-based session handling + redirect on `401`, direct presigned upload progress in resume uploader, crawl run polling (`202 Accepted` -> status updates), candidate notification preferences + transactional digest adapter (e.g. Resend/Postmark sending *redacted summaries* without PII/salary details in email subjects/bodies), and GDPR/privacy account export (`JSON` bundle) + hard deletion/crypto-shred UI.
- **Security Implications:** Email notifications never include confidential resume content, secret employer notes, or unauthenticated magic action links without login; account deletion triggers KMS DEK destruction + Postgres cascade + object storage purge.
- **Acceptance Criteria:** First-run browser onboarding -> >4.5 MB resume upload -> discovery source setup -> async crawl status -> Action Queue review -> data export & account deletion all work with zero local files or tokens.
- **Tests Required:** `@pursue/web` `node --test` component/API-client suite, Playwright E2E hosted journey test, account deletion irreversible-read test.
- **Dependencies / Blockers:** `P2-03` through `P2-07`.

### Step P2-09: CI/CD, Observability, Egress Hardening & Legacy Retirement
- **Objective:** Establish automated preview/production CI checks, structured telemetry, rate limiting, and formally retire Phase 1 desktop/SQLCipher artifacts from hosted deployment targets.
- **Components Affected:** `.github/workflows/` (new), `core/logging.py`, `apps/desktop/` (archived/removed from hosted workspace build), Phase 1 SQLCipher modules (removed once Postgres cutover completes).
- **Reused Code:** `SensitiveDataFilter`, SSRF `http_client.py`.
- **New Code:** GitHub Actions CI (`pytest`, `node --test`, `next build`, typecheck, RLS tests), OTel/Vercel Log Drain instrumentation (excluding PII), API rate-limiting middleware/WAF rules.
- **Security Implications:** Ensures production deployments cannot regress auth/RLS/PII redaction; removes dormant `X-Owner-ID` and SQLCipher dead code from hosted attack surface.
- **Acceptance Criteria:** Clean CI gate on PRs; zero `X-Owner-ID` or `sqlcipher3` references remaining in hosted API bundle; production monitoring alerts active for error spikes, DLQ depth, and KMS/DB failures.
- **Tests Required:** Full regression + security boundary check (`X-Owner-ID` rejected, cross-tenant isolation, `413` bypass via presigned upload).
- **Dependencies / Blockers:** `P2-08`.

### Step P2-10: Optional Phase 1 Encrypted Export -> Hosted Import Bridge
- **Objective:** Provide an optional one-way migration path for early Phase 1 local users to import their local profile, evidence, and applications into their hosted account via encrypted/validated JSON export.
- **Components Affected:** New import endpoint (`POST /api/v1/account/import-phase1`) + Next.js upload wizard.
- **Reused Code:** Pydantic domain schemas (`CandidateProfile`, `EvidenceItem`, `ApplicationRecord`).
- **New Code:** Versioned schema validator + ID remapper assigning new hosted `candidate_id` (`UUID`) and re-encrypting under the user's hosted KMS DEK.
- **Security Implications:** Strict schema validation and size bounds (`<4.5 MB` or presigned); rejects any embedded owner IDs (`local-default` rewritten to authenticated `candidate_id`).
- **Acceptance Criteria:** Valid Phase 1 export populates hosted profile/evidence cleanly without overwriting existing tenants.
- **Tests Required:** Import validation tests (malformed payloads, oversized files, injected owner IDs ignored).
- **Dependencies / Blockers:** `P2-08`.
