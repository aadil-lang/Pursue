import assert from "node:assert/strict";
import test from "node:test";
import type {
  DiscoveredJobResponse,
  EvaluatedOpportunityResponse,
  OpportunityDecisionSummary,
} from "../../../packages/contracts/src/index.ts";
import {
  DEFAULT_INBOX_FILTERS,
  extractAvailableFilterOptions,
  filterAndSortInbox,
  groupDecisionsForQueue,
  hydrateInboxWithDecisions,
} from "../src/lib/opportunity-helpers.ts";

function makeJob(overrides: Partial<DiscoveredJobResponse> = {}): DiscoveredJobResponse {
  return {
    job_id: "job-1",
    owner_id: "local-default",
    source_id: "src-1",
    source_kind: "greenhouse",
    external_listing_id: "ext-1",
    canonical_dedup_key: "key-1",
    employer_name: "Northstar Systems",
    title: "Senior Backend Engineer",
    description: "Python FastAPI Postgres role",
    responsibilities: ["Build APIs"],
    qualifications: ["Python", "PostgreSQL"],
    location: "Remote - US",
    work_arrangement: "remote",
    employment_type: "full_time",
    experience_requirements: "5+ years",
    compensation: {
      currency: "USD",
      min_amount: 180000,
      max_amount: 210000,
      period: "annual",
      summary: "$180k - $210k USD/yr",
    },
    application_url: "https://example.invalid/jobs/1",
    source_published_at: "2026-12-01T00:00:00Z",
    first_seen_at: "2026-12-01T00:00:00Z",
    last_verified_at: "2026-12-05T00:00:00Z",
    last_changed_at: "2026-12-01T00:00:00Z",
    status: "active",
    content_fingerprint: "fp-1",
    raw_metadata: {},
    cross_source_duplicate_count: 0,
    ...overrides,
  };
}

function makeOpp(
  overrides: Partial<EvaluatedOpportunityResponse> = {},
  jobOverrides: Partial<DiscoveredJobResponse> = {},
): EvaluatedOpportunityResponse {
  const job = makeJob(jobOverrides);
  return {
    evaluation_id: `eval-${job.job_id}`,
    profile_id: "prof-1",
    job_id: job.job_id,
    strategy_id: "strat-1",
    profile_version: 1,
    strategy_version: 1,
    job_content_fingerprint: job.content_fingerprint,
    category: "strong_match",
    composite_score: 88,
    base_score: 88,
    feedback_adjustment: 0,
    is_stale: false,
    stale_reasons: [],
    evaluated_at: "2026-12-05T12:00:00Z",
    updated_at: "2026-12-05T12:00:00Z",
    result: {
      category: overrides.category ?? "strong_match",
      composite_score: overrides.composite_score ?? 88,
      base_score: overrides.base_score ?? 88,
      feedback_adjustment: 0,
      category_rationale: "Strong alignment on Python and PostgreSQL.",
      why_it_matches: ["Python APIs", "Postgres RLS"],
      supporting_evidence: [],
      matching_responsibilities_and_projects: [],
      missing_required_qualifications: [],
      missing_preferred_qualifications: [],
      trade_offs: [],
      unverified_or_uncertain_requirements: [],
      hard_constraint_failures: [],
      dimensions: [],
      evidence_ids_used: [],
      candidate_context_fingerprint: "ctx-1",
    },
    job,
    active_feedback: [],
    feedback_history: [],
    ...overrides,
  };
}

