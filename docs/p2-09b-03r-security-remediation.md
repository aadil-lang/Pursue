# PURSUE P2-09B-03R — Pre-Stage-D Security Audit Remediation Report

> [!NOTE]
> **Superseded by AWS-Free Architecture Migration (2026-12-14):** AWS federation, AWS KMS, GCP KMS, and S3 adapters have been retired; non-AWS generic security hardening (secret redaction, diagnostic `404` removal, JWKS `RLock` + failed-fetch cooldown, desktop dependency separation) was carried forward into the AWS-free implementation. See [aws-free-architecture-migration.md](file:///c:/Projects/Pursue/docs/aws-free-architecture-migration.md).

- **Date:** 2026-12-09
- **Source of Truth:** Pre-Stage-D Read-Only Security Audit (Findings 1–10)
- **AWS / Vercel Actions Executed:** **None** (local implementation & verification only; zero AWS resource creation/modification, zero live STS calls, zero Vercel deploys or env changes, zero git commits/pushes)
- **Full Regression Suite Result:** **`169 passed, 0 failed, 0 skipped`** (`90.34s`, `1 warning`)

---

## 1. Executive Remediation Status vs. Audit Findings (1–10)

| # | Audit Area | Prior Verdict | Current Local Status | Live / Platform Caveat |
|---|---|---|---|---|
| 1 | `ContextVar` isolation (concurrent async, nested, exceptions, cancellations, child tasks) | `FAIL` | **PASS (Locally Verified)** | Verified via simulated ASGI concurrency/cancellation/detached-task tests |
| 2 | STS credential leakage or cross-request/cross-user reuse | `FAIL` | **PASS (Locally Verified)** | Verified via mocked STS & KMS; live STS remains **NEEDS LIVE VERIFICATION** |
| 3 | Same OIDC token digest causing cross-request credential reuse | `PASS` *(gaps)* | **PASS (Locally Verified)** | Concurrent identical-token async test added (mocked STS) |
| 4 | JWKS cache concurrency & signature verification | `FAIL` | **PASS (Locally Verified)** | Tested with `httpx.MockTransport`; live Vercel JWKS endpoint rotation untested in Stage D |
| 5 | Exact `iss`, `aud`, `sub`, `exp`, and `nbf` enforcement | `FAIL` | **PASS (Locally Verified)** | Strict claim & config guards verified locally |
| 6 | Production-role isolation & negative test validity | `FAIL` + `NEEDS LIVE VERIFICATION` | **Local Fix PASS / NEEDS LIVE VERIFICATION** | Local test confirms strict `AccessDenied`-only gate; live AWS IAM isolation requires Stage D |
| 7 | Credential & JWT redaction in logs, exceptions, `repr`, and test failures | `FAIL` | **PASS (Locally Verified)** | Tracebacks scrubbed + tests compare SHA-256 digests |
| 8 | `boto3` dependency & hosted deployment footprint assumptions | `NEEDS LIVE VERIFICATION` | **Manifest Reconciled / NEEDS LIVE VERIFICATION** | Desktop-only `sqlcipher3`/`keyring` removed from Vercel install surface; Linux `manylinux` bundle size requires Vercel Preview build |
| 9 | Middleware context cleanup under every exit path | `PASS` *(gaps)* | **PASS (Locally Verified)** | Early `401`/`403`, unhandled `500`, `CancelledError`, and detached task tests added |
| 10 | Trust policy correctness & least privilege | `NEEDS LIVE VERIFICATION` | **Static Design PASS / NEEDS LIVE VERIFICATION** | Stage C templates unchanged (`StringEquals`, `DurationSeconds=900`, zero service policies); live AWS STS check pending Stage D |

---

## 2. Detailed Remediation by Scope Item

### Scope 1 — Fix Headerless HTTP OIDC Token Fallback
- **Original Finding:** Audit #2 (`FAIL`) — `resolve_vercel_oidc_token()` fell back to `VERCEL_OIDC_TOKEN_FILE` and `VERCEL_OIDC_TOKEN` whenever `x-vercel-oidc-token` was absent.
- **Root Cause:** `current_vercel_oidc_token_ctx` stored `None` when the header was missing, making a headerless HTTP request indistinguishable from a CLI/non-HTTP invocation.
- **Fix:** Added [`RequestAWSSecurityScope`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py#L51-L78) and `current_request_aws_scope_ctx` bound by [`request_context_middleware`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py#L619-L645). In [`resolve_vercel_oidc_token()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py#L276-L329), whenever `current_request_aws_scope_ctx.get()` is non-`None` and `scope.oidc_token` is empty/`None`, execution fails closed immediately with `AWSCredentialsError` and never reads `VERCEL_OIDC_TOKEN_FILE` or `VERCEL_OIDC_TOKEN`.
- **Verification (Mocked):** `test_missing_http_oidc_header_fails_closed_when_env_and_file_set` verifies HTTP requests lacking `x-vercel-oidc-token` return `503 aws_credentials_unavailable` with `0` STS calls even when both `VERCEL_OIDC_TOKEN` and `VERCEL_OIDC_TOKEN_FILE` are populated.

### Scope 2 — Mandatory `iss`, `aud`, `sub`, and `request_scoped_credentials` in Hosted Modes
- **Original Finding:** Audit #2 & #5 (`FAIL`) — `aws_oidc_issuer`, `aws_oidc_audience`, `aws_oidc_subject` defaulted to `None` and were unchecked by [`Settings`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py#L431-L489); `request_scoped_credentials` defaulted to `False` on `VercelOIDCAWSCredentialProvider` and could be disabled in hosted configs.
- **Root Cause:** `_validate_aws_oidc_config()` only checked `aws_role_arn` and region, and allowed wildcard/missing subject claims and `aws_oidc_request_scoped_credentials=False`.
- **Fix:** Updated [`_validate_aws_oidc_config()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py#L431-L489) to require non-empty `aws_oidc_issuer`, `aws_oidc_audience`, non-wildcard `aws_oidc_subject` (`*`/`?` rejected), and `aws_oidc_request_scoped_credentials=True` in `vercel_staging` and `hosted_postgres` whenever hosted AWS KMS/S3 or `aws_role_arn` is active. Changed [`VercelOIDCAWSCredentialProvider.__init__`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py#L429-L515) defaults to `require_jwks_verification=True`, `require_strict_claims=True`, and `request_scoped_credentials=True`, and passed `require_strict_claims=True` from [`build_hosted_aws_credential_provider()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py#L30-L60).
- **Verification:** `test_strict_hosted_configuration_and_provider_validation` plus updated strict `Settings` fixtures in `test_aws_oidc_credentials.py` and `test_hosted_auth.py`.

### Scope 3 — JWKS Cache Refresh Amplification, Malformed Claims, Key Handling & Event-Loop Safety
- **Original Finding:** Audit #4 & #5 (`FAIL`) — `_resolve_signing_key` dropped `self._lock` before HTTP fetch, lacked unknown-`kid` cooldown, accepted unguarded `NaN`/`Infinity` floats, mismatched `kid=None` cache-hit vs miss behavior, ignored JWK `alg` mismatches, and ran synchronous `httpx.Client` on `async def` event loops.
- **Root Cause:** No per-issuer singleflight fetch lock, no fetch timestamp cooldown, no `math.isfinite` guard or `parse_constant` rejection, and no `asyncio.to_thread` async API.
- **Fix:** In [`vercel_oidc_verifier.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/vercel_oidc_verifier.py#L101-L263) and [`aws_credentials.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py#L183-L250):
  - Added per-issuer singleflight `_fetch_locks`, `jwks_refresh_cooldown_seconds=60`, and `_last_fetch_mono` double-checked locking so cold-start storms perform 1 fetch and unknown/forged `kid` attempts within cooldown fail closed without hitting JWKS.
  - Unified `_lookup_key_from_map` across cache hit and miss, enforced JWK `alg` matching against JWT header `alg`, added `_coerce_finite_int` (`math.isfinite`) and JSON `parse_constant` rejection for `NaN`/`Infinity`, and required string-only `aud` arrays.
  - Added non-blocking `averify_token()`, `aget_credentials()`, `averify_aws_sts_federation()`, and `averify_disallowed_role_denied()` via `asyncio.to_thread`.
- **Verification (Mocked HTTP):** `test_malformed_exp_nbf_aud_sub_and_jwk_alg_mismatch_fail_closed` and `test_forged_kid_cooldown_prevents_jwks_amplification_and_concurrent_singleflight`.

### Scope 4 & 5 — `verify_disallowed_role_denied()` Strict `AccessDenied` Gate & Universal JWKS/Claim Enforcement
- **Original Finding:** Audit #5 & #6 (`FAIL` + `NEEDS LIVE VERIFICATION`) — `verify_disallowed_role_denied()` skipped JWKS verification and caught bare `Exception` (treating DNS/network/auth failures as isolation proof); legacy tests bypassed JWKS checks.
- **Root Cause:** `verify_disallowed_role_denied()` called structural `validate_vercel_oidc_jwt()` directly and returned `True` in an unguarded `except Exception:`.
- **Fix:** [`verify_disallowed_role_denied()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/aws_credentials.py#L879-L945) now validates via `provider._validate_and_resolve_token(now)` (running full JWKS + exact claim checks) and returns `True` **only** when AWS STS returns `AccessDenied` or `AccessDeniedException`, failing closed with `AWSCredentialsError` on network, timeout, invalid-token, or unexpected success responses. All `VercelOIDCAWSCredentialProvider` exchanges default `require_jwks_verification=True` and `require_strict_claims=True`.
- **Verification (Mocked STS/HTTP):** `test_disallowed_role_isolation_requires_explicit_access_denied_and_jwks` confirms `ConnectionError` and forged signatures fail closed, while explicit `AccessDenied` passes. **Live AWS IAM isolation remains `NEEDS LIVE VERIFICATION` until Stage D.**

### Scope 6 — Middleware `ContextVar` Cleanup, Concurrent Isolation & Detached Child Tasks
- **Original Finding:** Audit #1, #3 & #9 (`FAIL` / gaps) — `.set()` sat before `try:`, mutable `req_cache` dict was not `.clear()`ed on exit, and detached `asyncio.create_task` children could inherit copied `Context` values past request completion.
- **Root Cause:** Resetting a `ContextVar` in parent `finally:` does not revoke a `Context` copy already captured by an active child `asyncio.Task` or clear its shared `dict` reference.
- **Fix:** [`request_context_middleware`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py#L597-L845) now initializes handles to `None` before `try:`, binds `RequestAWSSecurityScope` inside `try:`, and calls `aws_scope.close_and_clear()` in `finally:` before resetting all `ContextVar` handles in reverse order. Both `resolve_vercel_oidc_token()` and `get_credentials()` fail closed if `scope.active` is `False`, and `req_cache` keys by unique `provider._instance_id` rather than `id(self)`.
- **Verification (Simulated ASGI):** `test_concurrent_async_identical_and_different_token_requests_never_share_sts_creds` (6 concurrent identical-token + mixed-token async requests via `httpx.ASGITransport`) and `test_detached_task_cancellation_exception_and_early_exit_cleanup` (detached `asyncio.create_task`, unhandled `500`, early `401`/`403`, and mid-flight `asyncio.CancelledError`).

### Scope 7 — `AWSKMSProvider` Temporary Credential Retention
- **Original Finding:** Audit #2 (`FAIL`) — `AWSKMSProvider` cached `_dynamic_client` and `_dynamic_creds_key` (holding temporary STS creds) on the app-wide singleton across invocations.
- **Root Cause:** `_get_client()` stored temporary credentialed boto3 clients on `self._dynamic_client`.
- **Fix:** Replaced `_get_client()` with [`_borrow_client()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/aws_kms.py#L77-L130): when `self._credential_provider` is set inside an active HTTP `RequestAWSSecurityScope`, clients live solely in `scope.kms_clients` and are closed/cleared in middleware `finally:`; outside HTTP request scopes, an ephemeral client is built per KMS operation and closed immediately in `finally:`. `self._dynamic_client` is never populated for credential providers.
- **Verification (Mocked KMS):** `test_aws_kms_provider_isolates_credentials_and_retains_zero_singleton_clients` and updated `test_aws_kms_rotates_boto_client_when_sts_credentials_refresh`.

### Scope 8 — Federation-Only Provider Initialization Without S3/KMS
- **Original Finding:** Audit #2 (`Stage D note`) — `create_app()` only built `shared_aws_credential_provider` when `aws_kms` or AWS S3 was active.
- **Root Cause:** Guard in [`main.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py#L171-L185) gated provider initialization on KMS/S3 provider selection.
- **Fix:** [`create_app()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py#L171-L185) now initializes `shared_jwks_verifier` and `app.state.aws_credential_provider` whenever `aws_role_arn` is non-empty, even when `kms_provider="none"` and `object_storage_provider="none"`. Also removed duplicate import lines from [`integrations/kms/__init__.py`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/integrations/kms/__init__.py#L9-L13).
- **Verification:** `test_create_app_initializes_federation_only_provider_without_kms_or_s3`.

### Scope 9 — Traceback & Test Failure Redaction
- **Original Finding:** Audit #7 (`FAIL`) — `JsonFormatter.formatException` emitted unredacted tracebacks, `aws_credentials.py` / `aws_kms.py` chained raw external exceptions (`from exc`), and test assertions directly compared raw `.session_token`/credential strings.
- **Root Cause:** `SensitiveDataFilter` inspected only `extra` keys, not formatted exception strings or message strings, and `from exc` attached `ClientError` causes.
- **Fix:** Added [`redact_secret_patterns()`](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/logging.py) scrubbing compact JWTs, `ASIA`/`AKIA` keys, `Bearer` tokens, and named credential query/header pairs across `JsonFormatter` messages, `sanitize_value`, and `JsonFormatter.formatException()`. Updated `aws_credentials.py` and `aws_kms.py` error wrappers to raise sanitized exceptions `from None` without chaining raw upstream exceptions. Updated test assertions in `test_aws_federation.py` and `test_aws_oidc_credentials.py` to compare SHA-256 digests (`_sha256(...)`) rather than raw credentials.
- **Verification:** `test_traceback_and_federation_exception_secret_redaction` and `test_federation_verification_redacts_secrets_and_validates_settings`.

### Scope 10 — Reconcile Hosted Dependencies & Remove Desktop Packages
- **Original Finding:** Audit #8 (`NEEDS LIVE VERIFICATION`) — `apps/api/pyproject.toml` included desktop-only `sqlcipher3` and `keyring` in `[project].dependencies` while omitting `google-auth` present in `requirements-hosted.txt`.
- **Root Cause:** Local desktop packages were declared alongside hosted runtime packages in `[project].dependencies`, which Vercel installs from (`root: "apps/api/"` in `vercel.json`).
- **Fix:** Removed `keyring` and `sqlcipher3` from `[project].dependencies` in [`apps/api/pyproject.toml`](file:///c:/Projects/Pursue/apps/api/pyproject.toml#L10-L33) (moving them to `[project.optional-dependencies].local`), added `google-auth>=2.35.0,<3.0.0`, and aligned `PyJWT[crypto]>=2.9.0,<3.0.0` across both [`pyproject.toml`](file:///c:/Projects/Pursue/apps/api/pyproject.toml#L22) and [`requirements-hosted.txt`](file:///c:/Projects/Pursue/apps/api/requirements-hosted.txt#L14).
- **Verification & Remaining Platform Limitation:** `test_hosted_requirements_pins_kms_providers_and_excludes_desktop_libs` passes locally. Actual Linux `manylinux_x86_64` wheel sizes and Vercel Serverless bundle size with `boto3` and without `sqlcipher3`/`keyring` remain **NEEDS LIVE VERIFICATION** until an authorized Vercel Preview deployment runs.

---

## 3. Full Regression Verification Executed After All Edits

| Suite / Command | Environment & Mocks | Result |
|---|---|---|
| `apps\api\.venv\Scripts\python.exe -m pytest -c apps\api\pyproject.toml apps\api\tests -v` | Mocked AWS STS / KMS / JWKS HTTP transports + live local Docker `postgres:16-alpine` & SeaweedFS S3 (`task-5892`) | **`169 passed, 0 failed, 0 skipped`** (`90.34s`, `1 warning`) |

---

## 4. Remaining Limitations & `NEEDS LIVE VERIFICATION` Gate

1. **Live AWS STS & Production-Role Isolation (`NEEDS LIVE VERIFICATION`):** Real `sts:AssumeRoleWithWebIdentity`, `sts:GetCallerIdentity`, IAM OIDC provider thumbprint verification, and AWS IAM denial against an unrelated role ARN can only be proven in Stage D after explicit authorization.
2. **Linux Vercel Build Footprint (`NEEDS LIVE VERIFICATION`):** Removing `sqlcipher3`/`keyring` and adding `boto3`/`google-auth` in `apps/api/pyproject.toml` has not yet been built on Vercel's Linux `x86_64` builder.
3. **Diagnostic `404` on Rebuilt Preview & Vercel Cleanup:** As noted in `p2-09b-03`, live `HTTP 404` confirmation on `p2-09b-02-preview` (`e112caf`) behind Vercel `Standard Protection` remains pending signed-in browser or authenticated `vercel curl` verification.
4. **Next Gate:** Conduct a fresh read-only security audit of these P2-09B-03R remediations before committing, pushing, deploying to Vercel Preview, or creating Stage D AWS IAM resources.
