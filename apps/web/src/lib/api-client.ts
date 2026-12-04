import type {
  ApplicationPrepListResponse,
  ApplicationPrepWorkspaceResponse,
  ApplicationQuestionType,
  ApplySuggestionsRequest,
  BatchEvaluationResponse,
  CandidateProfileListResponse,
  CandidateProfileResponse,
  CrawlRunListResponse,
  CrawlRunResponse,
  CreateCandidateProfileRequest,
  DecisionBatchResponse,
  DecisionDetailResponse,
  DecisionFeedbackMutationResponse,
  DecisionFeedbackType,
  DecisionListResponse,
  DeleteDiscoverySourceResponse,
  DeleteGeminiCredentialResponse,
  DiscoveredJobListResponse,
  DiscoverySourceListResponse,
  EmployerAliasResponse,
  EmployerDetailResponse,
  EmployerListResponse,
  ErrorResponse,
  EvaluatedOpportunityResponse,
  EvidenceCreateInput,
  EvidenceListResponse,
  EvidenceRecordResponse,
  EvidenceSourceType,
  EvidenceVerificationStatus,
  ExportFormat,
  FeedbackListResponse,
  FeedbackMutationResponse,
  FeedbackType,
  GeminiStatusResponse,
  GeminiVerifyResponse,
  HealthResponse,
  InsightSourceType,
  InterviewPrepListResponse,
  InterviewPrepWorkspaceResponse,
  InterviewTopicStatus,
  JobCredibilityResponse,
  JobListingStatus,
  LocalSessionStatusResponse,
  MockFocusArea,
  OpportunityCategory,
  OpportunityDecisionSummary,
  OpportunityListResponse,
  OpportunityStrategyResponse,
  ProfileVersionHistoryResponse,
  PursuitClassification,
  RecommendedAction,
  RegisterDiscoverySourceRequest,
  RegisteredSourceResponse,
  ResolveEmployersResponse,
  ResumeExtractionResponse,
  ReviewDecisionStatus,
  ReviewEvidenceRequest,
  StrategyVersionHistoryResponse,
  SuggestionExtractRequest,
  SuggestionExtractResponse,
  SuggestionPreviewRequest,
  SuggestionPreviewResponse,
  UpdateCandidateProfileRequest,
  UpdateDiscoverySourceRequest,
  UpdateStrategyRequest,
} from "@pursue/contracts";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";
export const AUTH_REQUIRED_EVENT = "pursue:auth-required";

let inMemorySessionToken: string | null = null;

export function setLocalApiToken(token: string | null): void {
  const cleaned = token?.trim() ?? "";
  inMemorySessionToken = cleaned ? cleaned : null;
}

export function clearLocalApiToken(): void {
  inMemorySessionToken = null;
}

export function hasLocalApiToken(): boolean {
  return inMemorySessionToken !== null;
}

function buildAuthHeaders(): Record<string, string> {
  return inMemorySessionToken
    ? { Authorization: `Bearer ${inMemorySessionToken}` }
    : {};
}

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (configured === "/" || configured === "same-origin") {
    return "";
  }
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const hostname = window.location?.hostname?.toLowerCase() ?? "";
    const protocol = window.location?.protocol?.toLowerCase() ?? "";
    const isHttpOrigin = protocol === "http:" || protocol === "https:";
    const isLocalHost =
      hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]";
    if (isHttpOrigin && hostname && !isLocalHost) {
      return "";
    }
  }
  return DEFAULT_API_BASE_URL;
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(
    message: string,
    options: { status: number; code: string; requestId?: string | null },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = options.status;
    this.code = options.code;
    this.requestId = options.requestId ?? null;
  }
}

function isErrorResponse(payload: unknown): payload is ErrorResponse {
  if (typeof payload !== "object" || payload === null || !("error" in payload)) {
    return false;
  }
  const err = (payload as { error: unknown }).error;
  return typeof err === "object" && err !== null && "code" in err && "message" in err;
}

function isHealthResponse(payload: unknown): payload is HealthResponse {
  if (typeof payload !== "object" || payload === null) {
    return false;
  }
  return "status" in payload && "database" in payload && "ai" in payload;
}

