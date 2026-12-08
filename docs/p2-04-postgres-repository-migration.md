# PURSUE — Phase 2, P2-04: PostgreSQL Repository Migration & Encrypted Persistence

- **Status:** **P2-04 Verification Gate PASSED** (Docker PostgreSQL 16 `14/14` integration tests & complete backend suite `131/131` passing; live Cloud KMS, Neon pooler, and commercial OIDC IdP remain staging cutover gates)
- **Companion Architecture & Migrations:**
  - [ADR-0015: Vercel-First Hosted SaaS Architecture](adr/0015-vercel-first-hosted-saas-architecture.md)
  - [Hosted System Architecture](hosted-architecture.md)
  - [Phase 2 Migration Plan](phase2-migration-plan.md)
  - [Phase 2 Risk & Decision Register](phase2-risk-register.md)

---

## 1. Repository-to-Table Mapping

Every Phase 1 SQLCipher domain repository (`88/88` public repository methods) is implemented under [`apps/api/src/pursue_api/persistence/postgres_repos/`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/__init__.py) with identical service-facing interfaces:

| Phase 1 SQLCipher Class & Dependents | Hosted PostgreSQL Class | PostgreSQL Table(s) | Zone | Encryption Purpose (`PayloadAAD` `purpose` / `table_name`) | Dependent Domain Services & Routes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `SQLCipherCandidateRepository` (9 methods) | [`PostgresCandidateRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/candidate_repository.py) | `candidate_profiles`, `profile_versions`, `evidence_records`, `attribute_evidence_links` | **Zone B** (RLS + Encrypted) | `candidate_profile_data` (`candidate_profiles`), `profile_version_snapshot` (`profile_versions`), `evidence_record_payload` (`evidence_records`); `attribute_evidence_links` stores relational keys only | `CandidateProfileService`, `AISuggestionService`, `api/routes/profiles.py`, `api/routes/resumes.py`, `api/routes/ai.py` |
| `SQLCipherDiscoveryRepository` (13 methods) | [`PostgresDiscoveryRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/discovery_repository.py) | `tenant_source_subscriptions` (**Zone B**); `public_discovery_sources`, `public_crawl_runs`, `public_jobs`, `public_job_observations` (**Zone A**) | **Hybrid Zone A + Zone B** | None (`public_*` stores zero candidate PII; `tenant_source_subscriptions` stores relational subscription preferences under RLS) | `DiscoveryService`, `CareerCoordinator`, `api/routes/discovery.py` |
| `SQLCipherRelevanceRepository` (10 methods) | [`PostgresRelevanceRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/relevance_repository.py) | `opportunity_strategies`, `opportunity_strategy_versions`, `job_evaluations`, `opportunity_feedback` | **Zone B** (RLS + Encrypted) | `opportunity_strategy_settings` (`opportunity_strategies`), `strategy_version_snapshot` (`opportunity_strategy_versions`), `job_evaluation_result` (`job_evaluations`), `opportunity_feedback_note` (`opportunity_feedback`) | `RelevanceService`, `OpportunityDecisionService`, `CareerCoordinator`, `api/routes/relevance.py` |
| `SQLCipherEmployerRepository` (16 methods) | [`PostgresEmployerRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/employer_repository.py) | `public_employers`, `public_employer_aliases`, `public_employer_evidence`, `public_employer_snapshots`, `public_vacancy_verifications`, `public_job_duplicate_relations`, `public_employer_research_runs` | **Zone A** (Shared Public Catalog) | None (genuinely public company/ATS/verification records; zero candidate identifiers) | `EmployerIntelligenceService`, `CareerCoordinator`, `OpportunityDecisionService`, `api/routes/employers.py` |
| `SQLCipherDecisionRepository` (8 methods) | [`PostgresDecisionRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/decision_repository.py) | `opportunity_decisions`, `opportunity_decision_history`, `decision_feedback` | **Zone B** (RLS + Encrypted) | `opportunity_decision_result` (`opportunity_decisions`), `decision_history_snapshot` (`opportunity_decision_history`), `decision_feedback_note` (`decision_feedback`) | `OpportunityDecisionService`, `ApplicationPreparationService`, `InterviewPreparationService`, `api/routes/decisions.py` |
| `SQLCipherApplicationRepository` (13 methods) | [`PostgresApplicationRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/application_repository.py) | `application_preparations`, `application_resume_versions`, `application_cover_letter_versions`, `application_question_responses`, `application_exports` | **Zone B** (RLS + Encrypted) | `application_prep_workspace` (`application_preparations`), `application_resume_version` (`application_resume_versions`), `application_cover_letter_version` (`application_cover_letter_versions`), `application_question_response` (`application_question_responses`), `application_export_metadata` (`application_exports`) | `ApplicationPreparationService`, `InterviewPreparationService`, `api/routes/applications.py` |
| `SQLCipherInterviewRepository` (19 methods) | [`PostgresInterviewRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_repos/interview_repository.py) | `interview_preparations`, `interview_insights`, `interview_questions`, `interview_mock_sessions`, `interview_mock_turns` | **Zone B** (RLS + Encrypted) | `interview_prep_workspace` (`interview_preparations`), `interview_insight_payload` (`interview_insights`), `interview_question_payload` (`interview_questions`), `interview_mock_turn_payload` (`interview_mock_turns`); `interview_mock_sessions` stores non-content state counters & opaque `topic_id` UUID | `InterviewPreparationService`, `api/routes/interviews.py` |

Note: Hosted authentication (`users`, `tenants`, `tenant_memberships`, `oidc_auth_states`, `auth_sessions`) was migrated in `P2-03` via [`PostgresAuthRepository`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/auth_repository.py) and [`0004_hosted_auth_and_sessions.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_migrations/versions/0004_hosted_auth_and_sessions.py).

