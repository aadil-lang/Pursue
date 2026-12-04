# ADR 0007: Continuous Job Discovery Foundation

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
PURSUE needs an extensible, local-first job discovery foundation that monitors permitted public ATS job boards and registered employer career pages, detects updates/reposts/expirations, prevents duplicates, and persists results in encrypted SQLCipher storage without sending candidate information externally.

## Decision
1. **Common Adapter Protocol & Isolated Sources**:
   Define `JobSourceAdapter` (`domain/discovery.py`) implemented by:
   - `GreenhouseAdapter` (`https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true`)
   - `LeverAdapter` (`https://api.lever.co/v0/postings/{site}?mode=json`)
   - `AshbyAdapter` (`https://api.ashbyhq.com/posting-api/job-board/{board_name}?includeCompensation=true`)
   - `CareerPageAdapter` (respecting `robots.txt`, preferring `JobPosting` JSON-LD and RSS/Atom XML feeds, falling back only to validated vacancy link paths).
2. **SSRF & Resource Controls (`DiscoveryHttpClient`)**:
   Validate all registered URLs, redirect `Location` hops (up to 3 hops), and extracted application URLs against public IP/DNS checks (`validate_public_url`), blocking localhost, private, link-local, metadata, and non-HTTP(S) URLs. Enforce streaming max response size (`5 MB`), timeouts, per-host rate limiting, and bounded retries.
3. **Change Detection & Failure Safeguards**:
   - Store `source_published_at` separately from `first_seen_at`.
   - Compute deterministic `content_fingerprint` and cross-source `canonical_dedup_key`.
   - Mark missing listings `expired` **only** when a crawl succeeds cleanly; upstream source failures update `health_status` and `crawl_runs` without expiring existing jobs.
4. **Local-Only Scheduling**:
   `DiscoveryScheduler` executes due sources with bounded concurrency (`asyncio.Semaphore`) and per-source overlap protection only while the local FastAPI agent is running.

## Consequences
- Zero candidate profile or resume data is ever transmitted to job sources, and discovery never invokes Gemini.
- Headless/JS-only career pages without JSON-LD, feeds, or server-rendered vacancy links are flagged with warnings rather than scraped via unsafe browser/script execution.