function isResumeExtractionResponse(
  payload: unknown,
): payload is ResumeExtractionResponse {
  if (typeof payload !== "object" || payload === null) {
    return false;
  }
  return (
    "extraction_id" in payload &&
    "document_type" in payload &&
    "extracted_text" in payload &&
    "status" in payload
  );
}

async function requestJson<T>(
  path: string,
  init: RequestInit,
  fallbackMessage: string,
): Promise<T> {
  const response = await fetch(`${getApiBaseUrl()}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...buildAuthHeaders(),
      ...(init.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...init.headers,
    },
    cache: "no-store",
  });

  const payload: unknown = await response.json().catch(() => null);

  if (response.ok && payload !== null) {
    return payload as T;
  }

  if (response.status === 401) {
    inMemorySessionToken = null;
    if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
    }
  }

  if (isErrorResponse(payload)) {
    throw new ApiClientError(payload.error.message, {
      status: response.status,
      code: payload.error.code,
      requestId: payload.error.request_id,
    });
  }

  throw new ApiClientError(`${fallbackMessage} (HTTP ${response.status}).`, {
    status: response.status,
    code: "unexpected_response",
  });
}

export async function fetchBackendHealth(
  signal?: AbortSignal,
): Promise<HealthResponse> {
  const response = await fetch(`${getApiBaseUrl()}/health`, {
    method: "GET",
    headers: {
      Accept: "application/json",
    },
    cache: "no-store",
    signal,
  });

  const payload: unknown = await response.json().catch(() => null);

  if (isHealthResponse(payload)) {
    return payload;
  }

  if (response.status === 401) {
    inMemorySessionToken = null;
    if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
    }
  }

  if (isErrorResponse(payload)) {
    throw new ApiClientError(payload.error.message, {
      status: response.status,
      code: payload.error.code,
      requestId: payload.error.request_id,
    });
  }

  throw new ApiClientError(
    `Unexpected response from local backend (HTTP ${response.status}).`,
    {
      status: response.status,
      code: "unexpected_response",
    },
  );
}

export async function extractResumeFile(
  file: File,
  signal?: AbortSignal,
): Promise<ResumeExtractionResponse> {
  const formData = new FormData();
  formData.append("file", file, file.name);

  const response = await fetch(`${getApiBaseUrl()}/api/v1/resumes/extract`, {
    method: "POST",
    headers: {
      Accept: "application/json",
      ...buildAuthHeaders(),
    },
    body: formData,
    signal,
  });

  const payload: unknown = await response.json().catch(() => null);

  if (response.ok && isResumeExtractionResponse(payload)) {
    return payload;
  }

  if (response.status === 401) {
    inMemorySessionToken = null;
    if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
      window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
    }
  }

  if (isErrorResponse(payload)) {
    throw new ApiClientError(payload.error.message, {
      status: response.status,
      code: payload.error.code,
      requestId: payload.error.request_id,
    });
  }

  throw new ApiClientError(
    `Resume extraction failed (HTTP ${response.status}).`,
    {
      status: response.status,
      code: "unexpected_response",
    },
  );
}

export async function listCandidateProfiles(
  signal?: AbortSignal,
): Promise<CandidateProfileListResponse> {
  return requestJson<CandidateProfileListResponse>(
    "/api/v1/profiles",
    { method: "GET", signal },
    "Failed to list candidate profiles",
  );
}

export async function createCandidateProfile(
  payload: CreateCandidateProfileRequest = {},
  signal?: AbortSignal,
): Promise<CandidateProfileResponse> {
  return requestJson<CandidateProfileResponse>(
    "/api/v1/profiles",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to create candidate profile",
  );
}

export async function getCandidateProfile(
  profileId: string,
  signal?: AbortSignal,
): Promise<CandidateProfileResponse> {
  return requestJson<CandidateProfileResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}`,
    { method: "GET", signal },
    "Failed to load candidate profile",
  );
}

export async function updateCandidateProfile(
  profileId: string,
  payload: UpdateCandidateProfileRequest,
  signal?: AbortSignal,
): Promise<CandidateProfileResponse> {
  return requestJson<CandidateProfileResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to save candidate profile changes",
  );
}

export interface EvidenceQueryFilters {
  attribute_path?: string;
  verification_status?: EvidenceVerificationStatus;
  source_type?: EvidenceSourceType;
  conflicts_only?: boolean;
}

