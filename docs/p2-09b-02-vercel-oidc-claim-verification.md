# PURSUE P2-09B-02 — Vercel OIDC Staging Claim Verification Report

- **Verification Date:** 2026-12-08
- **Target AWS Region:** `ap-southeast-2` (Sydney)
- **Live AWS / Billing Changes Made:** **None**
- **Vercel Production Changes / Deploys Made:** **None** (Production remains at `0513948` on `main`)
- **Preview Deployment Inspected:** `https://pursue-staging-a10xco4vk-aadil-langs-projects.vercel.app` (branch `p2-09b-02-preview`, commit `10ac766`)
- **Temporary Diagnostic Route Status:** **Removed from codebase after live capture**

---

## 1. Verified Vercel Project Configuration (`pursue-staging`)

Observed in the signed-in Vercel Dashboard (`https://vercel.com`):

- **Account / Team Slug:** `aadil-langs-projects` (`team_EKquyI5JFFGRIzuQ9RYZYIdD`, Plan: `Hobby`)
- **Project Name:** `pursue-staging`
- **Project ID:** `prj_aruO40rfJIIw86Rra00DwPs4ZePp`
- **Connected Git Repository:** `aadil-lang/Pursue` (Production Branch: `main`)
- **Production URL & Baseline:** `https://pursue-staging.vercel.app/` (commit `0513948` on `main`, untouched)
- **OIDC Federation (`Secure Backend Access with OIDC Federation`):** **Active / Configured** in **`Team` Issuer Mode** (`https://oidc.vercel.com/aadil-langs-projects`)
- **Deployment Protection:** `Vercel Authentication` is **ON** (`Standard Protection` protecting Preview deployments; Production open)

---

## 2. Live Staging Preview OIDC Claim Verification Results

Executed authenticated `GET /api/v1/internal/diagnostics/vercel-oidc` against Preview deployment `https://pursue-staging-a10xco4vk-aadil-langs-projects.vercel.app` (`HTTP 200`, `Cache-Control: no-store`, zero raw JWT or credentials returned/logged):

| Field / Claim | Verified Live Value (Observed 2026-12-08) |
| --- | --- |
| `jwks_verified` | `true` |
| `signing_alg` | `RS256` |
| `signing_kid` | `mrk-4302ec1b670f48a98ad61dade4a23be7` |
| `jwks_uri` | `https://oidc.vercel.com/aadil-langs-projects/.well-known/jwks` |
| `issuer` (`iss`) | `https://oidc.vercel.com/aadil-langs-projects` |
| `issuer_mode` | `team` |
| `audience` (`aud`) | `https://vercel.com/aadil-langs-projects` |
| `subject` (`sub`) | `owner:aadil-langs-projects:project:pursue-staging:environment:preview` |
| `iat` | `1796752699` (`2026-12-08T17:58:19+00:00`) |
| `nbf` | `1796752699` (`2026-12-08T17:58:19+00:00`) |
| `exp` | `1796759899` (`2026-12-08T19:58:19+00:00`) |
| Observed token lifetime (`exp - iat`) | **`7200` seconds (`2 hours`)** (`6040`s remaining at capture) |
| `project_claims.project` | `pursue-staging` |
| `project_claims.project_id` | `prj_aruO40rfJIIw86Rra00DwPs4ZePp` |
| `project_claims.owner` | `aadil-langs-projects` |
| `project_claims.owner_id` | `team_EKquyI5JFFGRIzuQ9RYZYIdD` |
| `project_claims.scope` | `owner:aadil-langs-projects:project:pursue-staging:environment:preview` |
| `environment_claims.environment` | `preview` |

---

## 3. Proposed AWS IAM OIDC Provider & Trust Policies (Not Applied to AWS)

> **Do not apply until P2-09B-03 and after verifying AWS Free Plan guardrails (`P2-09A`).**

### 3.1 AWS IAM OIDC Identity Provider (`aadil-langs-projects` Team Mode)
- **Provider Type:** OpenID Connect
- **Provider URL:** `https://oidc.vercel.com/aadil-langs-projects`
- **Audience:** `https://vercel.com/aadil-langs-projects`

### 3.2 Staging / Preview IAM Role Trust Policy (`PursueStagingVercelOIDCRole`)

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

