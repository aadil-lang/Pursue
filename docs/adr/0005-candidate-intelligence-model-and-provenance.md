# ADR 0005: Evidence-Backed Candidate Intelligence Model and Versioning

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
Resumes are incomplete snapshots of a candidate's background and career goals. PURSUE must support candidates with or without resumes or formal work experience, track provenance for every claim, keep AI-inferred claims separate from verified facts, preserve conflicting evidence, and maintain profile version history inside the encrypted SQLCipher database.

## Decision
1. **12-Section Candidate Profile (`CandidateProfileData`)**:
   Model identity, education, work experience, skills, domain/transferable capabilities, projects/achievements, certifications, target roles & interests, employment/location preferences, compensation expectations, career goals, and availability/constraints with optional/empty defaults so resume-less or partial profiles are first-class.
2. **Evidence Registry & Provenance (`evidence_records` + `attribute_evidence_links`)**:
   Every claim records `source_type` (`resume`, `user_provided`, `user_confirmed`, `external_document`, `ai_inferred`), `source_reference`, `supporting_excerpt`, `confidence`, `verification_status` (`unverified`, `confirmed`, `disputed`, `rejected`), and `supersedes_evidence_id`.
   - `ai_inferred` claims are rejected if submitted directly as `confirmed`; they must enter as `unverified` and transition only via explicit user review.
   - Conflicting evidence on the same `attribute_path` is preserved as distinct rows and surfaced via `has_conflicts` and `conflicting_attribute_paths`.
3. **Immutable Profile Versions (`profile_versions`)**:
   Every profile creation and `PATCH` update writes an immutable snapshot (`version_number`), `changed_attributes`, `change_reason`, and `created_by_source` inside the same SQLCipher transaction. Partial patches merge nested subfields (`identity`, `preferences`, `compensation`, `availability`) without erasing unmentioned fields.
4. **Owner Isolation**:
   Profiles and evidence are scoped by `owner_id` (`X-Owner-ID`, defaulting to `local-default` locally).

## Consequences
- Future job-suitability evaluation, skill-gap analysis, career strategy, project-grounded interview preparation, and outcome learning can query structured sections and verified evidence links without redesigning the schema.
- Encrypted SQLCipher persistence and atomic transactions protect all candidate data at rest without plaintext temp exports.
