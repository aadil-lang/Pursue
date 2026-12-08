# PURSUE — Stage F1: Product Architecture & Career Command Center

- **Status:** Implemented & Verified
- **Predecessor:** [Stage F0 / UI-UX Audit 01](ui-ux-audit-01.md)
- **Scope:** Frontend product architecture, persistent application shell, multi-route Next.js workspaces, and real-data Career Command Center (`apps/web` only; zero backend domain rewrites, zero mock APIs).

---

## 1. New Route & Navigation Architecture

Stage F1 replaces the legacy 12-tab single-page monolith (`ProfileWorkspace.tsx`) with an App Router multi-route application wrapped in a persistent workspace state provider and responsive application shell.

### Route Map

| Route | Title & Role | Sub-Views / Query Params | Underlying Layout & Gate |
| :--- | :--- | :--- | :--- |
| `/` | Entry Redirect | Redirects cleanly to `/dashboard` | [`apps/web/src/app/page.tsx`](file:///c:/Projects/Pursue/apps/web/src/app/page.tsx) |
| `/dashboard` | **Career Command Center** | Live career-search briefing, KPI strip, priority table, pending app/interview prep, profile readiness, discovery/coordinator diagnostics | `AppShell` + `WorkspaceGate` (`CommandCenterView`) |
| `/profile` | **Career Profile & Provenance** | `?section=builder \| resume \| evidence \| history` + anchor pills (`#section-identity`..`#section-availability`) | `AppShell` + `WorkspaceGate` (`requireProfile` except `resume`) |
| `/opportunities` | **Opportunities, Discovery & Strategy** | `?view=queue \| inbox \| sources \| employers \| strategy` | `AppShell` + `WorkspaceGate` (inline profile CTA on ranking tabs while `sources`/`employers` work immediately) |
| `/applications` | **Application Preparation & Tracking** | `?jobId=<id>` and `?prepId=<id>` deep-link pre-selection | `AppShell` + `WorkspaceGate(requireProfile)` |
| `/interviews` | **Interview Intelligence & Mock Practice** | `?jobId=<id>` and `?prepId=<id>` deep-link pre-selection | `AppShell` + `WorkspaceGate(requireProfile)` |
| `/settings` | **System, Privacy & Integrations** | Auth unlock/sign-out/tenant switcher, Gemini credentials, health diagnostics, privacy boundaries | `AppShell` + `WorkspaceGate(allowWhenLocked)` |

### Global Shell & Shared State Architecture
- **[`WorkspaceProvider.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/WorkspaceProvider.tsx)** (mounted inside [`layout.tsx`](file:///c:/Projects/Pursue/apps/web/src/app/layout.tsx)):
  - Holds in-memory authentication state cleanly across client-side `<Link>` route transitions (`inMemorySessionToken` / `inMemoryCsrfToken` never leave JS module memory).
  - Resolves backend mode once via `fetchBackendHealth()`, sets hosted vs. local credential behavior (`getRequestCredentials()`), manages `profileRecord`, `latestExtraction`, `hostedSession`, and clears transient `saveFeedback` on `pathname` changes.
- **[`AppShell.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/AppShell.tsx)**:
  - Persistent `268px` desktop sidebar (`> 1024px`) with active `aria-current="page"` links across the 6 top-level routes, live unverified/conflict evidence badge on Profile & Evidence, active account/tenant switcher in hosted mode, and active candidate summary in the footer.
  - Collapses cleanly to a sticky top bar + accessible toggleable drawer (`aria-expanded`) at `<= 1024px` tablet and mobile viewports.
- **[`WorkspaceGate.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/WorkspaceGate.tsx)**:
  - Standardizes loading, connection-error, access-locked (Hosted OIDC Sign-In or Local Bearer Unlock `<form>`), and missing-profile onboarding states across all protected routes.

---

## 2. Component Reuse & Restructuring

Existing Stage F0-hardened components were preserved and composed into focused routes instead of rebuilding domain workflows:

| Existing Component | Stage F1 Destination & Composition | Enhancements Added |
| :--- | :--- | :--- |
| `ScalarSectionCards.tsx`, `ListSectionCards.tsx` | `/profile` (`builder` sub-view) | Added section anchor IDs + compact quick-jump pills (`#section-identity`..`#section-availability`) to reduce scrolling friction across 12 sections |
| `ResumeUploadCard.tsx`, `AISuggestionWorkflow.tsx` | `/profile` (`resume` sub-view) | Accessible directly from Dashboard & onboarding CTAs (`/profile?section=resume`) without requiring prior empty profile creation |
| `EvidenceReviewPanel.tsx`, `ProfileHistoryPanel.tsx` | `/profile` (`evidence`, `history` sub-views) | Connected directly to sidebar review badge & Dashboard evidence links |
| `PrioritizedOpportunitiesPanel.tsx` | `/opportunities` (`queue` sub-view) | Added direct `<Link href="/applications?jobId=...">` and `<Link href="/interviews?jobId=...">` on decision cards |
| `OpportunityInboxPanel.tsx` | `/opportunities` (`inbox` sub-view) | Added direct `Prepare Application ->` and `Interview Prep ->` links on opportunity cards |
| `DiscoveryPanel.tsx`, `EmployersPanel.tsx`, `OpportunityStrategyCard.tsx` | `/opportunities` (`sources`, `employers`, `strategy` sub-views) | Consolidated discovery-to-decision workflow under one top-level navigation area |
| `ApplicationWorkspacePanel.tsx` | `/applications` (`ApplicationsRouteView`) | Added `initialJobId` / `initialPrepId` deep-link selection + `Prepare Interview ->` link in active workspace header |
| `InterviewWorkspacePanel.tsx` | `/interviews` (`InterviewsRouteView`) | Added `initialJobId` / `initialPrepId` deep-link selection + `Application Prep ->` link in active workspace header |
| `BackendStatusCard.tsx`, `GeminiSettingsCard.tsx` | `/settings` (`SettingsRouteView`) | Passed `onSessionUpdated` callback so auth actions inside Settings immediately sync `AppShell` and `WorkspaceProvider` |

*(Note: Legacy `ProfileWorkspace.tsx` remains untouched cleanly in place while `/` redirects to `/dashboard`.)*

---

## 3. Dashboard Data Sources & Calculations

Every metric, table row, status indicator, and recommended next-step on `/dashboard` ([`CommandCenterView.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/CommandCenterView.tsx)) is computed strictly from live authenticated API responses—zero simulated, mock, or placeholder values exist:

| Dashboard Element | Real API Source(s) | Exact Calculation Rule |
| :--- | :--- | :--- |
| **Current Career Search Focus (Briefing + CTA)** | `listCandidateProfiles`, `listDiscoverySources`, `listDiscoveredJobs`, `listOpportunities`, `listPrioritizedDecisions`, `listProfileEvidence`, `listApplicationWorkspaces`, `listInterviewWorkspaces` | Priority waterfall evaluated on live state: missing profile -> missing sources -> 0 active jobs -> stale evaluations / un-triaged jobs -> unresolved evidence conflicts -> high-priority/strategic decisions -> pending application drafts -> incomplete interviews -> all caught up. |
| **Refresh Action Queue Action** | `POST /api/v1/coordinator/profiles/{profile_id}/action-queue/refresh` ([`api-client.ts`](file:///c:/Projects/Pursue/apps/web/src/lib/api-client.ts)) | Explicitly invokes backend `CareerCoordinator.refresh_action_queue()` and surfaces actual `decisions_evaluated` and `vacancies_verified` counts returned by the API. |
| **Profile & Evidence KPI + Completeness Checklist** | `profileRecord.profile`, `profileRecord.traceability`, `GET /api/v1/profiles/{id}/evidence` | Counts which of the 12 profile sections are non-empty using `hasIdentityData`, `hasPreferencesData`, `hasCompensationData`, `hasAvailabilityData`, and array `.length > 0`; counts exact `unverified` and `conflicting_attribute_paths`. |
| **Discovery Coverage KPI & Source List** | `GET /api/v1/discovery/sources`, `GET /api/v1/discovery/jobs` | Exact counts of `enabled` sources, non-`expired` jobs, most recent `last_success_at` across sources, and `failing`/`degraded` source health flags. |
| **Priority Queue KPI & Priority Opportunities Table** | `GET /api/v1/profiles/{id}/decisions?include_do_not_pursue=false`, `GET /api/v1/profiles/{id}/opportunities` | Shows exact `high_priority`, `strategic_opportunity`, and actionable totals, `stale_count`, and top 6 ranked decisions (`pursuit_classification`, `recommended_action`, and `/applications?jobId=...` / `/interviews?jobId=...` shortcuts). |
| **Application & Interview Prep Lists** | `GET /api/v1/profiles/{id}/applications`, `GET /api/v1/profiles/{id}/interviews` | Filters `status !== "submitted_externally"` applications; displays real `questions_attempted / questions_total`, `weak_areas_count`, and `in_progress`/`paused` mock sessions. |
| **Runtime Coordinator Status** | `GET /api/v1/coordinator/status` (`CoordinatorStatusSummary`) | Reports `processed_crawl_run_count` and `recent_profile_runs.length` directly from backend memory and explicitly labels in-process scope limitations. |

---

## 4. Missing Backend Capabilities Discovered

During implementation and inspection of `apps/api/src/pursue_api/domain/coordinator.py` and `api/routes/`, the following backend gaps were identified and handled **honestly in the UI** rather than simulated:

1. **No Persistent Cross-Process Coordinator Run History or Event Feed:**
   - `CareerCoordinator` (`domain/coordinator.py:131-137`) stores `_processed_crawl_runs`, `_recent_discovery`, and `_recent_profile` in an in-memory `deque(maxlen=25)` on FastAPI `app.state`. Values reset on backend restarts and across serverless invocations.
   - *UI handling:* Labeled explicitly as **Runtime Coordinator Status** noting in-process-only retention until durable background execution lands in backend milestone `P2-07`.
2. **No Hosted Scheduled Automation / Notification Digests (`P2-07` / `P2-08`):**
   - Hosted deployments have no persistent cron queue status or transactional notification endpoints yet (`settings` explicitly notes these as deferred in `Account Lifecycle & Automation Scope` rather than rendering fake toggles).
3. **No Server-Side Dashboard Aggregation Endpoint or Pre-Built Direct Storage Upload (`P2-05`):**
   - `/dashboard` currently aggregates across existing granular REST endpoints cleanly via `Promise.allSettled` (marking partial failures cleanly if any individual call fails); direct presigned object upload progress for >4.5 MB resumes remains tracked for `P2-05`.
4. **No Self-Service Export Bundle / KMS Account Deletion Endpoint (`P2-08`):**
   - Deferred to `P2-08` / Stage `F3` and disclosed transparently on `/settings`.

---

## 5. Browser Verification & Screenshots

Live Playwright Chromium verification ran against the isolated documented dev setup (`http://127.0.0.1:3000` frontend <-> `http://127.0.0.1:8000` FastAPI SQLCipher backend) after all Stage F1 edits completed:

- **Console / Network Result:**
  - `console_errors`: **`0`** (unexpected)
  - `cors_errors`: **`0`**
  - `unexpected_5xx_or_404`: **`0`**
- **Verified User Journeys:**
  - `/` automatically redirected to `/dashboard`, displaying `Local API Session Required` inside `AppShell`.
  - Unlocking once persisted in-memory bearer authentication across `<Link>` navigation to `/profile`, `/opportunities`, `/applications`, `/interviews`, and `/settings`.
  - Creating profile, editing `Identity`, uploading and linking `sample_resume.pdf`, viewing `Evidence Review` & `Version History`, and registering a Greenhouse source (`Acme Demo`) updated `/dashboard` live metrics (`1 / 12 sections`, `Resume linked`, `1 / 1 active` sources, and updated next-step focus callout).
- **Responsive Viewport Matrix (`scrollWidth === innerWidth`, zero overflow across all 24 checks):**

| Viewport | `/dashboard` | `/profile` | `/opportunities` | `/applications` | `/interviews` | `/settings` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`1440×900`** | `1440px` (0 overflow) | `1440px` (0 overflow) | `1440px` (0 overflow) | `1440px` (0 overflow) | `1440px` (0 overflow) | `1440px` (0 overflow) |
| **`1280×800`** | `1280px` (0 overflow) | `1280px` (0 overflow) | `1280px` (0 overflow) | `1280px` (0 overflow) | `1280px` (0 overflow) | `1280px` (0 overflow) |
| **`768×1024`** | `768px` (0 overflow) | `768px` (0 overflow) | `768px` (0 overflow) | `768px` (0 overflow) | `768px` (0 overflow) | `768px` (0 overflow) |
| **`390×844`** | `390px` (0 overflow) | `390px` (0 overflow) | `390px` (0 overflow) | `390px` (0 overflow) | `390px` (0 overflow) | `390px` (0 overflow) |

- **Screenshot Archive** (`C:\Users\HP\.gemini\antigravity\brain\f8c74352-4a88-43af-a3c2-fb305f443708\f1_screenshots\`):
  - `f1-01-dashboard-locked-1440.png` — Unauthenticated `/dashboard` inside `AppShell`
  - `f1-02-dashboard-empty-1440.png` — Unlocked `/dashboard` initial onboarding state
  - `f1-03-profile-1440.png` — `/profile` builder sub-view with anchor pills
  - `f1-04-dashboard-populated-1440.png` — `/dashboard` updated live after profile + resume edits
  - `f1-05-opportunities-sources-1440.png` — `/opportunities` Discovery Sources tab & registered board
  - `f1-06-applications-1440.png` — `/applications` workspace with sidebar navigation
  - `f1-07-interviews-1440.png` — `/interviews` dark-themed workspace & queue CTAs
  - `f1-08-settings-1440.png` — `/settings` health, Gemini & deferred lifecycle boundaries
  - `f1-09-dashboard-1280.png`, `f1-10-dashboard-768.png`, `f1-11-dashboard-390.png` — Laptop, tablet, and mobile responsive layouts

---

## 6. Automated Test Results & Remaining Limitations

- **Backend & Contract Suite (`apps/api/.venv/Scripts/python.exe -m pytest apps/api/tests tests -q`):** **`131 passed, 0 failed`** (`34.22s`).
- **Frontend Unit & Architecture Tests (`npm --workspace=@pursue/web run test`):** **`19 passed, 0 failed`** (includes coordinator API client unit tests + Stage F1 6-route architecture invariants).
- **TypeScript Check (`npm run typecheck:web`):** **`tsc --noEmit` exit `0`**.
- **Production Next.js Build (`npm run build:web`):** **`next build` exit `0`** across `/`, `/dashboard`, `/profile`, `/opportunities`, `/applications`, `/interviews`, `/settings`, and `/_not-found`.

### Remaining Limitations
- **Populated Multi-Job Table & Deep-Linked Prep Verification:** While `?jobId=` and `?prepId=` routing and table rendering were implemented and verified structurally + in empty states, no live external ATS boards were crawled during verification; populated decision rows and active application/interview workspace deep-link pre-selection require at least one crawled job in storage.
- **Hosted OIDC Sign-In Flow (`D2`):** Live hosted OIDC browser redirects await external commercial IdP selection (`D2`).
- **Legacy `ProfileWorkspace.tsx` File:** Retained on disk without breaking Stage F0 exports; may be safely retired once any remaining direct imports are confirmed unneeded.
