# ADR 0009: Employer Intelligence & Opportunity Verification

- **Status**: Accepted
- **Date**: 2026-12-04

## Context

Task 7A ingests normalized job listings from public ATS boards and career pages, and Task 7B evaluates them against the candidate's profile and strategy. However, superficial listings can belong to staffing intermediaries, reposts across multiple boards, expired pages returning HTTP 200, or conflicting domains. Candidates need verified, source-attributed employer profiles and explicit vacancy credibility checks without exposing any candidate data externally.

## Decision

1. **Public-Only Domain Boundary (`pursue_api.domain.employer_intelligence`, `employer_service`)**:
   - Imports only public discovery models and SSRF/robots-guarded HTTP helpers (`DiscoveryHttpClient`, `ensure_robots_allowed`). Zero candidate profile, resume, or AI provider dependencies exist.
2. **Non-Destructive Employer Identity & Duplicate/Repost Detection**:
   - Legal suffixes (`Inc.`, `LLC`, `Ltd.`, etc.) and shared ATS hosts are stripped during normalization.
   - Uncertain fuzzy matches are stored as `ambiguous` aliases for human review rather than auto-merged; similarly, partial title similarities between listings of the same employer are recorded as `ambiguous_similar_distinct_role` (`auto_merged = False`).
3. **Configurable Research Providers & Trust-Tiered Evidence**:
   - External public research goes through `EmployerResearchProvider` protocols (initially `OfficialWebsiteResearchProvider` reading official homepages, `Organization` JSON-LD, meta tags, and careers links).
   - Every finding persists in SQLCipher `employer_evidence` (Migration 5) with URL, timestamp, source type, confidence, and conflict detection (`conflicting` when third-party claims contradict official records).
4. **Transparent Vacancy Verification Semantics**:
   - Classifies jobs into `verified`, `likely_valid`, `unverified`, `stale`, `expired`, or `conflicting_information`.
   - Never equates HTTP 200 alone with active validity (checks closed-vacancy markers and domain/ATS ownership), and never treats transient source errors (`5xx`, timeouts) as expiration.

## Consequences

- Every opportunity in the inbox displays verifiable employer intelligence, publication/first-seen/verification timestamps, and honest missing/conflicting warnings.
- Additional third-party public registries or SEC/company feeds can be plugged in later via `EmployerResearchProvider` without altering persistence or verification state machines.
