# PURSUE P2-09B-02 — Vercel OIDC Staging Claim Verification Report

- **Verification Date:** 2026-12-07
- **Target AWS Region:** `ap-southeast-2` (Sydney)
- **Live AWS / Billing Changes Made:** **None**
- **Vercel Production Changes / Deploys Made:** **None**
- **Git Commits Pushed:** **None**
- **Live Staging Project Inspection:** **Verified (Read-Only in Vercel Dashboard)**
- **Live Staging Endpoint Token Claim Verification:** **Pending Explicit Approval for Preview Env Vars & Preview Deploy**

---

## 1. Vercel Project Configuration Status (Observed Live 2026-12-07)

Read-only inspection of the signed-in Vercel Dashboard confirmed the exact `pursue-staging` project configuration (zero settings or env vars modified):

- **Account / Team Slug:** `aadil-langs-projects` (**Hobby** plan)
- **Project Name:** `pursue-staging`
- **Project ID:** `prj_aruO40rfJIIw86Rra00DwPs4ZePp`
- **Connected Git Repository:** `aadil-lang/Pursue` (Production Branch: `main`)
- **Latest Production Deployment:** `https://pursue-staging.vercel.app/` (`Ready`, commit `0513948` on `main`)
- **Recent Preview Deployment:** `https://pursue-staging-git-p2-00-preview-aadil-langs-projects.vercel.app/` (`Ready`, commit `b6cae83` on `p2-00-preview`)
- **OIDC Federation (`Secure Backend Access with OIDC Federation`):** **Active / Configured** (`Team` Issuer Mode selected; unselected alternative is `Global`)
  - **Displayed Issuer URL (`iss`):** `https://oidc.vercel.com/aadil-langs-projects`
  - **Displayed Example `aud`:** `https://vercel.com/aadil-langs-projects`
  - **Displayed Example `sub`:** `owner:aadil-langs-projects:project:pursue-staging:environment:production`
- **Deployment Protection:** `Vercel Authentication` is **ON** (`Standard Protection` — protects Preview deployments; Production is open)
- **Existing Environment Variables (`pursue-staging`):** `PURSUE_RUNTIME_MODE` and `PURSUE_ENV` (`Production and Preview`), System Environment Variables enabled, no shared env vars linked.

> **Important Epistemic Boundary:** The issuer/audience/subject values above are **Vercel Dashboard configuration displays** — they have **not yet** been cryptographically verified from a live `x-vercel-oidc-token` JWT inside the deployed FastAPI runtime (`pursue-staging` currently runs baseline commit `0513948`, before P2-09B-01/02 existed).

---

## 2. Diagnostic Endpoint Implemented (Fail-Closed & Default-Disabled)

- **Route:** `GET /api/v1/internal/diagnostics/vercel-oidc` ([`internal_diagnostics.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/api/routes/internal_diagnostics.py))
- **JWKS Verifier:** [`VercelOIDCJWKSVerifier`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/vercel_oidc_verifier.py)
- **Security Controls Verified Locally:**
  - **Disabled by Default (`404`):** Controlled by `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS=false` (default `False` in [`config.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py)).
  - **Strict Fail-Closed Administrative Auth (`401` / `403` / `503`):**
    - Accepts `Authorization: Bearer <PURSUE_ADMIN_DIAGNOSTICS_TOKEN>` (minimum 24 characters, compared with `hmac.compare_digest`), OR — strictly in `vercel_staging`/`local` modes — an explicitly env-configured `PURSUE_API_SESSION_TOKEN` (`storage_kind == "env"`).
    - **Rejects random in-memory startup tokens (`503 admin_access_not_configured`)** and **never permits regular candidate OIDC user sessions in `hosted_postgres` mode** to read internal OIDC diagnostics.
  - **Header-Only Token Extraction:** Reads strictly from `current_vercel_oidc_token_ctx` (`x-vercel-oidc-token` header). Rejects query parameters and request bodies (`400 unsupported_token_input`), and refuses `VERCEL_OIDC_TOKEN` env fallback.
  - **SSRF Guard & Cryptographic JWKS Verification:** Enforces `iss` matching `^https://oidc\.vercel\.com(?:/[a-zA-Z0-9._-]+)?$`, fetches discovery/JWKS strictly over HTTPS from `oidc.vercel.com` / `vercel.com`, and verifies JWT signature, `exp`, `nbf`, and `iss` via `PyJWT` (`PyJWK`).
  - **Sanitized Response (`Cache-Control: no-store`):** Returns only `jwks_verified`, `signing_alg`, `signing_kid`, `issuer`, `issuer_mode`, `jwks_uri`, `audience`, `subject`, `exp`, `exp_iso`, `iat`, `iat_iso`, `nbf`, `nbf_iso`, `observed_lifetime_seconds`, `remaining_seconds`, `project_claims`, `environment_claims`, and `configured_audience_matches`. Never returns or logs the raw JWT or credentials.

