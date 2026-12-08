import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import type {
  AttributeTraceability,
  CandidateProfileResponse,
  EvidenceRecordResponse,
} from "../../../packages/contracts/src/index.ts";
import {
  ApiClientError,
  AUTH_REQUIRED_EVENT,
  approveApplicationPackage,
  checkConsentReadiness,
  clearLocalApiToken,
  completeDocumentUpload,
  createApplicationWorkspace,
  createCandidateProfile,
  createDocumentUploadIntent,
  createInterviewWorkspace,
  deleteAuthenticatedAccount,
  downloadExportedPackageBinary,
  evaluateDecisionsBatch,
  exportApplicationPackage,
  extractResumeSuggestions,
  fetchBackendHealth,
  finishMockInterviewSession,
  generateTailoredResume,
  getAccountDeletionStatus,
  getApiBaseUrl,
  getConsentPolicyCatalog,
  getCoordinatorStatus,
  getDecisionDetail,
  getDocumentStorageCapabilities,
  getExportDownloadUrl,
  getGeminiStatus,
  getHostedCsrfToken,
  getHostedLoginUrl,
  getHostedSessionStatus,
  getJobCredibility,
  getLocalSessionStatus,
  getOpportunityStrategy,
  getProfileVersions,
  getRequestCredentials,
  grantExternalAIConsent,
  hasLocalApiToken,
  invalidateLocalSessionToken,
  listCandidateProfiles,
  listConsentEvents,
  listConsentGrants,
  listOpportunities,
  listPrioritizedDecisions,
  logoutHostedSession,
  pauseMockInterviewSession,
  previewResumeSuggestions,
  recordOpportunityFeedback,
  refreshCoordinatorActionQueue,
  researchEmployer,
  resolveEmployers,
  resumeMockInterviewSession,
  reverseDecisionFeedback,
  reverseOpportunityFeedback,
  reviewProfileEvidence,
  revokeExternalAIConsent,
  setGeminiCredential,
  setHostedCookieAuth,
  setHostedCsrfToken,
  setLocalApiToken,
  startMockInterviewSession,
  submitDecisionFeedback,
  submitMockInterviewAnswer,
  switchHostedTenant,
  updateCandidateProfile,
  uploadFileToPresignedUrl,
  uploadResumeViaDocumentWorkflow,
  verifyJobVacancy,
} from "../src/lib/api-client.ts";
import {
  getSectionProvenanceStatus,
  hasIdentityData,
  splitCommaList,
  splitLineList,
} from "../src/lib/profile-helpers.ts";

function makeSampleProfile(): CandidateProfileResponse {
  return {
    profile_id: "prof-1",
    owner_id: "local-default",
    current_version: 1,
    profile: {
      has_resume: false,
      identity: {
        headline: null,
        summary: null,
        current_title: null,
        years_of_experience: null,
        seniority_level: null,
        has_formal_work_experience: null,
      },
      education: [],
      work_experience: [],
      skills: [],
      domain_capabilities: [],
      projects: [],
      certifications: [],
      career_interests: [],
      target_roles: [],
      preferences: {
        preferred_locations: [],
        remote_preference: "unknown",
        willing_to_relocate: null,
        employment_types: [],
        work_authorizations: [],
      },
      compensation: {
        currency: null,
        min_amount: null,
        max_amount: null,
        period: "unknown",
        equity_preference: null,
        notes: null,
      },
      career_goals: [],
      availability: {
        availability_status: "unknown",
        earliest_start_date: null,
        notice_period_days: null,
        weekly_hours_limit: null,
        constraints: [],
      },
    },
    traceability: [],
    created_at: "2026-12-04T00:00:00Z",
    updated_at: "2026-12-04T00:00:00Z",
  };
}

test("provenance helper distinguishes unknown, entered, unverified, confirmed, and conflict", () => {
  const emptyProfile = makeSampleProfile().profile;
  assert.equal(hasIdentityData(emptyProfile), false);

  assert.equal(getSectionProvenanceStatus("identity", false, []).kind, "unknown");
  assert.equal(getSectionProvenanceStatus("identity", true, []).kind, "entered");

  const unverified: AttributeTraceability[] = [
    {
      attribute_path: "identity.headline",
      evidence_ids: ["ev-1"],
      has_conflicts: false,
      verified_count: 0,
      unverified_count: 1,
    },
  ];
  assert.equal(
    getSectionProvenanceStatus("identity", true, unverified).kind,
    "unverified",
  );

  const confirmed: AttributeTraceability[] = [
    {
      attribute_path: "identity.headline",
      evidence_ids: ["ev-1"],
      has_conflicts: false,
      verified_count: 1,
      unverified_count: 0,
    },
  ];
  assert.equal(
    getSectionProvenanceStatus("identity", true, confirmed).kind,
    "confirmed",
  );

  const conflicted: AttributeTraceability[] = [
    {
      attribute_path: "identity.headline",
      evidence_ids: ["ev-1", "ev-2"],
      has_conflicts: true,
      verified_count: 1,
      unverified_count: 1,
    },
  ];
  assert.equal(
    getSectionProvenanceStatus("identity", true, conflicted).kind,
    "conflict",
  );
});

test("list parsing helpers trim and ignore empty entries", () => {
  assert.deepEqual(splitCommaList(" Python, , TypeScript , "), [
    "Python",
    "TypeScript",
  ]);
  assert.deepEqual(splitLineList("line one\n\n  line two  \n"), [
    "line one",
    "line two",
  ]);
});

