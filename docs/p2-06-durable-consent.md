# PURSUE Phase 2 (P2-06): Durable Consent & External AI Data Controls

## 1. Consent Architecture & Data Model

P2-06 establishes persistent, tenant-scoped, narrowly scoped consent governance for every candidate-data transmission from PURSUE to external AI providers (`Google Gemini API — generativelanguage.googleapis.com`) across hosted Vercel Serverless + PostgreSQL 16 deployments, while preserving local SQLite/SQLCipher parity.

### Schema (`0007_durable_consent` & SQLite `0010_durable_consent`)

- **`ai_consent_grants` (Zone B, `ENABLE` + `FORCE ROW LEVEL SECURITY`)**:
  - Narrow scope identity: `consent_purpose` (`resume_profile_extraction`, `application_tailoring`, `interview_preparation`), `permitted_operation` (`extract_resume_suggestions`, `generate_application_drafts`, `generate_interview_practice`), `provider` (`gemini`), `model_tiers_json`, `allowed_model_ids_json`, `data_categories_json`, and `include_document_content`.
  - Lifecycle & versioning: `status` (`active`, `revoked`, `expired`, `superseded`), `policy_version` (`2026-12-06.v1`), exact server-generated `disclosure_text` + `disclosure_sha256`, optional non-PII `grant_note` / `revocation_reason`, `superseded_by_grant_id`, `granted_by_actor_id`, `revoked_by_actor_id`, `created_at`, `effective_at`, `expires_at`, `revoked_at`, `superseded_at`, `updated_at`.
  - Partial unique index `uq_ai_consent_active_grant (tenant_id, provider, consent_purpose) WHERE status = 'active'` ensures at most one active grant per `(tenant, provider, purpose)`. Re-granting atomically transitions the previous active grant to `superseded` inside the same database transaction.
- **`ai_consent_events` (Zone B, immutable append-only audit ledger)**:
  - Records `granted`, `revoked`, `superseded`, `expired`, `transmission_authorized`, and `transmission_blocked` events with `decision` (`allowed`, `denied`, `lifecycle_change`), `reason_code`, `provider`, `model_tier`, `model_id`, `data_categories_json`, `include_document_content`, `actor_id`, and `request_id`.
  - Protected by `FORCE ROW LEVEL SECURITY` and strictly `SELECT, INSERT` table privileges granted to `pursue_app` (`REVOKE ALL` removes `UPDATE` and `DELETE`, verified with `InsufficientPrivilege` tests).
- **`ai_preview_tokens` (Zone B, durable single-use preview confirmation tokens)**:
  - Stores only the 32-byte SHA-256 digest (`token_sha256`) and exact `payload_sha256`, `consent_purpose`, `permitted_operation`, `provider`, `model_tier`, `model_id`, `data_categories_json`, and `include_document_content`, replacing process-local RAM state so Task 6 single-use confirmation survives server restarts and multi-instance Serverless requests.

---

## 2. External AI Data-Flow Inventory

Every outbound call to Google Gemini across the codebase routes exclusively through `GeminiProviderAdapter`:

| Workflow / Endpoint | Consent Purpose & Permitted Operation | Data Categories Shared (All PII-Scrubbed First) | Document Content Flag |
| --- | --- | --- | --- |
| `POST /api/v1/ai/resumes/suggestions/preview` & `/extract` (`AISuggestionService`) | `resume_profile_extraction` / `extract_resume_suggestions` | `sanitized_resume_text`, optional `target_role_titles` | `include_document_content = true` required |
| `POST /api/v1/profiles/{id}/applications/{prep}/ai/preview` & `/generate` (`ApplicationPreparationService`) | `application_tailoring` / `generate_application_drafts` | `experience_and_project_summaries`, `job_posting_context`, `employer_public_summary`, optional `sanitized_resume_text` | `true` only when `include_original_resume=true` |
| `POST /api/v1/profiles/{id}/interviews/{prep}/ai/preview` & `/generate` (`InterviewPreparationService`) | `interview_preparation` / `generate_interview_practice` | `job_posting_context`, `employer_public_summary`, `target_role_titles`, optional `verified_profile_highlights` | `false` (not supported) |
| `POST /api/v1/ai/gemini/verify` (`GeminiProviderAdapter.verify_connection`) | Readiness ping (`models.get`) | None (zero candidate data or prompts sent) | N/A |

