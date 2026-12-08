# PURSUE — Stage F2: Opportunity Intelligence Experience

- **Status:** Implemented & Verified (Web UI + Synthetic End-to-End Browser Verification)
- **Predecessor:** [Stage F1 — Product Architecture & Career Command Center](stage-f1-product-architecture.md)
- **Scope:** Frontend decision-oriented Opportunity Intelligence upgrades inside `apps/web` (`/opportunities` sub-workspaces and `opportunity-helpers.ts`), built strictly on existing backend evaluation, verification, and decision APIs without changing decision scoring rules, adding AI models/notifications, or touching `P2-04` hosted persistence.

---

## 1. Architecture & Component Overview

| Module / Component | Role in Stage F2 | Key Capabilities Added |
| :--- | :--- | :--- |
| [`opportunity-helpers.ts`](file:///c:/Projects/Pursue/apps/web/src/lib/opportunity-helpers.ts) | Pure deterministic UI hydration, filtering, sorting, and Action Queue grouping | `hydrateInboxWithDecisions`, `extractAvailableFilterOptions`, `filterAndSortInbox`, `isDecisionTriagedCompleteOrDismissed`, `groupDecisionsForQueue` |
| [`OpportunityInboxPanel.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityInboxPanel.tsx) | Evaluative discovery inbox & filterable opportunity catalog | Multi-dimensional filtering on real contract fields, cross-joined decision & verification context, explicit separated `not_suitable` category tab, provenance & uncertainty badges, `+ Compare` toggle, reversible item feedback |
| [`OpportunityCompareView.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityCompareView.tsx) | Side-by-side comparison workspace (1–4 roles) | Fetches live `getOpportunityDetail`, `getDecisionDetail`, and `getJobCredibility`; renders desktop comparison matrix (`.compare-table`) and mobile stacked cards (`.compare-mobile-cards`) below `760px` |
| [`PrioritizedOpportunitiesPanel.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/PrioritizedOpportunitiesPanel.tsx) | Decision-oriented Action Queue | Groups opportunities into `immediate`, `investigate`, `monitor`, `triaged`, and `excluded`; surfaces staleness indicators, missing info/risk counts, reversible feedback (`Undo`), `+ Compare`, and `/applications` / `/interviews` handoff CTAs |
| [`OpportunityStrategyCard.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityStrategyCard.tsx) | Strategy & hard constraints configuration | Adds **Boundaries & Reversibility** explanation clarifying that per-job soft feedback never silently modifies Hard Constraints and Temporary Search Mode snapshots permanent settings |
| [`OpportunitiesRouteView.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunitiesRouteView.tsx) | `/opportunities` workspace coordinator | Adds `compare` sub-view (`Compare (N)`), manages up to 4 selected `jobId`s (`MAX_COMPARE_ITEMS = 4`), renders sticky `.compare-tray` selection bar |
| [`globals.css`](file:///c:/Projects/Pursue/apps/web/src/app/globals.css) | Responsive styling | Adds `.inbox-filters`, `.inbox-results-bar`, `.compare-tray`, `.compare-table-wrap`, `.compare-table`, `.compare-mobile-cards`, and `.queue-group*` with `900px`, `760px`, and `600px` breakpoints |

---

## 2. Opportunity Discovery & Evaluated Inbox Experience

[`OpportunityInboxPanel.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityInboxPanel.tsx) transforms the inbox from a flat category list into a transparent exploration workspace backed strictly by real [`@pursue/contracts`](file:///c:/Projects/Pursue/packages/contracts/src/index.ts) fields:

- **Honest Cross-Endpoint Hydration (`hydrateInboxWithDecisions`)**: Cross-joins `EvaluatedOpportunityResponse` records from `listOpportunities({ includeUnsuitable: true })` with `OpportunityDecisionSummary` records from `listPrioritizedDecisions({ includeDoNotPursue: true })` by `job_id`, exposing pursuit classifications and live vacancy verification status when available, and marking unprioritized/unverified records transparently as `not_decided` / `not_verified`.
- **Multi-Dimensional Filtering (`filterAndSortInbox`)**:
  - Keyword search across job title, employer name, canonical employer name, location, skills, descriptions, and qualifications.
  - Relevance category tabs (`Recommended Feed` vs. explicit separated `Not Suitable` tab — `not_suitable` roles stay out of `Recommended Feed` by default).
  - Decision classification filter (`high_priority`, `strategic_opportunity`, `worth_exploring`, `insufficient_information`, `low_priority`, `do_not_pursue`, `not_decided`).
  - Work arrangement filter (`remote`, `hybrid`, `onsite`, `flexible`, `unknown`).
  - Dynamic Location & Employment Type selectors populated directly from `extractAvailableFilterOptions` (plus explicit `Location Not Listed` and `Not Specified` buckets).
  - Honest Experience filter (`all`, `specified`, `unspecified`) without fabricating numerical year sliders over free-text `experience_requirements`.
  - Vacancy Verification status (`verified`, `likely_valid`, `unverified`, `stale`, `expired`, `conflicting_information`, `not_verified`).
  - Evaluation freshness & listing status (`fresh`, `stale`, `active`, `updated`, `reposted`, `expired`).
- **Sorting (`InboxSortKey`)**: `priority_desc`, `relevance_desc`, `recent_desc`, `verified_desc`, and `title_asc`, alongside a `Showing X of Y evaluated opportunities` counter and one-click `Reset Filters`.
- **Reasoning & Provenance Clarity**: Separates deterministic rule matches and confirmed candidate profile evidence from unverified / missing qualifications and employer/vacancy uncertainties.

---

## 3. Side-by-Side Comparison (`Compare` Workspace)

[`OpportunityCompareView.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityCompareView.tsx) enables structured comparison across up to **4** selected roles:

- Sticky `.compare-tray` on Queue and Inbox views tracks selected roles (`Compare Side-by-Side (N)` / `Clear`).
- Desktop renders a multi-column comparison matrix (`.compare-table`) across: Location & Arrangement, Compensation (`Not disclosed in posting` when `null`), Experience & Listing Type, Relevance Score & Pursuit Classification (with staleness markers), Employer & Vacancy Verification, Positive Alignment Evidence, Gaps / Risks / Missing Info, and Next-Step CTAs (`Apply Prep`, `Interview Prep`).
- Mobile (`<= 760px`) hides `.compare-table-wrap` and switches automatically to `.compare-mobile-cards` stacked comparison cards with zero horizontal overflow.

---

## 4. Action Queue Grouping & Strategy Boundaries

- **Grouped Action Queue (`groupDecisionsForQueue`)**: Organizes `Actionable Focus` into five clear sections (rendering non-empty groups):
  1. `Immediate Attention` (`apply`, `prepare_application`, or `high_priority`)
  2. `Verify & Investigate First` (`verify_vacancy`, `investigate_employer`, or `insufficient_information`)
  3. `Strategic, Saved & Explore` (`strategic_opportunity`, `worth_exploring`, `save_for_later`, `monitor`, `low_priority`)
  4. `Completed or Dismissed by You` (`already_applied`, `dismiss_recommendation`, `not_interested` active feedback — reversible via one-click `Undo`)
  5. `Excluded (Do Not Pursue)` (`do_not_pursue`)
- **Strategy Boundaries**: [`OpportunityStrategyCard.tsx`](file:///c:/Projects/Pursue/apps/web/src/components/OpportunityStrategyCard.tsx) explicitly informs the user that per-item soft feedback never overrides `HardConstraintFlags` and Temporary Search Mode preserves a restorable snapshot of permanent strategy settings.

---

## 5. Identified Backend Gaps & Concrete API Proposals

Stage F2 avoided inventing client-side calculations or fake schema fields. The following backend gaps were identified during inspection and handled honestly on the frontend:

1. **Gap — Inbox endpoint omits decision classification, canonical employer, and vacancy verification**
   - *Current state:* `GET /api/v1/profiles/{profile_id}/opportunities` returns `EvaluatedOpportunityResponse` without `pursuit_classification`, `recommended_action`, resolved `employer`, or `verification`. The frontend currently cross-joins `GET /api/v1/profiles/{profile_id}/decisions?include_do_not_pursue=true` client-side.
   - *Proposed contract addition:* Add optional `decision_summary?: { decision_id, pursuit_classification, recommended_action, priority_score, is_stale }`, `employer?: EmployerSummaryResponse | null`, and `verification?: VacancyVerificationResponse | null` fields (or `?hydrate_decisions=true`) to `EvaluatedOpportunityResponse` so Inbox renders in a single round-trip even before decisions are separately fetched.
2. **Gap — Server-side Inbox query filtering & sorting**
   - *Current state:* `GET /api/v1/profiles/{profile_id}/opportunities` supports `category`, `include_unsuitable`, and `stale_only`, while `q`, location, employment type, verification status, listing status, and sort orders are filtered/sorted client-side.
   - *Proposed API addition:* Support optional query params `q`, `classification`, `work_arrangement`, `location`, `employment_type`, `experience_presence` (`specified` | `unspecified`), `verification_status`, `listing_status`, `sort`, and pagination (`limit`, `offset`) for large opportunity volumes (>200 listings).
3. **Gap — Unstructured experience & compensation bounds**
   - *Current state:* `DiscoveredJobResponse.experience_requirements` is free-text `string | null` and `compensation` is frequently `null`.
   - *Proposed backend extraction enhancement:* Parse optional numeric `min_years_experience`, `max_years_experience`, and normalized `annual_comp_min` / `annual_comp_max` metadata during job normalization (never fabricated when unstated) before adding numeric slider filters.
4. **Gap — Persisted comparison sets & `/opportunities?jobId=` deep linking**
   - *Current state:* `compareJobIds` lives in route component state inside `OpportunitiesRouteView.tsx`, and clicking a job on `/dashboard` navigates to `/opportunities?view=queue` without pre-selecting a specific card.
   - *Proposed addition:* Support `?jobId=<id>` selection in `OpportunitiesRouteView` and optionally persist saved comparison sets per profile if cross-device persistence is needed later.

---

## 6. Verification & Synthetic Dataset Results

### Automated Checks (Verified After Final Edit)
- **Web unit tests (`npm --workspace=@pursue/web run test`):** `21` passed, `0` failed, `0` skipped (`tests/profile-client.test.ts`, `tests/discovery-ui.test.ts`, `tests/opportunity-ui.test.ts`).
- **Web TypeScript check (`npm run typecheck:web`):** Passed with `0` errors.
- **Web production build (`npm run build:web`):** Exited `0`; all `10` static routes compiled (`/` through `/settings`, including `/opportunities` at `23.1 kB` / `138 kB` First Load JS).
- **Backend pytest regression check (`apps/api/.venv/Scripts/python.exe -m pytest apps/api/tests tests -q`):** `117` passed, `1` warning, `14` Docker-dependent PostgreSQL fixture errors (because Docker Desktop daemon is not running locally in `test_envelope_encryption.py`, `test_hosted_auth.py`, `test_postgres_foundation.py`, and `test_postgres_repositories.py`); zero backend files were modified during Stage F2.

### Live Synthetic 22-Opportunity Chromium Verification
Ran an isolated temporary SQLCipher backend in test mode (`in_memory_test` key provider, zero real PII, 22 fictional opportunities across 11 fictional employers covering `verified`, `likely_valid`, `unverified`, `stale`, `expired`, and `conflicting_information` staffing-intermediary postings, plus `active`, `updated`, `reposted`, and `expired` listings, cross-source duplicates, missing compensation/experience, active reversible feedback, and stale evaluation states) against the Next.js frontend at `127.0.0.1:3000`:

- **Runtime Integrity:** `0` post-unlock console errors, `0` page errors, `0` non-aborted failed network requests, `0` post-unlock API `4xx/5xx` responses.
- **Responsive Overflow (`scrollWidth <= innerWidth`):** Passed all `9` viewport checks across `1440×900` (`dashboard`, `queue`, `inbox`, `compare`, `strategy`), `1280×800` (`inbox`), `768×1024` (`queue`), and `390×844` (`inbox`, stacked mobile `compare`).
- **Functional Assertions Observed:**
  - Dashboard populated live metrics, sources, and opportunity rows.
  - Action Queue grouped decisions into `Immediate Attention (2)`, `Verify & Investigate First (5)`, `Strategic, Saved & Explore (8)`, and `Completed or Dismissed by You (1)`.
  - Inbox rendered `16 of 22 evaluated opportunities` in `Recommended Feed` and separated `6 of 22` into `Not Suitable (6)`; keyword search (`Northstar` → `3 of 22`), dynamic locations (`Austin, TX`, `Boston, MA`, `New York, NY`, `Remote - US`, `Seattle, WA`, `Location Not Listed`), employment types (`contract`, `full time`, `internship`, `part time`), and `Experience Not Specified` (`1 of 22`) all filtered accurately.
  - Side-by-side Compare rendered a 3-role desktop comparison table (`4` table columns) and `2` stacked mobile compare cards on `390×844`.
  - Next-step CTAs routed accurately into `/applications?jobId=...` and `/interviews?jobId=...`.