---

## 2. Hosted & Local Repository Selection Architecture

[`apps/api/src/pursue_api/main.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py) wires repositories strictly from validated `Settings`:

- **`runtime_mode == "hosted_postgres"`**:
  - Constructs [`PostgresStorageBoundary`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres.py) (`is_postgres_mode = True`), `TenantKeyManager`, and `EnvelopeEncryptionService`.
  - Instantiates all seven `Postgres*Repository` implementations directly.
  - Rejects missing DSN, missing session cookie secret, missing OIDC config, insecure `sslmode` in `production`, or `LocalKMSEmulator` in `production` inside [`Settings`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py).
  - Never falls back to SQLite, SQLCipher, plaintext columns, or in-memory persistence:
    - Any direct legacy call to `PostgresStorageBoundary.get_connection()`, `.read_connection()`, or `.transaction()` fails explicitly with `PersistenceError(code="postgres_repositories_pending_p2_04")`.
    - Any encrypted Zone B read/write without configured KMS / `EnvelopeEncryptionService` fails closed via `PostgresTenantRepositoryBase._require_encryption()` (`ConfigurationError`).
- **`runtime_mode == "local"` / `"vercel_staging"`**:
  - Preserves `SQLiteStorageBoundary` + SQLCipher + OS keyring storage key provider and all 7 `SQLCipher*Repository` classes untouched.
  - Background `DiscoveryScheduler` only starts when `runtime_mode == "local"` and `discovery_scheduler_enabled=True`.

---

## 3. Tenant Isolation & Principal Boundary Audit

- **Server-Verified Identity Only**: In `hosted_postgres` mode, hosted cookie session middleware resolves a server-issued `TrustedTenantPrincipal` into request state and `current_tenant_principal_ctx`. [`get_owner_id`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/api/routes/profiles.py) ignores `X-Owner-ID` headers completely and returns `str(get_current_principal(request).tenant_id)`.
- **Repository Guard Verification (`88/88` Public Methods Audited via AST)**:
  - All `7` Zone B candidate repositories (`Candidate`, `Relevance`, `Decision`, `Application`, `Interview`) and tenant-scoped subscription/listing methods in `Discovery` invoke `_resolve_principal(principal=..., expected_owner_id=...)` -> `require_trusted_principal(...)` and execute inside `PostgresStorageBoundary.tenant_transaction(resolved)` (`SELECT set_config('app.current_tenant_id', %s, true)`).
  - Shared-catalog writes (`PostgresEmployerRepository`, `PostgresDiscoveryRepository.create_crawl_run`, `complete_crawl_success`, `complete_crawl_failure`) validate `_resolve_principal(...)` (and `_assert_tenant_subscribed` in Discovery) before entering `public_transaction(read_only=False)`. `PostgresDiscoveryRepository.cancel_stale_running_runs` is the lone non-tenant-scoped method (startup cleanup of shared `public_crawl_runs` rows via `pub_cancel_stale_crawl_runs`).
- **PostgreSQL Catalog RLS Audit (Live PostgreSQL 16 Verification)**:
  - Queried `pg_class`, `pg_roles`, and `information_schema.role_table_grants` directly after `upgrade_postgres_head`: all `25` Zone B tables (including `tenants` and `tenant_encryption_keys`) have `relrowsecurity = true`, `relforcerowsecurity = true`, and non-`pursue_app` ownership (`pursue_admin`).
  - Runtime role `pursue_app` holds `rolsuper = false`, `rolinherit = false`, `rolcreaterole = false`, `rolcreatedb = false`, `rolbypassrls = false`, and `SELECT`-only table grants on all `11` Zone A `public_*` tables.

---

## 4. Review of `SECURITY DEFINER pub_*` Functions

Live `pg_proc` catalog inspection across all **`16` `pub_*` functions** introduced in [`0005_hosted_encrypted_repositories.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_migrations/versions/0005_hosted_encrypted_repositories.py) (`pub_register_or_get_discovery_source`, `pub_create_crawl_run`, `pub_cancel_stale_crawl_runs`, `pub_upsert_job`, `pub_mark_job_expired`, `pub_insert_job_observation`, `pub_complete_source_and_run_success`, `pub_complete_source_and_run_failure`, `pub_upsert_employer`, `pub_upsert_employer_alias`, `pub_update_employer_alias_status`, `pub_add_employer_evidence`, `pub_save_employer_snapshot`, `pub_save_vacancy_verification`, `pub_upsert_duplicate_relation`, `pub_record_employer_research_run`):

