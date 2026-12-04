# Local Development Setup

## Prerequisites

- **Python** 3.11+ (verified on Python 3.12.7)
- **uv** (recommended) or `pip` + `venv`
- **Node.js** 20+ and **npm** 10+ (verified on Node v24.19.0, npm 12.0.2)
- **Rust & Cargo** (required only to compile/run the Tauri 2 desktop shell in `apps/desktop`)

## 1. Environment Configuration

Copy the environment template if you want custom local settings (defaults work out of the box):

```powershell
Copy-Item .env.example .env
```

All backend settings use the `PURSUE_` prefix (`PURSUE_HOST`, `PURSUE_PORT`, `PURSUE_DB_PATH`, `PURSUE_DB_KEY_PROVIDER`, `PURSUE_MAX_UPLOAD_SIZE_BYTES`, `PURSUE_LOG_LEVEL`, `PURSUE_CORS_ORIGINS`, `PURSUE_AI_PROVIDER`). Do not commit `.env` files or secrets.

### Encrypted Persistence & OS Credential Manager

- **Supported OS credential stores** (via `keyring`):
  - **Windows**: Windows Credential Manager
  - **macOS**: macOS Keychain
  - **Linux**: Secret Service (`gnome-keyring` / `kwallet` over D-Bus; headless Linux environments without an active Secret Service cannot start in `os_keyring` mode)
- **Local API Session Token (`pursue.local.api`)**: On startup in `development`/`production` (unless `PURSUE_API_SESSION_TOKEN` is supplied via env or `PURSUE_API_TOKEN_STORE=in_memory`), the backend generates/loads a random 256-bit bearer token in OS Credential Manager (`pursue.local.api` / `api-session-token`). Paste this token into the UI unlock prompt (stored strictly in browser memory, never `localStorage`/`sessionStorage`). Note that the current Tauri 2 shell in `apps/desktop` does not yet launch or bundle the Python API sidecar, so automatic IPC token delivery is deferred until sidecar bundling is enabled.
- **Initialization**: On first startup with a new `PURSUE_DB_PATH`, the backend generates a random 256-bit key, stores it in the OS credential manager under `pursue.local.database`, initializes the SQLCipher database, and applies `schema_migrations`.
- **Key loss & recovery limitation**: There is no plaintext key file or cloud backup. If you delete the credential from your OS credential manager (or move the `.db` file to another machine without its key), the encrypted database cannot be decrypted.
- **Testing**: When `PURSUE_ENV=test` and `PURSUE_DB_KEY_PROVIDER=auto`, the backend selects `InMemoryTestKeyProvider` so automated tests never touch real OS credentials. `in_memory_test` is rejected in `development` and `production`.

### Optional Gemini AI Configuration

- Store a personal Gemini API key via the **System & Privacy** tab (`PUT /api/v1/ai/gemini/credential`). It is stored in the OS credential manager under `pursue.local.ai` (`gemini-api-key`) and never returned to the frontend or persisted in SQLite.
- Tiered models default to `gemini-2.5-flash-lite` (lightweight), `gemini-2.5-flash` (primary), and `gemini-2.5-pro` (stronger), configurable via `PURSUE_GEMINI_MODEL_*` environment variables.
- When enabled, Gemini is invoked only after inspecting and consenting to a scrubbed outbound payload preview; all returned suggestions enter as unverified `ai_inferred` evidence.

### Continuous Job Discovery (Local Scheduler)

- Discovery sources are registered via `/api/v1/discovery/sources` (ATS boards: `greenhouse`, `lever`, `ashby`; or public `career_page` URLs).
- Set `PURSUE_DISCOVERY_SCHEDULER_ENABLED=true` to run background polling while the local FastAPI process is running (there is no cloud worker; monitoring stops when the local agent stops). Manual crawls can always be triggered via `POST /api/v1/discovery/sources/{source_id}/crawl`.

## 2. Backend Setup (FastAPI)

Create a virtual environment inside `apps/api` and install the package with dev dependencies:

```powershell
cd apps/api
uv venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

(Or with standard `python -m venv .venv` if `uv` is unavailable.)

Start the local FastAPI backend:

```powershell
.\.venv\Scripts\python.exe -m pursue_api.main
```

Verify health endpoint:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

## 3. Frontend Setup (Next.js)

From the repository root:

```powershell
npm install
npm --workspace=@pursue/web run dev
```

Open `http://127.0.0.1:3000` (or `http://localhost:3000`) in your browser. The UI fetches `GET http://127.0.0.1:8000/health` and displays backend, SQLite boundary, and AI provider readiness status.

To typecheck and build the frontend:

```powershell
npm run typecheck:web
npm run build:web
```

## 4. Running Automated Tests

From `apps/api`:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

To run the cross-package contract tests from the repository root:

```powershell
.\apps\api\.venv\Scripts\python.exe -m pytest tests
```

## 5. Desktop Shell (Tauri 2)

Once Rust (`cargo` / `rustc`) and platform WebView prerequisites are installed, run the desktop shell from the repository root:

```powershell
npm --workspace=@pursue/desktop run dev
```