test("api-client sends profile requests and surfaces structured ApiClientError", async () => {
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; method: string; body?: string }> = [];

  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({
        url,
        method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (url.endsWith("/api/v1/profiles") && method === "GET") {
        return new Response(JSON.stringify({ profiles: [makeSampleProfile()] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/api/v1/profiles") && method === "POST") {
        return new Response(JSON.stringify(makeSampleProfile()), {
          status: 201,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/api/v1/profiles/prof-1") && method === "PATCH") {
        const updated = makeSampleProfile();
        updated.current_version = 2;
        updated.profile.identity.headline = "Systems Engineer";
        return new Response(JSON.stringify(updated), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.includes("/evidence/ev-1/review") && method === "POST") {
        const ev: EvidenceRecordResponse = {
          evidence_id: "ev-1",
          profile_id: "prof-1",
          owner_id: "local-default",
          attribute_path: "identity.headline",
          claim: "Headline",
          value: "Systems Engineer",
          source_type: "ai_inferred",
          source_reference: null,
          supporting_excerpt: null,
          confidence: 0.8,
          verification_status: "confirmed",
          supersedes_evidence_id: null,
          resolution_note: "Confirmed",
          created_at: "2026-12-04T00:00:00Z",
          updated_at: "2026-12-04T00:00:01Z",
        };
        return new Response(JSON.stringify(ev), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }

      if (url.endsWith("/versions")) {
        return new Response(
          JSON.stringify({
            error: {
              code: "not_found",
              message: "Candidate profile was not found.",
              request_id: "req-99",
              details: null,
            },
          }),
          { status: 404, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const listRes = await listCandidateProfiles();
    assert.equal(listRes.profiles.length, 1);

    const created = await createCandidateProfile({
      profile: { has_resume: false },
    });
    assert.equal(created.profile_id, "prof-1");

    const patched = await updateCandidateProfile("prof-1", {
      profile: { identity: { headline: "Systems Engineer" } },
      change_reason: "Headline update",
    });
    assert.equal(patched.current_version, 2);

    const reviewed = await reviewProfileEvidence("prof-1", "ev-1", {
      verification_status: "confirmed",
      resolution_note: "Confirmed",
    });
    assert.equal(reviewed.verification_status, "confirmed");

    await assert.rejects(
      () => getProfileVersions("missing"),
      (err: unknown) =>
        err instanceof ApiClientError &&
        err.status === 404 &&
        err.code === "not_found" &&
        err.requestId === "req-99",
    );

    assert.equal(calls.length, 5);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client supports Gemini credential and consent-preview-extract flow", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.endsWith("/api/v1/ai/gemini/status") && method === "GET") {
        return new Response(
          JSON.stringify({
            provider: "none",
            configured: false,
            active: false,
            model_tiers: {
              lightweight: "gemini-2.5-flash-lite",
              primary: "gemini-2.5-flash",
              stronger: "gemini-2.5-pro",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/api/v1/ai/gemini/credential") && method === "PUT") {
        return new Response(
          JSON.stringify({
            provider: "gemini",
            configured: true,
            active: true,
            model_tiers: {
              lightweight: "gemini-2.5-flash-lite",
              primary: "gemini-2.5-flash",
              stronger: "gemini-2.5-pro",
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/api/v1/ai/resumes/suggestions/preview")) {
        return new Response(
          JSON.stringify({
            consent_token: "tok-1",
            destination: "Google Gemini API (generativelanguage.googleapis.com)",
            provider: "gemini",
            model_tier: "primary",
            model_id: "gemini-2.5-flash",
            outbound_text: "Python skills",
            included_context: {},
            redacted_categories: ["email"],
            redaction_count: 1,
            truncated: false,
            character_count: 13,
            payload_sha256: "a".repeat(64),
            expires_at: "2026-12-04T00:15:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/api/v1/ai/resumes/suggestions/extract")) {
        return new Response(
          JSON.stringify({
            batch_id: "batch-1",
            provider: "gemini",
            model_tier: "primary",
            model_id: "gemini-2.5-flash",
            source_reference: "ext-1",
            suggestions: [],
            rejected_invalid_count: 0,
            warnings: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const st = await getGeminiStatus();
    assert.equal(st.configured, false);

    const updatedSt = await setGeminiCredential("fake-key");
    assert.equal(updatedSt.configured, true);

    const prev = await previewResumeSuggestions({ source_text: "Python skills" });
    assert.equal(prev.consent_token, "tok-1");

    const extracted = await extractResumeSuggestions({
      consent_granted: true,
      consent_token: prev.consent_token,
      outbound_text: prev.outbound_text,
      included_context: prev.included_context,
    });
    assert.equal(extracted.batch_id, "batch-1");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client strategy, opportunities inbox, and reversible feedback endpoints work", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/strategy") && method === "GET") {
        return new Response(
          JSON.stringify({
            strategy_id: "strat-1",
            profile_id: "prof-1",
            owner_id: "local-default",
            version: 1,
            search_breadth: "balanced",
            experience_flexibility: "exact",
            compensation_flexibility: "flexible_range",
            compensation_min_override: null,
            compensation_target_override: null,
            compensation_currency_override: null,
            location_strategy: "remote_or_hybrid",
            allowed_locations: [],
            career_direction: "target_roles_priority",
            hard_constraints: {
              enforce_work_arrangement: true,
              enforce_location: true,
              enforce_compensation_floor: false,
              enforce_employment_type: true,
              enforce_mandatory_licenses_or_clearances: true,
            },
            temporary_mode: "none",
            temporary_mode_expires_at: null,
            temporary_mode_reason: null,
            previous_settings_snapshot: null,
            created_at: "2026-12-04T00:00:00Z",
            updated_at: "2026-12-04T00:00:00Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.includes("/opportunities?category=strong_match") && method === "GET") {
        return new Response(
          JSON.stringify({
            profile_id: "prof-1",
            strategy: { strategy_id: "strat-1" },
            category_counts: { strong_match: 1 },
            stale_count: 0,
            opportunities: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/jobs/job-1/feedback") || url.endsWith("/opportunities/job-1/feedback")) {
        return new Response(
          JSON.stringify({
            feedback: {
              feedback_id: "fb-1",
              owner_id: "local-default",
              profile_id: "prof-1",
              job_id: "job-1",
              feedback_type: "save_for_later",
              note: null,
              job_title_snapshot: "Backend Engineer",
              employer_name_snapshot: "Acme",
              is_active: true,
              reversed_at: null,
              created_at: "2026-12-04T00:00:00Z",
              updated_at: "2026-12-04T00:00:00Z",
            },
            opportunity: { evaluation_id: "eval-1" },
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/feedback/fb-1/reverse") && method === "POST") {
        return new Response(
          JSON.stringify({
            feedback: { feedback_id: "fb-1", is_active: false },
            opportunity: { evaluation_id: "eval-1" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const strat = await getOpportunityStrategy("prof-1");
    assert.equal(strat.version, 1);

    const list = await listOpportunities("prof-1", { category: "strong_match" });
    assert.equal(list.category_counts.strong_match, 1);

    const fb = await recordOpportunityFeedback("prof-1", "job-1", {
      feedback_type: "save_for_later",
    });
    assert.equal(fb.feedback.is_active, true);

    const rev = await reverseOpportunityFeedback("prof-1", "fb-1");
    assert.equal(rev.feedback.is_active, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client supports employer resolution, research, and vacancy verification endpoints", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/employers/resolve") && method === "POST") {
        return new Response(
          JSON.stringify({
            employer_count: 1,
            duplicate_relations_detected: 0,
            employers: [{ employer_id: "emp-1", canonical_name: "SecureCo" }],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/employers/emp-1/research") && method === "POST") {
        return new Response(
          JSON.stringify({
            employer: { employer_id: "emp-1", canonical_name: "SecureCo" },
            aliases: [],
            evidence: [],
            latest_snapshot: null,
            research_runs: [],
            linked_jobs: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/jobs/job-1/credibility") && method === "GET") {
        return new Response(
          JSON.stringify({
            job: { job_id: "job-1" },
            employer: { employer_id: "emp-1", canonical_name: "SecureCo" },
            employer_evidence: [],
            latest_verification: { verification_id: "v-1", status: "verified", confidence: 0.92 },
            verification_history: [],
            duplicate_relations: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/jobs/job-1/verify") && method === "POST") {
        return new Response(
          JSON.stringify({
            job: { job_id: "job-1" },
            employer: { employer_id: "emp-1", canonical_name: "SecureCo" },
            employer_evidence: [],
            latest_verification: { verification_id: "v-2", status: "likely_valid", confidence: 0.7 },
            verification_history: [],
            duplicate_relations: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const resolved = await resolveEmployers();
    assert.equal(resolved.employer_count, 1);

    const researched = await researchEmployer("emp-1", { forceRefresh: true });
    assert.equal(researched.employer.canonical_name, "SecureCo");

    const cred = await getJobCredibility("job-1");
    assert.equal(cred.latest_verification.status, "verified");

    const verified = await verifyJobVacancy("job-1", true);
    assert.equal(verified.latest_verification.status, "likely_valid");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client supports prioritized decisions, history, and reversible decision feedback", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/decisions/evaluate") && method === "POST") {
        return new Response(
          JSON.stringify({
            profile_id: "prof-1",
            evaluated_count: 1,
            skipped_fresh_count: 0,
            classification_counts: { high_priority: 1 },
            action_counts: { prepare_application: 1 },
            decisions: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.includes("/decisions?classification=high_priority") && method === "GET") {
        return new Response(
          JSON.stringify({
            profile_id: "prof-1",
            classification_counts: { high_priority: 1 },
            action_counts: { prepare_application: 1 },
            stale_count: 0,
            decisions: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/decisions/job-1") && method === "GET") {
        return new Response(
          JSON.stringify({
            decision: { decision_id: "dec-1", pursuit_classification: "high_priority" },
            history: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/decisions/job-1/feedback") && method === "POST") {
        return new Response(
          JSON.stringify({
            feedback: { feedback_id: "dfb-1", is_active: true },
            decision: { decision_id: "dec-1", recommended_action: "save_for_later" },
          }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/decisions/feedback/dfb-1/reverse") && method === "POST") {
        return new Response(
          JSON.stringify({
            feedback: { feedback_id: "dfb-1", is_active: false },
            decision: { decision_id: "dec-1", recommended_action: "prepare_application" },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const batch = await evaluateDecisionsBatch("prof-1", { staleOnly: true });
    assert.equal(batch.evaluated_count, 1);

    const list = await listPrioritizedDecisions("prof-1", { classification: "high_priority" });
    assert.equal(list.classification_counts.high_priority, 1);

    const detail = await getDecisionDetail("prof-1", "job-1");
    assert.equal(detail.decision.pursuit_classification, "high_priority");

    const fb = await submitDecisionFeedback("prof-1", "job-1", { feedback_type: "save_for_later" });
    assert.equal(fb.feedback.is_active, true);

    const rev = await reverseDecisionFeedback("prof-1", "dfb-1");
    assert.equal(rev.feedback.is_active, false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client supports application prep workspace, tailoring, and approval workflow", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/applications") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "prep-1", status: "draft", resume_versions: [] }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/applications/prep-1/resume/generate") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "prep-1", status: "ready_for_review", resume_versions: [{ version_number: 1 }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/applications/prep-1/approve") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "prep-1", status: "approved" }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const ws = await createApplicationWorkspace("prof-1", { job_id: "job-1" });
    assert.equal(ws.status, "draft");

    const resDraft = await generateTailoredResume("prof-1", "prep-1");
    assert.equal(resDraft.status, "ready_for_review");

    const approved = await approveApplicationPackage("prof-1", "prep-1", true);
    assert.equal(approved.status, "approved");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client supports interview workspace, mock sessions, pause/resume, and finish", async () => {
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/interviews") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", status: "active", questions: [], mock_sessions: [] }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/interviews/iprep-1/mock-sessions") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", status: "in_progress", mock_sessions: [{ session_id: "ms-1", status: "in_progress" }] }),
          { status: 201, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/mock-sessions/ms-1/pause") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", mock_sessions: [{ session_id: "ms-1", status: "paused" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/mock-sessions/ms-1/resume") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", mock_sessions: [{ session_id: "ms-1", status: "in_progress" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/mock-sessions/ms-1/answer") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", progress: { total_turns_answered: 1 } }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/mock-sessions/ms-1/finish") && method === "POST") {
        return new Response(
          JSON.stringify({ prep_id: "iprep-1", mock_sessions: [{ session_id: "ms-1", status: "completed" }] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const ws = await createInterviewWorkspace("prof-1", { job_id: "job-1" });
    assert.equal(ws.status, "active");

    const started = await startMockInterviewSession("prof-1", "iprep-1", { focus_area: "technical" });
    assert.equal(started.mock_sessions[0]?.status, "in_progress");

    const paused = await pauseMockInterviewSession("prof-1", "iprep-1", "ms-1");
    assert.equal(paused.mock_sessions[0]?.status, "paused");

    const resumed = await resumeMockInterviewSession("prof-1", "iprep-1", "ms-1");
    assert.equal(resumed.mock_sessions[0]?.status, "in_progress");

    const answered = await submitMockInterviewAnswer("prof-1", "iprep-1", "ms-1", "I built it using Python.");
    assert.equal(answered.progress.total_turns_answered, 1);

    const finished = await finishMockInterviewSession("prof-1", "iprep-1", "ms-1");
    assert.equal(finished.mock_sessions[0]?.status, "completed");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("api-client sends in-memory bearer token on protected calls and omits it from /health", async () => {
  const originalFetch = globalThis.fetch;
  const seenHeaders: { url: string; auth: string | undefined }[] = [];
  clearLocalApiToken();
  assert.equal(hasLocalApiToken(), false);

  try {
    setLocalApiToken("ephemeral-secret-session-tok");
    assert.equal(hasLocalApiToken(), true);

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      seenHeaders.push({ url, auth: headers.Authorization });

      if (url.endsWith("/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            service: "pursue-api",
            version: "0.1.0",
            environment: "test",
            database: { status: "ok", backend: "sqlite", encrypted: true },
            ai: { provider: "none", configured: false, active: false },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/auth/session")) {
        return new Response(
          JSON.stringify({
            authenticated: true,
            status: "active",
            storage: "in_memory",
            owner_partition: "local-default",
            rotated: false,
            invalidated: false,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/auth/session/invalidate")) {
        return new Response(
          JSON.stringify({
            authenticated: false,
            status: "invalidated",
            storage: "in_memory",
            owner_partition: "local-default",
            rotated: false,
            invalidated: true,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    await fetchBackendHealth();
    const st = await getLocalSessionStatus();
    assert.equal(st.authenticated, true);

    await invalidateLocalSessionToken();
    assert.equal(hasLocalApiToken(), false);

    assert.equal(seenHeaders[0]?.url.endsWith("/health"), true);
    assert.equal(seenHeaders[0]?.auth, undefined);
    assert.equal(seenHeaders[1]?.auth, "Bearer ephemeral-secret-session-tok");
    assert.equal(seenHeaders[2]?.auth, "Bearer ephemeral-secret-session-tok");
  } finally {
    clearLocalApiToken();
    globalThis.fetch = originalFetch;
  }
});

test("getApiBaseUrl supports same-origin Vercel routing while preserving localhost fallback", () => {
  const originalWindow = (globalThis as { window?: unknown }).window;
  const originalEnv = process.env.NEXT_PUBLIC_API_BASE_URL;

  try {
    delete process.env.NEXT_PUBLIC_API_BASE_URL;
    (globalThis as { window?: unknown }).window = undefined;
    assert.equal(getApiBaseUrl(), "http://127.0.0.1:8000");

    (globalThis as { window?: unknown }).window = {
      location: { hostname: "127.0.0.1", protocol: "http:" },
    };
    assert.equal(getApiBaseUrl(), "http://127.0.0.1:8000");

    (globalThis as { window?: unknown }).window = {
      location: { hostname: "pursue-staging.vercel.app", protocol: "https:" },
    };
    assert.equal(getApiBaseUrl(), "");

    process.env.NEXT_PUBLIC_API_BASE_URL = "/";
    assert.equal(getApiBaseUrl(), "");

    process.env.NEXT_PUBLIC_API_BASE_URL = "same-origin";
    assert.equal(getApiBaseUrl(), "");

    process.env.NEXT_PUBLIC_API_BASE_URL = "https://api.example.com/";
    assert.equal(getApiBaseUrl(), "https://api.example.com");
  } finally {
    if (originalEnv === undefined) {
      delete process.env.NEXT_PUBLIC_API_BASE_URL;
    } else {
      process.env.NEXT_PUBLIC_API_BASE_URL = originalEnv;
    }
    (globalThis as { window?: unknown }).window = originalWindow;
  }
});

test("hosted auth client uses credentials include, attaches in-memory X-CSRF-Token on writes, and sanitizes login URL", async () => {
  const originalFetch = globalThis.fetch;
  const requests: { url: string; method: string; credentials?: RequestCredentials; csrf?: string }[] = [];

  try {
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      requests.push({
        url,
        method: init?.method ?? "GET",
        credentials: init?.credentials,
        csrf: headers["X-CSRF-Token"],
      });

      if (url.endsWith("/api/v1/auth/session")) {
        return new Response(
          JSON.stringify({
            auth_mode: "hosted_oidc",
            authenticated: true,
            user_id: "user-1",
            tenant_id: "tenant-a",
            role: "owner",
            primary_email: "alice@example.test",
            display_name: "Alice",
            csrf_token: "csrf-secret-from-server",
            memberships: [{ tenant_id: "tenant-a", role: "owner", status: "active" }],
            idle_expires_at: "2026-12-06T00:00:00Z",
            absolute_expires_at: "2026-12-06T10:00:00Z",
            rotated: false,
            switched: false,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/auth/switch-tenant")) {
        return new Response(
          JSON.stringify({
            auth_mode: "hosted_oidc",
            authenticated: true,
            user_id: "user-1",
            tenant_id: "tenant-b",
            role: "member",
            primary_email: "alice@example.test",
            display_name: "Alice",
            csrf_token: "csrf-rotated-token",
            memberships: [
              { tenant_id: "tenant-a", role: "owner", status: "active" },
              { tenant_id: "tenant-b", role: "member", status: "active" },
            ],
            idle_expires_at: "2026-12-06T00:00:00Z",
            absolute_expires_at: "2026-12-06T10:00:00Z",
            rotated: true,
            switched: true,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/auth/logout")) {
        return new Response(
          JSON.stringify({ authenticated: false, logged_out: true }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const session = await getHostedSessionStatus();
    assert.equal(session.tenant_id, "tenant-a");
    assert.equal(getHostedCsrfToken(), "csrf-secret-from-server");

    const switched = await switchHostedTenant("tenant-b");
    assert.equal(switched.tenant_id, "tenant-b");
    assert.equal(getHostedCsrfToken(), "csrf-rotated-token");

    await logoutHostedSession();
    assert.equal(getHostedCsrfToken(), null);

    // GET session omits CSRF header and sends credentials: include
    assert.equal(requests[0]?.credentials, "include");
    assert.equal(requests[0]?.csrf, undefined);
    // POST switch-tenant and POST logout include matching in-memory X-CSRF-Token
    assert.equal(requests[1]?.csrf, "csrf-secret-from-server");
    assert.equal(requests[2]?.csrf, "csrf-rotated-token");
    assert.equal(
      getHostedLoginUrl("//evil.example/steal").endsWith("/api/v1/auth/login?next=%2F"),
      true,
    );
  } finally {
    setHostedCookieAuth(null);
    globalThis.fetch = originalFetch;
  }
});

test("local SQLite mode uses credentials omit instead of include while hosted mode uses include and attaches CSRF on exports", async () => {
  const originalFetch = globalThis.fetch;
  const recorded: { url: string; credentials?: RequestCredentials; auth?: string; csrf?: string }[] = [];

  try {
    setHostedCookieAuth(null);
    assert.equal(getRequestCredentials(), "same-origin");

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      recorded.push({
        url,
        credentials: init?.credentials,
        auth: headers.Authorization,
        csrf: headers["X-CSRF-Token"],
      });

      if (url.endsWith("/health")) {
        return new Response(
          JSON.stringify({
            status: "ok",
            service: "pursue-api",
            version: "0.1.0",
            environment: "development",
            database: {
              backend: url.includes("hosted") ? "postgres" : "sqlite",
              status: "ok",
              encrypted: true,
              in_memory: false,
            },
            ai: { provider: "none", configured: false, active: false },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/api/v1/profiles")) {
        return new Response(
          JSON.stringify({
            error: {
              code: "unauthorized",
              message: "Missing local bearer session token.",
              request_id: "req-401",
            },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        );
      }

      if (url.endsWith("/export")) {
        return new Response("pdf-bytes", {
          status: 200,
          headers: { "Content-Type": "application/pdf" },
        });
      }

      return new Response(JSON.stringify({ profiles: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await fetchBackendHealth();
    assert.equal(getRequestCredentials(), "omit");

    setLocalApiToken("local-dev-secret-token");
    await assert.rejects(
      () => listCandidateProfiles(),
      (err: unknown) => err instanceof ApiClientError && err.status === 401 && err.code === "unauthorized",
    );
    assert.equal(recorded[1]?.credentials, "omit");
    assert.equal(recorded[1]?.auth, "Bearer local-dev-secret-token");
    assert.equal(hasLocalApiToken(), false);

    setHostedCookieAuth(true);
    setHostedCsrfToken("csrf-export-token");
    const blob = await exportApplicationPackage("prof-1", "prep-1", "pdf");
    assert.equal(blob.size > 0, true);
    assert.equal(recorded[2]?.credentials, "include");
    assert.equal(recorded[2]?.csrf, "csrf-export-token");
    assert.equal(typeof AUTH_REQUIRED_EVENT, "string");
  } finally {
    clearLocalApiToken();
    setHostedCookieAuth(null);
    setHostedCsrfToken(null);
    globalThis.fetch = originalFetch;
  }
});

test("Stage F0 UI hygiene: CSS overflow guards, focus-visible, clean markup, and ARIA tab semantics", () => {
  const webSrcDir = path.resolve(import.meta.dirname, "../src");
  const cssPath = path.join(webSrcDir, "app/globals.css");
  const css = fs.readFileSync(cssPath, "utf8");

  assert.equal(css.includes(":focus-visible"), true);
  assert.match(css, /\.subform__actions\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(css, /\.evidence-card__buttons\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.equal((css.match(/\.stat-grid\s*\{/g) ?? []).length, 1);
  assert.equal(css.includes("color-scheme: dark;"), true);

  const interviewSrc = fs.readFileSync(
    path.join(webSrcDir, "components/InterviewWorkspacePanel.tsx"),
    "utf8",
  );
  assert.equal(interviewSrc.includes("field__input"), false);
  assert.equal(interviewSrc.includes("-- Select prioritized opportunity --"), true);
  assert.equal(interviewSrc.includes('className="preview__content"'), true);

  const prioritiesSrc = fs.readFileSync(
    path.join(webSrcDir, "components/PrioritizedOpportunitiesPanel.tsx"),
    "utf8",
  );
  assert.equal(prioritiesSrc.includes("metric__label"), false);
  assert.equal(prioritiesSrc.includes("metric__value"), false);
  assert.equal(prioritiesSrc.includes('className="filter-toolbar'), true);
  assert.equal(prioritiesSrc.includes('role="tab"'), true);
  assert.equal(prioritiesSrc.includes("aria-selected"), true);

  const inboxSrc = fs.readFileSync(
    path.join(webSrcDir, "components/OpportunityInboxPanel.tsx"),
    "utf8",
  );
  assert.equal(inboxSrc.includes("metric__label"), false);
  assert.equal(inboxSrc.includes('role="tab"'), true);
  assert.equal(inboxSrc.includes("aria-selected"), true);

  const workspaceSrc = fs.readFileSync(
    path.join(webSrcDir, "components/ProfileWorkspace.tsx"),
    "utf8",
  );
  assert.equal(workspaceSrc.includes('role="tablist"'), true);
  assert.equal(workspaceSrc.includes('role="tab"'), true);
  assert.equal(workspaceSrc.includes("aria-selected"), true);
  assert.equal(workspaceSrc.includes("<form"), true);

  const pageSrc = fs.readFileSync(path.join(webSrcDir, "app/page.tsx"), "utf8");
  assert.equal(pageSrc.includes("Phase 1"), false);
  assert.equal(pageSrc.includes("SQLCipher"), false);
});

test("Stage F1 coordinator api-client functions and multi-route architecture invariants", async () => {
  const originalFetch = globalThis.fetch;
  try {
    setLocalApiToken("f1-coord-test-token");
    setHostedCookieAuth(false);

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/coordinator/status")) {
        return new Response(
          JSON.stringify({
            processed_crawl_run_count: 2,
            recent_discovery_runs: [],
            recent_profile_runs: [],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.endsWith("/api/v1/coordinator/profiles/prof-1/action-queue/refresh")) {
        assert.equal(init?.method, "POST");
        return new Response(
          JSON.stringify({
            owner_id: "local-default",
            profile_id: "prof-1",
            reason: "manual",
            status: "completed",
            vacancies_verified: 3,
            vacancies_failed: 0,
            decisions_evaluated: 4,
            decisions_skipped_fresh: 0,
            warnings: [],
            errors: [],
            started_at: "2026-12-06T00:00:00Z",
            finished_at: "2026-12-06T00:00:01Z",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response("Not found", { status: 404 });
    }) as typeof fetch;

    const status = await getCoordinatorStatus();
    assert.equal(status.processed_crawl_run_count, 2);

    const refresh = await refreshCoordinatorActionQueue("prof-1");
    assert.equal(refresh.decisions_evaluated, 4);
    assert.equal(refresh.vacancies_verified, 3);
  } finally {
    clearLocalApiToken();
    setHostedCookieAuth(null);
    globalThis.fetch = originalFetch;
  }

  const webSrcDir = path.resolve(import.meta.dirname, "../src");
  for (const route of [
    "app/dashboard/page.tsx",
    "app/profile/page.tsx",
    "app/opportunities/page.tsx",
    "app/applications/page.tsx",
    "app/interviews/page.tsx",
    "app/settings/page.tsx",
  ]) {
    assert.equal(fs.existsSync(path.join(webSrcDir, route)), true, `Missing route ${route}`);
  }

  const layoutSrc = fs.readFileSync(path.join(webSrcDir, "app/layout.tsx"), "utf8");
  assert.equal(layoutSrc.includes("WorkspaceProvider"), true);

  const pageSrc = fs.readFileSync(path.join(webSrcDir, "app/page.tsx"), "utf8");
  assert.equal(pageSrc.includes('redirect("/dashboard")'), true);
});

test("private object storage and presigned resume/export API helpers behave cleanly", async () => {
  const originalFetch = globalThis.fetch;
  setHostedCookieAuth(true);
  setHostedCsrfToken("csrf-p205-token");

  const calls: Array<{ url: string; method: string; credentials?: RequestCredentials; headers?: HeadersInit }> = [];

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const method = init?.method ?? "GET";
    calls.push({ url, method, credentials: init?.credentials, headers: init?.headers });

    if (url.endsWith("/api/v1/documents/capabilities")) {
      return new Response(
        JSON.stringify({
          configured: true,
          presigned_supported: true,
          provider: "s3_compatible",
          max_upload_size_bytes: 10485760,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.endsWith("/api/v1/documents/upload-intent")) {
      return new Response(
        JSON.stringify({
          document: {
            document_id: "doc-1",
            profile_id: "prof-1",
            prep_id: null,
            document_kind: "resume_source",
            upload_state: "pending_upload",
            content_type: "application/pdf",
            original_filename: "resume.pdf",
            expected_size_bytes: 12,
            actual_size_bytes: null,
            actual_sha256: null,
            character_count: null,
            page_count: null,
            extraction_status: null,
            warnings: [],
            extraction_metadata: null,
            error_code: null,
            error_message: null,
            upload_intent_expires_at: "2026-12-06T00:05:00Z",
            verified_at: null,
            processed_at: null,
            created_at: "2026-12-06T00:00:00Z",
            updated_at: "2026-12-06T00:00:00Z",
          },
          upload: {
            url: "https://storage.example.test/bucket/v1/stg/t/doc-1/nonce?X-Amz-Signature=abc",
            method: "PUT",
            headers: { "Content-Type": "application/pdf" },
            expires_in_seconds: 180,
            max_size_bytes: 10485760,
          },
        }),
        { status: 201, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.startsWith("https://storage.example.test/")) {
      // Must never include PURSUE auth/CSRF headers or credentials to third-party presigned object URL
      const h = (init?.headers ?? {}) as Record<string, string>;
      assert.equal(init?.credentials, "omit");
      assert.equal(h["X-CSRF-Token"], undefined);
      assert.equal(h["Authorization"], undefined);
      if (url.includes("expired=1")) {
        return new Response("Expired", { status: 403 });
      }
      return new Response("", { status: 200 });
    }

    if (url.endsWith("/api/v1/documents/doc-1/complete")) {
      return new Response(
        JSON.stringify({
          document: {
            document_id: "doc-1",
            profile_id: "prof-1",
            prep_id: null,
            document_kind: "resume_source",
            upload_state: "processed",
            content_type: "application/pdf",
            original_filename: "resume.pdf",
            expected_size_bytes: 12,
            actual_size_bytes: 12,
            actual_sha256: "a".repeat(64),
            character_count: 18,
            page_count: 1,
            extraction_status: "EXTRACTED",
            warnings: [],
            extraction_metadata: null,
            error_code: null,
            error_message: null,
            upload_intent_expires_at: "2026-12-06T00:05:00Z",
            verified_at: "2026-12-06T00:00:01Z",
            processed_at: "2026-12-06T00:00:02Z",
            created_at: "2026-12-06T00:00:00Z",
            updated_at: "2026-12-06T00:00:02Z",
          },
          extraction: {
            extraction_id: "doc-1",
            filename: "resume.pdf",
            document_type: "pdf",
            extracted_text: "Sample Resume Text",
            character_count: 18,
            page_count: 1,
            status: "EXTRACTED",
            warnings: [],
            metadata: null,
          },
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.endsWith("/api/v1/profiles/prof-1/applications/prep-1/exports/exp-1/download-url")) {
      return new Response(
        JSON.stringify({
          document_id: "doc-exp-1",
          filename: "pursue_application.pdf",
          content_type: "application/pdf",
          download_url: "https://storage.example.test/bucket/v1/dl/t/doc-exp-1/nonce?X-Amz-Signature=def",
          method: "GET",
          headers: {},
          expires_in_seconds: 120,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }

    if (url.endsWith("/api/v1/profiles/prof-1/applications/prep-1/exports/exp-1/download")) {
      return new Response(new Blob(["%PDF-1.4 mock"]), { status: 200 });
    }

    return new Response("Not found", { status: 404 });
  }) as typeof fetch;

  try {
    const caps = await getDocumentStorageCapabilities();
    assert.equal(caps.presigned_supported, true);
    assert.equal(caps.provider, "s3_compatible");

    const file = new File(["%PDF-1.4 abc"], "resume.pdf", { type: "application/pdf" });
    let lastProgress = 0;
    const completed = await uploadResumeViaDocumentWorkflow(file, {
      profileId: "prof-1",
      onProgress: (p) => {
        lastProgress = p;
      },
    });
    assert.equal(completed.document.upload_state, "processed");
    assert.equal(completed.extraction?.extracted_text, "Sample Resume Text");
    assert.equal(lastProgress, 100);

    // Expired presigned PUT error surfaces clean code for UI retry UX
    await assert.rejects(
      () =>
        uploadFileToPresignedUrl(
          {
            url: "https://storage.example.test/bucket/v1/stg/t/doc-1/nonce?expired=1",
            method: "PUT",
            headers: { "Content-Type": "application/pdf" },
            expires_in_seconds: 180,
            max_size_bytes: 10485760,
          },
          file,
        ),
      (err: unknown) => err instanceof ApiClientError && err.code === "upload_intent_expired",
    );

    const dl = await getExportDownloadUrl("prof-1", "prep-1", "exp-1");
    assert.equal(dl.document_id, "doc-exp-1");
    assert.equal(dl.expires_in_seconds, 120);

    const blob = await downloadExportedPackageBinary("prof-1", "prep-1", "exp-1");
    assert.equal(await blob.text(), "%PDF-1.4 mock");

    // Verify direct upload did not send PURSUE credentials
    const s3Put = calls.find((c) => c.url.startsWith("https://storage.example.test/"));
    assert.equal(s3Put?.credentials, "omit");
  } finally {
    clearLocalApiToken();
    setHostedCookieAuth(null);
    globalThis.fetch = originalFetch;
  }
});

test("durable external AI consent grant, revoke, readiness check, and Settings component integration", async () => {
  const originalFetch = globalThis.fetch;
  setHostedCookieAuth(true);
  setHostedCsrfToken("csrf-p206-token");

  const grantRecord = {
    grant_id: "grant-1",
    consent_purpose: "resume_profile_extraction",
    permitted_operation: "extract_resume_suggestions",
    provider: "gemini",
    model_tiers: ["primary"],
    allowed_model_ids: [],
    data_categories: ["sanitized_resume_text"],
    include_document_content: true,
    status: "active",
    policy_version: "2026-12-06.v1",
    disclosure_text: "Disclosure",
    disclosure_sha256: "a".repeat(64),
    grant_note: null,
    revocation_reason: null,
    superseded_by_grant_id: null,
    granted_by_actor_id: "user-1",
    revoked_by_actor_id: null,
    created_at: "2026-12-06T00:00:00Z",
    effective_at: "2026-12-06T00:00:00Z",
    expires_at: "2027-01-05T00:00:00Z",
    revoked_at: null,
    superseded_at: null,
    updated_at: "2026-12-06T00:00:00Z",
  };

  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.endsWith("/api/v1/consent/policy")) {
      return new Response(
        JSON.stringify({
          durable_enforcement_enabled: true,
          policy_version: "2026-12-06.v1",
          purposes: [],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.endsWith("/api/v1/consent/grants") && (init?.method ?? "GET") === "POST") {
      return new Response(
        JSON.stringify({ grant: grantRecord, superseded_grant: null }),
        { status: 201, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.startsWith(`${getApiBaseUrl()}/api/v1/consent/grants`)) {
      if (url.endsWith("/revoke")) {
        return new Response(
          JSON.stringify({ ...grantRecord, status: "revoked", revoked_at: "2026-12-06T01:00:00Z" }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({ durable_enforcement_enabled: true, grants: [grantRecord] }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.includes("/api/v1/consent/events")) {
      return new Response(JSON.stringify({ events: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }
    if (url.endsWith("/api/v1/consent/check")) {
      return new Response(
        JSON.stringify({
          satisfied: false,
          mode_enforced: true,
          durable_enforcement_enabled: true,
          consent_purpose: "application_tailoring",
          permitted_operation: "generate_application_drafts",
          provider: "gemini",
          reason_code: "consent_grant_missing",
          reason_message: "Open Settings -> External AI Consent to authorize.",
          missing_categories: ["job_posting_context"],
          active_grant: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response("Not found", { status: 404 });
  }) as typeof fetch;

  try {
    const policy = await getConsentPolicyCatalog();
    assert.equal(policy.durable_enforcement_enabled, true);

    const granted = await grantExternalAIConsent({
      consent_purpose: "resume_profile_extraction",
      provider: "gemini",
      model_tiers: ["primary"],
      data_categories: ["sanitized_resume_text"],
      include_document_content: true,
      acknowledge_disclosure: true,
    });
    assert.equal(granted.grant.status, "active");

    const listed = await listConsentGrants();
    assert.equal(listed.grants.length, 1);

    const revoked = await revokeExternalAIConsent("grant-1", "Done");
    assert.equal(revoked.status, "revoked");

    const events = await listConsentEvents();
    assert.deepEqual(events.events, []);

    const check = await checkConsentReadiness({
      consent_purpose: "application_tailoring",
    });
    assert.equal(check.satisfied, false);
    assert.equal(check.reason_code, "consent_grant_missing");

    const settingsSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, "../src/components/SettingsRouteView.tsx"),
      "utf8",
    );
    assert.equal(settingsSrc.includes("AIConsentSettingsCard"), true);
  } finally {
    clearLocalApiToken();
    setHostedCookieAuth(null);
    globalThis.fetch = originalFetch;
  }
});

test("account deletion API client, CSRF clearing, and Settings integration work cleanly", async () => {
  const originalFetch = globalThis.fetch;
  setHostedCookieAuth(true);
  setHostedCsrfToken("csrf-del-tok-123");
  const seenHeaders: Array<{ url: string; csrf: string | null }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const hdrs = new Headers(init?.headers);
    seenHeaders.push({ url, csrf: hdrs.get("x-csrf-token") });
    if (url.endsWith("/api/v1/account/deletion-status")) {
      return new Response(
        JSON.stringify({
          deletion_id: "del-1",
          status: "partial_failure",
          workflow_id: "wf-del-1",
          keys_revoked_count: 1,
          objects_deleted_count: 1,
          pending_objects_count: 1,
          records_purged: false,
          last_error_category: "object_storage_cleanup_partial",
          last_error_message: "Temporary storage outage",
          requested_at: "2026-12-07T00:00:00Z",
          completed_at: null,
          updated_at: "2026-12-07T00:00:01Z",
          backup_retention_disclosure: "Backups expire per retention schedule.",
          shared_catalog_preserved: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.endsWith("/api/v1/account/delete")) {
      return new Response(
        JSON.stringify({
          deletion_id: "del-1",
          status: "completed",
          workflow_id: "wf-del-1",
          keys_revoked_count: 1,
          objects_deleted_count: 2,
          pending_objects_count: 0,
          records_purged: true,
          last_error_category: null,
          last_error_message: null,
          requested_at: "2026-12-07T00:00:00Z",
          completed_at: "2026-12-07T00:00:02Z",
          updated_at: "2026-12-07T00:00:02Z",
          backup_retention_disclosure: "Backups expire per retention schedule.",
          shared_catalog_preserved: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response("Not found", { status: 404 });
  }) as typeof fetch;

  try {
    const partial = await getAccountDeletionStatus();
    assert.equal(partial.status, "partial_failure");
    assert.equal(partial.pending_objects_count, 1);

    const receipt = await deleteAuthenticatedAccount("DELETE MY ACCOUNT");
    assert.equal(receipt.records_purged, true);
    assert.equal(seenHeaders[1].csrf, "csrf-del-tok-123");
    assert.equal(getHostedCsrfToken(), null);

    const settingsSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, "../src/components/SettingsRouteView.tsx"),
      "utf8",
    );
    assert.equal(settingsSrc.includes("AccountDeletionCard"), true);
  } finally {
    setHostedCookieAuth(null);
    globalThis.fetch = originalFetch;
  }
});
