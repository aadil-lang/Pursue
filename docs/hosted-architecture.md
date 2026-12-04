# PURSUE Phase 2 — Hosted System Architecture (Vercel-First)

> **Status**: Finalized Architecture Blueprint (Phase 2, Task 1B — Not Yet Implemented)
> **Decision Record**: [ADR 0015](adr/0015-vercel-first-hosted-saas-architecture.md)

---

## 1. System Overview & Deployment Boundaries

PURSUE Phase 2 operates exclusively as a browser-based SaaS platform hosted on **Vercel** using a **modular monolith** architecture (no microservices split, no desktop shell, no candidate-side software):

```text
+-----------------------------------------------------------------------------+
|                             Candidate Browser                               |
|  - Hosted Next.js App (HTTPS only, strict CSP, zero browser storage tokens) |
|  - Direct-to-Object-Store uploads for resumes > 4.5 MB via presigned PUT    |
+--------------------------------------+--------------------------------------+
                                       | HTTPS (TLS 1.3)
                                       v
+-----------------------------------------------------------------------------+
|                    Single Vercel Project (Vercel Services)                  |
|                                                                             |
|  +---------------------------------+   /api/v1/*    +--------------------+  |
|  | Next.js Service (`apps/web`)    | -------------> | FastAPI Service    |  |
|  | - Server Components & UI        |   (same origin | (`apps/api`,       |  |
|  | - Auth session cookie / BFF     |    rewrites)   | Python Fluid Comp.)|  |
|  +---------------------------------+                +----+--------+------+  |
|                                                          |        |         |
|  +---------------------------------+                     |        |         |
|  | Vercel Cron / Schedules         | ----(CRON_SECRET)---+        |         |
|  +---------------------------------+                              |         |
|                                                                   v         |
|  +-----------------------------------------------------------------------+  |
|  | Vercel Queues + Vercel Workflows (Python Fluid Compute Consumers)     |  |
|  |  - Public Discovery Crawl Consumer  (ZERO candidate PII / NO DEKs)    |  |
|  |  - Tenant Coordinator Consumer      (RLS + Tenant DEK scoped)         |  |
|  |  - Notification Dispatch Consumer   (Opt-in alerts, zero sensitive)   |  |
|  +----+-----------------------+------------------------+-----------------+  |
+-------|-----------------------|------------------------|--------------------+
        |                       |                        |
        v                       v                        v
+------------------+  +-------------------+  +--------------------------------+
| Managed Postgres |  | Private Object    |  | Cloud KMS (AWS / GCP KMS)      |
| (Vercel Mktpl.)  |  | Store (S3/R2/GCS) |  | - Root KEK wraps Tenant DEKs   |
| - FORCE RLS      |  | - Envelope AES-GCM|  | - EncryptionContext: tenant_id |
| - App AES-256-GCM|  |   per-tenant docs |  +--------------------------------+
+------------------+  +-------------------+
        |                       |
        +--- External Providers (Zero Unconsented PII) -----------------------+
             |                                   |                            |
             v                                   v                            v
   Public ATS & Career Sites            Google Gemini API             Notification Provider
   (Greenhouse/Lever/Ashby/HTML)        (Consent + PII Scrub)         (Email/Resend/Postmark)
```

### Deployment Topology Decision
- **Single Vercel Project with Vercel Services** (recommended): Hosts Next.js (`apps/web`) and FastAPI (`apps/api`) under **one origin** via `vercel.json` `services` + `/api/:path*` rewrites. Eliminates cross-domain CORS preflights and allows `HttpOnly; Secure; SameSite=Lax` cookies cleanly.
- **Fallback (Two Vercel Projects)**: Only used if Python `src/` workspace packaging conflicts with Next.js npm workspace builds under Vercel Services; requires parent-domain cookies (`.pursue.<domain>`) + strict `Origin` allowlists.

---

## 2. Phase 1 Audit: Local-Only Assumptions Identified

Inspection of the Phase 1 codebase (`apps/api`, `apps/web`, `apps/desktop`) identified every assumption tied to a persistent local machine:

1. **Single-File SQLCipher + Shared Connection (`persistence/sqlite.py`, 7 `*Repository` modules)**:
   - Opens one SQLite connection (`check_same_thread=False`, WAL mode) guarded by `threading.RLock`, expecting local disk (`./data/pursue.db`).
   - Several repositories still read through `get_connection()` (`_LockedConnectionProxy`) while others use `read_connection()`/`transaction()`. Cannot share state across ephemeral Vercel Function instances.
