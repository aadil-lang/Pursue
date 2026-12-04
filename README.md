# PURSUE — Candidate Intelligence Engine

PURSUE is a local-first autonomous career intelligence agent.

- **Phase 1, Task 1**: Monorepo foundation, FastAPI local backend, Next.js frontend, Tauri 2 shell, SQLite boundary, and configurable AI provider stub.
- **Phase 1, Task 2**: Local PDF and DOCX resume ingestion (`POST /api/v1/resumes/extract`) with bounded uploads, file signature validation, PyMuPDF/python-docx extraction, `OCR_REQUIRED` detection, and frontend upload preview.
- **Phase 1, Task 3**: Genuine SQLCipher database encryption (`sqlcipher3`) with OS credential-manager key storage (`keyring`) and encrypted schema migrations.
- **Phase 1, Task 4**: Evidence-backed Candidate Intelligence Model (`POST/GET/PATCH /api/v1/profiles`, evidence provenance & review, conflict preservation, and profile version history) persisted in encrypted SQLCipher storage.
- **Phase 1, Task 5**: Next.js 12-section Candidate Profile workspace, Evidence Review panel, Version History inspector, and manual resume linking.
- **Phase 1, Task 6**: Privacy-controlled Google Gemini integration (`google-genai`) with OS keyring API key storage, PII-scrubbed outbound payload preview, single-use consent tokens, tiered models (`gemini-2.5-flash-lite`, `gemini-2.5-flash`, `gemini-2.5-pro`), and unverified suggestion review.
- **Phase 1, Task 7A**: Continuous job discovery foundation with public ATS adapters (Greenhouse, Lever, Ashby), public career-page adapter, SSRF/redirect guards, change detection & deduplication, SQLCipher persistence, and local-only scheduler.
- **Phase 1, Task 7B**: Local-first Candidate-Aware Relevance Engine with candidate-controlled Opportunity Strategy, temporary search modes, 10-dimension transparent scoring & categorization, evidence links, reversible feedback learning, stale-evaluation detection, and Opportunity Strategy & Inbox UI.
- **Phase 1, Task 8**: Employer Intelligence & Opportunity Verification subsystem resolving canonical employers, aliases, intermediaries, official vs. third-party evidence, cross-platform duplicates/reposts, and live vacancy credibility checks without touching candidate data or Gemini.
- **Phase 1, Task 9**: Opportunity Intelligence & Career Strategy decision engine combining relevance, employer/vacancy credibility, strategy constraints, and career value into explainable pursuit classifications and actionable next steps with decision history and reversible feedback.
- **Phase 1, Task 10**: Local-first Application Intelligence & Preparation workspace providing evidence-grounded resume tailoring, cover letters, application question assistance, strict claim integrity validation, Task 6 consented Gemini integration, mandatory human approval, and validated PDF/DOCX/Markdown exports.
- **Phase 1, Task 11**: Interview Intelligence & Preparation integrating job/employer/evidence-grounded study plans, epistemic distinction between verified employer sources, anecdotal community reports, predicted questions, missing-ownership clarification prompts, adaptive pauseable/resumable mock interviews, and Task 6 consented AI practice questions.

## Repository Layout

- `apps/desktop/` — Tauri 2 desktop shell configuration and Rust entrypoints
- `apps/web/` — Next.js, React, and TypeScript frontend (includes local resume upload UI)
- `apps/api/` — Local Python and FastAPI backend (`pursue_api`)
- `packages/contracts/` — Shared JSON Schemas and TypeScript contract definitions
- `docs/` — Architecture documentation, API reference, local development setup, and ADRs
- `tests/` — Cross-package contract tests

## Documentation

- [Local Development Setup](docs/local-development.md)
- [Architecture & Privacy Boundaries](docs/architecture.md)
- [API Reference](docs/api.md)