- **Ownership & `SECURITY DEFINER`:** All 16 are owned by `pursue_admin` (migration/admin owner, never `pursue_app`) with `prosecdef = true`.
- **Pinned `search_path`:** All 16 have `proconfig = ["search_path=public, pg_temp"]`, preventing search-path shadowing attacks.
- **Grants (`proacl`):** `EXECUTE` is revoked from `PUBLIC` (`REVOKE ALL ... FROM PUBLIC`) and granted exclusively to `pursue_app` (`pursue_admin=X/pursue_admin, pursue_app=X/pursue_admin`).
- **Input Validation & SQL Injection Exposure:** All 16 use strictly typed SQL parameter signatures (`UUID`, `TEXT`, `JSONB`, `INTEGER`, `DOUBLE PRECISION`, `BOOLEAN`, `TIMESTAMPTZ`) with zero dynamic SQL (`EXECUTE` absent from all function bodies; `has_dynamic_sql = false`).
- **Tenant-Context Safety Note:** None of the `pub_*` functions reference, read, or write any Zone B table or `tenant_id` (Zone A remains PII-free). Shared-catalog authorization (e.g., verifying tenant subscription before updating crawl/job status) is enforced in Python (`PostgresDiscoveryRepository._assert_tenant_subscribed` and `PostgresEmployerRepository._resolve_principal`) prior to invoking `pub_*`; database `EXECUTE` privilege itself assumes requests traverse authenticated application repositories as `pursue_app`.

---

## 5. Field Classification, Encryption Audit & Plaintext Review

### Encrypted-Only Zone B Constraints (`19/19` Payload-Bearing Tables Audited in Live Postgres 16)
Direct `pg_constraint` inspection confirmed **19 validated (`convalidated = true`) `chk_p204_*_enc_only` `CHECK` constraints** enforcing `(encrypted_payload IS NOT NULL AND encryption_key_version IS NOT NULL AND <legacy_plaintext_cols> IS NULL)` on all 19 payload-bearing Zone B tables:
`candidate_profiles`, `profile_versions`, `evidence_records`, `opportunity_strategies`, `opportunity_strategy_versions`, `job_evaluations`, `opportunity_feedback`, `opportunity_decisions`, `opportunity_decision_history`, `decision_feedback`, `application_preparations`, `application_resume_versions`, `application_cover_letter_versions`, `application_question_responses`, `application_exports`, `interview_preparations`, `interview_insights`, `interview_questions`, and `interview_mock_turns`.

