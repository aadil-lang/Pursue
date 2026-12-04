import type {
  CrawlRunResponse,
  DiscoveredJobResponse,
  DiscoveryAdapterType,
  DiscoverySourceListResponse,
  RegisterDiscoverySourceRequest,
  RegisteredSourceResponse,
  UpdateDiscoverySourceRequest,
} from "@pursue/contracts";
import { ApiClientError } from "./api-client.ts";

export interface SourceFormValues {
  adapter_type: DiscoveryAdapterType;
  employer_name: string;
  board_identifier: string;
  career_page_url: string;
  poll_interval_seconds: string;
  enabled: boolean;
}

export type SourceFormValidationResult =
  | {
      valid: true;
      registerPayload: RegisterDiscoverySourceRequest;
      updatePayload: UpdateDiscoverySourceRequest;
    }
  | { valid: false; error: string };

export interface DiscoveryOverviewMetrics {
  totalSources: number;
  enabledSources: number;
  schedulerRunning: boolean;
  monitoringScope: string;
  lastSuccessfulCrawlAt: string | null;
  recentFailuresCount: number;
  activeOpportunities: number;
  updatedOrRepostedOpportunities: number;
  expiredOpportunities: number;
  totalJobsTracked: number;
}

const BOARD_SLUG_RE = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$/;

function isDisallowedLocalHostname(hostname: string): boolean {
  const low = hostname.trim().toLowerCase().replace(/^\[|\]$/g, "");
  return (
    low === "localhost" ||
    low === "127.0.0.1" ||
    low === "0.0.0.0" ||
    low === "::1" ||
    low.endsWith(".local")
  );
}

/**
 * Validate source registration or edit inputs before submitting to the backend.
 * Mirrors backend adapter rules without duplicating crawling logic.
 */
export function validateSourceFormInput(
  values: SourceFormValues,
): SourceFormValidationResult {
  const employerName = values.employer_name.trim();
  if (!employerName) {
    return { valid: false, error: "Employer name is required." };
  }

  const parsedInterval = Number(values.poll_interval_seconds);
  if (
    !Number.isFinite(parsedInterval) ||
    !Number.isInteger(parsedInterval) ||
    parsedInterval < 60 ||
    parsedInterval > 604800
  ) {
    return {
      valid: false,
      error: "Poll interval must be an integer between 60 and 604800 seconds.",
    };
  }

  if (
    values.adapter_type === "greenhouse" ||
    values.adapter_type === "lever" ||
    values.adapter_type === "ashby"
  ) {
    const board = values.board_identifier.trim();
    if (!board) {
      return {
        valid: false,
        error: `Board identifier is required for ${values.adapter_type} sources.`,
      };
    }
    if (board.includes("://") || board.includes("/")) {
      return {
        valid: false,
        error:
          "Enter only the board slug identifier (e.g. 'acme'), not a full URL.",
      };
    }
    if (!BOARD_SLUG_RE.test(board)) {
      return {
        valid: false,
        error:
          "Board identifier must contain only letters, digits, hyphens, underscores, or periods (1-80 chars).",
      };
    }
    return {
      valid: true,
      registerPayload: {
        adapter_type: values.adapter_type,
        employer_name: employerName,
        board_identifier: board,
        career_page_url: null,
        poll_interval_seconds: parsedInterval,
        enabled: values.enabled,
      },
      updatePayload: {
        employer_name: employerName,
        board_identifier: board,
        career_page_url: null,
        poll_interval_seconds: parsedInterval,
        enabled: values.enabled,
      },
    };
  }

  const rawUrl = values.career_page_url.trim();
  if (!rawUrl) {
    return {
      valid: false,
      error: "Career page URL is required for career_page sources.",
    };
  }
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { valid: false, error: "Career page URL must be a valid HTTP(S) URL." };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return {
      valid: false,
      error: "Career page URL must start with https:// or http://.",
    };
  }
  if (!parsed.hostname || isDisallowedLocalHostname(parsed.hostname)) {
    return {
      valid: false,
      error:
        "Career page URL must target a public domain (localhost and internal hosts are blocked).",
    };
  }

  return {
    valid: true,
    registerPayload: {
      adapter_type: "career_page",
      employer_name: employerName,
      board_identifier: null,
      career_page_url: rawUrl,
      poll_interval_seconds: parsedInterval,
      enabled: values.enabled,
    },
    updatePayload: {
      employer_name: employerName,
      board_identifier: null,
      career_page_url: rawUrl,
      poll_interval_seconds: parsedInterval,
      enabled: values.enabled,
    },
  };
}

/**
 * Determine whether a source currently has a manual or active backend crawl running.
 */
export function isSourceCrawling(
  sourceId: string,
  pendingCrawlIds: ReadonlySet<string> | readonly string[],
  runsBySource: Record<string, CrawlRunResponse[] | undefined>,
): boolean {
  const inPending = Array.isArray(pendingCrawlIds)
    ? pendingCrawlIds.includes(sourceId)
    : (pendingCrawlIds as ReadonlySet<string>).has(sourceId);
  if (inPending) return true;
  const runs = runsBySource[sourceId] ?? [];
  return runs.some((r) => r.status === "running");
}

