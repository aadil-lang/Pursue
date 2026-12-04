# ADR 0001: Monorepo Layout and Layer Boundaries

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
PURSUE combines a Tauri 2 desktop shell, a Next.js/TypeScript UI, a local Python FastAPI backend, shared contracts, and automated tests.

## Decision
Organize the repository into `apps/desktop`, `apps/web`, `apps/api`, `packages/contracts`, `docs`, and `tests`. Inside `apps/api/src/pursue_api`, separate `api/` (HTTP transport), `domain/` (business logic), `persistence/` (SQLite boundary), and `integrations/` (AI provider boundary) using Python `Protocol` interfaces so business logic does not depend on FastAPI or `sqlite3` concretions.

## Consequences
- UI and backend remain decoupled across a documented HTTP/JSON contract.
- Future phases (resume ingestion, matching, encryption) can evolve behind existing domain and storage protocols without restructuring the repository.
