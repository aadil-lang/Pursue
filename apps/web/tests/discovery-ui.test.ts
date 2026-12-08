import assert from "node:assert/strict";
import test from "node:test";
import type {
  CrawlRunResponse,
  DiscoveredJobResponse,
  DiscoverySourceListResponse,
  RegisteredSourceResponse,
} from "../../../packages/contracts/src/index.ts";
import {
  ApiClientError,
  cancelWorkflow,
  clearLocalApiToken,
  deleteDiscoverySource,
  enqueueDiscoveryWorkflow,
  listDiscoveredJobs,
  listDiscoverySourceRuns,
  listDiscoverySources,
  listWorkflows,
  registerDiscoverySource,
  resumeWorkflow,
  retryWorkflow,
  setLocalApiToken,
  triggerDiscoveryCrawl,
  updateDiscoverySource,
} from "../src/lib/api-client.ts";
import {
  buildDiscoveryOverview,
  formatCrawlDuration,
  formatDiscoveryError,
  formatPollInterval,
  isSourceCrawling,
  sourceToFormValues,
  validateSourceFormInput,
} from "../src/lib/discovery-helpers.ts";

function makeSource(
  overrides: Partial<RegisteredSourceResponse> = {},
): RegisteredSourceResponse {
  return {
    source_id: "src-1",
    owner_id: "local-default",
    adapter_type: "greenhouse",
    employer_name: "Acme Systems",
    board_identifier: "acme",
    career_page_url: null,
    poll_interval_seconds: 3600,
    enabled: true,
    health_status: "healthy",
    consecutive_failures: 0,
    last_run_at: "2026-12-04T10:00:00Z",
    last_success_at: "2026-12-04T10:00:00Z",
    last_error_code: null,
    last_error_message: null,
    page_structure_fingerprint: "fp-1",
    created_at: "2026-12-04T09:00:00Z",
    updated_at: "2026-12-04T10:00:00Z",
    ...overrides,
  };
}

function makeRun(overrides: Partial<CrawlRunResponse> = {}): CrawlRunResponse {
  return {
    run_id: "run-1",
    source_id: "src-1",
    owner_id: "local-default",
    trigger_type: "manual",
    status: "succeeded",
    started_at: "2026-12-04T10:00:00Z",
    finished_at: "2026-12-04T10:00:02Z",
    jobs_seen: 4,
    jobs_new: 2,
    jobs_updated: 1,
    jobs_reposted: 0,
    jobs_expired: 1,
    duplicates_detected: 0,
    warnings: [],
    error_code: null,
    error_message: null,
    ...overrides,
  };
}

function makeJob(
  overrides: Partial<DiscoveredJobResponse> = {},
): DiscoveredJobResponse {
  return {
    job_id: "job-1",
    owner_id: "local-default",
    source_id: "src-1",
    source_kind: "greenhouse",
    external_listing_id: "ext-1",
    canonical_dedup_key: "acme|backend",
    employer_name: "Acme Systems",
    title: "Backend Engineer",
    description: "Python & FastAPI",
    responsibilities: [],
    qualifications: ["Python"],
    location: "Remote",
    work_arrangement: "remote",
    employment_type: "full_time",
    experience_requirements: null,
    compensation: null,
    application_url: "https://boards.greenhouse.io/acme/jobs/1",
    source_published_at: "2026-12-01T00:00:00Z",
    first_seen_at: "2026-12-04T10:00:00Z",
    last_verified_at: "2026-12-04T10:00:00Z",
    last_changed_at: "2026-12-04T10:00:00Z",
    status: "active",
    content_fingerprint: "cfp-1",
    raw_metadata: {},
    cross_source_duplicate_count: 0,
    ...overrides,
  };
}

