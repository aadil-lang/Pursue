# ADR 0015: Vercel-First Hosted Multi-Tenant SaaS Architecture

- **Status**: Proposed (Approved Product Direction — Pending Phase 2 Migration Execution)
- **Date**: 2026-12-04
- **Supersedes (for Hosted SaaS Deployment)**: Phase 1 Local-Only Desktop Assumptions ([ADR 0002](0002-sqlite-encryption-ready-boundary.md), [ADR 0004](0004-sqlcipher-and-os-credential-storage.md), [ADR 0013](0013-local-api-authentication-and-origin-hardening.md))

## Context

Phase 1 (Tasks 1–16) built PURSUE as a local-first Python + Next.js application using encrypted SQLCipher storage (`sqlcipher3`), OS Credential Manager secrets (`keyring`), an advisory `X-Owner-ID` header, a single shared local Bearer token, an in-process `DiscoveryScheduler`, an in-memory `CareerCoordinator`, and an unbundled Tauri wrapper (`apps/desktop`). As documented in Task 16, operating a local backend + Tauri shell + manual token bootstrap introduces heavy installation friction and prevents continuous job discovery while the candidate's machine is powered off.

Product direction for Phase 2 establishes that PURSUE will operate strictly as a **browser-only hosted SaaS application** with **Vercel as its sole application hosting and compute platform**—eliminating candidate-side installations, local databases, local schedulers, and desktop shells.

## Decision

1. **Unified Vercel Application Platform (Modular Monolith)**:
   - Host the **Next.js (`apps/web`)** frontend and **FastAPI (`apps/api`)** backend as **Vercel Services** inside a **single Vercel project** (preferred) so both share one primary domain (`app.<domain>`) via `/api/:path*` rewrites, enabling `SameSite=Lax` `HttpOnly` cookies without cross-origin cookie fragmentation or CORS complexity.
   - Retain a single modular FastAPI monolith behind domain protocols rather than splitting into microservices.
   - Retire `apps/desktop` (`src-tauri`) from Phase 2 release scope (preserved read-only during Phase 2 transition or archived once hosted parity is reached).
2. **PostgreSQL via Vercel Marketplace + Row-Level Security (RLS)**:
   - Replace file-backed `SQLiteStorageBoundary` (`sqlcipher3` + single `threading.RLock`) with a Vercel Marketplace **Managed PostgreSQL** integration (e.g., Neon Postgres) pooled for serverless functions (`psycopg` / SQLAlchemy async).
   - Enforce tenant isolation at **both** service/repository boundaries and the PostgreSQL engine layer using `FORCE ROW LEVEL SECURITY` scoped by server-verified `tenant_id`.
3. **Cloud KMS + Per-Candidate Envelope Encryption**:
   - Replace OS `keyring` stores (`keys.py`, `security.py`, `credentials.py`) with managed **Cloud KMS** (AWS KMS / GCP KMS) wrapping per-candidate 256-bit Data Encryption Keys (`DEK`), plus application-layer `AES-256-GCM` with record-bound AAD for sensitive candidate fields and uploaded documents.
4. **Private Object Storage + Direct Client Upload (Bypassing 4.5 MB Function Limit)**:
   - Replace direct `POST /api/v1/resumes/extract` multipart uploads above Vercel's **4.5 MB** serverless body cap with direct-to-private-object-storage uploads (e.g., private S3/GCS/R2 or Vercel Blob private store via short-lived presigned PUT / upload token), followed by lightweight API processing and server-side cleanup/retention.
5. **Vercel-Native Durable Execution (Queues, Workflows, Cron — No Redis Initially)**:
   - Replace in-process `DiscoveryScheduler` and in-memory `CareerCoordinator` state (`_processed_crawl_runs`, `asyncio.Lock` dicts) with **Vercel Cron / Schedules**, **Vercel Queues**, and **Vercel Workflows** on Fluid Compute.
   - **No separate Redis/Valkey or Celery/Kafka broker** is introduced initially; lightweight Postgres + Vercel Queues/Workflows state handles locking, idempotency, rate-limit metadata, and AI consent grants without operating another stateful cluster.
6. **Hosted Multi-Tenant Auth & Preserved Privacy/Safety Invariants**:
   - Replace single local Bearer auth and client-supplied `X-Owner-ID` with server-verified multi-user authentication (`HttpOnly`, `Secure`, `SameSite=Lax` cookies + CSRF/Origin verification).
   - Preserve Phase 1 domain engines, SSRF/robots discovery safeguards, zero PII in discovery/employer research, Task 6 PII-scrubbed consent flow (`SHA-256` payload verification), immutable candidate approval/export gates, and zero automated external job applications.

## Consequences

- **Positive**: Zero candidate installation; offline continuous job discovery; horizontal serverless scaling; same-origin cookie security; full reuse of Phase 1 pure domain engines (`relevance.py`, `decisions.py`, `employer_intelligence.py`, `applications.py`, `interviews.py`) and shared contracts (`@pursue/contracts`).
- **Trade-offs & Honest Constraints**:
  - Hosted execution means PURSUE's serverless backend/worker processes temporarily decrypt candidate plaintext in memory during authorized requests and background evaluations (not zero-access encryption against a compromised host or root KMS+memory operator).
  - Vercel Python Functions enforce a **4.5 MB** HTTP payload ceiling and **500 MB** default Python bundle ceiling (5 GB on Large Functions beta), plus step-level timeouts (300s default; up to 1,800s on Fluid Compute workflow steps), requiring direct-to-storage uploads and fan-out per-source / per-tenant queue tasks.
  - Because `vercel` CLI and live Vercel credentials are absent in the current workspace, live Vercel deployment behavior (`vercel.json` `services`, Vercel Queues/Workflows Python beta) must be validated via a staging POC before production migration commits.