export async function listProfileEvidence(
  profileId: string,
  filters: EvidenceQueryFilters = {},
  signal?: AbortSignal,
): Promise<EvidenceListResponse> {
  const params = new URLSearchParams();
  if (filters.attribute_path) params.set("attribute_path", filters.attribute_path);
  if (filters.verification_status) {
    params.set("verification_status", filters.verification_status);
  }
  if (filters.source_type) params.set("source_type", filters.source_type);
  if (filters.conflicts_only) params.set("conflicts_only", "true");
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";

  return requestJson<EvidenceListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/evidence${suffix}`,
    { method: "GET", signal },
    "Failed to load evidence records",
  );
}

export async function addProfileEvidence(
  profileId: string,
  payload: EvidenceCreateInput,
  signal?: AbortSignal,
): Promise<EvidenceRecordResponse> {
  return requestJson<EvidenceRecordResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/evidence`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to record evidence claim",
  );
}

export async function reviewProfileEvidence(
  profileId: string,
  evidenceId: string,
  payload: ReviewEvidenceRequest,
  signal?: AbortSignal,
): Promise<EvidenceRecordResponse> {
  return requestJson<EvidenceRecordResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/evidence/${encodeURIComponent(evidenceId)}/review`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update evidence review status",
  );
}

export async function getProfileVersions(
  profileId: string,
  signal?: AbortSignal,
): Promise<ProfileVersionHistoryResponse> {
  return requestJson<ProfileVersionHistoryResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/versions`,
    { method: "GET", signal },
    "Failed to load profile version history",
  );
}

export async function getGeminiStatus(
  signal?: AbortSignal,
): Promise<GeminiStatusResponse> {
  return requestJson<GeminiStatusResponse>(
    "/api/v1/ai/gemini/status",
    { method: "GET", signal },
    "Failed to inspect Gemini provider status",
  );
}

export async function setGeminiCredential(
  apiKey: string,
  signal?: AbortSignal,
): Promise<GeminiStatusResponse> {
  return requestJson<GeminiStatusResponse>(
    "/api/v1/ai/gemini/credential",
    {
      method: "PUT",
      body: JSON.stringify({ api_key: apiKey }),
      signal,
    },
    "Failed to store Gemini API key",
  );
}

export async function deleteGeminiCredential(
  signal?: AbortSignal,
): Promise<DeleteGeminiCredentialResponse> {
  return requestJson<DeleteGeminiCredentialResponse>(
    "/api/v1/ai/gemini/credential",
    { method: "DELETE", signal },
    "Failed to remove Gemini API key",
  );
}

export async function verifyGeminiConnection(
  signal?: AbortSignal,
): Promise<GeminiVerifyResponse> {
  return requestJson<GeminiVerifyResponse>(
    "/api/v1/ai/gemini/verify",
    { method: "POST", signal },
    "Failed to verify Gemini API connection",
  );
}

export async function previewResumeSuggestions(
  payload: SuggestionPreviewRequest,
  signal?: AbortSignal,
): Promise<SuggestionPreviewResponse> {
  return requestJson<SuggestionPreviewResponse>(
    "/api/v1/ai/resumes/suggestions/preview",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to prepare outbound Gemini payload preview",
  );
}

export async function extractResumeSuggestions(
  payload: SuggestionExtractRequest,
  signal?: AbortSignal,
): Promise<SuggestionExtractResponse> {
  return requestJson<SuggestionExtractResponse>(
    "/api/v1/ai/resumes/suggestions/extract",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to extract resume suggestions via Gemini",
  );
}

export async function applyResumeSuggestions(
  payload: ApplySuggestionsRequest,
  signal?: AbortSignal,
): Promise<CandidateProfileResponse> {
  return requestJson<CandidateProfileResponse>(
    "/api/v1/ai/resumes/suggestions/apply",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to apply approved AI suggestions to profile",
  );
}

export async function getOpportunityStrategy(
  profileId: string,
  signal?: AbortSignal,
): Promise<OpportunityStrategyResponse> {
  return requestJson<OpportunityStrategyResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/strategy`,
    { method: "GET", signal },
    "Failed to load Opportunity Strategy",
  );
}

export async function updateOpportunityStrategy(
  profileId: string,
  payload: UpdateStrategyRequest,
  signal?: AbortSignal,
): Promise<OpportunityStrategyResponse> {
  return requestJson<OpportunityStrategyResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/strategy`,
    {
      method: "PUT",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update Opportunity Strategy",
  );
}