---

## 3. Observed Live Staging Token Claims

- **Status:** **PENDING PREVIEW DEPLOYMENT APPROVAL** (OIDC settings inspected in Vercel UI, **not yet** verified from a live `x-vercel-oidc-token` HTTP header in FastAPI).
- **Placeholder Table (To Fill Upon Live Preview Execution):**
  - `iss`: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - `issuer_mode`: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - `aud`: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - `sub`: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - `signing_alg` / `signing_kid`: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - `exp` / `iat` / observed lifetime: `<PENDING_LIVE_STAGING_OBSERVATION>`
  - Project / Environment identity claims: `<PENDING_LIVE_STAGING_OBSERVATION>`

---

## 4. Proposed AWS IAM OIDC Provider & Trust Policy Templates (Pre-Verification Placeholders)

> **CRITICAL:** Do **not** create or apply these in AWS until Section 3 is populated with actual observed claims from Staging.

### 4.1 AWS IAM OIDC Identity Provider (Draft Template)
- **Provider Type:** OpenID Connect
- **Provider URL:** `https://oidc.vercel.com/<OBSERVED_TEAM_SLUG>` *(or `https://oidc.vercel.com` if Global mode is observed)*
- **Audience:** `<OBSERVED_AUD_CLAIM>` *(typically `https://vercel.com/<OBSERVED_TEAM_SLUG>`)*

### 4.2 Staging / Preview Trust Policy Template (Isolated From Production)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PursueStagingPreviewOIDCOnly",
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/<OBSERVED_PROVIDER_HOST_AND_PATH>"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "<OBSERVED_PROVIDER_HOST_AND_PATH>:aud": "<OBSERVED_AUD_CLAIM>",
          "<OBSERVED_PROVIDER_HOST_AND_PATH>:sub": "<OBSERVED_STAGING_OR_PREVIEW_SUB_CLAIM>"
        }
      }
    }
  ]
}
```

### 4.3 Production Trust Policy Template (Separate IAM Role Required)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PursueProductionOIDCOnly",
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/<OBSERVED_PROVIDER_HOST_AND_PATH>"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "<OBSERVED_PROVIDER_HOST_AND_PATH>:aud": "<OBSERVED_AUD_CLAIM>",
          "<OBSERVED_PROVIDER_HOST_AND_PATH>:sub": "owner:<OBSERVED_TEAM_SLUG>:project:<OBSERVED_PRODUCTION_PROJECT_NAME>:environment:production"
        }
      }
    }
  ]
}
```

*(Production must use a separate IAM Role, separate KMS key, and separate S3 bucket so Preview `sub` claims can never assume the Production role.)*

---

## 5. P2-09B-01 Compatibility Audit & Fixes Applied

