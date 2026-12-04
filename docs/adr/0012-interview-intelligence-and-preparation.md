# ADR 0012: Interview Intelligence, Epistemic Provenance & Local Mock Preparation

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Task 11 adds interview preparation directly into the existing PURSUE career agent without introducing an independent autonomous agent, duplicate candidate memory, voice/video capture, or hiring-probability scoring.

## Decision

1. **Integrated Local Workspace (`SQLCipherInterviewRepository`, `Migration 8`)**:
   - Reuses `CandidateProfileService`, `DiscoveryService`, `EmployerIntelligenceService`, `RelevanceService`, `OpportunityDecisionService`, and `ApplicationPreparationService` via references (`profile_id`, `job_id`, `employer_id`, `decision_id`, `app_prep_id`).
2. **Epistemic Integrity & Anti-Fabrication**:
   - `LocalInterviewPrepEngine` explicitly separates `confirmed_job_requirement` from `inferred_priority`, excludes unverified `ai_inferred` profile claims from verified backing (routing them to `potential_skill_gaps`), and emits `missing_information` clarification prompts whenever project/work entries lack recorded ownership, validation, or outcome evidence.
   - `InterviewQuestionRecord` and `InterviewInsightRecord` enforce `origin_kind` (`verified_employer_provided`, `publicly_reported_experience`, `inferred_from_requirements`, `ai_generated_practice`) and treat anonymous/third-party reports as `is_anecdotal=True`.
3. **Interactive Mock Interviews & Adaptive Coaching**:
   - `InterviewPreparationService` conducts stateful single-question-at-a-time mock sessions (`in_progress` / `paused` / `completed`) evaluating answers deterministically across Relevance, Technical Correctness (with `assessable=False` when non-technical), Clarity, Evidence & Examples, Reasoning & Depth, and Completeness — triggering adaptive follow-ups when individual ownership, trade-off depth, or unverified skills require probing. Evaluations carry explicit non-predictive coaching disclaimers.
4. **Task 6 AI Privacy Reuse**:
   - Optional Gemini practice generation reuses `AISuggestionService.prepare_custom_preview` and `consume_consent_and_generate`, defaulting `include_verified_highlights=False` and stripping contact/sensitive fields before preview or transmission.

## Consequences

- Candidates gain unified preparation, gap discovery, and reusable practice history in encrypted local SQLCipher storage with full control over external data disclosure.