export async function revertTemporaryStrategy(
  profileId: string,
  signal?: AbortSignal,
): Promise<OpportunityStrategyResponse> {
  return requestJson<OpportunityStrategyResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/strategy/revert-temporary`,
    { method: "POST", signal },
    "Failed to revert temporary search mode",
  );
}

export async function getStrategyHistory(
  profileId: string,
  signal?: AbortSignal,
): Promise<StrategyVersionHistoryResponse> {
  return requestJson<StrategyVersionHistoryResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/strategy/history`,
    { method: "GET", signal },
    "Failed to load Opportunity Strategy history",
  );
}

export async function evaluateOpportunitiesBatch(
  profileId: string,
  options: { staleOnly?: boolean; jobIds?: string[] } = {},
  signal?: AbortSignal,
): Promise<BatchEvaluationResponse> {
  return requestJson<BatchEvaluationResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/opportunities/evaluate`,
    {
      method: "POST",
      body: JSON.stringify({
        stale_only: options.staleOnly ?? false,
        job_ids: options.jobIds ?? null,
      }),
      signal,
    },
    "Failed to evaluate discovered opportunities",
  );
}

export async function listOpportunities(
  profileId: string,
  filters: {
    category?: OpportunityCategory;
    includeUnsuitable?: boolean;
    staleOnly?: boolean;
  } = {},
  signal?: AbortSignal,
): Promise<OpportunityListResponse> {
  const params = new URLSearchParams();
  if (filters.category) params.set("category", filters.category);
  if (filters.includeUnsuitable) params.set("include_unsuitable", "true");
  if (filters.staleOnly) params.set("stale_only", "true");
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";

  return requestJson<OpportunityListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/opportunities${suffix}`,
    { method: "GET", signal },
    "Failed to load evaluated opportunities",
  );
}

export async function getOpportunityDetail(
  profileId: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<EvaluatedOpportunityResponse> {
  return requestJson<EvaluatedOpportunityResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/opportunities/${encodeURIComponent(jobId)}`,
    { method: "GET", signal },
    "Failed to load opportunity explanation detail",
  );
}

export async function recordOpportunityFeedback(
  profileId: string,
  jobId: string,
  payload: { feedback_type: FeedbackType; note?: string | null },
  signal?: AbortSignal,
): Promise<FeedbackMutationResponse> {
  return requestJson<FeedbackMutationResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/opportunities/${encodeURIComponent(jobId)}/feedback`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to record opportunity feedback",
  );
}

export async function reverseOpportunityFeedback(
  profileId: string,
  feedbackId: string,
  signal?: AbortSignal,
): Promise<FeedbackMutationResponse> {
  return requestJson<FeedbackMutationResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/feedback/${encodeURIComponent(feedbackId)}/reverse`,
    { method: "POST", signal },
    "Failed to reverse opportunity feedback",
  );
}

export async function listOpportunityFeedback(
  profileId: string,
  activeOnly = false,
  signal?: AbortSignal,
): Promise<FeedbackListResponse> {
  const qs = activeOnly ? "?active_only=true" : "";
  return requestJson<FeedbackListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/feedback${qs}`,
    { method: "GET", signal },
    "Failed to list opportunity feedback",
  );
}

export async function listDiscoverySources(
  signal?: AbortSignal,
): Promise<DiscoverySourceListResponse> {
  return requestJson<DiscoverySourceListResponse>(
    "/api/v1/discovery/sources",
    { method: "GET", signal },
    "Failed to load discovery sources",
  );
}

export async function registerDiscoverySource(
  payload: RegisterDiscoverySourceRequest,
  signal?: AbortSignal,
): Promise<RegisteredSourceResponse> {
  return requestJson<RegisteredSourceResponse>(
    "/api/v1/discovery/sources",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to register discovery source",
  );
}