2. **OS Credential Manager (`keyring`) Dependencies**:
   - `OSKeyringStorageKeyProvider` ([keys.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/keys.py)), `OSKeyringAPITokenStore` ([security.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/security.py)), and `OSKeyringAICredentialStore` ([credentials.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/ai/credentials.py)) rely on desktop OS keychains unavailable in Linux serverless containers.
3. **Single-User Auth & Client-Provided `X-Owner-ID` ([profiles.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/api/routes/profiles.py#L37-L46))**:
   - `LocalSessionTokenManager` stores one global token; `get_owner_id()` reads `X-Owner-ID` directly from the client. Unacceptable for multi-tenant SaaS.
4. **In-Process `DiscoveryScheduler` & Inline `CareerCoordinator` ([discovery_service.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/discovery_service.py), [coordinator.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/coordinator.py))**:
   - `DiscoveryScheduler._loop` runs as an `asyncio.Task` inside `create_app()` `lifespan` (`tick_seconds=30.0`), incompatible with serverless request-scoped lifecycles.
   - `CareerCoordinator` holds `_processed_crawl_runs`, `_crawl_run_locks`, `_profile_locks`, `_employer_locks`, and `_recent_*` deques in RAM, and executes synchronously at the end of `POST /api/v1/discovery/sources/{id}/crawl`.
5. **In-Memory Consent Grants ([ai_suggestions.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/ai_suggestions.py))**:
   - `_ConsentGrant` tokens live in a per-process Python dictionary (`15m` TTL). A user previewing on serverless container A and confirming consent on container B would fail `consent_required`.
6. **Direct Multipart Resume Upload & Temp Disk (`resumes.py`)**:
   - Streams up to `10 MB` (`max_upload_size_bytes`) directly into FastAPI and temp disk (`tempfile.mkstemp`), exceeding Vercel's hard `4.5 MB` HTTP request body ceiling.
7. **Frontend Token Prompt & Desktop Wrapper (`apps/web`, `apps/desktop`)**:
   - [ProfileWorkspace.tsx](file:///c:/Projects/Pursue/apps/web/src/components/ProfileWorkspace.tsx) prompts the user to paste an OS-keyring Bearer token, [api-client.ts](file:///c:/Projects/Pursue/apps/web/src/lib/api-client.ts#L93-L99) falls back to `http://127.0.0.1:8000` when `NEXT_PUBLIC_API_BASE_URL` is blank, and [lib.rs](file:///c:/Projects/Pursue/apps/desktop/src-tauri/src/lib.rs) provides no sidecar launcher.

---

## 3. PostgreSQL Schema Segmentation & Row-Level Security (RLS)

Data is partitioned strictly into **two trust zones** inside PostgreSQL (integrated via Vercel Marketplace):

### Zone A: Shared Public Intelligence Catalog (Zero Candidate PII)
- Tables: `public_discovery_sources`, `public_crawl_runs`, `public_jobs`, `public_job_observations`, `public_employers`, `public_employer_aliases`, `public_employer_evidence`, `public_employer_snapshots`, `public_vacancy_verifications`, `public_job_duplicate_relations`, `public_employer_research_runs`.
- Uniqueness key for shared ATS boards: `(adapter_type, board_identifier)` so multiple candidates watching the same public board share one crawl cadence without duplicating network traffic.
- Accessible read-only by tenant evaluation workflows; writable **only** by the Public Discovery Crawler worker role (`pursue_public_crawler`) which holds **zero IAM permissions** on Cloud KMS or tenant tables.

### Zone B: Private Candidate Intelligence (Tenant-Scoped + RLS + Envelope Encrypted)
- Tables: `tenants`, `users`, `tenant_encryption_keys`, `tenant_source_subscriptions`, `candidate_profiles`, `profile_versions`, `evidence_records`, `attribute_evidence_links`, `opportunity_strategies`, `opportunity_strategy_versions`, `job_evaluations`, `opportunity_feedback`, `opportunity_decisions`, `opportunity_decision_history`, `decision_feedback`, `application_preparations`, `application_resume_versions`, `application_cover_letter_versions`, `application_question_responses`, `application_exports`, `interview_preparations`, `interview_insights`, `interview_questions`, `interview_mock_sessions`, `interview_mock_turns`, `ai_consent_grants`, `document_assets`, `security_audit_events`, `notification_preferences`, `notification_deliveries`.
- **PostgreSQL RLS Policy Pattern**:
  ```sql
  ALTER TABLE candidate_profiles ENABLE ROW LEVEL SECURITY;
  ALTER TABLE candidate_profiles FORCE ROW LEVEL SECURITY;
  CREATE POLICY tenant_isolation_policy ON candidate_profiles
    USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
  ```
- Every API request and tenant worker executes inside a transaction setting `SET LOCAL app.current_tenant_id = :tenant_id`. Application role `pursue_app_user` never has `BYPASSRLS`.

---

## 4. Per-Candidate Envelope Encryption & KMS Responsibilities

1. **Key Hierarchy**:
   - **Root KEK**: Hardware-backed symmetric key in **Cloud KMS** (AWS KMS or GCP KMS) with automatic annual rotation enabled.
   - **Per-Tenant DEK**: Unique 256-bit AES key generated via `KMS.GenerateDataKey` at tenant provisioning, stored wrapped (`wrapped_dek_ciphertext`, `key_version`, `kms_key_arn`) in `tenant_encryption_keys`.
2. **Application Encryption (`AES-256-GCM`)**:
   - Sensitive text/JSON payloads (`profile_json`, `evidence_records.claim/value/excerpt`, `original_resume_text`, `tailored_text`, `cover_letter_text`, `answer_text`, `interview_mock_turns`, `extracted_text`) are encrypted/decrypted in Python (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`) with AAD `f"{tenant_id}:{table}:{row_id}:{key_version}"`.
   - Indexed sorting/filtering metadata (`status`, `category`, `pursuit_classification`, `priority_score`, timestamps) remain SQL-queryable columns protected by RLS + Postgres volume encryption at rest.
3. **KMS & Plaintext Decryption Boundary**:
   - KMS `Decrypt` calls include `EncryptionContext={"tenant_id": str(tenant_id)}`.
   - Plaintext DEKs reside briefly in worker/API process RAM (bounded short-TTL LRU cache, wiped on key rotation/revocation).
   - **Honest Security Statement**: Because server-side relevance scoring, resume claim validation, PDF/DOCX rendering, and PII scrubbing operate on plaintext inside Vercel Python Functions, **backend compute temporarily sees plaintext during authorized operations**. PURSUE does **not** claim client-only zero-knowledge encryption against compromised host compute; defense relies on KMS IAM isolation, `EncryptionContext` binding, Postgres RLS, zero sensitive logging, and crypto-shredding deletion.

---

## 5. Private Document Storage & Large File Handling

- Resumes uploaded by candidates (`PDF`/`DOCX`, up to `10 MB`) and generated application exports (`PDF`/`DOCX`/`Markdown`) bypass Vercel's `4.5 MB` API request cap cleanly:
  1. Browser requests `POST /api/v1/documents/upload-url` (small JSON payload with sanitized filename, MIME, byte size <= 10 MB).
  2. Backend checks quota + auth, provisions `document_assets` record (`status="pending_upload"`), and issues a short-lived (e.g., 2-minute) presigned upload URL scoped to `tenants/{tenant_id}/uploads/{doc_id}` (or Vercel Blob client upload token).
  3. Browser uploads directly to private Object Storage -> notifies `POST /api/v1/documents/{doc_id}/process`.
  4. Backend streams object into ephemeral `/tmp` (with existing magic-byte, zip-bomb, size-cap validations from [resumes.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/resumes.py)), extracts text locally, encrypts both raw blob (`tenants/{tenant_id}/resumes/{doc_id}.enc`) and extracted text with the tenant's `DEK`, deletes the temporary unencrypted upload object, and unlinks `/tmp` in `finally:`.
  5. Exports generate in memory/ephemeral `/tmp`, require explicit `status == "approved"`, encrypt or stream over HTTPS with `X-Content-SHA256`, and store encrypted export records under `tenants/{tenant_id}/exports/`.

---

## 6. Durable Discovery, Workflows & Recovery

### Why Vercel Queues + Workflows (No Redis Required Initially)
- Replacing Phase 1's `DiscoveryScheduler` + inline `CareerCoordinator`:
  - **Vercel Cron / Schedules** (every e.g. 5–15 min on Pro) calls an authenticated `POST /api/v1/internal/cron/discovery-dispatch` endpoint guarded by `CRON_SECRET`.
  - The dispatcher queries `public_discovery_sources` where `next_due_at <= now()` (`FOR UPDATE SKIP LOCKED` lease) and publishes lightweight messages `{source_id, lease_token}` to **Vercel Queues** (`discovery.crawl` topic).
  - **Discovery Crawl Consumer** (Python Vercel Function using `DiscoveryService` adapters + `DiscoveryHttpClient`): executes crawl without any candidate data or DEK access, commits `public_crawl_runs`, updates `public_employers` / `public_vacancy_verifications`, and—only when `changed_job_ids` is non-empty—publishes per-tenant **`coordinator.reconcile`** tasks (`{tenant_id, public_source_id, crawl_run_id, changed_job_ids}`) to Vercel Queues (or triggers a **Vercel Workflow** with step-level checkpoints: `resolve_employers -> research_stale -> verify_vacancies -> evaluate_tenant_profiles`).
- **Idempotency & Checkpointing**:
  - `coordinator_executions` Postgres table keyed by `(tenant_id, crawl_run_id, profile_id)` (or `(tenant_id, trigger_fingerprint)`) replaces Phase 1's in-memory `_processed_crawl_runs` set.
  - Per-domain crawl politeness & backoff timestamps live on `public_discovery_sources` (`next_eligible_at`, `consecutive_failures`) in Postgres—eliminating the need for a separate Redis cluster initially.
  - Duplicate triggers or crashed function retries check `coordinator_executions.status`; unchanged runs skip decision recomputation cleanly (`skipped_no_changes`).

---

## 7. Authentication, Tenant Context, Consent, Retention & Deletion

- **Authentication**: Managed OIDC / Auth provider (e.g., Clerk, Auth0, WorkOS, or BetterAuth hosted in Next.js) verified server-side on every request -> sets `HttpOnly; Secure; SameSite=Lax` cookies.
- **Trusted Tenant Context**: FastAPI dependency `get_current_principal()` resolves verified `(user_id, tenant_id)` from server session/JWT and rejects any reliance on `X-Owner-ID` (header ignored/stripped).
- **Persistent Consent**: `ai_consent_grants` table stores `(grant_id, tenant_id, user_id, purpose, consent_token_sha256, payload_sha256, expires_at, consumed_at)` atomically (`UPDATE ... WHERE consumed_at IS NULL RETURNING *`) so single-use Task 6 consent works across horizontally scaled serverless workers.
- **Retention & Deletion (`Right to Erasure`)**:
  - Candidates can trigger `POST /api/v1/account/export` (bundles decrypted profile, evidence, decisions, application drafts, interview history) and `DELETE /api/v1/account` (revokes sessions, deletes S3/Blob artifacts, runs Postgres cascade deletion, **destroys tenant `wrapped_dek`**, and appends an immutable `security_audit_events` record).
  - Unreferenced temporary uploads expire via Object Storage lifecycle policy (24h).

---

## 8. Notification Architecture & External Provider Boundaries

- **Notifications (New Phase 2 Capability — Deferred Until Hosted Auth/Coordinator)**:
  - Opt-in notification preferences (`digest_daily`, `high_priority_alert`, `crawl_failure_alert`) per tenant.
  - Dispatched asynchronously via a dedicated `notifications.send` Vercel Queue topic invoking a transactional email provider (e.g., Resend / Postmark via API key in Vercel Env / Secrets Manager).
  - **Privacy Rule**: Notification emails contain **only** generic actionable alerts (`"New high-priority opportunity matched in your Action Queue"`) and a deep link back into the authenticated browser session—never resumes, compensation targets, or full job/company sensitive notes in email plaintext.
- **External Provider Boundaries**:
  - **Public ATS / Employer Sites**: Strictly `DiscoveryHttpClient` SSRF + `robots.txt` + domain rate-limit + size-cap enforcement; zero candidate PII; untrusted HTML parsed deterministically.
  - **Gemini (`google-genai`)**: Platform API key in Vercel Encrypted Environment Variables / Secrets Manager + per-tenant daily quota enforced in Postgres; invoked strictly after `ai_consent_grants` verification on PII-scrubbed payloads; responses fail closed against strict Pydantic JSON schemas.
