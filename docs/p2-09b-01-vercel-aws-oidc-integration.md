# PURSUE P2-09B-01 — Vercel OIDC to AWS Temporary Credentials Integration

- **Date:** 2026-12-07
- **Target Region:** `ap-southeast-2` (Sydney)
- **AWS Account / Vercel Project Changes Made:** **None** (implementation and local mocked verification only)
- **Live AWS / Live Vercel OIDC Verification:** **Not yet executed** (no live AWS STS, KMS, S3, or deployed Vercel OIDC verification run in this phase)

---

## 1. Vercel OIDC Mechanism & FastAPI Python Runtime Compatibility

Per official Vercel OIDC documentation (`vercel.com/docs/oidc`, `vercel.com/docs/oidc/aws`):

### 1.1 How Vercel Exposes OIDC Tokens Across Runtimes
1. **Deployed Vercel Functions (including FastAPI Python serverless runtime & Vercel Cron invocations):**
   - Vercel mints an RS256-signed JWT OIDC identity token per incoming request and delivers it in the **`x-vercel-oidc-token`** HTTP request header.
   - Function tokens expire after **2 hours** in Preview and Production deployments and are rotated automatically by Vercel before mid-execution expiry.
   - **Supported on Hobby plan:** Vercel OIDC Federation is available on **all Vercel plans, including the Hobby plan**, at no additional cost.
2. **Vercel Builds:**
   - Exposed via `VERCEL_OIDC_TOKEN` (`1`-hour lifetime).
3. **Vercel Daemons / Token-File Environments:**
   - Exposed via `VERCEL_OIDC_TOKEN_FILE` and refreshed on disk by the platform.
4. **Local Development (`vercel link` + `vercel env pull`):**
   - `vercel env pull` populates `VERCEL_OIDC_TOKEN` in `.env.local` (`12`-hour lifetime).