export async function updateDiscoverySource(
  sourceId: string,
  payload: UpdateDiscoverySourceRequest,
  signal?: AbortSignal,
): Promise<RegisteredSourceResponse> {
  return requestJson<RegisteredSourceResponse>(
    `/api/v1/discovery/sources/${encodeURIComponent(sourceId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update discovery source",
  );
}

export async function deleteDiscoverySource(
  sourceId: string,
  signal?: AbortSignal,
): Promise<DeleteDiscoverySourceResponse> {
  return requestJson<DeleteDiscoverySourceResponse>(
    `/api/v1/discovery/sources/${encodeURIComponent(sourceId)}`,
    { method: "DELETE", signal },
    "Failed to remove discovery source",
  );
}

export async function triggerDiscoveryCrawl(
  sourceId: string,
  signal?: AbortSignal,
): Promise<CrawlRunResponse> {
  return requestJson<CrawlRunResponse>(
    `/api/v1/discovery/sources/${encodeURIComponent(sourceId)}/crawl`,
    { method: "POST", signal },
    "Failed to execute discovery crawl",
  );
}

export async function listDiscoverySourceRuns(
  sourceId: string,
  limit = 20,
  signal?: AbortSignal,
): Promise<CrawlRunListResponse> {
  return requestJson<CrawlRunListResponse>(
    `/api/v1/discovery/sources/${encodeURIComponent(sourceId)}/runs?limit=${limit}`,
    { method: "GET", signal },
    "Failed to load crawl execution history",
  );
}

export async function listDiscoveredJobs(
  filters: { sourceId?: string; status?: JobListingStatus } = {},
  signal?: AbortSignal,
): Promise<DiscoveredJobListResponse> {
  const params = new URLSearchParams();
  if (filters.sourceId) params.set("source_id", filters.sourceId);
  if (filters.status) params.set("status", filters.status);
  const qs = params.toString();
  return requestJson<DiscoveredJobListResponse>(
    qs ? `/api/v1/discovery/jobs?${qs}` : "/api/v1/discovery/jobs",
    { method: "GET", signal },
    "Failed to load discovered opportunities",
  );
}

export async function resolveEmployers(
  signal?: AbortSignal,
): Promise<ResolveEmployersResponse> {
  return requestJson<ResolveEmployersResponse>(
    "/api/v1/employers/resolve",
    { method: "POST", signal },
    "Failed to resolve employers from discovered jobs",
  );
}

export async function listEmployers(
  signal?: AbortSignal,
): Promise<EmployerListResponse> {
  return requestJson<EmployerListResponse>(
    "/api/v1/employers",
    { method: "GET", signal },
    "Failed to load resolved employers",
  );
}

export async function getEmployerDetail(
  employerId: string,
  signal?: AbortSignal,
): Promise<EmployerDetailResponse> {
  return requestJson<EmployerDetailResponse>(
    `/api/v1/employers/${encodeURIComponent(employerId)}`,
    { method: "GET", signal },
    "Failed to load employer intelligence detail",
  );
}

export async function researchEmployer(
  employerId: string,
  options: { forceRefresh?: boolean; websiteUrl?: string | null } = {},
  signal?: AbortSignal,
): Promise<EmployerDetailResponse> {
  return requestJson<EmployerDetailResponse>(
    `/api/v1/employers/${encodeURIComponent(employerId)}/research`,
    {
      method: "POST",
      body: JSON.stringify({
        force_refresh: options.forceRefresh ?? false,
        website_url: options.websiteUrl ?? null,
      }),
      signal,
    },
    "Failed to run public employer research",
  );
}

export async function reviewEmployerAlias(
  employerId: string,
  aliasId: string,
  payload: { decision: "confirmed" | "rejected"; note?: string | null },
  signal?: AbortSignal,
): Promise<EmployerAliasResponse> {
  return requestJson<EmployerAliasResponse>(
    `/api/v1/employers/${encodeURIComponent(employerId)}/aliases/${encodeURIComponent(aliasId)}/review`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to review employer alias",
  );
}

export async function getJobCredibility(
  jobId: string,
  signal?: AbortSignal,
): Promise<JobCredibilityResponse> {
  return requestJson<JobCredibilityResponse>(
    `/api/v1/jobs/${encodeURIComponent(jobId)}/credibility`,
    { method: "GET", signal },
    "Failed to load vacancy credibility and employer profile",
  );
}

export async function verifyJobVacancy(
  jobId: string,
  checkUrl = true,
  signal?: AbortSignal,
): Promise<JobCredibilityResponse> {
  return requestJson<JobCredibilityResponse>(
    `/api/v1/jobs/${encodeURIComponent(jobId)}/verify`,
    {
      method: "POST",
      body: JSON.stringify({ check_url: checkUrl }),
      signal,
    },
    "Failed to verify vacancy",
  );
}

export async function evaluateDecisionsBatch(
  profileId: string,
  options: { staleOnly?: boolean; forceRefresh?: boolean; jobIds?: string[] } = {},
  signal?: AbortSignal,
): Promise<DecisionBatchResponse> {
  return requestJson<DecisionBatchResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions/evaluate`,
    {
      method: "POST",
      body: JSON.stringify({
        stale_only: options.staleOnly ?? true,
        force_refresh: options.forceRefresh ?? false,
        job_ids: options.jobIds ?? null,
      }),
      signal,
    },
    "Failed to synthesize opportunity pursuit decisions",
  );
}