function makeDec(
  overrides: Partial<OpportunityDecisionSummary> = {},
  jobOverrides: Partial<DiscoveredJobResponse> = {},
): OpportunityDecisionSummary {
  const job = makeJob(jobOverrides);
  return {
    decision_id: `dec-${job.job_id}`,
    profile_id: "prof-1",
    job_id: job.job_id,
    employer_id: "emp-1",
    profile_version: 1,
    strategy_version: 1,
    job_content_fingerprint: job.content_fingerprint,
    relevance_evaluation_id: `eval-${job.job_id}`,
    relevance_updated_at: "2026-12-05T12:00:00Z",
    vacancy_verification_id: `ver-${job.job_id}`,
    employer_snapshot_id: null,
    pursuit_classification: "high_priority",
    recommended_action: "prepare_application",
    priority_score: 86,
    is_stale: false,
    stale_reasons: [],
    evaluated_at: "2026-12-05T12:00:00Z",
    updated_at: "2026-12-05T12:00:00Z",
    result: {
      pursuit_classification: overrides.pursuit_classification ?? "high_priority",
      recommended_action: overrides.recommended_action ?? "prepare_application",
      priority_breakdown: {
        candidate_alignment_score: 88,
        opportunity_quality_score: 85,
        candidate_strategy_score: 90,
        career_value_score: 82,
        uncertainty_penalty: 0,
        feedback_adjustment: 0,
        weighted_priority_score: overrides.priority_score ?? 86,
        weights: {},
        disclaimer: "Deterministic ranking.",
      },
      dimensions: [],
      why_it_matters: ["High backend alignment"],
      supporting_reasons: [],
      satisfied_requirements: [],
      risks_and_uncertainties: [],
      trade_offs: [],
      skill_gaps: [],
      missing_information: [],
      career_value_notes: [],
      evidence_references: [],
      feedback_influence_notes: [],
      decision_input_fingerprint: "dfp-1",
    },
    job,
    employer: {
      employer_id: "emp-1",
      owner_id: "local-default",
      canonical_name: "Northstar Systems Inc.",
      normalized_name: "northstar systems",
      employer_kind: "direct_employer",
      official_website: "https://northstar.example.invalid",
      official_domain: "northstar.example.invalid",
      careers_page_url: null,
      identity_status: "resolved",
      identity_confidence: 0.95,
      industry: "Cloud Software",
      summary: "Cloud database infrastructure company.",
      products_services: [],
      engineering_focus: ["Python", "PostgreSQL"],
      locations: ["Remote - US"],
      public_hiring_notes: null,
      last_researched_at: "2026-12-05T10:00:00Z",
      stale_after_hours: 168,
      is_stale: false,
      ambiguous_alias_count: 0,
      linked_job_count: 1,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-05T10:00:00Z",
    },
    verification: {
      verification_id: `ver-${job.job_id}`,
      job_id: job.job_id,
      employer_id: "emp-1",
      status: "verified",
      confidence: 0.92,
      originates_from_official_source: true,
      application_url_valid: true,
      application_url_belongs_to_employer: true,
      recently_verified: true,
      multi_source_confirmed: false,
      source_conflict_detected: false,
      employer_identity_established: true,
      original_published_at: "2026-12-01T00:00:00Z",
      first_seen_at: "2026-12-01T00:00:00Z",
      last_verified_at: "2026-12-05T00:00:00Z",
      checks_performed: ["official_source_match", "application_url_domain"],
      conflicting_or_missing_notes: [],
      rationale: "Verified on official ATS board.",
      verified_at: "2026-12-05T00:00:00Z",
    },
    active_feedback: [],
    feedback_history: [],
    ...overrides,
  };
}

