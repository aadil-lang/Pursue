# PURSUE — Free-Tier AWS-Free Architecture Migration

- **Date:** 2026-12-14
- **Target Architecture:** Vercel Hobby (`services`: Next.js + FastAPI) · Neon Free PostgreSQL (`hosted_postgres`) · Vercel Blob Private Storage (`vercel_blob`) · Versioned Environment Keyring (`env_keyring`) · Google OIDC PKCE (`https://accounts.google.com`) · Google Gemini · Existing PostgreSQL `DurableWorkflowEngine`
- **Verification Boundary:** All changes implemented and tested locally only (mocked Vercel Blob HTTP transport, mocked Google OIDC JWKS/token endpoints, local SQLite/SQLCipher, and Docker PostgreSQL where available). Zero live Vercel, Neon, Google, or AWS operations executed.

## 1. Key Changes Summary

1. **Encryption (`EnvKeyringKMSProvider`):**
   - Implemented [`env_keyring.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/env_keyring.py) with AES-256-GCM master key wrapping, canonical encryption-context AAD binding, and multi-version decryption from `PURSUE_MASTER_ENCRYPTION_KEYS` and `PURSUE_MASTER_ENCRYPTION_ACTIVE_KEY_VERSION`.
   - Retained `TenantKeyManager`, `EnvelopeEncryptionService`, `PayloadAAD`, per-tenant DEKs, crypto-shredding, and `LocalKMSEmulator` for local tests.
2. **Storage (`VercelBlobObjectStorage` + `4,250,000` Upload Cap):**
   - Implemented [`vercel_blob.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/vercel_blob.py) using the official `vercel-blob` Python SDK (`access="private"`).
   - Added direct encrypted multipart upload (`POST /api/v1/documents/upload`) and authenticated streaming downloads (`GET /api/v1/documents/{document_id}/download` and `/exports/{export_id}/download`) with `Cache-Control: no-store`.
   - Enforced `4,250,000` byte binary upload limit (`PURSUE_MAX_UPLOAD_SIZE_BYTES`) and `4,500,000` byte HTTP request body limit pre-check.
3. **Database Compatibility & RLS:**
   - Added guarded PostgreSQL migration [`0010_aws_free_providers.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/postgres_migrations/versions/0010_aws_free_providers.py) and SQLite parity migration in [`migrations.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/migrations.py).
   - Configured [`vercel_app.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/vercel_app.py) and [`config.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py) for Neon Free (`hosted_postgres`, `postgres_prepare_statements=False`, `postgres_pool_min_size=0`, `postgres_pool_max_size=3`).
4. **Google OIDC & Hardening:**
   - Defaulted Google OIDC authorization, token, and JWKS endpoints when `PURSUE_OIDC_ISSUER=https://accounts.google.com`.
   - Hardened `OIDCTokenVerifier` in [`oidc.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/auth/oidc.py) with `threading.RLock`, 15-second failed-fetch JWKS cooldown, and `verify_iat` enforcement.
5. **Free-Tier Background Execution:**
   - Updated `POST /api/v1/discovery/sources/{source_id}/crawl` in hosted mode to persist the durable workflow first, return `HTTP 202` (`CrawlTriggerAcceptedResponse`), dispatch `BackgroundTasks` best-effort work, enforce `PURSUE_WORKFLOW_INVOCATION_BUDGET_SECONDS=210.0` checkpoint yields via `yield_at_checkpoint()`, and renew leases between steps.
   - Configured `vercel.json` with Vercel Schedule `0 * * * *` (`jitter: 15`) calling `/api/v1/workflows/cron/tick`.
6. **Obsolete AWS/GCP Removal:**
   - Removed `aws_credentials.py`, `vercel_oidc_verifier.py`, `aws_kms.py`, `gcp_kms.py`, `s3.py`, AWS-only test modules, `boto3`, `google-auth`, and `p2-09b-03r.diff`.
   - Preserved and transferred generic secret redaction (`core/logging.py`) and `/api/v1/internal/diagnostics/vercel-oidc` `404` regression tests.