(The remaining Zone B tables — `tenants`, `tenant_source_subscriptions`, `attribute_evidence_links`, `interview_mock_sessions`, plus auth/key-wrapping tables — store relational keys, statuses, counters, or wrapped DEKs only.)

### Field Classification Table

| Table / Domain Area | 1. Public Shared Data | 2. Minimal Queryable Metadata | 3. Sensitive Encrypted Payload (`encrypted_payload`) | 4. Operational Metadata |
| :--- | :--- | :--- | :--- | :--- |
| `candidate_profiles`, `profile_versions`, `evidence_records`, `attribute_evidence_links` | — | `id`, `tenant_id`, `current_version`, `version_number`, `attribute_path`, `source_type`, `confidence`, `verification_status`, `supersedes_evidence_id`, `linked_at_version` | Full `CandidateProfileData`, `change_reason`, `claim`, `value`, `source_reference`, `supporting_excerpt`, `resolution_note` | `created_by_source`, `changed_attributes_json` (schema paths only), timestamps |
| `opportunity_strategies`, `opportunity_strategy_versions`, `job_evaluations`, `opportunity_feedback` | — | `id`, `tenant_id`, `profile_id`, `job_id`, `strategy_id`, `version`, `search_breadth`, `experience_flexibility`, `compensation_flexibility`, `location_strategy`, `career_direction`, `temporary_mode`, `category`, `composite_score`, `base_score`, `feedback_adjustment`, `feedback_type`, `is_active`, `job_title_snapshot`, `employer_name_snapshot` | `compensation_*_override`, `allowed_locations`, `hard_constraints`, `temporary_mode_reason`, `previous_settings_snapshot`, `strategy_snapshot`, `change_summary`, `JobEvaluationResult`, candidate feedback `note` | `profile_version`, `strategy_version`, `job_content_fingerprint`, `candidate_context_fingerprint`, timestamps |
| `opportunity_decisions`, `opportunity_decision_history`, `decision_feedback` | — | `id`, `tenant_id`, `profile_id`, `job_id`, `employer_id`, `pursuit_classification`, `recommended_action`, `priority_score`, `feedback_type`, `corrected_classification`, `corrected_action`, `is_active` | `OpportunityDecisionResult`, candidate decision feedback `note` | `profile_version`, `strategy_version`, fingerprints, `change_reason` (system reason tokens only), `input_versions_json`, timestamps |
| `application_preparations`, `application_resume_versions`, `application_cover_letter_versions`, `application_question_responses`, `application_exports` | — | `id`, `tenant_id`, `profile_id`, `job_id`, `employer_id`, `decision_id`, `status`, `version_number`, `generation_mode`, `review_status`, `candidate_edited`, `question_type`, `export_format` | `original_resume_reference`, `original_resume_text`, `submission_note`, `summary_text`, `rendered_text`, `proposed_changes`, `claims`, `warnings`, `letter_text`, `question_prompt`, `answer_text`, `concise_alternative`, `missing_information`, export `filename` | `content_sha256`, `byte_size`, `candidate_approved_at`, `submitted_confirmed_at`, `exported_at`, timestamps |
| `interview_preparations`, `interview_insights`, `interview_questions`, `interview_mock_sessions`, `interview_mock_turns` | — | `id`, `tenant_id`, `profile_id`, `job_id`, `prep_id`, `employer_id`, `decision_id`, `app_prep_id`, `status`, `source_type`, `origin_kind`, `confidence`, `is_anecdotal`, `question_category`, `topic_id`, `is_attempted`, `focus_area`, `current_question_index`, `turn_number`, `question_id`, `is_follow_up`, `parent_turn_id` | Full `plan`, `topics`, insight `title` / `summary` / `source_url` / `anecdote_notice` / `excerpt`, question `question_text` / `rationale` / `evidence_ids` / `source_attribute_paths` / `missing_information` / `follow_up_angles` / `preparation_notes` / `clarification_note` / `confirmation_disclaimer`, mock turn `question_text` / `adaptation_reason` / `answer_text` / `evaluation` | `published_or_retrieved_at`, `started_at`, `paused_at`, `completed_at`, `answered_at`, timestamps |
| Zone A Discovery & Employer (`public_*`) + `tenant_source_subscriptions` | Public ATS boards, career URLs, job postings, public employer dossiers & verifications, crawl/research runs | `tenant_source_subscriptions`: `id`, `tenant_id`, `public_source_id`, `enabled`, `custom_poll_interval_seconds` | None (zero candidate PII) | Crawl counters, health status, content/page fingerprints, error codes, timestamps |

