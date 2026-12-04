# ADR 0006: Privacy-Controlled Gemini Integration

- **Status:** Accepted
- **Date:** 2026-12-04

## Context
PURSUE needs structured resume-to-profile suggestions powered by Google Gemini without compromising local-first privacy, leaking API keys, silently overwriting candidate facts, or falling prey to prompt injection in untrusted documents.

## Decision
1. **Official SDK & Tiered Models**: Use `google-genai` (`google.genai.Client`) with configurable model tiers verified against Google Gemini API documentation:
   - Lightweight: `gemini-2.5-flash-lite`
   - Primary: `gemini-2.5-flash`
   - Stronger: `gemini-2.5-pro`
   Configure explicit HTTP timeouts (`HttpOptions(timeout=...)`) and bounded transient retries (`max_retries`, no retry on 4xx auth/validation errors).
2. **OS Credential Storage**: Store user-provided Gemini API keys exclusively in the OS credential manager via `keyring` (`OSKeyringAICredentialStore`). Never store keys in SQLite, browser storage, plaintext files, or logs, and never return keys to the frontend after submission. Test isolation uses `InMemoryTestAICredentialStore` restricted to `PURSUE_ENV=test`.
3. **Outbound Minimization & Single-Use Consent**:
   - Every AI call requires a two-step preview-then-extract flow.
   - `scrub_outbound_text` redacts personal identifiers (name headers, emails, phone numbers, street addresses) by default before preview.
   - Only the inspected sanitized text (and optional minimal target-role titles if explicitly opted in) is included; full profiles and compensation are never sent.
   - A single-use `consent_token` bound to `sha256(model_id + included_context + outbound_text)` enforces explicit consent on the exact inspected bytes.
4. **Prompt Injection & Output Validation**:
   - Wrap untrusted text inside `<untrusted_candidate_document>` tags with `system_instruction` separation and zero enabled tools.
   - Validate Gemini JSON outputs strictly against Task 4 domain schemas and an explicit `attribute_path` whitelist; reject malformed or unsupported outputs.
5. **Unverified Provenance**:
   - All AI-generated suggestions are labeled `source_type="ai_inferred"` and `verification_status="unverified"`, require candidate approval/editing before saving, and never overwrite existing profile attributes automatically.

## Consequences
- When Gemini is enabled and the candidate explicitly consents, the inspected outbound text leaves the device and is sent to `generativelanguage.googleapis.com`.
- Users without a Gemini key retain full local extraction and manual profile capabilities with zero external network calls.