test("opportunity-helpers filters by query, location, experience, verification, and sorts cleanly", () => {
  const opps = [
    makeOpp(
      { category: "strong_match", composite_score: 90, is_stale: false },
      {
        job_id: "j1",
        title: "Staff Python Engineer",
        location: "Remote - US",
        work_arrangement: "remote",
        employment_type: "full_time",
        experience_requirements: "5+ years",
      },
    ),
    makeOpp(
      { category: "adjacent_opportunity", composite_score: 72, is_stale: true },
      {
        job_id: "j2",
        title: "Platform Contract Lead",
        employer_name: "TalentBridge Partners",
        location: null,
        work_arrangement: "hybrid",
        employment_type: "contract",
        experience_requirements: null,
        source_published_at: "2026-12-04T00:00:00Z",
      },
    ),
    makeOpp(
      { category: "not_suitable", composite_score: 30 },
      {
        job_id: "j3",
        title: "Embedded Firmware Intern",
        location: "Austin, TX",
        work_arrangement: "onsite",
        employment_type: "internship",
      },
    ),
  ];

  const decs = {
    profile_id: "prof-1",
    classification_counts: {},
    action_counts: {},
    stale_count: 1,
    decisions: [
      makeDec(
        { job_id: "j1", pursuit_classification: "high_priority", priority_score: 91 },
        { job_id: "j1" },
      ),
      makeDec(
        {
          job_id: "j2",
          pursuit_classification: "insufficient_information",
          recommended_action: "investigate_employer",
          priority_score: 64,
          is_stale: true,
          verification: {
            verification_id: "v2",
            job_id: "j2",
            employer_id: "emp-2",
            status: "conflicting_information",
            confidence: 0.45,
            originates_from_official_source: false,
            application_url_valid: true,
            application_url_belongs_to_employer: false,
            recently_verified: true,
            multi_source_confirmed: false,
            source_conflict_detected: true,
            employer_identity_established: false,
            original_published_at: null,
            first_seen_at: "2026-12-01T00:00:00Z",
            last_verified_at: "2026-12-02T00:00:00Z",
            checks_performed: ["staffing_intermediary_check"],
            conflicting_or_missing_notes: ["Client company undisclosed"],
            rationale: "Staffing intermediary detected.",
            verified_at: "2026-12-02T00:00:00Z",
          },
          employer: {
            employer_id: "emp-2",
            owner_id: "local-default",
            canonical_name: "TalentBridge Partners",
            normalized_name: "talentbridge partners",
            employer_kind: "staffing_intermediary",
            official_website: null,
            official_domain: null,
            careers_page_url: null,
            identity_status: "ambiguous_review_required",
            identity_confidence: 0.55,
            industry: "Staffing",
            summary: null,
            products_services: [],
            engineering_focus: [],
            locations: [],
            public_hiring_notes: null,
            last_researched_at: null,
            stale_after_hours: 168,
            is_stale: false,
            ambiguous_alias_count: 1,
            linked_job_count: 1,
            created_at: "2026-12-01T00:00:00Z",
            updated_at: "2026-12-02T00:00:00Z",
          },
        },
        { job_id: "j2" },
      ),
    ],
  };

  const hydrated = hydrateInboxWithDecisions(opps, decs);
  const options = extractAvailableFilterOptions(opps);
  assert.deepEqual(options.locations, ["Austin, TX", "Remote - US"]);
  assert.equal(options.hasUnspecifiedLocation, true);
  assert.deepEqual(options.employmentTypes, ["contract", "full_time", "internship"]);

  // Recommended feed excludes not_suitable
  const recommended = filterAndSortInbox(hydrated, DEFAULT_INBOX_FILTERS, "priority_desc");
  assert.equal(recommended.length, 2);
  assert.equal(recommended[0].opportunity.job_id, "j1");

  // Filter by verification conflicting_information + unspecified experience
  const conflicts = filterAndSortInbox(
    hydrated,
    {
      ...DEFAULT_INBOX_FILTERS,
      verification: "conflicting_information",
      experience: "unspecified",
    },
    "relevance_desc",
  );
  assert.equal(conflicts.length, 1);
  assert.equal(conflicts[0].opportunity.job_id, "j2");

  // Search query across canonical employer
  const queryMatches = filterAndSortInbox(
    hydrated,
    { ...DEFAULT_INBOX_FILTERS, query: "northstar systems" },
    "title_asc",
  );
  assert.equal(queryMatches.length, 1);
  assert.equal(queryMatches[0].opportunity.job_id, "j1");
});

test("groupDecisionsForQueue separates immediate, verify/investigate, monitor, triaged, and excluded items", () => {
  const decisions: OpportunityDecisionSummary[] = [
    makeDec({
      decision_id: "d1",
      job_id: "j1",
      pursuit_classification: "high_priority",
      recommended_action: "prepare_application",
    }),
    makeDec({
      decision_id: "d2",
      job_id: "j2",
      pursuit_classification: "insufficient_information",
      recommended_action: "verify_vacancy",
    }),
    makeDec({
      decision_id: "d3",
      job_id: "j3",
      pursuit_classification: "strategic_opportunity",
      recommended_action: "save_for_later",
    }),
    makeDec({
      decision_id: "d4",
      job_id: "j4",
      pursuit_classification: "high_priority",
      recommended_action: "apply",
      active_feedback: [
        {
          feedback_id: "fb-1",
          owner_id: "local-default",
          profile_id: "prof-1",
          job_id: "j4",
          decision_id: "d4",
          feedback_type: "already_applied",
          corrected_classification: null,
          corrected_action: null,
          note: "Applied on ATS",
          is_active: true,
          reversed_at: null,
          created_at: "2026-12-05T00:00:00Z",
          updated_at: "2026-12-05T00:00:00Z",
        },
      ],
    }),
    makeDec({
      decision_id: "d5",
      job_id: "j5",
      pursuit_classification: "do_not_pursue",
      recommended_action: "skip",
    }),
  ];

  const groups = groupDecisionsForQueue(decisions);
  assert.deepEqual(
    groups.map((g) => [g.id, g.decisions.length]),
    [
      ["immediate", 1],
      ["investigate", 1],
      ["monitor", 1],
      ["triaged", 1],
      ["excluded", 1],
    ],
  );
});