### Specific Plaintext Metadata Review Findings
1. **`interview_mock_sessions.focus_area` & `topic_id`:**
   - `focus_area` is constrained by DB `CHECK` and domain `Literal` to fixed practice mode tokens (`'mixed'`, `'technical'`, `'behavioral'`, `'project_deep_dive'`, `'scenario'`, `'weak_areas'`).
   - `topic_id` is generated in [`domain/interviews.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/interviews.py) via `str(uuid.uuid4())` — an opaque random UUID rather than human-readable project or skill names (actual topic titles and plans reside strictly inside `interview_preparations.encrypted_payload`).
2. **`opportunity_feedback.job_title_snapshot` & `employer_name_snapshot`:**
   - Verified in [`domain/relevance_service.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/relevance_service.py) (`job_title_snapshot=job.title`, `employer_name_snapshot=job.employer_name`) to originate from Zone A public job postings rather than candidate-authored notes (`note` IS encrypted in `opportunity_feedback.encrypted_payload`). Because the row also stores `job_id REFERENCES public_jobs(id)` under `FORCE ROW LEVEL SECURITY`, keeping these public job display strings introduces minimal metadata exposure; if stricter metadata minimization is desired later, they could be moved into `encrypted_payload` or joined from `public_jobs`.

---

## 6. Migration & Consistency Guarantees

- **Migration Chain:** `0001_shared_catalog` -> `0002_tenant_intel_rls` -> `0003_tenant_envelope_keys` -> `0004_hosted_auth_and_sessions` -> [`0005_encrypted_repos`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_migrations/versions/0005_hosted_encrypted_repositories.py). Round-trip `upgrade head` -> `downgrade base` -> `upgrade head` passed on real PostgreSQL 16.
- **Legacy Plaintext Handling:** On new deployments, `chk_p204_*_enc_only` enforces zero plaintext fallback at the database engine level. On any pre-existing database containing pre-`0005` rows with NULL `encrypted_payload` or non-null legacy columns, applying `0005` fails closed on constraint validation until an authenticated tenant backfill populates `encrypted_payload` and clears legacy columns.
- **Atomicity & Concurrency:** Multi-table mutations (`create_profile`, `update_profile_version`, `save_strategy`, `save_decision_and_history`) commit/roll back atomically within a single `tenant_transaction`, using `WHERE id = %s AND current_version = %s` optimistic locking on profile updates and `SELECT ... FOR UPDATE` on strategy/evaluation/decision/question/turn updates.

---

## 7. Verification Results (Real Docker PostgreSQL 16 & Full Suite)

Docker Desktop (`ServerVersion 29.9.3`) was started cleanly and all tests ran without mocks or relaxed assertions:

