# PURSUE Phase 2 (P2-05): Private Object Storage & Presigned File Workflows

## 1. Architecture Overview

PURSUE P2-05 replaces proxied large-file uploads through Vercel Functions with a private, provider-neutral object storage layer backed by PostgreSQL 16 (`document_assets` under `FORCE ROW LEVEL SECURITY`) and P2-02 per-tenant envelope encryption (`TenantKeyManager` + `EnvelopeEncryptionService`).

```
Browser (Next.js)
  ├─ 1. POST /api/v1/documents/upload-intent (authenticated, small JSON)
  │     └─► FastAPI validates MIME/size/profile ownership, creates Zone B `document_assets` row,
  │         mints short-lived SigV4 PUT URL targeting opaque key `v1/stg/<tenant>/<doc_id>/<nonce>`
  ├─ 2. HTTP PUT <presigned_url> (credentials: "omit", no PURSUE cookies/tokens, bypasses ~4.5 MB Vercel limit)
  │     └─► Private S3-compatible bucket (AWS S3 / Cloudflare R2 / MinIO / SeaweedFS)
  ├─ 3. POST /api/v1/documents/{document_id}/complete (idempotent)
  │     └─► FastAPI runs `head_object`, bounded `/tmp` download, SHA-256 + magic-byte + DOCX/PDF checks,
  │         extracts text via `ResumeIngestionService.extract_from_path`, encrypts raw bytes with P2-02
  │         tenant DEK (`PayloadAAD`), archives `.enc` at `v1/enc/<tenant>/<doc_id>/<nonce>.enc`,
  │         deletes staging object, commits `document_assets` (`processed`) with encrypted metadata
  └─ 4. GET /api/v1/documents/{id}/download-url or /applications/{prep}/exports/{export}/download-url
        └─► FastAPI verifies tenant ownership (+ candidate approval for exports), decrypts `.enc` archive
            under active tenant DEK/KMS (failing closed on revoked/unavailable keys), writes ephemeral
            SSE key `v1/dl/<tenant>/<doc_id>/<nonce>`, returns 120s presigned GET URL with
            `Content-Disposition: attachment`
```

---

## 2. Storage Provider Abstraction & Implementations

Implemented under `apps/api/src/pursue_api/integrations/storage/`:

- **`ObjectStorageProvider` (`base.py`)**: Provider-neutral Protocol returning `PresignedUploadInstruction`, `PresignedDownloadInstruction`, `StoredObjectMetadata`, and `StorageHealth`.
- **`S3CompatibleObjectStorage` (`s3.py`)**: Pure-Python AWS SigV4 (`AWS4-HMAC-SHA256`) + `httpx` implementation compatible with Cloudflare R2, AWS S3, MinIO, and SeaweedFS without adding heavy SDKs to `requirements-hosted.txt`.
  - Presigned `PUT` signs `host` + `content-type` (`expires_in_seconds` default `180s`, configurable `60..900s`).
  - Presigned `GET` signs `response-content-disposition=attachment; filename="..."` and `response-content-type` (`expires_in_seconds` default `120s`, configurable `30..600s`).
  - Server-side `put_object` attaches optional `x-amz-server-side-encryption` (`AES256` or `aws:kms` + `x-amz-server-side-encryption-aws-kms-key-id`).
  - `get_object_to_path` and `get_object_bytes` stream with hard `max_bytes` cutoffs to prevent unbounded memory/disk consumption.
- **`LocalFileObjectStorage` (`local.py`)**: Path-traversal-checked filesystem store restricted strictly to `runtime_mode == "local"`. `supports_presigned_urls` is `False`, raising `ObjectStorageUnavailableError` if presigned URL generation is attempted.
- **`select_object_storage` (`__init__.py`)**: Fails closed (`ConfigurationError`) if `hosted_postgres` selects `"local"`, if `"s3_compatible"` is missing bucket/endpoint/keys, or in production if `object_storage_provider != "s3_compatible"` or `object_storage_server_side_encryption == "none"`. Never silently falls back to local disk in hosted mode.

---

## 3. PostgreSQL Schema & Encrypted Metadata (`0006_object_storage`)

Alembic revision `0006_object_storage` (`apps/api/src/pursue_api/persistence/postgres_migrations/versions/0006_private_object_storage.py`, revising `0005_encrypted_repos`):

- **Zone B `document_assets` table**:
  - Enforces `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` scoped to `tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid`, owned by migration role and granted strictly `SELECT, INSERT, UPDATE, DELETE` to `pursue_app`.
  - Composite foreign keys `(tenant_id, profile_id) -> candidate_profiles(tenant_id, id)` and `(tenant_id, prep_id) -> application_preparations(tenant_id, id) ON DELETE SET NULL (prep_id)`.
  - Lifecycle states enforced via check constraint: `pending_upload`, `uploaded`, `verified`, `processing`, `processed`, `failed`, `expired`, `deleted`.
  - Operational-only columns (`storage_provider`, `storage_bucket`, opaque keys `v1/stg/...`, `v1/enc/...`, `v1/dl/...`, `content_type`, byte sizes, SHA-256 digests, `blob_encryption_key_version`, timestamps).
  - Enforces `chk_p205_document_assets_enc_only` (`encrypted_payload IS NOT NULL AND encryption_key_version IS NOT NULL`): `original_filename`, `extracted_text`, `character_count`, `page_count`, `extraction_status`, `warnings`, `extraction_metadata`, `error_code`, and `error_message` live exclusively inside P2-02 AES-256-GCM `encrypted_payload` (`purpose="document_asset_metadata"`, `PayloadAAD`).