### 1.2 Documented Python / FastAPI Runtime Limitations & Mitigations
- **Per-Request Availability (Never Cache at Startup):** Unlike Next.js/Node environments where `@vercel/oidc`'s `getVercelOidcToken()` handles runtime refresh helpers (including optional custom audience minting via internal runtime APIs), Python FastAPI functions receive the invocation token via `x-vercel-oidc-token` inside the active HTTP request lifecycle rather than as a permanent process-startup `os.environ` secret.
- **Workaround Implemented:** FastAPI request middleware ([`main.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py)) extracts `x-vercel-oidc-token` on every request into an async/thread-safe `ContextVar` (`current_vercel_oidc_token_ctx`) and resets it in `finally` so tokens never leak across requests or tenants.
- **Audience Behavior (`aud`):** Platform-injected `x-vercel-oidc-token` headers carry the configured Vercel OIDC issuer mode audience (e.g., `https://vercel.com/<TEAM_SLUG>` in Team Mode). Your AWS IAM OIDC Identity Provider must register that matching audience (unless custom audience configuration is explicitly enabled).
- **Zero Unsigned Proxy Assertions:** Next.js never creates or forwards custom unsigned identity assertions to FastAPI. Even though `x-vercel-oidc-token` is read from an HTTP header on Vercel Functions (stripped/injected at Vercel's edge), AWS STS `AssumeRoleWithWebIdentity` cryptographically verifies the RS256 signature against Vercel's OIDC JWKS, `iss`, `aud`, `sub`, and `exp`.

---

## 2. Implemented Architecture & Credential Selection

### 2.1 Temporary AWS Credential Boundary
- Module: [`apps/api/src/pursue_api/integrations/aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py)
- Key components:
  - `AWSCredentialsSnapshot` (immutable, `__repr__` / `__str__` redact secrets)
  - `AWSCredentialProvider` Protocol (`get_credentials()`, `invalidate()`)
  - `resolve_vercel_oidc_token()` -> `ContextVar` (`x-vercel-oidc-token` header) -> `VERCEL_OIDC_TOKEN_FILE` -> `VERCEL_OIDC_TOKEN` env var
  - `validate_vercel_oidc_jwt()` -> rejects malformed JWTs, `alg=none`, missing/expired `exp`, future `nbf`, or mismatched `aud` (when `PURSUE_AWS_OIDC_AUDIENCE` is configured) **before** calling AWS STS
  - `VercelOIDCAWSCredentialProvider`:
    - Uses `boto3.client("sts", region_name=..., config=Config(signature_version=UNSIGNED))` so `botocore` **never** reads static `AWS_ACCESS_KEY_ID` or probes EC2 IMDS
    - Calls STS `AssumeRoleWithWebIdentity` with `DurationSeconds` (default `900`s)
    - Thread-safe singleflight caching via `threading.RLock`: refreshes proactively when within `refresh_buffer_seconds` (default `300`s), eliminates duplicate concurrent STS calls, and fails closed (`AWSCredentialsError` -> HTTP `503`) on missing/expired/rejected tokens without keeping stale credentials

### 2.2 AWS KMS & S3 SigV4 Integration
- **AWS KMS ([`aws_kms.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/aws_kms.py), [`kms/__init__.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py)):**
  - `AWSKMSProvider` accepts `credential_provider` and dynamically rebuilds its `boto3` KMS client whenever temporary `AccessKeyId` / `SessionToken` rotates.
  - Preserves existing `KMSProvider` interface, `EncryptionContext` (`purpose="candidate_dek"`, `tenant_id`, `dek_id`, `key_version`), key rotation/revocation, and `AES-256-GCM` envelope encryption unchanged.
  - Invalidates cached STS credentials automatically if AWS KMS reports `ExpiredTokenException` / `ExpiredToken`.
- **Amazon S3 SigV4 ([`s3.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/s3.py), [`storage/__init__.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/__init__.py)):**
  - Header-signed S3 requests include `x-amz-security-token` inside signed headers when `session_token` is active.
  - Presigned `PUT` and `GET` URLs include `X-Amz-Security-Token` inside canonical query parameters and **clamp** `X-Amz-Expires` + `expires_at` so presigned URLs **never** outlive the temporary STS credentials (`effective_expires = min(requested_ttl, remaining_credential_seconds)`).
  - Forces virtual-hosted-style addressing (`<bucket>.s3.<region>.amazonaws.com`) for AWS S3 (`amazonaws.com`) endpoints while preserving R2/MinIO/SeaweedFS path-style & static-credential SigV4 completely unchanged (no `x-amz-security-token` emitted for non-AWS providers).

### 2.3 Strict Credential Source Selection
- **Hosted AWS Mode (`hosted_postgres` or `vercel_staging` with `aws_kms` or AWS S3 endpoint):**
  - Strictly **Vercel OIDC -> STS temporary credentials only**.
  - Rejects missing `PURSUE_AWS_ROLE_ARN`, missing AWS region, static `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID` / `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY`, or `force_path_style=true` on hosted AWS S3 at startup in [`Settings`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py).
  - Never falls back to `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` or anonymous credentials; `LocalBoto3CredentialProvider(hosted_mode=True)` raises `ConfigurationError`.
- **Local Development (`runtime_mode="local"`):**
  - Preserves `LocalBoto3CredentialProvider` (profiles, env vars, AWS SSO via `boto3.session.Session`) completely independent of Vercel OIDC unless `PURSUE_AWS_ROLE_ARN` is explicitly set for local OIDC testing.
- **Other S3-Compatible Providers (R2 / MinIO / SeaweedFS):**
  - Preserves static `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID` + `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY` and `PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE` unchanged.

---

## 3. Configuration Mapping

### 3.1 Hosted Vercel FastAPI Environment Variables (No Static AWS Keys)

| Variable | Value / Example | Notes |
| --- | --- | --- |
| `PURSUE_AWS_ROLE_ARN` | `arn:aws:iam::<AWS_ACCOUNT_ID>:role/<ROLE_NAME>` | Required in hosted AWS mode; IAM role trusting Vercel OIDC |
| `PURSUE_AWS_REGION` | `ap-southeast-2` | AWS STS / KMS / S3 region |
| `PURSUE_AWS_OIDC_AUDIENCE` | `https://vercel.com/<VERCEL_TEAM_SLUG>` *(optional)* | Enforces pre-STS `aud` claim matching if configured |
| `PURSUE_VERCEL_OIDC_TOKEN_HEADER` | `x-vercel-oidc-token` *(default)* | Documented Vercel Function OIDC header |
| `PURSUE_VERCEL_OIDC_TOKEN_ENV_VAR` | `VERCEL_OIDC_TOKEN` *(default)* | Documented build / local `vercel env pull` variable |
| `PURSUE_AWS_STS_DURATION_SECONDS` | `900` *(default; range 900–43200)* | Requested STS temporary credential lifetime |
| `PURSUE_AWS_OIDC_REFRESH_BUFFER_SECONDS` | `300` *(default)* | Proactive refresh window prior to STS expiration |
| `PURSUE_KMS_PROVIDER` | `aws_kms` | Uses temporary STS credentials from `PURSUE_AWS_ROLE_ARN` |
| `PURSUE_KMS_KEY_ID` | `arn:aws:kms:ap-southeast-2:<AWS_ACCOUNT_ID>:key/<KEY_ID>` | CMK ARN in `ap-southeast-2` |
| `PURSUE_KMS_REGION` | `ap-southeast-2` | KMS region |
| `PURSUE_OBJECT_STORAGE_PROVIDER` | `s3_compatible` | Private document & export storage |
| `PURSUE_OBJECT_STORAGE_BUCKET` | `<BUCKET_NAME>` | Dedicated `ap-southeast-2` bucket |
| `PURSUE_OBJECT_STORAGE_REGION` | `ap-southeast-2` | SigV4 signing region |
| `PURSUE_OBJECT_STORAGE_ENDPOINT` | `https://s3.ap-southeast-2.amazonaws.com` | Virtual-hosted addressing automatically active |
| `PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE` | `false` | Required for hosted AWS S3 |
| `PURSUE_OBJECT_STORAGE_SERVER_SIDE_ENCRYPTION` | `AES256` | SSE-S3 alongside app-layer AES-256-GCM envelope encryption |

*(Do **not** set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID`, or `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY` on Vercel.)*

---

## 4. AWS IAM Templates (Placeholder Claims Only)

> **Warning:** Replace all `<...>` placeholders after enabling OIDC Federation in your Vercel Dashboard (`Project Settings -> Security -> Secure Backend Access` / team issuer settings) and verifying the exact `iss`, `aud`, and `sub` claims emitted for your Vercel team/project.

### 4.1 AWS IAM OIDC Identity Provider
- **Provider Type:** OpenID Connect
- **Provider URL (Team Issuer Mode):** `https://oidc.vercel.com/<VERCEL_TEAM_SLUG>` *(or `https://oidc.vercel.com` if Global mode is selected)*
- **Audience:** `https://vercel.com/<VERCEL_TEAM_SLUG>` *(must match `aud` in your project's OIDC JWT)*

### 4.2 IAM Role Trust Policy (`sts:AssumeRoleWithWebIdentity`)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowVercelProjectProductionAndPreviewOIDC",
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/oidc.vercel.com/<VERCEL_TEAM_SLUG>"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "oidc.vercel.com/<VERCEL_TEAM_SLUG>:aud": "https://vercel.com/<VERCEL_TEAM_SLUG>",
          "oidc.vercel.com/<VERCEL_TEAM_SLUG>:sub": "owner:<VERCEL_TEAM_SLUG>:project:<VERCEL_PROJECT_SLUG>:environment:production"
        }
      }
    }
  ]
}
```

*(For staging/preview testing, either scope a separate staging role or restrict `StringLike` strictly to `owner:<VERCEL_TEAM_SLUG>:project:<VERCEL_PROJECT_SLUG>:environment:preview` — never leave `sub` wildcarded across an entire team.)*

### 4.3 Least-Privilege IAM Permissions Policy (`PursueStagingKmsS3RuntimePolicy`)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PursueEnvelopeKmsWrapUnwrap",
      "Effect": "Allow",
      "Action": [
        "kms:Encrypt",
        "kms:Decrypt"
      ],
      "Resource": "arn:aws:kms:ap-southeast-2:<AWS_ACCOUNT_ID>:key/<KEY_ID>",
      "Condition": {
        "StringEquals": {
          "kms:EncryptionContext:purpose": "candidate_dek"
        }
      }
    },
    {
      "Sid": "PursueBucketListAndHealthHead",
      "Effect": "Allow",
      "Action": [
        "s3:ListBucket"
      ],
      "Resource": "arn:aws:s3:::<BUCKET_NAME>"
    },
    {
      "Sid": "PursueTenantPrefixedObjects",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:DeleteObject"
      ],
      "Resource": [
        "arn:aws:s3:::<BUCKET_NAME>/v1/stg/*",
        "arn:aws:s3:::<BUCKET_NAME>/v1/enc/*",
        "arn:aws:s3:::<BUCKET_NAME>/v1/dl/*"
      ]
    }
  ]
}
```

---

## 5. Local Development Instructions

1. **Pure Local / SQLCipher / Existing AWS Credentials (No Vercel OIDC Required):**
   - Set `PURSUE_RUNTIME_MODE=local`, `PURSUE_KMS_PROVIDER=aws_kms` (if testing AWS KMS), `PURSUE_KMS_KEY_ID=<key-arn-or-alias>`, `PURSUE_KMS_REGION=ap-southeast-2`, and omit `PURSUE_AWS_ROLE_ARN`.
   - `AWSKMSProvider` uses `LocalBoto3CredentialProvider` (`AWS_PROFILE`, `~/.aws/credentials`, AWS SSO, or local `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`).
   - Local SeaweedFS / MinIO / R2 testing continues using static `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID` and `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY`.
2. **Optional Local Testing of Vercel OIDC Flow (`vercel env pull`):**
   - Run `vercel link` and `vercel env pull apps/api/.env.local` (populates temporary 12-hour `VERCEL_OIDC_TOKEN`).
   - Set `PURSUE_AWS_ROLE_ARN`, `PURSUE_AWS_REGION=ap-southeast-2`, and ensure `VERCEL_OIDC_TOKEN` is loaded in the environment (re-pull when the 12-hour token expires).

---

## 6. Security Boundaries & Credential Lifecycle

- **In-Memory Ephemeral Cache Only:** Temporary STS credentials are held only inside the process `VercelOIDCAWSCredentialProvider` instance and are never written to disk, SQLite, PostgreSQL, or response payloads (outside standard SigV4 `X-Amz-Security-Token` query parameters on short-lived presigned URLs).
- **Redacted Logging:** [`logging.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/logging.py) explicitly redacts `x-vercel-oidc-token`, `vercel_oidc_token`, `web_identity_token`, `oidc_token`, `aws_access_key_id`, `access_key_id`, `secret_access_key`, `session_token`, and `x-amz-security-token`.
- **No Browser Token Exposure:** Only bounded, object-specific presigned `PUT`/`GET` URLs leave the backend (`X-Amz-Expires <= remaining_cred_seconds`). Underlying STS/KMS privileges and `SecretAccessKey` never reach the browser.

---

## 7. Verification Status & Remaining Live Gates

### 7.1 Local & Mocked Verification Executed

| Suite / Command | Scope & Mocking Boundary | Observed Result |
| --- | --- | --- |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests\test_aws_oidc_credentials.py -o faulthandler_timeout=10 -vv` | Mocked STS (`_FakeSTSClient`), mocked `AWSKMSProvider` client, local boto3 session mock, SigV4 vector verification (`X-Amz-Security-Token`, expiry bounding, R2 static compatibility), FastAPI `TestClient` header `ContextVar` isolation, and JSON log redaction | **12 passed, 0 failed, 0 skipped** (`0.88s`) |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -v` | Complete backend regression suite (including P2-00–P2-09B-01 tests, live Docker `postgres:16-alpine` integration tests, and live Docker SeaweedFS S3 integration tests) | **154 passed, 0 failed, 0 skipped** (`93.75s`) |

*(Note: `test_aws_oidc_credentials.py` mocks AWS STS `AssumeRoleWithWebIdentity` and boto3 clients locally because `boto3` and live AWS credentials are not provisioned in local `.venv`. Live AWS OIDC and KMS/S3 roundtrips remain unverified.)*

### 7.2 Remaining Live Infrastructure Verification Gates (Not Executed Here)
1. Enable OIDC Federation in Vercel Project Settings (`Team` or `Global` issuer mode) and capture real `iss`, `aud`, and `sub` claim strings from a preview deployment.
2. Provision AWS IAM OIDC Provider + Role (`ap-southeast-2`) + single CMK + private S3 bucket and verify real `sts:AssumeRoleWithWebIdentity` from deployed Vercel FastAPI (including `/api/v1/workflows/cron/tick` and `/api/v1/documents/*`).
3. Confirm live presigned `PUT` (`>4.5 MB`) and `GET` with `X-Amz-Security-Token` against real AWS S3 `ap-southeast-2` CORS rules.

---

## 8. Recommendation for Live AWS Provisioning: **CONDITIONAL GO**

- **Codebase Readiness:** Ready (**GO**) from an application implementation standpoint — long-lived AWS keys are eliminated in hosted AWS configuration, `AWSKMSProvider` and `S3CompatibleObjectStorage` cleanly consume temporary STS credentials with thread-safe proactive refresh and strict presigned expiry clamping, and local development / non-AWS S3 providers remain unaffected.
- **Conditions Before Live Provisioning:**
  1. Verify AWS Free Plan billing guardrails (`$100` credit expiry, Free Tier alerts, Budget alarm, and CMK Free Plan availability per [docs/p2-09a-aws-free-plan-readiness.md](file:///c:/Projects/Pursue/docs/p2-09a-aws-free-plan-readiness.md)).
  2. Enable Vercel OIDC Federation and inspect a real deployment's `iss`, `aud`, and `sub` claims before finalizing the AWS IAM Trust Policy.
  3. Install `requirements-hosted.txt` (`boto3>=1.35.0,<2.0.0`) on Vercel deployment build and verify live STS -> KMS & S3 in Staging using synthetic non-PII fixtures.