1. **All `14` PostgreSQL 16 Integration Tests**
   - Command: `apps/api/.venv/Scripts/python.exe -m pytest apps/api/tests -m postgres_integration -v`
   - Result: **`14 passed, 106 deselected, 1 warning in 48.88s`** (`0` failed, `0` skipped, `0` errors):
     - [`test_postgres_repositories.py`](file:///c:/Projects/Pursue/apps/api/tests/test_postgres_repositories.py) (`2 passed`): principal/owner mismatch fail-closed, `CheckViolation` on plaintext `candidate_profiles` write, full multi-tenant E2E workflows across all 7 repositories + app restarts, zero sensitive plaintext in raw DB bytes, cross-table/AAD ciphertext substitution rejection (`503 payload_decryption_error`), DEK rotation (`kv=1 -> kv=2`) preserving historical reads, DEK revocation fail-closed (`503 encryption_key_revoked`), and KMS outage fail-closed (`503 kms_unavailable`).
     - [`test_postgres_foundation.py`](file:///c:/Projects/Pursue/apps/api/tests/test_postgres_foundation.py) (`6 passed`): `0001`–`0005` upgrade/downgrade/reapply, `pursue_app` non-bypass & `FORCE RLS` across 23 tenant tables, hosted `/health` + auth boundary, cross-tenant CRUD & FK rejection, pooled connection `app.current_tenant_id` reset under concurrent threads, and Zone A shared isolation.
     - [`test_envelope_encryption.py`](file:///c:/Projects/Pursue/apps/api/tests/test_envelope_encryption.py) (`3 passed`): AES-256-GCM roundtrip, tamper & wrong-AAD/tenant/record/table/purpose rejection, key lifecycle rotation/re-encryption/revocation without silent key regeneration, and corrupted wrapped DEK fail-closed behavior.
     - [`test_hosted_auth.py`](file:///c:/Projects/Pursue/apps/api/tests/test_hosted_auth.py) (`3 passed`): OIDC PKCE/state/nonce/CSRF/rotation/cross-instance logout, negative claims/signature rejection, and `X-Owner-ID` header ignore + idle/absolute timeout/revocation/RLS.
2. **Complete Backend Regression Suite**
   - Command: `apps/api/.venv/Scripts/python.exe -m pytest apps/api/tests tests -q`
   - Result: **`131 passed, 1 warning in 64.54s`** (`0` failed, `0` skipped, `0` errors) across all unit, SQLite/SQLCipher, domain, security, API, contract (`test_contracts.py`), and PostgreSQL 16 integration tests.
3. **Live PostgreSQL 16 Catalog Audit**
   - Verified `19/19` validated `chk_p204_*_enc_only` constraints, `25/25` Zone B tables with `FORCE ROW LEVEL SECURITY` (`owner = pursue_admin`), `16/16` `SECURITY DEFINER pub_*` functions with `search_path=public, pg_temp` & `PUBLIC` revoked, and `pursue_app` non-superuser/non-bypass privileges.

---

## 8. Unverified External Cloud Dependencies

Real Docker PostgreSQL 16 + `LocalKMSEmulator` + local RSA-signed mock OIDC endpoints are verified, while live external SaaS infrastructure remains unverified offline:

1. **Live Cloud KMS (`AWS KMS` / `GCP Cloud KMS`):** Real IAM `kms:Encrypt` / `kms:Decrypt` calls, KEK policy scoping, and network error handling (code-level adapters `AWSKMSProvider` and `GCPCloudKMSProvider` are ready; `LocalKMSEmulator` is blocked in `env="production"`).
2. **Managed Neon Postgres + PgBouncer Transaction Pooling:** Live TLS (`sslmode=require`/`verify-full`) pooled latency, admin-role migration run vs. `pursue_app` runtime role separation on provisioned Neon branch.
3. **Commercial OIDC IdP (`Decision D2`):** Provider selection and live OIDC discovery/token/JWKS smoke test in staging.

---

## 9. Production-Readiness Decision & Gates

- **P2-04 Milestone Gate Decision:** **APPROVED / COMPLETE** — PostgreSQL repositories, tenant isolation, RLS defense-in-depth, zero-plaintext constraints, AES-256-GCM envelope encryption, and regression parity pass completely against real PostgreSQL 16 (`131/131` backend tests green). Ready to proceed to `P2-05`.
- **Production SaaS Launch Gates (Open Prior to Production Traffic):**
  1. Execute live staging verification against **AWS/GCP Cloud KMS**, **Neon Postgres / PgBouncer**, and the selected **OIDC IdP** (`D2`).
  2. Complete **`P2-05`** (private object storage & presigned >4.5 MB resume uploads/exports), **`P2-06`** (durable `ai_consent_grants`), and **`P2-07`** (durable Cron/Queues/Workflows replacing volatile scheduler/coordinator memory state).
