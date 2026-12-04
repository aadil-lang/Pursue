# PURSUE Local API Documentation

Base URL (local default): `http://127.0.0.1:8000`

**Authentication & Origin Hardening**:
- **Public health/status only**: `GET /health` (and CORS `OPTIONS` preflight).
- **Protected routes**: **All** `/api/v1/*` routes require `Authorization: Bearer <local_session_token>` verified in constant time (`hmac.compare_digest`), and enforce strict `Origin` + Fetch Metadata (`Sec-Fetch-Site` / `Sec-Fetch-Mode`) validation. `X-Owner-ID` is advisory local logical partitioning only (`local-default`), never authentication.
- **Session management endpoints** (`/api/v1/auth`):
  - `GET /api/v1/auth/session` (`200 OK`): Verify session token status without returning secrets.
  - `POST /api/v1/auth/session/rotate` (`200 OK`): Rotate 256-bit local bearer token and revoke the previous token (without returning secrets in JSON).
  - `POST /api/v1/auth/session/invalidate` (`200 OK`): Revoke active local session token immediately (`401` on subsequent requests).

All error responses conform to [packages/contracts/schemas/error-response.schema.json](../packages/contracts/schemas/error-response.schema.json):

```json
{
  "error": {
    "code": "string",
    "message": "string",
    "request_id": "string | null",
    "details": "array | object | null"
  }
}
```

---

## `GET /health`

Returns local backend, SQLite persistence boundary, and AI provider boundary status.

- **Contract**: [packages/contracts/schemas/health-response.schema.json](../packages/contracts/schemas/health-response.schema.json)
- **Status codes**: `200 OK` when healthy, `503 Service Unavailable` when database health check reports `"error"`.

---

## `POST /api/v1/resumes/extract`

Accepts a `multipart/form-data` upload with field `file`, validates the document locally, extracts text using PyMuPDF (PDF) or `python-docx` (DOCX), and returns structured extraction output without persisting to SQLite or calling external AI/OCR services.

- **Request**: `multipart/form-data` with `file` (`.pdf` or `.docx`, default limit `10485760` bytes / 10 MB via `PURSUE_MAX_UPLOAD_SIZE_BYTES`).
- **Contract**: [packages/contracts/schemas/resume-extract-response.schema.json](../packages/contracts/schemas/resume-extract-response.schema.json)

### Validation Rules

1. **Filename & Extension**: Requires `.pdf` or `.docx`; strips directory paths to basename.
2. **MIME Type**: Validates `Content-Type` (`application/pdf` / `application/x-pdf` for PDF; `application/vnd.openxmlformats-officedocument.wordprocessingml.document` for DOCX) without trusting MIME alone.
3. **Bounded Streaming & Size**: Streams in 64 KiB chunks to a temporary file, aborting immediately if size exceeds `PURSUE_MAX_UPLOAD_SIZE_BYTES` or if empty (`0` bytes).
4. **Signature & Structure**:
   - PDF: checks `%PDF-` header magic bytes, rejects encrypted/password-protected or malformed PDFs.
   - DOCX: checks `PK\x03\x04` header, verifies `[Content_Types].xml` and `word/document.xml`, and enforces bounded ZIP entry count (`<= 1000`) and uncompressed size (`<= 50 MB`).
5. **Cleanup**: Temporary files are removed in a `finally` block on both success and failure (standard filesystem unlink; cryptographic wiping is not claimed).

### Success Response (`200 OK`)

```json
{
  "extraction_id": "uuid",
  "filename": "resume.pdf",
  "document_type": "pdf",
  "extracted_text": "...",
  "character_count": 1240,
  "page_count": 2,
  "status": "EXTRACTED",
  "warnings": [],
  "metadata": {
    "title": null,
    "author": null,
    "subject": null,
    "creator": null
  }
}
```

- `status` is `"EXTRACTED"` when text extraction succeeds (or for DOCX), or `"OCR_REQUIRED"` when a valid PDF contains no selectable text.
- `page_count` is an integer for PDFs and `null` for DOCX documents.

### Error Responses

| HTTP Status | `error.code` | Condition |
| :--- | :--- | :--- |
| `400` | `unsupported_file_type` | Missing filename or unsupported file extension |
| `400` | `empty_file` | Uploaded file is 0 bytes |
| `413` | `file_too_large` | Uploaded file exceeds `PURSUE_MAX_UPLOAD_SIZE_BYTES` |
| `415` | `unsupported_media_type` | Client MIME type conflicts with declared extension |
| `422` | `invalid_file_signature` | File signature or DOCX ZIP structure does not match extension |
| `422` | `malformed_document` | Corrupt, unreadable, password-protected, or oversized-archive document |