test("1. source registration validation accepts ATS/career_page and rejects bad inputs", () => {
  const validGh = validateSourceFormInput({
    adapter_type: "greenhouse",
    employer_name: "Acme Systems",
    board_identifier: "acme-co",
    career_page_url: "",
    poll_interval_seconds: "3600",
    enabled: true,
  });
  assert.equal(validGh.valid, true);
  if (validGh.valid) {
    assert.equal(validGh.registerPayload.adapter_type, "greenhouse");
    assert.equal(validGh.registerPayload.board_identifier, "acme-co");
    assert.equal(validGh.registerPayload.career_page_url, null);
  }

  const validCareer = validateSourceFormInput({
    adapter_type: "career_page",
    employer_name: "PublicCo",
    board_identifier: "",
    career_page_url: "https://publicco.example/careers",
    poll_interval_seconds: "7200",
    enabled: false,
  });
  assert.equal(validCareer.valid, true);

  // Missing employer name
  const noEmployer = validateSourceFormInput({
    adapter_type: "lever",
    employer_name: "   ",
    board_identifier: "acme",
    career_page_url: "",
    poll_interval_seconds: "3600",
    enabled: true,
  });
  assert.equal(noEmployer.valid, false);

  // Full URL typed into ATS board slug instead of slug
  const urlInSlug = validateSourceFormInput({
    adapter_type: "ashby",
    employer_name: "AshCo",
    board_identifier: "https://jobs.ashbyhq.com/ashco",
    career_page_url: "",
    poll_interval_seconds: "3600",
    enabled: true,
  });
  assert.equal(urlInSlug.valid, false);

  // Localhost SSRF literal rejected upfront on career_page
  const localhostUrl = validateSourceFormInput({
    adapter_type: "career_page",
    employer_name: "LocalTest",
    board_identifier: "",
    career_page_url: "http://127.0.0.1:8000/secret",
    poll_interval_seconds: "3600",
    enabled: true,
  });
  assert.equal(localhostUrl.valid, false);

  // Poll interval below minimum 60s
  const badInterval = validateSourceFormInput({
    adapter_type: "greenhouse",
    employer_name: "Acme",
    board_identifier: "acme",
    career_page_url: "",
    poll_interval_seconds: "15",
    enabled: true,
  });
  assert.equal(badInterval.valid, false);
});