export async function listPrioritizedDecisions(
  profileId: string,
  filters: {
    classification?: PursuitClassification;
    action?: RecommendedAction;
    includeDoNotPursue?: boolean;
    staleOnly?: boolean;
  } = {},
  signal?: AbortSignal,
): Promise<DecisionListResponse> {
  const params = new URLSearchParams();
  if (filters.classification) params.set("classification", filters.classification);
  if (filters.action) params.set("action", filters.action);
  if (filters.includeDoNotPursue) params.set("include_do_not_pursue", "true");
  if (filters.staleOnly) params.set("stale_only", "true");
  const qs = params.toString();
  const suffix = qs ? `?${qs}` : "";

  return requestJson<DecisionListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions${suffix}`,
    { method: "GET", signal },
    "Failed to load prioritized opportunity decisions",
  );
}

export async function getDecisionDetail(
  profileId: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<DecisionDetailResponse> {
  return requestJson<DecisionDetailResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions/${encodeURIComponent(jobId)}`,
    { method: "GET", signal },
    "Failed to load decision detail",
  );
}

export async function refreshSingleDecision(
  profileId: string,
  jobId: string,
  forceRefresh = false,
  signal?: AbortSignal,
): Promise<OpportunityDecisionSummary> {
  return requestJson<OpportunityDecisionSummary>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions/${encodeURIComponent(jobId)}/refresh`,
    {
      method: "POST",
      body: JSON.stringify({ force_refresh: forceRefresh }),
      signal,
    },
    "Failed to refresh opportunity decision",
  );
}

export async function submitDecisionFeedback(
  profileId: string,
  jobId: string,
  payload: {
    feedback_type: DecisionFeedbackType;
    corrected_classification?: PursuitClassification | null;
    corrected_action?: RecommendedAction | null;
    note?: string | null;
  },
  signal?: AbortSignal,
): Promise<DecisionFeedbackMutationResponse> {
  return requestJson<DecisionFeedbackMutationResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions/${encodeURIComponent(jobId)}/feedback`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to submit decision feedback",
  );
}

export async function reverseDecisionFeedback(
  profileId: string,
  feedbackId: string,
  signal?: AbortSignal,
): Promise<DecisionFeedbackMutationResponse> {
  return requestJson<DecisionFeedbackMutationResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/decisions/feedback/${encodeURIComponent(feedbackId)}/reverse`,
    { method: "POST", signal },
    "Failed to reverse decision feedback",
  );
}

export async function createApplicationWorkspace(
  profileId: string,
  payload: {
    job_id: string;
    original_resume_reference?: string | null;
    original_resume_text?: string | null;
    create_new?: boolean;
  },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to create application preparation workspace",
  );
}

export async function listApplicationWorkspaces(
  profileId: string,
  signal?: AbortSignal,
): Promise<ApplicationPrepListResponse> {
  return requestJson<ApplicationPrepListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications`,
    { method: "GET", signal },
    "Failed to load application workspaces",
  );
}

export async function getApplicationWorkspace(
  profileId: string,
  prepId: string,
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}`,
    { method: "GET", signal },
    "Failed to load application workspace",
  );
}

export async function generateTailoredResume(
  profileId: string,
  prepId: string,
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/resume/generate`,
    { method: "POST", signal },
    "Failed to generate tailored resume draft",
  );
}