---

## Candidate Intelligence Profile Endpoints (`/api/v1/profiles`)

All profile endpoints accept an optional `X-Owner-ID` header (default `"local-default"`) for logical partitioning. **Limitation:** `X-Owner-ID` is a client-supplied logical scope only and is **not** authentication or a multi-user security boundary. Sensitive candidate content is never logged, and internal encryption keys/metadata are never returned.

- `GET /api/v1/profiles` (`200 OK`): List candidate profiles for the active owner scope, ordered by most recently updated.
  - **Contract**: [candidate-profile-list-response.schema.json](../packages/contracts/schemas/candidate-profile-list-response.schema.json)
- `POST /api/v1/profiles` (`201 Created`): Create a new candidate profile (supports partial profiles without resumes or formal work experience) with optional initial evidence.
  - **Contract**: [candidate-profile-response.schema.json](../packages/contracts/schemas/candidate-profile-response.schema.json)
- `GET /api/v1/profiles/{profile_id}` (`200 OK`): Retrieve current profile state and per-attribute evidence traceability.
- `PATCH /api/v1/profiles/{profile_id}` (`200 OK`): Apply a partial update without erasing unmentioned fields, optionally attach new evidence, and append a new immutable profile version snapshot.
- `GET /api/v1/profiles/{profile_id}/evidence` (`200 OK`): List evidence records (filterable by `attribute_path`, `verification_status`, `source_type`, `conflicts_only`) alongside `conflicting_attribute_paths`.
  - **Contract**: [evidence-list-response.schema.json](../packages/contracts/schemas/evidence-list-response.schema.json)
- `POST /api/v1/profiles/{profile_id}/evidence` (`201 Created`): Record a new evidence-backed claim. `ai_inferred` claims cannot start as `confirmed` (`422 ai_inference_cannot_auto_confirm`). Conflicting claims on the same `attribute_path` are preserved.
- `POST /api/v1/profiles/{profile_id}/evidence/{evidence_id}/review` (`200 OK`): Confirm, dispute, or reject an evidence claim with an optional `resolution_note`.
- `GET /api/v1/profiles/{profile_id}/versions` (`200 OK`): Retrieve immutable profile version history.
  - **Contract**: [profile-version-history-response.schema.json](../packages/contracts/schemas/profile-version-history-response.schema.json)

---

## Privacy-Controlled Gemini AI Endpoints (`/api/v1/ai`)

- `GET /api/v1/ai/gemini/status` (`200 OK`): Non-sensitive readiness status and configured model tiers (`lightweight`, `primary`, `stronger`). Never exposes credentials.
  - **Contract**: [gemini-status-response.schema.json](../packages/contracts/schemas/gemini-status-response.schema.json)
- `PUT /api/v1/ai/gemini/credential` (`200 OK`): Store a user-provided Gemini API key in the OS credential manager.
- `DELETE /api/v1/ai/gemini/credential` (`200 OK`): Remove the stored Gemini API key from the OS credential manager.
- `POST /api/v1/ai/gemini/verify` (`200 OK`): Verify stored Gemini API credential via a zero-PII model metadata lookup.
- `POST /api/v1/ai/resumes/suggestions/preview` (`200 OK`): Scrub PII locally, prepare exact outbound text, and issue a single-use `consent_token` bound to `payload_sha256` without calling Gemini.
  - **Contract**: [suggestion-preview-response.schema.json](../packages/contracts/schemas/suggestion-preview-response.schema.json)
- `POST /api/v1/ai/resumes/suggestions/extract` (`200 OK` or `403 consent_required`): Validate consent and payload hash, call Gemini with untrusted-input isolation, validate returned JSON against domain schemas, and return unverified `ai_inferred` suggestions.
  - **Contract**: [suggestion-extract-response.schema.json](../packages/contracts/schemas/suggestion-extract-response.schema.json)
- `POST /api/v1/ai/resumes/suggestions/apply` (`200 OK`): Persist candidate-accepted suggestions into the profile without automatically overwriting existing values, recording all AI evidence as `source_type="ai_inferred"` and `verification_status="unverified"`.


---

## Continuous Job Discovery Endpoints (`/api/v1/discovery`)

- `POST /api/v1/discovery/sources` (`201 Created`): Register a public ATS board (`greenhouse`, `lever`, `ashby`) or `career_page` URL (validates SSRF rules and board slugs).
  - **Contract**: [discovery-source-response.schema.json](../packages/contracts/schemas/discovery-source-response.schema.json)
