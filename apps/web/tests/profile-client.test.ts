import assert from "node:assert/strict";
import test from "node:test";
import type {
  AttributeTraceability,
  CandidateProfileResponse,
  EvidenceRecordResponse,
} from "../../../packages/contracts/src/index.ts";
import {
  ApiClientError,
  approveApplicationPackage,
  clearLocalApiToken,
  createApplicationWorkspace,
  createCandidateProfile,
  createInterviewWorkspace,
  evaluateDecisionsBatch,
  extractResumeSuggestions,
  fetchBackendHealth,
  finishMockInterviewSession,
  generateTailoredResume,
  getApiBaseUrl,
  getDecisionDetail,
  getGeminiStatus,
  getJobCredibility,
  getLocalSessionStatus,
  getOpportunityStrategy,
  getProfileVersions,
  hasLocalApiToken,
  invalidateLocalSessionToken,
  listCandidateProfiles,
  listOpportunities,
  listPrioritizedDecisions,
  pauseMockInterviewSession,
  previewResumeSuggestions,
  recordOpportunityFeedback,
  researchEmployer,
  resolveEmployers,
  resumeMockInterviewSession,
  reverseDecisionFeedback,
  reverseOpportunityFeedback,
  reviewProfileEvidence,
  setGeminiCredential,
  setLocalApiToken,
  startMockInterviewSession,
  submitDecisionFeedback,
  submitMockInterviewAnswer,
  updateCandidateProfile,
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