/**
 * Format crawl duration cleanly from ISO start/finish timestamps.
 */
export function formatCrawlDuration(
  startedAt: string,
  finishedAt: string | null,
): string {
  if (!finishedAt) return "Running...";
  const startMs = Date.parse(startedAt);
  const endMs = Date.parse(finishedAt);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs < startMs) {
    return "—";
  }
  const diffMs = endMs - startMs;
  if (diffMs < 1000) return `${diffMs} ms`;
  const totalSec = diffMs / 1000;
  if (totalSec < 60) return `${totalSec.toFixed(1)} s`;
  const mins = Math.floor(totalSec / 60);
  const remSec = Math.round(totalSec % 60);
  return `${mins}m ${remSec}s`;
}

/**
 * Compute concise discovery overview metrics directly from existing backend responses.
 */
export function buildDiscoveryOverview(
  sourceList: DiscoverySourceListResponse | null,
  jobs: DiscoveredJobResponse[],
  runsBySource: Record<string, CrawlRunResponse[] | undefined>,
): DiscoveryOverviewMetrics {
  const sources = sourceList?.sources ?? [];
  let lastSuccessfulCrawlAt: string | null = null;
  let lastSuccessMs = -Infinity;

  for (const s of sources) {
    if (s.last_success_at) {
      const ms = Date.parse(s.last_success_at);
      if (Number.isFinite(ms) && ms > lastSuccessMs) {
        lastSuccessMs = ms;
        lastSuccessfulCrawlAt = s.last_success_at;
      }
    }
  }
  for (const runs of Object.values(runsBySource)) {
    for (const r of runs ?? []) {
      if (r.status === "succeeded" && r.finished_at) {
        const ms = Date.parse(r.finished_at);
        if (Number.isFinite(ms) && ms > lastSuccessMs) {
          lastSuccessMs = ms;
          lastSuccessfulCrawlAt = r.finished_at;
        }
      }
    }
  }

  let recentFailuresCount = 0;
  for (const s of sources) {
    const runs = runsBySource[s.source_id];
    if (runs && runs.length > 0) {
      const latestRun = runs[0];
      if (latestRun.status === "failed" || s.health_status === "failing") {
        recentFailuresCount += 1;
      }
    } else if (s.health_status === "failing" || s.consecutive_failures > 0) {
      recentFailuresCount += 1;
    }
  }

  return {
    totalSources: sources.length,
    enabledSources: sources.filter((s) => s.enabled).length,
    schedulerRunning: sourceList?.scheduler_running ?? false,
    monitoringScope: sourceList?.monitoring_scope ?? "local_agent_only",
    lastSuccessfulCrawlAt,
    recentFailuresCount,
    activeOpportunities: jobs.filter((j) => j.status === "active").length,
    updatedOrRepostedOpportunities: jobs.filter(
      (j) => j.status === "updated" || j.status === "reposted",
    ).length,
    expiredOpportunities: jobs.filter((j) => j.status === "expired").length,
    totalJobsTracked: jobs.length,
  };
}

/**
 * Format interval labels cleanly for UI display.
 */
export function formatPollInterval(seconds: number): string {
  if (seconds % 86400 === 0) {
    const days = seconds / 86400;
    return `Every ${days} day${days > 1 ? "s" : ""}`;
  }
  if (seconds % 3600 === 0) {
    const hrs = seconds / 3600;
    return `Every ${hrs} hour${hrs > 1 ? "s" : ""}`;
  }
  if (seconds % 60 === 0) {
    const mins = seconds / 60;
    return `Every ${mins} min`;
  }
  return `Every ${seconds}s`;
}

/**
 * Map API and unexpected errors into user-safe messages with actionable auth/conflict context.
 */
export function formatDiscoveryError(err: unknown): {
  message: string;
  isAuthError: boolean;
} {
  if (err instanceof ApiClientError) {
    if (
      err.status === 401 ||
      err.code === "unauthorized" ||
      err.code === "session_invalidated"
    ) {
      return {
        message:
          "Local API bearer authentication required or expired. Unlock your session above and retry.",
        isAuthError: true,
      };
    }
    if (err.status === 409 || err.code === "crawl_in_progress") {
      return {
        message: `${err.message} Wait for the active crawl to finish before retrying.`,
        isAuthError: false,
      };
    }
    return {
      message: `${err.message} (${err.code})`,
      isAuthError: false,
    };
  }
  return {
    message:
      err instanceof Error
        ? err.message
        : "Unexpected error communicating with the local discovery service.",
    isAuthError: false,
  };
}

export function sourceToFormValues(source: RegisteredSourceResponse): SourceFormValues {
  return {
    adapter_type: source.adapter_type,
    employer_name: source.employer_name,
    board_identifier: source.board_identifier ?? "",
    career_page_url: source.career_page_url ?? "",
    poll_interval_seconds: String(source.poll_interval_seconds),
    enabled: source.enabled,
  };
}