export async function reviewTailoredResume(
  profileId: string,
  prepId: string,
  versionId: string,
  payload: {
    edited_rendered_text?: string | null;
    change_decisions?: Record<string, ReviewDecisionStatus>;
    overall_decision?: ReviewDecisionStatus | null;
  },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/resume/${encodeURIComponent(versionId)}/review`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to review tailored resume draft",
  );
}

export async function generateCoverLetter(
  profileId: string,
  prepId: string,
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/cover-letter/generate`,
    { method: "POST", signal },
    "Failed to generate cover letter draft",
  );
}

export async function updateCoverLetter(
  profileId: string,
  prepId: string,
  versionId: string,
  payload: { letter_text?: string | null; review_status?: ReviewDecisionStatus | null },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/cover-letter/${encodeURIComponent(versionId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update cover letter draft",
  );
}

export async function answerApplicationQuestion(
  profileId: string,
  prepId: string,
  payload: { question_type: ApplicationQuestionType; question_prompt: string },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/questions/answer`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to prepare application question response",
  );
}

export async function updateApplicationQuestion(
  profileId: string,
  prepId: string,
  questionId: string,
  payload: { answer_text?: string | null; review_status?: ReviewDecisionStatus | null },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/questions/${encodeURIComponent(questionId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update application question response",
  );
}

export async function previewApplicationAI(
  profileId: string,
  prepId: string,
  options: { includeOriginalResume?: boolean; modelTier?: "lightweight" | "primary" | "stronger" } = {},
  signal?: AbortSignal,
): Promise<SuggestionPreviewResponse> {
  return requestJson<SuggestionPreviewResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/ai/preview`,
    {
      method: "POST",
      body: JSON.stringify({
        include_original_resume: options.includeOriginalResume ?? false,
        model_tier: options.modelTier ?? "primary",
      }),
      signal,
    },
    "Failed to prepare outbound AI preview",
  );
}

export async function generateApplicationAI(
  profileId: string,
  prepId: string,
  payload: {
    consent_granted: boolean;
    consent_token: string | null;
    outbound_text: string;
    included_context?: Record<string, unknown>;
    model_tier?: "lightweight" | "primary" | "stronger";
  },
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/ai/generate`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to generate consented AI application draft",
  );
}

export async function approveApplicationPackage(
  profileId: string,
  prepId: string,
  acknowledgeWarnings = true,
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ acknowledge_warnings: acknowledgeWarnings }),
      signal,
    },
    "Failed to approve application package",
  );
}

export async function confirmExternalSubmission(
  profileId: string,
  prepId: string,
  note?: string | null,
  signal?: AbortSignal,
): Promise<ApplicationPrepWorkspaceResponse> {
  return requestJson<ApplicationPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/confirm-submitted`,
    {
      method: "POST",
      body: JSON.stringify({ note: note ?? null }),
      signal,
    },
    "Failed to confirm external submission",
  );
}

export async function exportApplicationPackage(
  profileId: string,
  prepId: string,
  exportFormat: ExportFormat,
  signal?: AbortSignal,
): Promise<Blob> {
  const response = await fetch(
    `${getApiBaseUrl()}/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/export`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...buildAuthHeaders(),
      },
      body: JSON.stringify({ export_format: exportFormat }),
      signal,
    },
  );
  if (!response.ok) {
    let message = "Failed to export application materials";
    let code = `http_${response.status}`;
    try {
      const payload = (await response.json()) as { error?: { message?: string; code?: string } };
      if (payload?.error?.message) message = payload.error.message;
      if (payload?.error?.code) code = payload.error.code;
    } catch {
      // keep fallback
    }
    throw new ApiClientError(message, { status: response.status, code });
  }
  return response.blob();
}

export async function createInterviewWorkspace(
  profileId: string,
  payload: { job_id: string; create_new?: boolean },
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to create interview preparation workspace",
  );
}

export async function listInterviewWorkspaces(
  profileId: string,
  signal?: AbortSignal,
): Promise<InterviewPrepListResponse> {
  return requestJson<InterviewPrepListResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews`,
    { method: "GET", signal },
    "Failed to load interview workspaces",
  );
}

export async function getInterviewWorkspace(
  profileId: string,
  prepId: string,
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}`,
    { method: "GET", signal },
    "Failed to load interview workspace",
  );
}