---

## 3. Centralized Enforcement & Fail-Closed Behavior

`AIConsentService.enforce_and_consume_operation(...)` (`apps/api/src/pursue_api/domain/consent.py`) sits directly ahead of `GeminiProviderAdapter.generate_structured_json(...)` inside `AISuggestionService.extract_resume_suggestions` and `AISuggestionService.consume_consent_and_generate`:

1. **Tenant Principal Check**: Hosted mode requires a valid, matching `TrustedTenantPrincipal` (`require_trusted_principal`). Missing or mismatched principals fail closed.
2. **Scope & Expiration Evaluation**: Any `active` grant past `expires_at` is atomically marked `expired` (with an `expired` audit event) before enforcement. In hosted mode (`enforce_durable_grant=True`), an active grant matching exact `(provider, consent_purpose, model_tier, allowed_model_ids, data_categories, include_document_content)` is mandatory.
   - Environment flags (`PURSUE_AI_PROVIDER=gemini`) or configured API keys never count as user consent.
   - A grant for one purpose (e.g., `resume_profile_extraction`) never authorizes `application_tailoring` or `interview_preparation`.
   - Unavailable or failing consent storage raises `ConsentRequiredError` (`403`) rather than allowing unverified requests.
3. **Data Minimization & Per-Operation Confirmation Preserved**: Active durable consent **never** bypasses `scrub_outbound_text(...)` or Task 6 single-use preview confirmation (`consent_granted=True` + atomic `consume_preview_token_atomic` check matching `consent_purpose`, `permitted_operation`, `model_id`, and `payload_sha256`).
4. **Local Mode Compatibility**: `SQLCipherConsentRepository` persists durable grants, revocations, expirations, and audit events identically on SQLCipher. Once a user records or revokes a grant for a purpose in local mode, it is enforced strictly; legacy pure Phase 1 local flows that have never created a standing grant continue using explicit per-operation Task 6 confirmation so local workflows remain intact.

---

## 4. User Experience & Consent Lifecycle

- **Settings Consent Management (`apps/web/src/components/AIConsentSettingsCard.tsx` mounted on `/settings#ai-consent`)**:
  - Backed strictly by server state (`/api/v1/consent/policy`, `/api/v1/consent/grants`, `/api/v1/consent/events`) rather than browser storage.
  - Shows active grants with provider destination, permitted operation, model tiers, data categories, document inclusion state, effective timestamp, expiry timestamp, policy version, and one-click **Revoke Consent**.
  - Scoped Grant Composer enforces an explicit **Review Exact Disclosure Before Granting** step (flagging broader choices such as `stronger` model tier, `application_tailoring` document inclusion, or non-expiring grants) and requires checkbox confirmation before `POST /api/v1/consent/grants`.
  - Displays historical/revoked/superseded/expired grants and the immutable audit log.
- **In-Workflow Readiness & Denial Explanations**:
  - `AISuggestionWorkflow.tsx`, `ApplicationWorkspacePanel.tsx`, and `InterviewWorkspacePanel.tsx` query `POST /api/v1/consent/check` for the exact purpose, tier, categories, and document toggle, explain clearly why external AI transmission is blocked when consent is missing/revoked/expired/out-of-scope, disable confirmed generation while blocked, and link directly to `/settings#ai-consent`.

---

## 5. Security Decisions: Plaintext Metadata vs. Envelope Encryption

