# ADR 0011: Application Intelligence & Candidate-Approved Preparation

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Task 10 equips candidates to prepare tailored resumes, cover letters, and application question responses for prioritized jobs without fabricating credentials, mutating verified evidence, silently calling Gemini, or exporting unapproved AI drafts.

## Decision

1. **Local Deterministic Foundation + Immutable Original Resume**:
   - `LocalApplicationPrepEngine` ranks verified/user-provided work experiences, projects, and skills for the target job without altering employment dates, titles, organizations, or numeric metrics, while excluding unverified `ai_inferred` skills from confirmed claims.
   - `application_preparations` stores `original_resume_text` as an immutable reference so no tailoring or edit ever overwrites the original document.
2. **Claim Traceability & Validation (`validate_material_claims`)**:
   - Material claims track provenance (`source_attribute_path`, `source_evidence_id`, `evidence_verification_status`, `candidate_edited`, `review_decision`) and check deterministically for `unsupported_claim`, `unverified_ai_inferred`, `conflicts_with_verified_evidence`, `modified_date_title_or_metric`, `materially_exceeds_source`, and partial support.
3. **Reuse Task 6 Consent Architecture**:
   - `ApplicationPreparationService` reuses `AISuggestionService.prepare_custom_preview` and `consume_consent_and_generate`, preserving single-use `consent_token` grants bound to `payload_sha256`, default PII/contact scrubbing, untrusted external text framing, and mandatory `"pending"` review status on all AI drafts.
4. **Approval Gate & Validated Exports**:
   - Exports (`pdf` via PyMuPDF, `docx` via `python-docx`, `markdown`) verify document structure on generation and strictly require explicit `approve_package()` beforehand (`approval_required`). External submission is tracked only upon explicit candidate confirmation.

## Consequences

- Candidates maintain end-to-end editorial authority and provenance traceability from discovered job through final exportable materials.
