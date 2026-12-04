# ADR 0008: Local-First Candidate-Aware Relevance Engine

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Task 7A established continuous, source-respecting job discovery with normalized `DiscoveredJobRecord`s persisted in encrypted SQLCipher tables. PURSUE must now evaluate discovered opportunities against each candidate's real evidence-backed profile, flexible career strategies, and non-negotiable constraints—without turning matching into an opaque single-number percentage, leaking candidate data externally, or treating unverified AI guesses as verified facts.

## Decision

1. **Strictly Local, Deterministic Matching (`pursue_api.domain.relevance`)**:
   - Evaluation never makes external network calls and never invokes Gemini.
   - `build_candidate_search_context()` constructs a PII-free `CandidateSearchContext` separating `verified_and_user_skills` (confirmed or user-provided) from `unverified_ai_skills` and excluding `disputed`/`rejected` evidence.
   - Unverified `ai_inferred` claims receive reduced credit with explicit uncertainty warnings so they cannot masquerade as confirmed capabilities.

2. **Candidate-Controlled Opportunity Strategy & Temporary Modes**:
   - Stored in encrypted SQLCipher tables (`opportunity_strategies`, `opportunity_strategy_versions` via Migration 4).
   - Supports deliberate trade-offs (`search_breadth`, `experience_flexibility`, `compensation_flexibility`, `location_strategy`, `career_direction`) alongside explicit `hard_constraints`.
   - Temporary modes (`return_to_employment`, `stepping_stone`, `temporary_broaden`) snapshot prior core settings in `previous_settings_snapshot_json`, never silently relax `hard_constraints`, support one-click manual reversal, and auto-restore on expiration.

3. **10-Dimension Explainability, Categories, and Uncertainty Preservation**:
   - Job text is treated as untrusted input and split into mandatory, preferred, responsibility, and ambiguous items.
   - Missing or unknown job attributes (e.g., undisclosed salary or location) produce `unknown` statuses and uncertainty notes rather than false rejections.
   - Jobs classify into `strong_match`, `adjacent_opportunity`, `flexible_opportunity`, `stretch_opportunity`, and separated `not_suitable`.

4. **Staleness Tracking & Reversible Feedback Learning**:
   - Every stored `job_evaluations` record stamps `profile_version`, `strategy_version`, `job_content_fingerprint`, and `candidate_context_fingerprint` so stale evaluations are surfaced and selectively re-evaluated.
   - Candidate feedback (`opportunity_feedback`) adjusts ranking within bounded limits and can be reversed at any time (`is_active = 0`) without mutating evidence or hard constraints.

## Consequences

- Every recommended or excluded opportunity is reproducible offline and backed by explicit evidence IDs and 10-dimension rationales.
- Adding future LLM-assisted deep critique remains cleanly additive on top of the local baseline without altering core matching integrity.