### 3.3 Production IAM Role Trust Policy (Separate Role, KMS Key & S3 Bucket)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "PursueProductionOIDCOnly",
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<AWS_ACCOUNT_ID>:oidc-provider/oidc.vercel.com/aadil-langs-projects"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "oidc.vercel.com/aadil-langs-projects:aud": "https://vercel.com/aadil-langs-projects",
          "oidc.vercel.com/aadil-langs-projects:sub": "owner:aadil-langs-projects:project:<PRODUCTION_VERCEL_PROJECT_NAME>:environment:production"
        }
      }
    }
  ]
}
```

*(Note: Preview deployments carry `environment:preview`, so `StringEquals` on `environment:production` prevents Preview deployments from assuming any Production IAM Role. If `pursue-staging` itself stays staging-only and a separate Vercel project is used for Production, set `<PRODUCTION_VERCEL_PROJECT_NAME>` accordingly — Vercel UI showed `owner:aadil-langs-projects:project:pursue-staging:environment:production` for `pursue-staging`'s production slot.)*

---

## 4. P2-09B-01 Credential Provider Compatibility Summary

Verified against the observed live Preview claims in Section 2:

1. **Token Source Match:** FastAPI received the Vercel JWT via the request-scoped **`x-vercel-oidc-token`** header (`ContextVar` reset in middleware `finally`), matching [`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py).
2. **Audience Enforcement:** Live `aud` is `https://vercel.com/aadil-langs-projects`. Configure **`PURSUE_AWS_OIDC_AUDIENCE=https://vercel.com/aadil-langs-projects`** in Vercel hosted env vars so P2-09B-01 enforces pre-STS audience matching in addition to AWS STS trust validation.
3. **Issuer & Cryptographic Auth:** Tightened [`validate_vercel_oidc_jwt()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py) to allowlist `https://oidc.vercel.com(/...)` (matching `https://oidc.vercel.com/aadil-langs-projects`); runtime authentication relies on AWS STS `AssumeRoleWithWebIdentity` JWKS verification (never unverified decoding) and no static fallback is permitted in hosted AWS mode.
4. **Lifetime & Refresh Match:** Observed Vercel JWT lifetime of `7200`s (`2 hours`) integrates cleanly with `PURSUE_AWS_STS_DURATION_SECONDS=900` and `PURSUE_AWS_OIDC_REFRESH_BUFFER_SECONDS=300`.

---

## 5. Verification, Diagnostic Cleanup & Open User Actions

### 5.1 Code Cleanup Completed
- Removed `apps/api/src/pursue_api/api/routes/internal_diagnostics.py`, router registration, `vercel_oidc_jwks_verifier` app state, temporary `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS` / `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` settings in [`config.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py), and rate-limit route rule in [`rate_limit.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/rate_limit.py).
- Retained [`VercelOIDCJWKSVerifier`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/vercel_oidc_verifier.py) and updated [`test_vercel_oidc_diagnostics.py`](file:///c:/Projects/Pursue/apps/api/tests/test_vercel_oidc_diagnostics.py) to verify `404` route removal and RS256 JWKS verification.

### 5.2 Operator Cleanup Action Required in Vercel Dashboard (Mandatory)
- Because `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` was temporarily used during troubleshooting, **delete BOTH** `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS` and `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` from **`pursue-staging` -> Settings -> Environment Variables (Preview)** immediately, and push/redeploy `p2-09b-02-preview` so the diagnostic route is no longer live on Preview.

### 5.3 Backend Verification Results

| Command | Scope | Observed Result |
| --- | --- | --- |
| Live `GET /api/v1/internal/diagnostics/vercel-oidc` (`https://pursue-staging-a10xco4vk-aadil-langs-projects.vercel.app`) | Deployed Vercel Preview runtime (`10ac766`), `RS256` JWKS signature check against `https://oidc.vercel.com/aadil-langs-projects/.well-known/jwks` | **HTTP `200`** (`jwks_verified: true`) |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -m "not postgres_integration and not object_storage_integration" -v` | Non-Docker backend regression suite after removing temporary diagnostic route (`test_temporary_diagnostic_route_is_removed` returns `404`; `25` Docker tests deselected) | **131 passed, 25 deselected, 0 failed** (`20.84s`) |
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -v` | Full backend suite including Docker `postgres:16-alpine` & SeaweedFS S3 (run earlier with diagnostic route present, prior to final route-removal cleanup) | **157 passed, 0 failed, 0 skipped** (`127.94s`) |

---

## 6. GO / NO-GO Recommendation for P2-09B-03: **GO (CONDITIONAL ON CLEANUP + FREE PLAN CHECKS)**

**Verdict: GO for P2-09B-03 (first live AWS IAM OIDC federation test in `ap-southeast-2` Staging Preview).**

- Live Vercel Staging OIDC claims (`iss`, `aud`, `sub`, `exp`, `RS256` JWKS signature, and `team` mode) have now been directly captured and cryptographically verified from the deployed FastAPI runtime (`200 OK`).
- **Preconditions before creating AWS IAM / KMS / S3 resources in P2-09B-03:**
  1. Remove `PURSUE_ENABLE_VERCEL_OIDC_DIAGNOSTICS` and `PURSUE_ADMIN_DIAGNOSTICS_TOKEN` from Vercel Preview Environment Variables.
  2. Complete the P2-09A AWS Console billing guardrails (`$100` credit expiry, Free Tier alerts, Budget alert, and KMS CMK Free Plan eligibility check per [`docs/p2-09a-aws-free-plan-readiness.md`](file:///c:/Projects/Pursue/docs/p2-09a-aws-free-plan-readiness.md)).
