# ADR 0013: Local API Session Authentication & Browser-Origin Hardening

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Even though PURSUE binds to `127.0.0.1:8000` by default, any unauthenticated process or cross-origin localhost page could previously invoke candidate, resume, discovery, or Gemini credential endpoints.

## Decision

1. **Cryptographically Random Local Bearer Session (`LocalSessionTokenManager`)**:
   - Generates a 256-bit URL-safe token (`secrets.token_urlsafe(32)`).
   - Verified via `hmac.compare_digest` in HTTP middleware across all routes except `GET /health` and CORS `OPTIONS` preflight.
   - `X-Owner-ID` remains strictly advisory local logical partitioning (`local-default`), never authentication.
   - Persists in OS Credential Manager (`pursue.local.api` / `api-session-token`) in dev/prod unless `PURSUE_API_SESSION_TOKEN` is supplied via process environment or `PURSUE_API_TOKEN_STORE=in_memory` is configured. Never stored in plaintext files, browser `localStorage`, `sessionStorage`, URLs, or logs.
2. **Browser-Origin & Fetch Metadata Enforcement (`validate_browser_origin_and_csrf`)**:
   - `CORSMiddleware` wraps outermost with explicit origin allowlist (`*` rejected by `Settings`), `allow_credentials=False`, and `Authorization` permitted in `allow_headers`.
   - Middleware rejects unexpected `Origin` headers (including `null`) with `403 untrusted_origin`, blocks untrusted `Sec-Fetch-Site: cross-site` requests with `403 cross_site_request_blocked`, and blocks state-changing `Sec-Fetch-Mode: navigate` calls while continuing to allow legitimate non-browser CLI callers that present a valid bearer token without `Sec-Fetch-*` headers.
3. **Desktop Sidecar / Development Limitation**:
   - `apps/desktop/src-tauri` does not yet launch or bundle the Python API sidecar cleanly, so the static WebView/browser client (`apps/web/src/lib/api-client.ts`) holds the token strictly in JS memory entered via the masked unlock UI (`ProfileWorkspace` / `BackendStatusCard`) rather than bundling any secret or writing browser storage. Once sidecar spawning is added to Tauri, an ephemeral per-launch token should be passed directly via sidecar env + `#[tauri::command]` IPC.
