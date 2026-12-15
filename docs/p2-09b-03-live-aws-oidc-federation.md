# PURSUE P2-09B-03 — Live AWS IAM OIDC Federation Implementation & Preparation Report

> [!NOTE]
> **Superseded by AWS-Free Architecture Migration (2026-12-14):** PURSUE retired AWS STS/OIDC federation, AWS KMS, S3, and GCP KMS in favor of Neon Free PostgreSQL (`hosted_postgres`), `EnvKeyringKMSProvider`, Vercel Blob Private Storage (`vercel_blob`), and Google OIDC (`https://accounts.google.com`). See [aws-free-architecture-migration.md](file:///c:/Projects/Pursue/docs/aws-free-architecture-migration.md).

- **Date:** 2026-12-08
- **Target AWS Region:** `ap-southeast-2` (Sydney)
- **Target Vercel Project / Environment:** `pursue-staging` (`prj_aruO40rfJIIw86Rra00DwPs4ZePp`) / `preview`
- **Current Stage Completed:** **Stage B (Local Implementation & Tests) + Stage C (IAM & Infra Preparation) + P2-09B-02 Diagnostic Cleanup Push (`e112caf`)**
- **Live AWS Actions Performed:** **None** (STOPPED before Stage D; awaiting explicit approval & prerequisites)

---

## 1. Verified Identity Baseline (From P2-09B-02 Live Preview Capture)

- **Issuer (`iss`):** `https://oidc.vercel.com/aadil-langs-projects` (`team` mode)
- **JWKS Endpoint:** `https://oidc.vercel.com/aadil-langs-projects/.well-known/jwks` (`RS256`)
- **Audience (`aud`):** `https://vercel.com/aadil-langs-projects`
- **Staging Preview Subject (`sub`):** `owner:aadil-langs-projects:project:pursue-staging:environment:preview`

---

## 2. Stage B — Local Implementation & Security Hardening

1. **Hosted Dependency Manifest ([`apps/api/pyproject.toml`](file:///c:/Projects/Pursue/apps/api/pyproject.toml)):**
   - Added `boto3>=1.35.0,<2.0.0` (matching [`apps/api/requirements-hosted.txt`](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt#L4)) so Vercel Python deployments install `boto3` cleanly.
2. **Cryptographic JWKS + Strict Claim Verification ([`vercel_oidc_verifier.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/vercel_oidc_verifier.py), [`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py)):**
   - Thread-safe `VercelOIDCJWKSVerifier` caches public JWKS keys cleanly (`300`s TTL via `threading.RLock`), enforces allowed `https://oidc.vercel.com(/...)` issuer regex (SSRF guard), checks `RS256`/asymmetric JWK signature, `exp`, `nbf`, exact `expected_issuer`, exact `expected_audience`, and exact `expected_subject`.
   - `VercelOIDCAWSCredentialProvider` wires `VercelOIDCJWKSVerifier` in hosted AWS configuration (`require_jwks_verification=True`) so malformed, tampered, expired, wrong-issuer, wrong-audience, or wrong-subject tokens fail closed (`AWSCredentialsError`) **before** any AWS STS call.
3. **Request-Scoped STS Credential Isolation ([`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py), [`main.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py)):**
   - Added `aws_oidc_issuer`, `aws_oidc_subject`, and `aws_oidc_request_scoped_credentials=True` to [`Settings`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py).
   - `main.py` middleware initializes `current_request_aws_credentials_ctx` (`{}`) and `current_vercel_oidc_token_ctx` per HTTP request and resets both in `finally`.
   - When `request_scoped_credentials=True`, `VercelOIDCAWSCredentialProvider` binds temporary STS credentials strictly to the active HTTP request and SHA-256 digest of the active OIDC JWT — **never** sharing STS credentials across users or HTTP requests, while continuing safe public-key JWKS caching.
4. **Sanitized `GetCallerIdentity` & Role-Isolation Helpers ([`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py)):**
   - Added `verify_aws_sts_federation()` (`AssumeRoleWithWebIdentity` -> `sts:GetCallerIdentity`) returning strictly sanitized `AWSFederationVerificationResult` (`aws_account_id`, `caller_arn`, `assumed_role_arn`, `region`, `session_expires_at`, OIDC metadata — zero access keys, secret keys, session tokens, or JWTs).
   - Added `verify_disallowed_role_denied()` confirming STS rejects attempts by Staging Preview credentials to assume an unrelated/Production role ARN.
   - Kept **zero temporary diagnostic/test HTTP routes** in the FastAPI app.

---

## 3. Dependency Footprint Check (vs. Vercel `500 MB` Uncompressed Limit)

- Measured non-test `.venv/Lib/site-packages` footprint (`uvicorn`, `fastapi`, `cryptography`, `PyJWT`, `pymupdf`, `python-docx`, `google-genai`, `psycopg`, `sqlcipher3`, `keyring`, etc.): **`143.08 MB`**
- Measured uncompressed `boto3>=1.35.0,<2.0.0` + transitive tree (`boto3`, `botocore`, `s3transfer`, `jmespath`, `python-dateutil`, `urllib3`, `six`) installed cleanly via `pip install --target`: **`26.35 MB`**
- **Combined worst-case uncompressed total:** **`~169.43 MB`** (`~33.9%` of Vercel's `500 MB` limit, with >`330 MB` headroom remaining).

---

## 4. P2-09B-02 Diagnostic Cleanup & Preview Redeploy Status

- Committed and pushed **only** the P2-09B-02 diagnostic removal cleanup to branch **`p2-09b-02-preview`** at commit **`e112caf`** (`chore(p2-09b-02): remove temporary OIDC diagnostic endpoint`):
  - Deleted `apps/api/src/pursue_api/api/routes/internal_diagnostics.py`
  - Removed router mount, state, config flags (`PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS`, `PURSUE_ADMIN_DIAGNOSTICS_TOKEN`), and diagnostic rate-limit rule from `main.py`, `config.py`, and `rate_limit.py`
  - Verified `/api/v1/internal/diagnostics/vercel-oidc` returns **`404`** locally in [`test_vercel_oidc_diagnostics.py`](file:///c:/Projects/Pursue/apps/api/tests/test_vercel_oidc_diagnostics.py).
- **Live Preview `404` Verification Blocker:** Pushing `e112caf` triggers Vercel's Git Preview deployment for `p2-09b-02-preview`, **but `vc whoami` is `Logged out` on this workstation**, and `pursue-staging` Preview has Vercel `Standard Protection` ON. Rather than improvising credentials, live `HTTP 404` verification on the new Preview deployment URL remains pending your `npx vercel login` / signed-in browser check.

---

## 5. Stage C — AWS IAM Infrastructure Preparation (NOT APPLIED YET)

### 5.1 AWS IAM OIDC Identity Provider Configuration
- **Provider Type:** OpenID Connect
- **Provider URL:** `https://oidc.vercel.com/aadil-langs-projects`
- **Audience:** `https://vercel.com/aadil-langs-projects`
- **Target ARN Pattern:** `arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/oidc.vercel.com/aadil-langs-projects`

### 5.2 Dedicated Staging IAM Role & Strict Trust Policy

- **Role Name:** `pursue-staging-oidc-federation-role`
- **IAM Role `MaxSessionDuration`:** `3600` seconds (`1` hour — minimum configurable IAM role limit)
- **STS Request `DurationSeconds` (`PURSUE_AWS_STS_DURATION_SECONDS`):** `900` seconds (`15` minutes — strict minimum STS session duration)
- **Permissions Policy Attached:** **None (`0` managed or inline S3 / KMS / Secrets Manager policies)**. `sts:GetCallerIdentity` requires zero additional IAM service permissions.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PursueStagingPreviewOIDCOnly",
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/oidc.vercel.com/aadil-langs-projects"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "oidc.vercel.com/aadil-langs-projects:aud": "https://vercel.com/aadil-langs-projects",
          "oidc.vercel.com/aadil-langs-projects:sub": "owner:aadil-langs-projects:project:pursue-staging:environment:preview"
        }
      }
    }
  ]
}
```

### 5.3 Required Vercel Environment Variables (`pursue-staging` -> `Preview` Scope ONLY)

| Variable | Value |
| --- | --- |
| `PURSUE_AWS_ROLE_ARN` | `arn:aws:iam::<AWS_ACCOUNT_ID>:role/pursue-staging-oidc-federation-role` |
| `PURSUE_AWS_REGION` | `ap-southeast-2` |
| `PURSUE_AWS_OIDC_ISSUER` | `https://oidc.vercel.com/aadil-langs-projects` |
| `PURSUE_AWS_OIDC_AUDIENCE` | `https://vercel.com/aadil-langs-projects` |
| `PURSUE_AWS_OIDC_SUBJECT` | `owner:aadil-langs-projects:project:pursue-staging:environment:preview` |
| `PURSUE_AWS_STS_DURATION_SECONDS` | `900` |
| `PURSUE_AWS_OIDC_REQUEST_SCOPED_CREDENTIALS` | `true` |

*(Do **not** set `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, S3, or KMS env vars for Stage D.)*

### 5.4 Explicit List of Resources Proposed for Stage D
1. **IAM OpenID Connect Provider:** `https://oidc.vercel.com/aadil-langs-projects`
2. **IAM Role:** `pursue-staging-oidc-federation-role` (trust policy above, zero service permission policies)
*(No Production roles, no KMS keys, no S3 buckets, no CloudTrail changes, no IAM users/keys.)*

### 5.5 Rollback Procedure
1. Remove the `PURSUE_AWS_*` variables from Vercel `pursue-staging` Preview environment variables.
2. Delete IAM Role `pursue-staging-oidc-federation-role`.
3. Delete IAM OIDC Identity Provider `oidc.vercel.com/aadil-langs-projects` (if no longer needed).

### 5.6 Expected AWS Costs & Billing Implications
- **`$0.00` (Always Free):** AWS IAM Identity Providers, IAM Roles, STS `AssumeRoleWithWebIdentity`, and STS `GetCallerIdentity` incur zero charges on AWS Free Plan and consume `$0.00` of your `$100` promotional credits.

---

## 6. Verification Executed (Simulated/Local Only — Zero Live AWS Calls)

All AWS STS, JWKS, and OIDC checks below were executed locally with mocked STS/JWKS responders (no live AWS calls were made). Docker-backed PostgreSQL (`postgres:16-alpine`) and SeaweedFS S3 integration suites also ran as part of the full Stage B regression check.

| Check | Command | Outcome | Notes |
|---|---|---|---|
| Full Stage B API regression suite | `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -v` | `159 passed, 0 failed, 0 skipped` (`95.04s`, `1 warning`) | Includes `test_aws_federation.py` (positive/negative OIDC claim enforcement, STS exchange, disallowed Production role isolation, cross-request isolation with JWKS caching, secret/log redaction), `test_aws_oidc_credentials.py`, `test_vercel_oidc_diagnostics.py` (`404` cleanup), and Docker Postgres/SeaweedFS suites |
| `.venv` non-test dependency footprint | PowerShell `Get-ChildItem -Recurse` over `apps/api/.venv/Lib/site-packages` (excluding test dirs) | `143.08 MB` | Uncompressed baseline installed runtime packages |
| `boto3` clean install delta | `python -m pip install --no-cache-dir --target <scratch> "boto3>=1.35.0,<2.0.0"` | `+26.35 MB` | Measured on clean scratch target (deleted after measurement); combined worst-case total `~169.43 MB` vs Vercel `500 MB` limit |

---

## 7. Remaining Prerequisites & Explicit Approval Gate Before Stage D

1. **AWS Console Readiness (P2-09A):** Confirm `$100` Free Plan credit expiry date, Free Tier usage alerts enabled, and `$1`–`$5` AWS Budget configured.
2. **Vercel Dashboard Cleanup Confirmation:** Confirm `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS` and `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` have been deleted from `pursue-staging` **Preview** env vars and verify `/api/v1/internal/diagnostics/vercel-oidc` returns **`404`** on the rebuilt `p2-09b-02-preview` (`e112caf`) deployment.
3. **Explicit Approval for Stage D:** Confirm whether to create the 2 IAM identity resources above (`oidc.vercel.com/aadil-langs-projects` OIDC provider + `pursue-staging-oidc-federation-role`) in `ap-southeast-2` and run live Stage D STS federation verification.