- **`application_exports.document_id` linkage**: Adds `document_id UUID` + composite FK `fk_app_exports_tenant_document` referencing `document_assets(tenant_id, id) ON DELETE SET NULL (document_id)`.
- **Local SQLite parity (`migrations.py` v9 `0009_private_object_storage`)**: Creates matching local SQLCipher `document_assets` table and `application_exports.document_id` column.

---

## 4. Service Orchestration, Encryption at Rest & Fail-Closed Controls

Implemented in `apps/api/src/pursue_api/domain/documents.py` (`DocumentStorageService`), `apps/api/src/pursue_api/persistence/document_repository.py`, and `apps/api/src/pursue_api/persistence/postgres_repos/document_repository.py`:

- **Double protection for stored blobs**:
  - Permanent objects (`v1/enc/{owner_id}/{doc_id}/{nonce}.enc`) are encrypted application-side using P2-02 `EnvelopeEncryptionService.encrypt_bytes(...)` with `PayloadAAD(tenant_id, table_name="document_assets", record_id=doc_id, purpose="candidate_document_blob" | "application_export_blob")` **in addition to** bucket SSE.
  - Brand-new OIDC tenants uploading a resume prior to profile creation trigger safe initial key provisioning (`_ensure_initial_key_for_new_candidate`) so encryption is active immediately without silent key regeneration when prior data exists.
- **Zero trust in client declarations**:
  - `complete_upload` validates staging object existence via `head_object`, rejects empty (`0` bytes) or oversized uploads (`> max_upload_size_bytes`), checks declared byte size and SHA-256 checksums, validates magic bytes (`%PDF-` / ZIP+DOCX parts), rejects encrypted PDFs and oversized ZIPs via `ResumeIngestionService.extract_from_path`, purges invalid staging objects immediately, and transitions failed rows to `failed`.
  - Duplicate `/complete` calls on `processed` documents are idempotent.
  - Expired upload intents transition to `expired`, delete any staging object, and return HTTP `410` (`upload_intent_expired`).
- **Authorized download gates**:
  - `get_download_url` and `get_download_bytes` require tenant ownership (`TrustedTenantPrincipal` + RLS).
  - For application exports (`document_kind` starting with `application_export_`), `_validate_export_download_allowed` re-checks that the workspace is explicitly approved (`status in {"approved", "exported", "submitted_externally"}` with `candidate_approved_at`).
  - Decryption runs under the active tenant DEK/KMS before any ephemeral download key or presigned `GET` URL is created — DEK revocation (`EncryptionKeyRevokedError`) or KMS outages fail closed (`503` / `500`).
- **Cleanup & Orphan Reconciliation**:
  - `delete_document` deletes staging, `.enc`, and ephemeral download keys from object storage and marks the record `deleted` (clearing `extracted_text`).
  - `cleanup_abandoned_documents` (`POST /api/v1/documents/cleanup`) reconciles expired upload intents, residual staging objects on terminal records, expired `v1/dl/...` ephemeral download keys, and any unpurged deleted objects strictly within the authenticated tenant boundary.
- **No Sensitive Logging**:
  - `SENSITIVE_KEYS` and `_is_sensitive_key` in `apps/api/src/pursue_api/core/logging.py` redact `upload_url`, `download_url`, `presigned_url`, `upload_headers`, `object_storage_secret_access_key`, `x-amz-security-token`, and `x-amz-signature`. Opaque object keys contain only UUID/nonce segments — never filenames or candidate content.

---

## 5. API Endpoints, Contracts & Frontend UX

- **Document API (`apps/api/src/pursue_api/api/routes/documents.py`)**:
  - `GET /api/v1/documents/capabilities`
  - `POST /api/v1/documents/upload-intent`
  - `POST /api/v1/documents/{document_id}/complete`
  - `GET /api/v1/documents`, `GET /api/v1/documents/{document_id}`
  - `GET /api/v1/documents/{document_id}/download-url`, `GET /api/v1/documents/{document_id}/download`
  - `DELETE /api/v1/documents/{document_id}`
  - `POST /api/v1/documents/cleanup`
- **Export API (`apps/api/src/pursue_api/api/routes/applications.py`)**:
  - Preserves binary `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/export` backward compatibility while archiving exports via `DocumentStorageService.store_approved_export` and returning `X-Document-ID` + `document_id` on `ApplicationExportResponseSchema`.
  - Adds `GET /api/v1/profiles/{profile_id}/applications/{prep_id}/exports/{export_id}/download-url` (hosted presigned `GET`) and `GET .../exports/{export_id}/download` (authenticated binary download).