- `GET /api/v1/discovery/sources` (`200 OK`): List registered sources, health status, last verification timestamps, and local scheduler running state (`monitoring_scope: "local_agent_only"`).
- `GET /api/v1/discovery/sources/{source_id}` (`200 OK`): Inspect a single source and its health metadata.
- `PATCH /api/v1/discovery/sources/{source_id}` (`200 OK` or `409 crawl_in_progress`): Edit supported configuration (`employer_name`, `board_identifier`, `career_page_url`, `poll_interval_seconds`) or toggle `enabled` using the same SSRF and board validation rules.
- `DELETE /api/v1/discovery/sources/{source_id}` (`200 OK` or `409 crawl_in_progress`): Remove a registered source and its cascade-owned crawl runs and discovered listings.
- `POST /api/v1/discovery/sources/{source_id}/crawl` (`200 OK` or `409 crawl_in_progress`): Trigger an authorized manual crawl and return the persistent `CrawlRunResponse`.
  - **Contract**: [crawl-run-response.schema.json](../packages/contracts/schemas/crawl-run-response.schema.json)
- `GET /api/v1/discovery/sources/{source_id}/runs` (`200 OK`): Retrieve crawl execution history for a source.
- `GET /api/v1/discovery/jobs` (`200 OK`): List normalized discovered jobs (filterable by `source_id`, `status`, `employer_name`, `work_arrangement`) with `cross_source_duplicate_count`.
  - **Contract**: [discovered-job-list-response.schema.json](../packages/contracts/schemas/discovered-job-list-response.schema.json)
- `GET /api/v1/discovery/jobs/{job_id}` (`200 OK`): Inspect a discovered job and its historical `job_observations`.

---

## Opportunity Strategy & Relevance Endpoints (`/api/v1/profiles/{profile_id}`)

- `GET /api/v1/profiles/{profile_id}/strategy` (`200 OK`): Retrieve (or initialize from profile defaults) the candidate's Opportunity Strategy; automatically restores expired temporary search modes.
  - **Contract**: [opportunity-strategy-response.schema.json](../packages/contracts/schemas/opportunity-strategy-response.schema.json)
- `PUT /api/v1/profiles/{profile_id}/strategy` (`200 OK`): Update search breadth, experience/compensation flexibility, location strategy, career direction, explicit hard constraints, or temporary search mode while preserving immutable version history.
- `POST /api/v1/profiles/{profile_id}/strategy/revert-temporary` (`200 OK`): Manually end an active temporary search mode and restore preserved prior strategy settings.
- `GET /api/v1/profiles/{profile_id}/strategy/history` (`200 OK`): List immutable strategy version snapshots.
- `POST /api/v1/profiles/{profile_id}/opportunities/evaluate` (`200 OK`): Locally evaluate discovered jobs (`stale_only` and `job_ids` optional) without sending candidate data externally or invoking Gemini.
- `POST /api/v1/profiles/{profile_id}/opportunities/{job_id}/evaluate` (`200 OK`): Evaluate or re-evaluate a single discovered job.
- `GET /api/v1/profiles/{profile_id}/opportunities` (`200 OK`): List evaluated opportunities (`category`, `include_unsuitable`, `stale_only` filters), excluding `not_suitable` roles by default while returning full category counts and staleness flags.
  - **Contract**: [opportunity-list-response.schema.json](../packages/contracts/schemas/opportunity-list-response.schema.json)
- `GET /api/v1/profiles/{profile_id}/opportunities/{job_id}` (`200 OK`): Retrieve complete 10-dimension explanation, supporting evidence IDs, missing requirements, trade-offs, and feedback state.
  - **Contract**: [opportunity-detail-response.schema.json](../packages/contracts/schemas/opportunity-detail-response.schema.json)
- `POST /api/v1/profiles/{profile_id}/opportunities/{job_id}/feedback` (`201 Created`): Record soft, reversible candidate feedback (`relevant`, `not_relevant`, `already_applied`, `not_interested`, `incorrectly_matched`, `save_for_later`) and update ranking locally.
- `GET /api/v1/profiles/{profile_id}/feedback` (`200 OK`): List active or historical candidate feedback records for the profile.
- `POST /api/v1/profiles/{profile_id}/feedback/{feedback_id}/reverse` (`200 OK`): Reverse prior feedback cleanly and recalculate job ranking without altering hard constraints or profile evidence.

---