test("2 & 3. api-client supports listing, registering, editing, enabling/disabling, and removing sources", async () => {
  const originalFetch = globalThis.fetch;
  setLocalApiToken("tok-discovery-test");
  try {
    const calls: { url: string; method: string; auth: string | null }[] = [];
    const src = makeSource();

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const headers = new Headers(init?.headers);
      calls.push({ url, method, auth: headers.get("Authorization") });

      if (url.endsWith("/api/v1/discovery/sources") && method === "GET") {
        const res: DiscoverySourceListResponse = {
          scheduler_running: true,
          monitoring_scope: "local_agent_only",
          sources: [src],
        };
        return new Response(JSON.stringify(res), { status: 200 });
      }
      if (url.endsWith("/api/v1/discovery/sources") && method === "POST") {
        return new Response(JSON.stringify(src), { status: 201 });
      }
      if (url.endsWith("/api/v1/discovery/sources/src-1") && method === "PATCH") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        return new Response(
          JSON.stringify({ ...src, ...body }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/discovery/sources/src-1") && method === "DELETE") {
        return new Response(
          JSON.stringify({ source_id: "src-1", deleted: true }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    }) as typeof fetch;

    const listed = await listDiscoverySources();
    assert.equal(listed.scheduler_running, true);
    assert.equal(listed.sources[0].adapter_type, "greenhouse");

    const registered = await registerDiscoverySource({
      adapter_type: "greenhouse",
      employer_name: "Acme Systems",
      board_identifier: "acme",
      poll_interval_seconds: 3600,
      enabled: true,
    });
    assert.equal(registered.source_id, "src-1");

    const formInit = sourceToFormValues(registered);
    assert.equal(formInit.employer_name, "Acme Systems");

    const disabled = await updateDiscoverySource("src-1", { enabled: false });
    assert.equal(disabled.enabled, false);

    const edited = await updateDiscoverySource("src-1", {
      employer_name: "Acme Cloud",
      poll_interval_seconds: 1800,
    });
    assert.equal(edited.employer_name, "Acme Cloud");
    assert.equal(edited.poll_interval_seconds, 1800);

    const deleted = await deleteDiscoverySource("src-1");
    assert.equal(deleted.deleted, true);

    assert.ok(calls.every((c) => c.auth === "Bearer tok-discovery-test"));
  } finally {
    clearLocalApiToken();
    globalThis.fetch = originalFetch;
  }
});

test("4, 5 & 6. crawl initiation, duplicate crawl guard, history, duration, and overview aggregation", async () => {
  const originalFetch = globalThis.fetch;
  setLocalApiToken("tok-crawl-test");
  try {
    const runningRun = makeRun({
      run_id: "run-active",
      status: "running",
      finished_at: null,
    });
    const failedRun = makeRun({
      run_id: "run-fail",
      status: "failed",
      started_at: "2026-12-04T09:00:00Z",
      finished_at: "2026-12-04T09:00:04Z",
      jobs_seen: 0,
      jobs_new: 0,
      jobs_updated: 0,
      jobs_expired: 0,
      error_code: "source_timeout",
      error_message: "Upstream timed out after 10s.",
    });

    // Duplicate crawl prevention checks both UI pending set AND active running run record
    assert.equal(isSourceCrawling("src-1", new Set(["src-1"]), {}), true);
    assert.equal(
      isSourceCrawling("src-1", new Set(), { "src-1": [runningRun] }),
      true,
    );
    assert.equal(
      isSourceCrawling("src-1", new Set(), { "src-1": [failedRun] }),
      false,
    );

    assert.equal(
      formatCrawlDuration("2026-12-04T10:00:00Z", "2026-12-04T10:00:04Z"),
      "4.0 s",
    );
    assert.equal(formatCrawlDuration("2026-12-04T10:00:00Z", null), "Running...");
    assert.equal(formatPollInterval(3600), "Every 1 hour");
    assert.equal(formatPollInterval(86400), "Every 1 day");

    // Overview calculation reuses API data without duplicate state
    const overview = buildDiscoveryOverview(
      {
        scheduler_running: false,
        monitoring_scope: "local_agent_only",
        sources: [
          makeSource({ source_id: "src-1", enabled: true, health_status: "healthy" }),
          makeSource({
            source_id: "src-2",
            enabled: false,
            health_status: "failing",
            consecutive_failures: 2,
            last_success_at: null,
          }),
        ],
      },
      [
        makeJob({ job_id: "j1", status: "active" }),
        makeJob({ job_id: "j2", status: "updated" }),
        makeJob({ job_id: "j3", status: "reposted" }),
        makeJob({ job_id: "j4", status: "expired" }),
      ],
      { "src-1": [makeRun()], "src-2": [failedRun] },
    );
    assert.equal(overview.enabledSources, 1);
    assert.equal(overview.totalSources, 2);
    assert.equal(overview.recentFailuresCount, 1);
    assert.equal(overview.activeOpportunities, 1);
    assert.equal(overview.updatedOrRepostedOpportunities, 2);
    assert.equal(overview.expiredOpportunities, 1);
    assert.equal(overview.lastSuccessfulCrawlAt, "2026-12-04T10:00:02Z");

    // Crawl trigger, runs list, and jobs list HTTP requests
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (url.endsWith("/api/v1/discovery/sources/src-1/crawl") && method === "POST") {
        return new Response(JSON.stringify(makeRun()), { status: 200 });
      }
      if (url.includes("/api/v1/discovery/sources/src-1/runs") && method === "GET") {
        return new Response(
          JSON.stringify({ source_id: "src-1", runs: [makeRun(), failedRun] }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/discovery/jobs") && method === "GET") {
        return new Response(
          JSON.stringify({ jobs: [makeJob()] }),
          { status: 200 },
        );
      }
      return new Response("{}", { status: 404 });
    }) as typeof fetch;

    const crawlRes = await triggerDiscoveryCrawl("src-1");
    assert.equal(crawlRes.status, "succeeded");
    assert.equal(crawlRes.jobs_new, 2);

    const runsRes = await listDiscoverySourceRuns("src-1");
    assert.equal(runsRes.runs.length, 2);
    assert.equal(runsRes.runs[1].error_code, "source_timeout");

    const jobsRes = await listDiscoveredJobs();
    assert.equal(jobsRes.jobs.length, 1);
  } finally {
    clearLocalApiToken();
    globalThis.fetch = originalFetch;
  }
});

test("7 & 8. empty state overview and 401/409/API error formatting", async () => {
  const emptyOverview = buildDiscoveryOverview(null, [], {});
  assert.equal(emptyOverview.totalSources, 0);
  assert.equal(emptyOverview.enabledSources, 0);
  assert.equal(emptyOverview.lastSuccessfulCrawlAt, null);
  assert.equal(emptyOverview.recentFailuresCount, 0);
  assert.equal(emptyOverview.activeOpportunities, 0);

  const authErr = formatDiscoveryError(
    new ApiClientError("Valid token required", {
      status: 401,
      code: "unauthorized",
      requestId: "req-1",
    }),
  );
  assert.equal(authErr.isAuthError, true);
  assert.match(authErr.message, /authentication required/i);

  const dupErr = formatDiscoveryError(
    new ApiClientError("A crawl for source 'src-1' is already running.", {
      status: 409,
      code: "crawl_in_progress",
      requestId: "req-2",
    }),
  );
  assert.equal(dupErr.isAuthError, false);
  assert.match(dupErr.message, /Wait for the active crawl/i);

  // Verify live fetch surfaces 401 ApiClientError cleanly without storing tokens in browser storage
  const originalFetch = globalThis.fetch;
  try {
    globalThis.fetch = (async () =>
      new Response(
        JSON.stringify({
          error: {
            code: "unauthorized",
            message: "Missing bearer token.",
            details: [],
            request_id: "req-auth",
          },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      )) as typeof fetch;

    await assert.rejects(
      () => listDiscoverySources(),
      (err: unknown) =>
        err instanceof ApiClientError &&
        err.status === 401 &&
        err.code === "unauthorized",
    );
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("durable workflow API client routes list, enqueue, retry, resume, and cancel cleanly", async () => {
  const originalFetch = globalThis.fetch;
  const requests: Array<{ url: string; method: string }> = [];
  const sampleWorkflow = {
    workflow_id: "wf-1",
    owner_id: "local-default",
    profile_id: null,
    workflow_kind: "discovery_crawl_pipeline",
    idempotency_key: "key-1",
    trigger_type: "manual",
    status: "completed",
    current_step: null,
    attempt_count: 1,
    max_attempts: 3,
    next_retry_at: null,
    lease_expires_at: null,
    heartbeat_at: null,
    last_error_category: null,
    last_error_message: null,
    input_refs: { source_id: "src-1" },
    result_summary: {},
    cancel_requested: false,
    created_at: "2026-12-06T00:00:00Z",
    started_at: "2026-12-06T00:00:01Z",
    completed_at: "2026-12-06T00:00:02Z",
    updated_at: "2026-12-06T00:00:02Z",
    steps: [],
    deduplicated: false,
  };
  try {
    setLocalApiToken("wf-test-token");
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const method = init?.method ?? "GET";
      requests.push({ url, method });
      if (url.includes("/api/v1/workflows?") || url.endsWith("/api/v1/workflows")) {
        return new Response(JSON.stringify({ workflows: [sampleWorkflow] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify(sampleWorkflow), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    const listed = await listWorkflows({ status: "completed", limit: 10 });
    assert.equal(listed.workflows.length, 1);

    const enq = await enqueueDiscoveryWorkflow({ source_id: "src-1", execute_now: true });
    assert.equal(enq.workflow_id, "wf-1");

    await retryWorkflow("wf-1", true);
    await resumeWorkflow("wf-1");
    await cancelWorkflow("wf-1");

    assert.deepEqual(
      requests.map((r) => `${r.method} ${new URL(r.url).pathname}`),
      [
        "GET /api/v1/workflows",
        "POST /api/v1/workflows/discovery/enqueue",
        "POST /api/v1/workflows/wf-1/retry",
        "POST /api/v1/workflows/wf-1/resume",
        "POST /api/v1/workflows/wf-1/cancel",
      ],
    );
  } finally {
    clearLocalApiToken();
    globalThis.fetch = originalFetch;
  }
});
