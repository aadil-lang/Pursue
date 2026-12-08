# PURSUE P2-09A — AWS Free Plan Readiness & Integration Audit

- **Audit Date:** 2026-12-07
- **Target AWS Region:** `ap-southeast-2` (Asia Pacific — Sydney)
- **Account Posture Audited:** AWS **Free Plan** with `$100` USD promotional credits (eligibility & expiry unverified in local repo; must be confirmed in AWS Console)
- **Live AWS Actions Performed:** **None** (read-only codebase, architecture, and documentation audit only; zero AWS resources provisioned, zero AWS account plan changes, zero live AWS integration tests run)

---

## 1. Existing Implementation Audit

Inspection of the current PURSUE hosted backend (`apps/api`) confirms that all AWS KMS and S3 integration primitives are already implemented, pinned in [`apps/api/requirements-hosted.txt`](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt), and covered locally via mocked/emulated suites (`LocalKMSEmulator` and local SeaweedFS S3-compatible container).

### 1.1 AWS KMS Integration (`AWSKMSProvider`)

- **Source:** [`apps/api/src/pursue_api/integrations/kms/__init__.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py), [`apps/api/src/pursue_api/integrations/kms/aws_kms.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/aws_kms.py), [`apps/api/src/pursue_api/persistence/encryption.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/encryption.py)
- **SDK Dependency:** `boto3>=1.35.0,<2.0.0` (pinned in [`requirements-hosted.txt`](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt#L4)).
- **Runtime API Calls Used:**
  - `kms:Encrypt` (`client.encrypt(KeyId=..., Plaintext=..., EncryptionContext=ctx)`)
  - `kms:Decrypt` (`client.decrypt(CiphertextBlob=..., EncryptionContext=ctx, KeyId=...)`)
  - `health_check()` only verifies `boto3.client("kms", region_name=...)` instantiation (`_get_client()`); it does **not** invoke `kms:DescribeKey` or `kms:ListKeys` at runtime.
- **Encryption Context Bound to Every Wrapped DEK:**
  Verified in [`_build_encryption_context()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/encryption.py#L221-L232):
  ```json
  {
    "purpose": "candidate_dek",
    "tenant_id": "<tenant-uuid>",
    "dek_id": "<dek-uuid>",
    "key_version": "<int>"
  }
  ```
- **Error Handling & Fail-Closed Semantics:**
  `AWSKMSProvider` handles `InvalidCiphertextException`, `IncorrectKeyException`, `DisabledException`, `KMSInvalidStateException`, `NotFoundException`, and `AccessDeniedException`.
- **Credential Resolution Caveat (Important):**
  [`select_kms_provider()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py) only passes `key_id=settings.kms_key_id` and `region_name=settings.kms_region` to `AWSKMSProvider`. Boto3 resolves AWS credentials from standard AWS environment variables (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, optional `AWS_SESSION_TOKEN` / `AWS_REGION` / `AWS_DEFAULT_REGION`) — **not** from `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID` / `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY`.
- **Envelope Encryption & Account Deletion Behavior:**
  - P2-02 wraps a random 256-bit DEK per tenant using KMS and encrypts all sensitive candidate payloads and uploaded documents (`AES-256-GCM`) before persisting to PostgreSQL or `.enc` objects in S3.
  - Account deletion ([`AccountDeletionService`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/account_deletion.py#L648-L667)) calls `TenantKeyManager.revoke_tenant_keys(principal, destroy_wrapped_material=True)` (destroying DB-stored wrapped DEKs and marking the key `revoked` rather than scheduling deletion of the shared multi-tenant KMS CMK).

### 1.2 Amazon S3 Integration (`S3CompatibleObjectStorage`)

- **Source:** [`apps/api/src/pursue_api/integrations/storage/__init__.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/__init__.py), [`apps/api/src/pursue_api/integrations/storage/base.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/base.py), [`apps/api/src/pursue_api/integrations/storage/s3.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/storage/s3.py)
- **HTTP Client & Signing:** Pure-Python AWS SigV4 (`AWS4-HMAC-SHA256`, service `s3`, `UNSIGNED-PAYLOAD` for presigned URLs) over `httpx`.
- **Object Key Namespaces:**
  - `v1/stg/<owner_id>/<document_id>/<nonce>` — temporary plaintext upload staging before virus/magic-byte/parser validation & envelope encryption ([`documents.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/documents.py#L249))
  - `v1/enc/<owner_id>/<document_id>/<nonce>.enc` — permanent AES-256-GCM encrypted candidate documents & archived application exports ([`documents.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/documents.py#L492))
  - `v1/dl/<owner_id>/<document_id>/<nonce>` — short-lived decrypted download staging objects ([`documents.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/documents.py#L736))
- **Runtime S3 Operations Used:**
  - `generate_presigned_upload()` -> Browser `PUT` signing `host` + `content-type` (`PURSUE_OBJECT_STORAGE_PRESIGN_TTL_SECONDS`, default `180`s)
  - `generate_presigned_download()` -> Browser `GET` with `response-content-disposition` and `response-content-type` (`PURSUE_OBJECT_STORAGE_DOWNLOAD_TTL_SECONDS`, default `120`s)
  - `put_object()` -> Server `PUT` sending `x-amz-server-side-encryption` (`AES256` or `aws:kms` + optional `x-amz-server-side-encryption-aws-kms-key-id`)
  - `head_object()` -> Server `HEAD` (`s3:GetObject` on AWS S3)
  - `get_object_to_path()` / `get_object_bytes()` -> Server `GET` (`s3:GetObject`)
  - `delete_object()` -> Server `DELETE` (`s3:DeleteObject`)
  - `list_objects()` -> Server `GET ?list-type=2&prefix=...&max-keys=...` (`s3:ListBucket`; used by orphan cleanup and [`collect_tenant_object_keys()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/account_deletion.py#L607-L616))
  - `check_health()` -> Server `HEAD /{bucket}` (requires `s3:ListBucket` on `arn:aws:s3:::<bucket>` without a restrictive `s3:prefix` condition)
- **AWS Compatibility Findings (Important Configuration Notes):**
  1. **Virtual-Hosted Style Required for AWS S3:** Set `PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE=false` and `PURSUE_OBJECT_STORAGE_ENDPOINT=https://s3.ap-southeast-2.amazonaws.com` so `_build_target()` generates `https://<bucket>.s3.ap-southeast-2.amazonaws.com/<key>`.
  2. **Do Not Require Explicit `x-amz-server-side-encryption` Header in S3 Bucket Policy:** Browser presigned `PUT` requests generated by `generate_presigned_upload()` sign `host` and `content-type`, **not** `x-amz-server-side-encryption`. Rely on S3 **Bucket Default Encryption (`SSE-S3 AES256`)** (applied automatically by AWS S3 to every `PutObject`) instead of rejecting presigned `PUT` uploads lacking an explicit encryption header.
  3. **Use `SSE-S3 (AES256)` Rather Than `SSE-KMS (aws:kms)` for S3 Bucket Encryption:** Keeping `PURSUE_OBJECT_STORAGE_SERVER_SIDE_ENCRYPTION=AES256` avoids generating S3-side `kms:GenerateDataKey` / `kms:Decrypt` billing requests on every staging upload/download, while PURSUE's application-layer P2-02 envelope encryption already protects permanent `.enc` objects and PostgreSQL fields using the AWS KMS CMK.

### 1.3 Hosted Configuration & Secret Hygiene Audit

From [`apps/api/src/pursue_api/core/config.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py) and [`.gitignore`](file:///c:/Projects/Pursue/.gitignore):
- `env="production"` in `hosted_postgres` mode enforces: `kms_provider != "none"`, `PURSUE_KMS_KEY_ID` present, `object_storage_provider == "s3_compatible"`, and `object_storage_server_side_encryption != "none"`.
- Zero AWS access keys, KMS ARNs, or real S3 bucket names are committed in tracked repo files; `.env`, `.env.local`, `.env.*.local`, `apps/*/.env`, `apps/*/.env.local`, and `.vercel/` are gitignored.

---

## 2. AWS Free Plan Compatibility & Cost Analysis (`ap-southeast-2`)

> **Important Distinction — AWS Free Plan vs. Traditional 12-Month Free Tier:**
> Under AWS's account plan model (introduced 2025), new accounts select either a **Free Account Plan** (up to 6 months, backed by `$100` sign-up promotional credits + up to `$100` onboarding-activity credits, hard-capped so no unexpected charges occur — account services stop/close at expiry or credit exhaustion unless upgraded) or a **Paid Account Plan** (pay-as-you-go after credits).
>
> **Console Verification Required:** Because AWS restricts certain services/features on Free Account Plans until upgrading to a Paid Plan, you **must verify inside your AWS Console** whether KMS Customer Managed Key (`CMK`) creation is enabled on your specific Free Plan account, and verify your exact `$100` promotional credit expiry date.

### 2.1 Service-by-Service Breakdown

| Service | Usage in PURSUE Staging | Cost / Free-Tier Mechanics | Free Plan vs. Paid Plan Caveat |
| --- | --- | --- | --- |
| **AWS IAM** | Least-privilege runtime IAM user (or future OIDC role) + policy | **Always Free ($0)** | Available on Free Plan; no hidden charges. |
| **Amazon S3** | Single private bucket in `ap-southeast-2` (`v1/stg/`, `v1/enc/`, `v1/dl/`), small test uploads (<100 MB) | Standard storage (5 GB), `20,000` `GET`, `2,000` `PUT/COPY/POST/LIST` covered under S3 free tier / onboarding credits; tiny overages are cents (`~$0.025/GB-mo` in `ap-southeast-2`). | Core S3 Standard usage is supported; avoid Glacier/Intelligent-Tiering/Replication/Transfer Acceleration. |
| **AWS KMS** | 1 symmetric **Customer Managed Key (CMK)** in `ap-southeast-2` for `kms:Encrypt` / `kms:Decrypt` of tenant DEKs | **20,000 requests/month Always Free** (symmetric keys pooled across regions; `$0.03/10k` beyond). **HOWEVER:** Each active CMK incurs a **`$1.00/month`** (prorated) key storage charge. | **CRITICAL CHECK:** On Free Plan, `$1.00/mo` must either draw cleanly from your `$100` credits (if KMS CMKs are allowed on Free Plan and credits apply to KMS) OR AWS Free Plan may block CMK creation until Paid Plan upgrade. Verify KMS credit eligibility in Billing -> Credits before creating a CMK. |
| **AWS CloudTrail** | Viewing management audit events (last 90 days) | **Event History (90 days)** and **1 management-event trail** = **Free** (S3 storage for trail logs counts toward S3). **S3 Data Events** & **CloudTrail Lake** = **Paid** from event 1. | Leave CloudTrail **Data Events** and **CloudTrail Lake** **OFF**. |
| **AWS Budgets** | Zero-spend / low-spend safety net + Free Tier usage alerts | **Free** for standard cost/usage alerts (first 2 Free Tier/budget alerts). | Always configure **before** provisioning KMS/S3. |

### 2.2 Estimated Monthly Burn During Light Staging Tests

- **Best Case (CMK `$1.00/mo` covered by `$100` credits, S3 <5 GB / <2k PUTs, KMS <20k reqs):** `$0.00` out-of-pocket; `~$1.00/month` deducted from promotional credits (`~1%` of `$100` balance per month).
- **Zero-Cost Safeguard Note:** Keep **1 CMK only** (shared across all staging tenants, which PURSUE's tenant-isolated `EncryptionContext` already enforces), disable S3 Versioning or attach aggressive lifecycle expiration, and schedule key deletion (`7`-day minimum window) if pausing staging long-term.

---

## 3. Minimum Safe `ap-southeast-2` AWS Setup (Design & Console Runbook)

### Step 0: Pre-Provisioning Console Checks & Billing Guardrails (Do First)

1. Open **AWS Billing and Cost Management**:
   - Check **Account Settings / Account Plan** -> Confirm status is **Free Plan** (do **not** upgrade unless explicitly decided after auditing).
   - Check **Credits** -> Verify `$100` USD promotional credit status, exact expiration date, and eligible service categories (specifically check whether **AWS KMS** is included).
2. Enable **AWS Free Tier usage alerts** (`Billing preferences -> Alert preferences -> Receive AWS Free Tier alerts`).
3. Create an **AWS Budget** (`Budgets -> Create budget`):
   - **Zero-Spend Budget** (or Cost Budget = `$5.00 USD / month`) notifying your email at `80%` and `100%` actual + forecasted spend.

---

### Step 1: Create Customer Managed KMS Key (`ap-southeast-2`)

**Proposed Alias:** `alias/pursue-staging-kek`

1. Switch AWS Console region selector (top right) to **`Asia Pacific (Sydney) ap-southeast-2`**.
2. Open **AWS Key Management Service (KMS) -> Customer managed keys -> Create key**.
3. Configure:
   - **Key type:** `Symmetric`
   - **Key usage:** `Encrypt and decrypt`
   - **Advanced options -> Key material origin:** `KMS` (single-region `Single-Region key` — do **not** choose Multi-Region to avoid duplicate `$1/mo` replica fees).
4. **Alias:** `pursue-staging-kek` (Description: `PURSUE staging tenant DEK wrapping key`).
5. **Key administrators:** Your AWS Console admin IAM user/role (do **not** grant key administration to the runtime IAM user).
6. **Key usage permissions:** Leave unchecked for now (attach dedicated scoped IAM policy in Step 3).
7. Record the full **Key ARN**:
   `arn:aws:kms:ap-southeast-2:<ACCOUNT_ID>:key/<KEY_ID>`
8. **Optional Annual Rotation:** Standard KMS automatic annual rotation is supported, though verify whether auto-rotation pricing adds charges once active versions accumulate (single-key annual auto-rotation on KMS is free to enable for current/historical CMK versions, though keeping only 1 active key version for staging avoids confusion).

---

### Step 2: Create Private Amazon S3 Bucket (`ap-southeast-2`)

**Proposed Bucket Name:** `pursue-staging-docs-ap-southeast-2-<unique-4char-suffix>` *(globally unique lowercase name)*

1. Confirm Console region is **`ap-southeast-2` (Sydney)**.
2. Open **Amazon S3 -> Create bucket**:
   - **Bucket type:** `General purpose`
   - **Object Ownership:** `ACLs disabled (recommended)`
   - **Block Public Access settings:** Keep **ALL 4 checkboxes ON** (`Block all public access`).
   - **Bucket Versioning:** `Disable` for `$0` minimal staging tests (enable later for production compliance with a noncurrent-version expiration rule).
   - **Default encryption:** `Server-side encryption with Amazon S3 managed keys (SSE-S3)` + **Bucket Key:** `Enabled`.
   - **Object Lock:** `Disable`.

#### 2.1 Bucket Policy (Enforce HTTPS Only)

Under **Bucket -> Permissions -> Bucket policy**, apply (replacing `<BUCKET_NAME>`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyInsecureTransport",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": [
        "arn:aws:s3:::<BUCKET_NAME>",
        "arn:aws:s3:::<BUCKET_NAME>/*"
      ],
      "Condition": {
        "Bool": {
          "aws:SecureTransport": "false"
        }
      }
    }
  ]
}
```

#### 2.2 S3 CORS Policy (Presigned Browser Upload & Download)

Under **Bucket -> Permissions -> Cross-origin resource sharing (CORS)**, configure strictly matching your exact Next.js web origin (example below uses a staging Vercel URL; remove `http://localhost:3000` once staging-only, never use `"*"` in production):

```json
[
  {
    "AllowedOrigins": [
      "https://<YOUR_VERCEL_STAGING_DOMAIN>",
      "http://localhost:3000"
    ],
    "AllowedMethods": [
      "PUT",
      "GET",
      "HEAD"
    ],
    "AllowedHeaders": [
      "Content-Type"
    ],
    "ExposeHeaders": [
      "ETag"
    ],
    "MaxAgeSeconds": 300
  }
]
```

*(Note: `S3CompatibleObjectStorage.generate_presigned_upload` signs `host` + `content-type`; browser `credentials: "omit"` requires matching `AllowedOrigins` and `AllowedHeaders: ["Content-Type"]`.)*

#### 2.3 S3 Lifecycle Rules (Staging Cleanup Defense-in-Depth)

Under **Bucket -> Management -> Create lifecycle rule**, create 3 rules scoped to `v1/` prefixes:
1. **`expire-staging-uploads`**: Prefix `v1/stg/` -> Expire current versions after **`1` day** (defense-in-depth alongside PURSUE's orphan cleanup).
2. **`expire-ephemeral-downloads`**: Prefix `v1/dl/` -> Expire current versions after **`1` day**.
3. **`abort-incomplete-multipart`**: Scope `All objects in the bucket` -> **Delete expired object delete markers or incomplete multipart uploads** -> Abort incomplete multipart uploads after **`1` day**.

---

### Step 3: Create Least-Privilege Runtime IAM User & Policy

> **Credential Strategy Note:** Long-term IAM access keys are the simplest baseline to configure inside Vercel Env Vars (`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` + `PURSUE_OBJECT_STORAGE_*`), provided they are strictly least-privilege and rotated regularly. As a hardened follow-up, Vercel OIDC federation with AWS IAM (`sts:AssumeRoleWithWebIdentity`) can replace static `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` for `AWSKMSProvider` (while `S3CompatibleObjectStorage` currently signs SigV4 using static/STS access keys rather than IAM instance/OIDC roles).

1. Open **AWS IAM -> Policies -> Create policy -> JSON**, name it **`PursueStagingKmsS3RuntimePolicy`**:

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
      "Resource": "arn:aws:kms:ap-southeast-2:<ACCOUNT_ID>:key/<KEY_ID>",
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

> **Why `s3:ListBucket` omits a prefix condition here:** `S3CompatibleObjectStorage.check_health()` calls `HEAD /{bucket}` without a query prefix. Adding `StringLike: {"s3:prefix": "v1/*"}` on `s3:ListBucket` would break `HEAD /{bucket}` (`403 Forbidden`). Keep the bucket single-purpose (`<BUCKET_NAME>`) so bucket-wide `ListBucket` reveals no foreign data.

2. Open **AWS IAM -> Users -> Create user**:
   - **User name:** `pursue-staging-runtime`
   - **Console access:** Disabled (**do NOT** enable AWS Management Console access)
   - **Permissions:** Attach existing policies directly -> select `PursueStagingKmsS3RuntimePolicy`
3. Open **Security credentials -> Create access key -> Application running outside AWS**:
   - Store the generated **Access key ID** and **Secret access key** directly into Vercel staging environment variables (or your password manager — **never** commit to git or store unencrypted in repo files).

---

## 4. PURSUE Runtime Environment Variable Mapping

Set these in the **FastAPI hosted service** (`Vercel` Staging / local `hosted_postgres` staging test `.env.local`, gitignored):

| Variable | Value for `ap-southeast-2` Staging | Notes |
| --- | --- | --- |
| `PURSUE_KMS_PROVIDER` | `aws_kms` | Selects [`AWSKMSProvider`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py) |
| `PURSUE_KMS_KEY_ID` | `arn:aws:kms:ap-southeast-2:<ACCOUNT_ID>:key/<KEY_ID>` | Prefer full ARN over alias so key rotation/audit is unambiguous |
| `PURSUE_KMS_REGION` | `ap-southeast-2` | Passed directly to `boto3.client("kms", region_name=...)` |
| `AWS_ACCESS_KEY_ID` | `<IAM user access key>` | Required by `boto3` for `AWSKMSProvider` |
| `AWS_SECRET_ACCESS_KEY` | `<IAM user secret key>` | Required by `boto3` for `AWSKMSProvider` |
| `AWS_DEFAULT_REGION` | `ap-southeast-2` | Optional fallback region for `boto3` |
| `PURSUE_OBJECT_STORAGE_PROVIDER` | `s3_compatible` | Required when `PURSUE_ENV=production` + `hosted_postgres` |
| `PURSUE_OBJECT_STORAGE_BUCKET` | `<BUCKET_NAME>` | Dedicated private `ap-southeast-2` bucket |
| `PURSUE_OBJECT_STORAGE_REGION` | `ap-southeast-2` | SigV4 signing region |
| `PURSUE_OBJECT_STORAGE_ENDPOINT` | `https://s3.ap-southeast-2.amazonaws.com` | Regional S3 endpoint |
| `PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE` | `false` | **Critical:** enables virtual-hosted URLs (`<bucket>.s3.ap-southeast-2.amazonaws.com`) |
| `PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID` | `<IAM user access key>` | Can use the same `pursue-staging-runtime` key (or split into two separate IAM users later for tighter blast radius) |
| `PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY` | `<IAM user secret key>` | Secret key for SigV4 HTTPX requests |
| `PURSUE_OBJECT_STORAGE_SERVER_SIDE_ENCRYPTION` | `AES256` | Uses S3-managed SSE-S3 alongside app-layer P2-02 envelope encryption |
| `PURSUE_OBJECT_STORAGE_PRESIGN_TTL_SECONDS` | `180` | Upload URL expiry |
| `PURSUE_OBJECT_STORAGE_DOWNLOAD_TTL_SECONDS` | `120` | Download URL expiry |

---

## 5. Non-Destructive & Synthetic Verification Plan (Future Provisioning Phase)

Run these checks **only after** creating the `ap-southeast-2` resources and setting staging environment variables (using synthetic test fixtures — never real candidate PII):

1. **Read-Only AWS Health & Deny-Boundary Checks (Python / `apps/api/.venv`):**
   - Instantiate `select_kms_provider(settings)` and confirm `kms.health_check()` passes.
   - Verify `kms.wrap_dek` / `kms.unwrap_dek` succeeds with `purpose="candidate_dek"`, and that attempting `unwrap_dek` with a tampered `tenant_id` raises `KMSWrappingError` / `InvalidCiphertextException`.
   - Instantiate `select_object_storage(settings)` and verify `storage.check_health()` returns healthy (`HEAD /{bucket}` -> `200`).
   - Verify anonymous `GET` against `https://<BUCKET_NAME>.s3.ap-southeast-2.amazonaws.com/` returns **`403 Forbidden`** (public access blocked).
   - Verify plaintext HTTP (`http://...`) is denied by the bucket policy (`aws:SecureTransport=false`).
2. **Synthetic End-to-End Application Flow (Staging Smoke Test):**
   - Upload a synthetic PDF `>4.5 MB` from the hosted browser UI via presigned `PUT` -> confirm browser uploads straight to S3 (`credentials: "omit"`, CORS succeeds, `200 OK`).
   - Complete ingestion -> confirm `v1/stg/` object is removed, permanent object under `v1/enc/` is **encrypted ciphertext only** (non-PDF header bytes in S3), and document deletion removes the `v1/enc/` object cleanly.
   - Generate an application export -> verify presigned `GET` download works within `120s` and expires cleanly thereafter.
3. **Teardown / Clean-Up Procedure (If Pausing or Resetting Staging):**
   - Empty all objects (`v1/stg/`, `v1/enc/`, `v1/dl/`) from `<BUCKET_NAME>`, then delete the bucket in S3 Console.
   - Delete IAM access keys, detach policy, and delete `pursue-staging-runtime` user + `PursueStagingKmsS3RuntimePolicy`.
   - **AWS KMS Safeguard:** Disable the CMK first, then schedule key deletion with the **`7`-day minimum waiting period** (CMKs cannot be deleted instantaneously in AWS). Remember that any staging database rows encrypted with DEKs wrapped by that CMK become permanently unreadable once key deletion executes.

---

## 6. Security & Readiness Checklist

- [ ] Billing Console confirmed: Free Plan status, `$100` credit expiry date, and whether KMS CMKs are allowed & credit-eligible on the Free Plan
- [ ] AWS Free Tier usage alerts enabled + `$1`/`$5` AWS Budget created
- [ ] Single `ap-southeast-2` symmetric KMS CMK (`alias/pursue-staging-kek`) created (Single-Region)
- [ ] Private S3 bucket in `ap-southeast-2` created with all 4 **Block Public Access** checks ON, **SSE-S3 (`AES256`)** default encryption, **Deny HTTP** bucket policy, origin-scoped **CORS**, and **1-day** lifecycle cleanup on `v1/stg/`, `v1/dl/`, and multipart uploads
- [ ] Dedicated non-console IAM user `pursue-staging-runtime` created with `PursueStagingKmsS3RuntimePolicy` (`kms:Encrypt`/`Decrypt` scoped by ARN + `EncryptionContext:purpose=candidate_dek`, `s3:ListBucket` on bucket ARN, `s3:PutObject`/`GetObject`/`DeleteObject` scoped to `v1/{stg,enc,dl}/*`)
- [ ] Hosted env vars configured in Vercel (never committed to git), including `PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE=false` and `PURSUE_OBJECT_STORAGE_SERVER_SIDE_ENCRYPTION=AES256`
- [ ] CloudTrail S3 **Data Events** and **CloudTrail Lake** remain **OFF**
- [ ] Remaining Open Live Verification Gates: real KMS wrap/unwrap/wrong-AAD test, real S3 CORS + >4.5 MB browser presigned `PUT`/`GET`, account deletion full purge on real AWS S3 + KMS, Neon pooled DB + live OIDC checks

---

## 7. Recommendation: **CONDITIONAL GO**

**Verdict: CONDITIONAL GO for creating the minimum `ap-southeast-2` staging setup on the AWS Free Plan (do NOT upgrade to Paid Plan yet).**

### Conditions That Must Be Verified in the AWS Console Before Provisioning
1. **Confirm Billing & Credits First:** Open AWS Billing and Cost Management to record the `$100` promotional credit expiration date and confirm that **AWS KMS** CMK storage (`$1.00/month`) is covered/allowed on your Free Plan account (if the KMS Console blocks CMK creation on Free Plan, stop and decide explicitly before any account plan change).
2. **Create Billing Safety Net First:** Enable Free Tier alerts and a `$1.00`–`$5.00` AWS Budget **before** provisioning KMS or S3.
3. **Provision Strictly the Minimum Design Above:** 1 single-region CMK (`SSE-S3` on bucket instead of `SSE-KMS` to prevent extra KMS API spend), 1 private S3 bucket in `ap-southeast-2` with Block Public Access + 1-day staging lifecycle rules, and 1 least-privilege non-console IAM runtime user.

### Explicitly Not Validated Yet
No live AWS credentials, KMS CMKs, S3 buckets, CORS rules, or >4.5 MB browser uploads against AWS have been executed in this session.