## Employer Intelligence & Vacancy Verification Endpoints (`/api/v1`)

- `POST /api/v1/employers/resolve` (`200 OK`): Resolve canonical employers, ambiguous aliases, intermediary classifications, and duplicate/repost relations from discovered jobs.
- `GET /api/v1/employers` (`200 OK`): List resolved employers with identity status, staleness, and alias counts.
  - **Contract**: [employer-list-response.schema.json](../packages/contracts/schemas/employer-list-response.schema.json)
- `GET /api/v1/employers/{employer_id}` (`200 OK`): Inspect an employer profile, aliases, source-attributed evidence, latest snapshot, research run history, and linked jobs.
  - **Contract**: [employer-detail-response.schema.json](../packages/contracts/schemas/employer-detail-response.schema.json)
- `POST /api/v1/employers/{employer_id}/research` (`200 OK`): Run idempotent public employer research via configured `EmployerResearchProvider` implementations over SSRF/robots guards (zero candidate data).
- `POST /api/v1/employers/{employer_id}/aliases/{alias_id}/review` (`200 OK`): Confirm or reject an ambiguous employer alias match.
- `GET /api/v1/jobs/{job_id}/credibility` (`200 OK`): Inspect combined employer profile, official/third-party evidence, vacancy verification status/history, and duplicate/repost relationships.
  - **Contract**: [job-credibility-response.schema.json](../packages/contracts/schemas/job-credibility-response.schema.json)
- `POST /api/v1/jobs/{job_id}/verify` (`200 OK`): Verify vacancy status, ATS/domain ownership, live application URL safety/activity, and duplicate/repost relations.

---

## Opportunity Decision & Prioritization Endpoints (`/api/v1/profiles/{profile_id}`)

- `POST /api/v1/profiles/{profile_id}/decisions/evaluate` (`200 OK`): Locally synthesize or refresh stale pursuit decisions (`stale_only`, `force_refresh`, `job_ids`), skipping unchanged fresh inputs automatically.
- `GET /api/v1/profiles/{profile_id}/decisions` (`200 OK`): List prioritized opportunities filtered by `classification`, `action`, `exclude_classification`, `include_do_not_pursue`, and `stale_only`.
  - **Contract**: [decision-list-response.schema.json](../packages/contracts/schemas/decision-list-response.schema.json)
- `GET /api/v1/profiles/{profile_id}/decisions/{job_id}` (`200 OK`): Inspect full 4-dimension pursuit decision, non-probability sorting score breakdown, evidence links, trade-offs, and decision history.
  - **Contract**: [decision-detail-response.schema.json](../packages/contracts/schemas/decision-detail-response.schema.json)
- `POST /api/v1/profiles/{profile_id}/decisions/{job_id}/refresh` (`200 OK`): Re-evaluate or refresh a single decision while preserving history.
- `GET /api/v1/profiles/{profile_id}/decisions/{job_id}/history` (`200 OK`): View immutable historical decision snapshots and change reasons.
- `POST /api/v1/profiles/{profile_id}/decisions/{job_id}/feedback` (`201 Created`): Submit reversible prioritization, trade-off, interest, or next-action feedback.
- `POST /api/v1/profiles/{profile_id}/decisions/feedback/{feedback_id}/reverse` (`200 OK`): Reverse prior decision feedback cleanly and recalculate priority.

---

## Application Preparation Endpoints (`/api/v1/profiles/{profile_id}/applications`)

- `POST /api/v1/profiles/{profile_id}/applications` (`201 Created`): Create or open an application preparation workspace for a target `job_id`, preserving any linked `original_resume_text` immutably.
- `GET /api/v1/profiles/{profile_id}/applications` (`200 OK`): List application preparation workspaces.
  - **Contract**: [application-list-response.schema.json](../packages/contracts/schemas/application-list-response.schema.json)