- **TypeScript Contracts (`packages/contracts/src/index.ts`)**: Added `DocumentStorageCapabilitiesResponse`, `DocumentAssetResponse`, `PresignedUploadInstruction`, `DocumentUploadIntentResponse`, `CompleteDocumentUploadResponse`, `DocumentListResponse`, `DocumentDownloadUrlResponse`, `DocumentCleanupResponse`, and `document_id?: string | null` on `ApplicationExportResponse`.
- **Frontend (`apps/web/src/lib/api-client.ts`, `ResumeUploadCard.tsx`, `ApplicationWorkspacePanel.tsx`)**:
  - Hosted mode with `presigned_supported=true` uploads directly via `createDocumentUploadIntent` -> `uploadFileToPresignedUrl` (XHR `withCredentials = false` with live progress % and zero PURSUE cookies/tokens sent to S3/R2) -> `completeDocumentUpload`, preserving local multipart `POST /api/v1/resumes/extract` cleanly in local mode or when presigned storage is disabled.
  - Explicit UI states for stage transitions, upload progress bar, expired links (`upload_intent_expired`), and one-click Retry Upload.
  - `ApplicationWorkspacePanel.tsx` adds per-export download buttons (`Download (Private Link)` in hosted mode using `getExportDownloadUrl`, authenticated binary download locally).

---

## 6. Verification Executed

| Suite / Check | Scope & Environment | Observed Result |
| --- | --- | --- |
| `apps/api/tests/test_object_storage.py` (within full `pytest`) | Unit checks (prod fail-closed config, traversal, log redaction, local SQLCipher compatibility) + **live Docker `postgres:16-alpine` + live Docker `chrislusf/seaweedfs:latest` S3 IAM**: >4.5 MB (`4,800,000` B) presigned `PUT` upload, anonymous S3 `403`, ciphertext-only `.enc` verification, idempotent `/complete`, cross-tenant `404` RLS isolation, spoofed magic bytes `422` + staging purge, oversize `413` + staging purge, corrupt DOCX `422`, expired `410` intent cleanup, approved export `.enc` archival + presigned `GET` download, DEK revocation fail-closed | Passed (6/6 inside full suite run) |
| Full backend suite (`apps/api/.venv/Scripts/python.exe -m pytest -c apps/api/pyproject.toml apps/api/tests tests -v`) | All API unit, contract, security, local SQLCipher, PostgreSQL 16 integration (`0001`–`0006` upgrade/downgrade/RLS), P2-03 OIDC, P2-04 encrypted repo, and P2-05 SeaweedFS + Postgres tests | **137 passed, 0 failed, 0 skipped** (`210.92s`) |
| Web unit tests (`npm --workspace=@pursue/web run test`) | `tests/profile-client.test.ts`, `tests/discovery-ui.test.ts`, and `tests/opportunity-ui.test.ts` (including presigned upload/download & `credentials: "omit"` checks) | **22 passed, 0 failed, 0 skipped** |
| TypeScript & Next.js build (`npm run typecheck:web`, `npm run build:web`) | Full workspace TS check + production Next.js build across all routes | Passed (exit `0`, 10 static pages generated) |

---

## 7. Remaining Live Cloud Staging Verification Checklist

Before cutting production traffic, execute these deployment-environment checks using real cloud infrastructure (not emulated by local SeaweedFS / `LocalKMSEmulator` / local Docker Postgres):

1. **Bucket Privacy & CORS Configuration (AWS S3 or Cloudflare R2)**:
   - Confirm public access / bucket ACLs are completely blocked (`Block Public Access` enabled) and anonymous `GET`/`HEAD` returns `403`.
   - Configure bucket CORS policy strictly permitting the exact Next.js web origin for `PUT` and `GET` with allowed header `Content-Type` (no `*` wildcard origin in production).
   - Enable native bucket lifecycle expiration rules as defense-in-depth: expire `v1/stg/` objects after 24 hours and `v1/dl/` objects after 1 hour.
2. **Real Bucket Encryption (`SSE-S3` / `SSE-KMS`) + Cloud KMS (`aws_kms` / `gcp_kms`)**:
   - Verify `PURSUE_OBJECT_STORAGE_SERVER_SIDE_ENCRYPTION` (`AES256` or `aws:kms`) and `PURSUE_KMS_PROVIDER` (`aws_kms` or `gcp_kms`) end-to-end against live IAM credentials.
3. **Production Reverse-Proxy / Vercel Services Smoke Test**:
   - Upload a `>4.5 MB` resume from the hosted Next.js browser session to verify zero `413 CONTENT_TOO_LARGE` errors on Vercel while `complete` and `download-url` operate over same-origin `/api/v1/*` with Neon connection pooling and live OIDC sessions.