Audited [`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py) against all P2-09B-02 Section 5 criteria:
1. **Vercel Token Source:** Consumes request-scoped `x-vercel-oidc-token` via `ContextVar` first (matching Vercel Functions), followed by `VERCEL_OIDC_TOKEN_FILE` and `VERCEL_OIDC_TOKEN`.
2. **Expected Audience Validation:** Validates `aud` against `PURSUE_AWS_OIDC_AUDIENCE` when configured, and leaves authoritative audience/signature verification to AWS STS `AssumeRoleWithWebIdentity`. **Action after live observation:** configure `PURSUE_AWS_OIDC_AUDIENCE` explicitly to the observed `aud` claim.
3. **Discrepancy Fixed — Issuer Allowlist in Pre-Flight Validator:** Tightened [`validate_vercel_oidc_jwt()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py) so non-Vercel `iss` strings (outside `^https://oidc\.vercel\.com(?:/[a-zA-Z0-9._-]+)?$`) fail closed before STS exchange.
4. **No Unverified Auth Trust:** Pre-flight JWT claim decoding is never used for application authorization; `VercelOIDCJWKSVerifier` uses cryptographic `PyJWK` + JWKS verification, and P2-09B-01 uses AWS STS `AssumeRoleWithWebIdentity`.
5. **No Static Fallback in Hosted Mode:** Verified `Settings` rejects static S3 keys and missing `PURSUE_AWS_ROLE_ARN`, STS uses `Config(signature_version=UNSIGNED)`, and `LocalBoto3CredentialProvider(hosted_mode=True)` fails closed.
6. **Request Context Isolation & Expiration:** `current_vercel_oidc_token_ctx` resets in middleware `finally` on every request; raw OIDC JWTs are never cached across requests; cached STS credentials expire strictly at/before `Expiration` with proactive `refresh_buffer_seconds` refresh.

---

## 6. Local Verification Performed & Cleanup Procedure

### 6.1 Local & Docker Verification Executed

| Suite / Command | Scope & Mocking Boundary | Observed Result |
| --- | --- | --- |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests\test_vercel_oidc_diagnostics.py apps\api\tests\test_aws_oidc_credentials.py apps\api\tests\test_vercel_staging.py -vv` | Diagnostic endpoint guards (`404`/`503`/`401`/`403`/`400`), real RS256 RSA/JWKS checks via `httpx.MockTransport`, SSRF guard, mocked STS exchange/refresh/SigV4 tests, plus `vercel_app` & `vercel_staging` smoke tests (run after final dependency & rate-limit edits) | **18 passed, 0 failed, 0 skipped** (`2.26s`) |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -v` | Prior full backend regression suite including Docker `postgres:16-alpine` & SeaweedFS S3 (executed prior to final `pyproject.toml` `PyJWT[crypto]` & diagnostic rate-limit classification tweaks) | **157 passed, 0 failed, 0 skipped** (`127.94s`) |

### 6.2 Blocking Items Required to Complete Live Token Verification (Task 8–10)
1. **Explicit User Approval** to add two **Preview-only** environment variables on `pursue-staging` (`PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS=true` and `PURSUE_ADMIN_DIAGNOSTICS_TOKEN=<random temporary secret>`), leaving `Production` completely untouched.
2. **Explicit User Approval** to trigger one **non-production Preview deployment** (either via Vercel CLI `vercel deploy` without `--prod` or a dedicated preview branch) so `GET /api/v1/internal/diagnostics/vercel-oidc` can be queried on Preview (accounting for Vercel `Standard Protection` via the signed-in browser session or temporary Preview Bypass).

### 6.3 Cleanup Instructions After Live Verification
1. Unset or set `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS=false` and remove `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` from Vercel Preview/Staging environment variables (and keep unset in Production).
2. Optionally delete [`internal_diagnostics.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/api/routes/internal_diagnostics.py) and its router registration from [`main.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py) (or leave disabled `False` until decommissioned).

---

## 7. GO / NO-GO Recommendation for P2-09B-03: **NO-GO (HOLD)**

**Verdict: NO-GO for creating AWS IAM OIDC Providers, IAM Roles, KMS keys, or S3 buckets in P2-09B-03 until live Vercel Staging claims are observed.**

- Code readiness (`VercelOIDCAWSCredentialProvider`, `VercelOIDCJWKSVerifier`, and restricted fail-closed diagnostic route) is complete and verified locally.
- Live AWS federation **must remain on hold** until a non-production Preview deployment confirms the actual `x-vercel-oidc-token` JWT claims (`iss`, `aud`, `sub`, `exp`, `signing_kid`, and environment fields) returned by Vercel's runtime (pending explicit approval to set Preview-only diagnostic env vars and trigger a Preview deployment).