- `GET /api/v1/profiles/{profile_id}/applications/{prep_id}` (`200 OK`): Retrieve workspace details, versions, claims, Q&A, and exports.
  - **Contract**: [application-prep-response.schema.json](../packages/contracts/schemas/application-prep-response.schema.json)
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/resume/generate` (`200 OK`): Generate a local deterministic tailored resume draft.
- `PATCH /api/v1/profiles/{profile_id}/applications/{prep_id}/resume/{version_id}/review` (`200 OK`): Accept/reject individual proposed changes or save candidate edits with automatic claim integrity validation.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/cover-letter/generate` (`200 OK`): Generate an evidence-grounded local cover letter draft.
- `PATCH /api/v1/profiles/{profile_id}/applications/{prep_id}/cover-letter/{version_id}` (`200 OK`): Edit or review a cover letter version.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/questions/answer` (`200 OK`): Generate grounded question answers (explicitly flagging missing profile info instead of guessing).
- `PATCH /api/v1/profiles/{profile_id}/applications/{prep_id}/questions/{question_id}` (`200 OK`): Edit or approve a question response.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/ai/preview` (`200 OK`): Prepare Task 6 PII-scrubbed outbound payload preview and single-use consent token.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/ai/generate` (`200 OK`): Verify Task 6 consent + payload SHA-256, run consented Gemini tailoring, validate all material claims, and save pending unapproved drafts.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/approve` (`200 OK`): Explicitly approve finalized application drafts.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/export` (`200 OK` or `422 approval_required`): Export validated PDF, DOCX, or Markdown materials strictly after candidate approval.
- `POST /api/v1/profiles/{profile_id}/applications/{prep_id}/confirm-submitted` (`200 OK`): Mark workspace `submitted_externally` solely on explicit candidate confirmation.

---

## Interview Intelligence & Preparation Endpoints (`/api/v1/profiles/{profile_id}/interviews`)

- `POST /api/v1/profiles/{profile_id}/interviews` (`201 Created`): Create or open an interview preparation workspace linking candidate profile/evidence, job posting, employer intelligence, relevance gaps, opportunity decision, and application prep.
- `GET /api/v1/profiles/{profile_id}/interviews` (`200 OK`): List interview preparation workspaces.
  - **Contract**: [interview-list-response.schema.json](../packages/contracts/schemas/interview-list-response.schema.json)
- `GET /api/v1/profiles/{profile_id}/interviews/{prep_id}` (`200 OK`): Inspect plan, topics, external insights, question bank, mock sessions/turns, and progress summary.
  - **Contract**: [interview-prep-response.schema.json](../packages/contracts/schemas/interview-prep-response.schema.json)
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/insights` (`200 OK`): Record (or optionally fetch over SSRF/robots-checked HTTP) an externally sourced employer interview insight with mandatory official vs. anecdotal provenance.
- `PATCH /api/v1/profiles/{profile_id}/interviews/{prep_id}/topics/{topic_id}` (`200 OK`): Update topic completion or mark/revisit weak areas.
- `PATCH /api/v1/profiles/{profile_id}/interviews/{prep_id}/questions/{question_id}` (`200 OK`): Save missing-detail clarifications or personal preparation notes locally.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/mock-sessions` (`201 Created`): Start a focused mock interview session asking one question at a time.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/mock-sessions/{session_id}/answer` (`200 OK`): Submit an answer for 6-dimension evaluation, adaptive follow-up generation, and progress tracking.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/mock-sessions/{session_id}/pause` (`200 OK`): Pause an active mock session.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/mock-sessions/{session_id}/resume` (`200 OK`): Resume a paused mock session.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/mock-sessions/{session_id}/finish` (`200 OK`): Complete a mock session and retain full transcript/feedback history.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/ai/preview` (`200 OK`): Prepare Task 6 PII-scrubbed outbound payload preview and consent token for practice questions.
- `POST /api/v1/profiles/{profile_id}/interviews/{prep_id}/ai/generate` (`200 OK`): Verify single-use Task 6 consent and SHA-256 hash to add clearly labeled `ai_generated_practice` questions.

---

## Autonomous Career Coordinator Endpoints (`/api/v1/coordinator`)

All endpoints enforce Task 13 Bearer authentication, browser-origin validation, and `X-Owner-ID` local partitioning. Post-crawl orchestration runs automatically after successful manual or scheduled crawls, and profile/strategy mutations refresh the candidate's Action Queue inline.

- `GET /api/v1/coordinator/status` (`200 OK`): Inspect owner-scoped diagnostic summaries of recent discovery and profile/strategy coordinator runs.
- `POST /api/v1/coordinator/discovery/run` (`200 OK`): Explicitly invoke post-discovery coordination (`on_discovery_completed`) for all or a specific `source_id`.
- `POST /api/v1/coordinator/profiles/{profile_id}/action-queue/refresh` (`200 OK`): Explicitly refresh employer resolution, stale vacancies, relevance, and Action Queue decisions for a profile.
- `POST /api/v1/coordinator/profiles/{profile_id}/opportunities/{job_id}/refresh` (`200 OK`): Explicitly refresh employer research, vacancy verification (with optional live URL check), relevance, and pursuit decision for a single opportunity.
