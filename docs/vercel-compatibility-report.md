# PURSUE Phase 2 — Vercel Deployment Compatibility Report

> **Verification Scope**: Local repository audit and reproducible local build/runtime verification executed directly against `apps/web`, `apps/api`, and `packages/contracts`.
> **Live Cloud Deployment Disclosure**: The `vercel` CLI is not installed in this environment (`Get-Command vercel` empty), and no live Vercel account credentials or linked Vercel project exist here. **No live `vercel deploy` to Vercel cloud infrastructure was executed**; items requiring live Vercel platform provisioning are explicitly marked **Unverified Live** below.

---

## 1. Verification Summary Matrix

| Area | Check Performed | Result / Measured Output | Compatibility Verdict & Required Adaptation |
| :--- | :--- | :--- | :--- |
| **Next.js Build (`apps/web`)** | Executed `npm run build:web` (`tsc` / `next build` non-static) | **Exit 0**; `4/4` routes built (`/` `43.9 kB`, First Load JS `147 kB`) with `@pursue/contracts` transpiled | **Compatible**. Minor fix needed in [api-client.ts](file:///c:/Projects/Pursue/apps/web/src/lib/api-client.ts#L93-L99): `getApiBaseUrl()` falls back to `"http://127.0.0.1:8000"` when `NEXT_PUBLIC_API_BASE_URL` is empty; must support `""` (relative same-origin `/api/v1/...`) on Vercel. Also add `credentials: "include"` when switching to `HttpOnly` cookies. |
| **FastAPI App & OpenAPI Import** | Executed Python ASGI creation (`create_app(...)`) across all 12 routers | **Verified**: `75` OpenAPI paths, `85` HTTP operations load cleanly | **Incompatible as-is entrypoint**: [main.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/main.py) exports `create_app()` factory (no module-level `app`), lives under `apps/api/src/`, and `lifespan` initializes local SQLCipher + `asyncio` `DiscoveryScheduler`. Must expose `app = create_app()` in a Vercel Python entrypoint (`api/index.py` or configured `entrypoint`) and disable local `lifespan` SQLCipher/scheduler initialization in hosted mode. |
| **Python Bundle Size** | Measured `apps/api/.venv/Lib/site-packages` directly on disk | **Current total**: `121.83 MB` (`57` dists). **Hosted runtime est.** (excluding `sqlcipher3` `5.81 MB`, `pytest`, `jsonschema`, `websockets`): **`110.84 MB`** (`pymupdf` `52.90 MB`, `cryptography` `10.83 MB`, `lxml` `8.70 MB`, `google-genai` `7.03 MB`, `pydantic_core` `6.04 MB`) | **Compatible**. Well under Vercel Python Function's standard **500 MB** uncompressed limit (with **5 GB** available via Large Functions beta on Fluid Compute). Note: `sqlcipher3` and `keyring` must be removed from hosted requirements to avoid native `libsqlcipher` / DBus Linux build issues. |
| **Resume Extraction & Document Export** | Audited [resumes.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/resumes.py) & [applications.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/domain/applications.py) | `pymupdf` (`.pdf`), `python-docx` (`.docx`), `tempfile.mkstemp(dir=None)` uses OS `/tmp` and unlinks in `finally:`; `Settings.max_upload_size_bytes = 10 MB` | **Partial Compatibility (Blocker on >4.5 MB uploads)**: Temporary extraction cleanly writes to `/tmp` (`500 MB` ephemeral limit) and works on read-only `/var/task`, **however** Vercel enforces a hard **4.5 MB** HTTP request/response payload cap. Existing `10 MB` direct multipart upload fails above `4.5 MB` with `413` unless migrated to direct-to-object-storage presigned upload. PDF/DOCX exports remain small (`< 500 KB`) and fit within `4.5 MB` responses. |
| **Persistence & State** | Audited [sqlite.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/sqlite.py), [keys.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/persistence/keys.py), [security.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/security.py) | Local SQLCipher file, OS `keyring`, in-memory `_ConsentGrant`, in-memory `CareerCoordinator` locks/dedup | **Incompatible with Serverless**: Ephemeral container filesystems lose SQLite files across invocations/scale-out, and desktop `keyring` fails in containers. Must move to Vercel Marketplace Postgres + KMS + DB-backed consent & coordinator state. |
| **Execution Time & Background Work** | Audited `DiscoveryService.crawl_source` + `CareerCoordinator.on_discovery_completed` | Manual crawl runs inline HTTP crawl + public employer website research + per-job URL verification + decision batch before returning `200 OK` | **Timeout Risk**: Standard Vercel Functions default to `300s` max duration (and browser gateways time out sooner on idle UX). Crawls across many sources/employers can exceed API request latency budgets; must enqueue crawl/coordinator tasks to **Vercel Queues / Workflows** (300s default step, extendable to 1,800s with Fluid Compute). |
| **Environment Configuration** | Audited [config.py](file:///c:/Projects/Pursue/apps/api/src/pursue_api/core/config.py) & [.env.example](file:///c:/Projects/Pursue/.env.example) | Typed `PURSUE_*` settings (`Settings`), wildcard CORS `*` already forbidden | **Compatible with Extension**: Keep `Settings` pattern; add Postgres DSN, KMS Key ARN, Object Store bucket/endpoint, OIDC issuer/secret, `CRON_SECRET`, and Notification API key. Remove `in_memory_test` outside `env="test"`. |
| **Single vs. Two Vercel Projects** | Evaluated monorepo (`apps/web`, `packages/contracts`, `apps/api`) | Root `package.json` uses npm workspaces; `apps/web` transpiles `@pursue/contracts`; `apps/api` uses `pyproject.toml` | **Recommended: Single Project (Vercel Services)** if Vercel Services builds both npm workspace `apps/web` and `apps/api` cleanly (tested in P2-00 POC); otherwise **Two Projects** sharing parent root domain cookies. |
| **CI/CD & Live Vercel Runtime** | Checked `.github` and `vercel.json` | Neither exists in Phase 1; `vercel` CLI absent; **105 pytest** and **14 web tests** pass locally | **Unverified Live**: Real Linux wheel builds (`pymupdf`), Vercel Services routing in monorepo, Vercel Queues/Workflows Python SDK behavior in production, Vercel Cron triggering, and Marketplace Postgres TLS latency remain to be verified against a live staging Vercel project in Phase 2 step `P2-00`. |

---

## 2. Reproducible Local Verification Commands

```powershell
# 1. Next.js SSR production build (run from repo root)
npm run build:web

# 2. Frontend unit tests & TypeScript checks
npm --workspace=@pursue/web run test
npm run typecheck:web

# 3. Full FastAPI + SQLCipher + Coordinator + Security suite
apps/api/.venv/Scripts/python.exe -m pytest apps/api/tests tests -v

# 4. Inspect FastAPI ASGI surface & Python package weights
apps/api/.venv/Scripts/python.exe -c "import pathlib; sp = pathlib.Path('apps/api/.venv/Lib/site-packages'); print(round(sum(f.stat().st_size for f in sp.rglob('*') if f.is_file())/1048576, 2), 'MB')"
```

---

## 3. Recommended Pre-Migration Vercel Staging Proof (`P2-00`)

Before migrating Phase 1 code:
1. Provision a throwaway staging Vercel project linked to a Marketplace Postgres database + private Blob/S3 bucket.
2. Deploy a minimal `vercel.json` using **Vercel Services** exposing existing `apps/web` + a thin Python FastAPI `/api/v1/health` + `/api/v1/resumes/extract` stub (`pymupdf` + `python-docx` + `cryptography`) to confirm Linux `manylinux` build size (`~111 MB`), `/tmp` extraction, `vercel.json` `@pursue/contracts` monorepo resolution, and **Vercel Queues/Workflows Python Beta** behavior in live Fluid Compute.