export async function addExternalInterviewInsight(
  profileId: string,
  prepId: string,
  payload: {
    title: string;
    summary?: string | null;
    source_url?: string | null;
    source_type?: InsightSourceType | null;
    published_or_retrieved_at?: string | null;
    excerpt?: string | null;
    fetch_public_url?: boolean;
  },
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/insights`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to add external interview insight",
  );
}

export async function updateInterviewTopicStatus(
  profileId: string,
  prepId: string,
  topicId: string,
  payload: { status: InterviewTopicStatus; weak_area?: boolean | null },
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/topics/${encodeURIComponent(topicId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update preparation topic",
  );
}

export async function updateInterviewQuestionNotes(
  profileId: string,
  prepId: string,
  questionId: string,
  payload: {
    preparation_notes?: string | null;
    clarification_note?: string | null;
    is_attempted?: boolean | null;
  },
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/questions/${encodeURIComponent(questionId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to update question preparation notes",
  );
}

export async function startMockInterviewSession(
  profileId: string,
  prepId: string,
  payload: { focus_area?: MockFocusArea; topic_id?: string | null } = {},
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/mock-sessions`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to start mock interview session",
  );
}

export async function submitMockInterviewAnswer(
  profileId: string,
  prepId: string,
  sessionId: string,
  answerText: string,
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/mock-sessions/${encodeURIComponent(sessionId)}/answer`,
    {
      method: "POST",
      body: JSON.stringify({ answer_text: answerText }),
      signal,
    },
    "Failed to submit mock interview answer",
  );
}

export async function pauseMockInterviewSession(
  profileId: string,
  prepId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/mock-sessions/${encodeURIComponent(sessionId)}/pause`,
    { method: "POST", signal },
    "Failed to pause mock interview session",
  );
}

export async function resumeMockInterviewSession(
  profileId: string,
  prepId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/mock-sessions/${encodeURIComponent(sessionId)}/resume`,
    { method: "POST", signal },
    "Failed to resume mock interview session",
  );
}

export async function finishMockInterviewSession(
  profileId: string,
  prepId: string,
  sessionId: string,
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/mock-sessions/${encodeURIComponent(sessionId)}/finish`,
    { method: "POST", signal },
    "Failed to finish mock interview session",
  );
}

export async function previewInterviewAI(
  profileId: string,
  prepId: string,
  options: { includeVerifiedHighlights?: boolean; modelTier?: "lightweight" | "primary" | "stronger" } = {},
  signal?: AbortSignal,
): Promise<SuggestionPreviewResponse> {
  return requestJson<SuggestionPreviewResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/ai/preview`,
    {
      method: "POST",
      body: JSON.stringify({
        include_verified_highlights: options.includeVerifiedHighlights ?? false,
        model_tier: options.modelTier ?? "primary",
      }),
      signal,
    },
    "Failed to build AI interview practice preview",
  );
}

export async function generateInterviewAI(
  profileId: string,
  prepId: string,
  payload: {
    consent_granted: boolean;
    consent_token: string;
    outbound_text: string;
    included_context: Record<string, unknown>;
    model_tier: "lightweight" | "primary" | "stronger";
  },
  signal?: AbortSignal,
): Promise<InterviewPrepWorkspaceResponse> {
  return requestJson<InterviewPrepWorkspaceResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/interviews/${encodeURIComponent(prepId)}/ai/generate`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to generate AI practice interview questions",
  );
}

export async function getLocalSessionStatus(
  signal?: AbortSignal,
): Promise<LocalSessionStatusResponse> {
  return requestJson<LocalSessionStatusResponse>(
    "/api/v1/auth/session",
    { method: "GET", signal },
    "Failed to verify local API session token",
  );
}

export async function rotateLocalSessionToken(
  signal?: AbortSignal,
): Promise<LocalSessionStatusResponse> {
  return requestJson<LocalSessionStatusResponse>(
    "/api/v1/auth/session/rotate",
    { method: "POST", signal },
    "Failed to rotate local API session token",
  );
}

export async function invalidateLocalSessionToken(
  signal?: AbortSignal,
): Promise<LocalSessionStatusResponse> {
  const res = await requestJson<LocalSessionStatusResponse>(
    "/api/v1/auth/session/invalidate",
    { method: "POST", signal },
    "Failed to invalidate local API session token",
  );
  clearLocalApiToken();
  return res;
}
