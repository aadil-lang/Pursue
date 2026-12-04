# ADR 0010: Opportunity Intelligence & Pursuit Decision Engine

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Task 7B scores job-to-candidate relevance and Task 8 verifies employer identity, public intelligence, and vacancy credibility. Candidates still face a synthesis question: *Which opportunities actually merit application effort right now versus employer investigation, vacancy re-verification, or skipping?* Equating high relevance alone with immediate `apply` recommendations risks wasted effort on stale postings, intermediary agencies, or unverified listings.

## Decision

1. **Separated Decision Layer (`pursue_api.domain.decisions`, `decision_service`)**:
   - Synthesizes four dimensions locally (`candidate_alignment`, `opportunity_quality`, `candidate_strategy`, `career_value`) without duplicating Task 7B or Task 8 tables/logic or invoking Gemini.
   - Outputs explicit `PursuitClassification` (`high_priority`, `worth_exploring`, `strategic_opportunity`, `low_priority`, `do_not_pursue`, `insufficient_information`) and `RecommendedAction` (`apply`, `prepare_application`, `investigate_employer`, `verify_vacancy`, `save_for_later`, `monitor`, `skip`), alongside a decomposed `PriorityScoreBreakdown` explicitly labeled *not a hiring probability*.
2. **Hard-Constraint & Safety Precedence**:
   - Hard constraint failures and expired listings strictly yield `do_not_pursue` + `skip`.
   - Unverified, stale, conflicting, or intermediary/uncertain-employer postings are routed to `verify_vacancy` or `investigate_employer` rather than `apply`.
3. **Six-Stamp Freshness & Immutable History (`Migration 6`)**:
   - `opportunity_decisions` records `profile_version`, `strategy_version`, `job_content_fingerprint`, `relevance_evaluation_id`/`relevance_updated_at`, `vacancy_verification_id`, `employer_snapshot_id`, and `decision_input_fingerprint`.
   - Fresh decisions skip redundant recomputation; changed inputs or reversible `decision_feedback` record new `opportunity_decision_history` rows showing why classification/priority changed.

## Consequences

- Candidates work from an actionable, noise-filtered queue (`Action Queue`) where every priority, uncertainty, and next step is auditable back to stored evidence.