`ai_consent_grants`, `ai_consent_events`, and `ai_preview_tokens` store constrained, enumerated control metadata (`consent_purpose`, `permitted_operation`, `provider`, `model_tiers_json`, `data_categories_json`, `include_document_content`, `status`, timestamps, deterministic `disclosure_text`, `disclosure_sha256`), `token_sha256`, and `payload_sha256`—and **never** store candidate profiles, resume documents, job descriptions, outbound prompt text, raw tokens, or AI API credentials.

Keeping these control fields structured plaintext under `FORCE ROW LEVEL SECURITY` rather than opaque ciphertext blobs enables:
1. PostgreSQL-enforced partial uniqueness (`uq_ai_consent_active_grant`) preventing two active conflicting grants for the same scope.
2. SQL `CHECK` constraints guaranteeing valid lifecycle states and non-overlapping enum scopes.
3. Database-enforced `SELECT, INSERT`-only privileges on `ai_consent_events` without requiring decryption keys merely to evaluate policy gates or audit denied attempts.

Because `grant_note` and `revocation_reason` are free-text fields (`<= 300` chars), the UI labels them explicitly as short non-PII audit notes.

---

## 6. Verification Executed

| Suite / Check | Environment & Scope | Observed Result |
| --- | --- | --- |
| `apps/api/tests/test_durable_consent.py` (within full `pytest`) | Local SQLCipher grant/supersede/revoke/expiry/audit-log lifecycle, unavailable-storage fail-closed check, and **live Docker `postgres:16-alpine`** multi-tenant `0007_durable_consent` FORCE RLS, all 3 AI paths (`extract`, `application ai/generate`, `interview ai/generate`), single-use token preservation, cross-purpose/model-tier/document-flag scope mismatches, process restart + new OIDC session persistence, cross-tenant isolation, SQL immutability (`InsufficientPrivilege` on `UPDATE`/`DELETE`), and stubbed `_StubGenAIModels` (not live Gemini network) | **3 passed, 0 failed, 0 skipped** |
| Full backend suite (`apps/api/.venv/Scripts/python.exe -m pytest -c apps/api/pyproject.toml apps/api/tests tests -v`) | All API unit, JSON Schema contract, security, local SQLCipher, Docker PostgreSQL 16 (`0001`–`0007`), Docker SeaweedFS S3 (P2-05), P2-03 OIDC, P2-04 encrypted repos, and P2-06 durable consent tests | **140 passed, 0 failed, 0 skipped** (`111.30s`) |
| Web unit tests (`npm --workspace=@pursue/web run test`) | `tests/profile-client.test.ts`, `tests/discovery-ui.test.ts`, `tests/opportunity-ui.test.ts` (including P2-06 `getConsentPolicyCatalog`, `grantExternalAIConsent`, `listConsentGrants`, `revokeExternalAIConsent`, `listConsentEvents`, `checkConsentReadiness`, and `SettingsRouteView` wiring) | **23 passed, 0 failed, 0 skipped** |
| TypeScript & Next.js build (`npm run typecheck:web`, `npm run build:web`) | Full TS check + production Next.js build across all routes including `/settings`, `/profile`, `/applications`, and `/interviews` | **Passed** (exit `0`, 10 static pages generated) |

---

## 7. Remaining Live-Provider & Hosted-Staging Gates

1. **Live External Gemini Provider Smoke Test**: All automated tests above used an in-memory `_StubGenAIModels` double rather than calling `generativelanguage.googleapis.com`. Staging verification must run one consented request per scope (`resume_profile_extraction`, `application_tailoring`, `interview_preparation`) against the real Gemini API and confirm `ai_consent_events` records `transmission_authorized` with scrubbed payloads.
2. **Hosted Vercel + Neon Staging Verification**: Verify end-to-end consent grant -> page reload -> across-function `/preview` + `/extract` -> revocation -> blocked `403` error UX in a live Vercel deployment connected to Neon Postgres with live OIDC authentication and live browser testing on `/settings#ai-consent`.
