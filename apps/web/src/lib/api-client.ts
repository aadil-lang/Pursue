import type {
  AIConsentGrantResponse,
  ApplicationPrepListResponse,
  ApplicationPrepWorkspaceResponse,
  ApplicationQuestionType,
  ApplySuggestionsRequest,
  BatchEvaluationResponse,
  CandidateProfileListResponse,
  CandidateProfileResponse,
  CompleteDocumentUploadResponse,
  ConsentCheckResponse,
  ConsentDataCategory,
  ConsentEventListResponse,
  ConsentGrantListResponse,
  ConsentGrantStatus,
  ConsentPolicyCatalogResponse,
  ConsentPurpose,
  CrawlRunListResponse,
  CrawlRunResponse,
  CrawlTriggerAcceptedResponse,
  CreateCandidateProfileRequest,
  GeminiModelTier,
  GrantConsentResponse,
  DecisionBatchResponse,
  DecisionDetailResponse,
  DecisionFeedbackMutationResponse,
  DecisionFeedbackType,
  DecisionListResponse,
  DeleteDiscoverySourceResponse,
  DeleteGeminiCredentialResponse,
  DiscoveredJobListResponse,
  DiscoverySourceListResponse,
  DocumentAssetResponse,
  DocumentDownloadUrlResponse,
  DocumentKind,
  DocumentListResponse,
  AccountDeletionStatusResponse,
  DocumentStorageCapabilitiesResponse,
  DocumentUploadIntentResponse,
  EmployerAliasResponse,
  WorkflowKind,
  WorkflowListResponse,
  WorkflowRunResponse,
  WorkflowStatus,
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
  HostedLogoutResponse,
  HostedSessionStatusResponse,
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
  PresignedUploadInstruction,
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
let inMemoryCsrfToken: string | null = null;
let hostedCookieAuthEnabled: boolean | null = null;

export function setHostedCookieAuth(enabled: boolean | null): void {
  hostedCookieAuthEnabled = enabled;
}

export function getRequestCredentials(forceHosted = false): RequestCredentials {
  if (forceHosted || hostedCookieAuthEnabled === true) {
    return "include";
  }
  if (hostedCookieAuthEnabled === false) {
    return "omit";
  }
  return "same-origin";
}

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

export function setHostedCsrfToken(token: string | null): void {
  const cleaned = token?.trim() ?? "";
  inMemoryCsrfToken = cleaned ? cleaned : null;
}

export function clearHostedCsrfToken(): void {
  inMemoryCsrfToken = null;
}

export function getHostedCsrfToken(): string | null {
  return inMemoryCsrfToken;
}

function isStateChangingMethod(method?: string): boolean {
  const upper = (method ?? "GET").toUpperCase();
  return upper === "POST" || upper === "PUT" || upper === "PATCH" || upper === "DELETE";
}

function buildAuthHeaders(method?: string): Record<string, string> {
  const headers: Record<string, string> = {};
  if (inMemorySessionToken) {
    headers.Authorization = `Bearer ${inMemorySessionToken}`;
  }
  if (inMemoryCsrfToken && isStateChangingMethod(method)) {
    headers["X-CSRF-Token"] = inMemoryCsrfToken;
  }
  return headers;
}

export function getHostedLoginUrl(nextPath = "/"): string {
  const safeNext =
    nextPath.startsWith("/") && !nextPath.startsWith("//") ? nextPath : "/";
  const base = getApiBaseUrl();
  return `${base}/api/v1/auth/login?next=${encodeURIComponent(safeNext)}`;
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
    credentials: init.credentials ?? getRequestCredentials(),
    headers: {
      Accept: "application/json",
      ...buildAuthHeaders(init.method),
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
    inMemoryCsrfToken = null;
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
    hostedCookieAuthEnabled = payload.database.backend === "postgres";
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
    credentials: getRequestCredentials(),
    headers: {
      Accept: "application/json",
      ...buildAuthHeaders("POST"),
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
    inMemoryCsrfToken = null;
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
): Promise<CrawlRunResponse | CrawlTriggerAcceptedResponse> {
  return requestJson<CrawlRunResponse | CrawlTriggerAcceptedResponse>(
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
      credentials: getRequestCredentials(),
      headers: {
        "Content-Type": "application/json",
        ...buildAuthHeaders("POST"),
      },
      body: JSON.stringify({ export_format: exportFormat }),
      signal,
    },
  );
  if (!response.ok) {
    if (response.status === 401) {
      inMemorySessionToken = null;
      inMemoryCsrfToken = null;
      if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
        window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
      }
    }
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

export async function getDocumentStorageCapabilities(
  signal?: AbortSignal,
): Promise<DocumentStorageCapabilitiesResponse> {
  return requestJson<DocumentStorageCapabilitiesResponse>(
    "/api/v1/documents/capabilities",
    { method: "GET", signal },
    "Failed to inspect document storage capabilities",
  );
}

export async function createDocumentUploadIntent(
  payload: {
    filename: string;
    content_type?: string | null;
    declared_size_bytes?: number | null;
    expected_sha256?: string | null;
    profile_id?: string | null;
    document_kind?: DocumentKind;
  },
  signal?: AbortSignal,
): Promise<DocumentUploadIntentResponse> {
  return requestJson<DocumentUploadIntentResponse>(
    "/api/v1/documents/upload-intent",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to prepare secure upload URL",
  );
}

export async function completeDocumentUpload(
  documentId: string,
  payload: {
    declared_size_bytes?: number | null;
    declared_sha256?: string | null;
  } = {},
  signal?: AbortSignal,
): Promise<CompleteDocumentUploadResponse> {
  return requestJson<CompleteDocumentUploadResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/complete`,
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to verify uploaded document",
  );
}

export async function listDocuments(
  params?: { profile_id?: string | null; document_kind?: DocumentKind | null },
  signal?: AbortSignal,
): Promise<DocumentListResponse> {
  const qs = new URLSearchParams();
  if (params?.profile_id) qs.set("profile_id", params.profile_id);
  if (params?.document_kind) qs.set("document_kind", params.document_kind);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<DocumentListResponse>(
    `/api/v1/documents${suffix}`,
    { method: "GET", signal },
    "Failed to list stored documents",
  );
}

export async function getDocumentDownloadUrl(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentDownloadUrlResponse> {
  return requestJson<DocumentDownloadUrlResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}/download-url`,
    { method: "GET", signal },
    "Failed to authorize document download",
  );
}

export async function deleteDocumentAsset(
  documentId: string,
  signal?: AbortSignal,
): Promise<DocumentAssetResponse> {
  return requestJson<DocumentAssetResponse>(
    `/api/v1/documents/${encodeURIComponent(documentId)}`,
    { method: "DELETE", signal },
    "Failed to delete stored document",
  );
}

export async function getExportDownloadUrl(
  profileId: string,
  prepId: string,
  exportId: string,
  signal?: AbortSignal,
): Promise<DocumentDownloadUrlResponse> {
  return requestJson<DocumentDownloadUrlResponse>(
    `/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/exports/${encodeURIComponent(exportId)}/download-url`,
    { method: "GET", signal },
    "Failed to authorize export download",
  );
}

export async function downloadExportedPackageBinary(
  profileId: string,
  prepId: string,
  exportId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  const response = await fetch(
    `${getApiBaseUrl()}/api/v1/profiles/${encodeURIComponent(profileId)}/applications/${encodeURIComponent(prepId)}/exports/${encodeURIComponent(exportId)}/download`,
    {
      method: "GET",
      credentials: getRequestCredentials(),
      headers: buildAuthHeaders("GET"),
      signal,
    },
  );
  if (!response.ok) {
    if (response.status === 401) {
      inMemorySessionToken = null;
      inMemoryCsrfToken = null;
      if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
        window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT));
      }
    }
    let message = "Failed to download exported application package";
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

export async function computeFileSha256Hex(file: File): Promise<string | null> {
  if (typeof globalThis.crypto === "undefined" || !globalThis.crypto.subtle) {
    return null;
  }
  const buffer = await file.arrayBuffer();
  const digest = await globalThis.crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

export async function uploadFileToPresignedUrl(
  instruction: PresignedUploadInstruction,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<void> {
  if (typeof XMLHttpRequest !== "undefined") {
    await new Promise<void>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open(instruction.method, instruction.url, true);
      xhr.withCredentials = false;
      for (const [k, v] of Object.entries(instruction.headers)) {
        xhr.setRequestHeader(k, v);
      }
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) {
          const pct = Math.min(100, Math.round((event.loaded / event.total) * 100));
          onProgress?.(pct);
        }
      };
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          onProgress?.(100);
          resolve();
          return;
        }
        const expired = xhr.status === 403 || xhr.status === 400;
        reject(
          new ApiClientError(
            expired
              ? "Direct upload link expired or was rejected by private storage. Request a fresh upload link and retry."
              : `Direct upload to private storage failed (HTTP ${xhr.status}).`,
            {
              status: xhr.status,
              code: expired ? "upload_intent_expired" : "presigned_upload_failed",
            },
          ),
        );
      };
      xhr.onerror = () => {
        reject(
          new ApiClientError(
            "Network error while uploading directly to private object storage.",
            { status: 0, code: "presigned_upload_network_error" },
          ),
        );
      };
      xhr.send(file);
    });
    return;
  }

  const response = await fetch(instruction.url, {
    method: instruction.method,
    credentials: "omit",
    headers: instruction.headers,
    body: file,
  });
  if (!response.ok) {
    const expired = response.status === 403 || response.status === 400;
    throw new ApiClientError(
      expired
        ? "Direct upload link expired or was rejected by private storage. Request a fresh upload link and retry."
        : `Direct upload to private storage failed (HTTP ${response.status}).`,
      {
        status: response.status,
        code: expired ? "upload_intent_expired" : "presigned_upload_failed",
      },
    );
  }
  onProgress?.(100);
}

export async function uploadResumeViaDocumentWorkflow(
  file: File,
  options?: {
    profileId?: string | null;
    onProgress?: (percent: number) => void;
    onStageChange?: (stage: "requesting_url" | "uploading" | "verifying") => void;
    signal?: AbortSignal;
  },
): Promise<CompleteDocumentUploadResponse> {
  options?.onStageChange?.("requesting_url");
  const sha256 = await computeFileSha256Hex(file);
  const intent = await createDocumentUploadIntent(
    {
      filename: file.name,
      content_type: file.type || null,
      declared_size_bytes: file.size,
      expected_sha256: sha256,
      profile_id: options?.profileId ?? null,
      document_kind: "resume_source",
    },
    options?.signal,
  );
  options?.onStageChange?.("uploading");
  await uploadFileToPresignedUrl(intent.upload, file, options?.onProgress);
  options?.onStageChange?.("verifying");
  return completeDocumentUpload(
    intent.document.document_id,
    {
      declared_size_bytes: file.size,
      declared_sha256: sha256,
    },
    options?.signal,
  );
}

export async function uploadResumeDirectDocument(
  file: File,
  options?: {
    profileId?: string | null;
    onProgress?: (percent: number) => void;
    onStageChange?: (stage: "requesting_url" | "uploading" | "verifying") => void;
    signal?: AbortSignal;
  },
): Promise<CompleteDocumentUploadResponse> {
  const formData = new FormData();
  formData.append("file", file, file.name);
  if (options?.profileId) {
    formData.append("profile_id", options.profileId);
  }
  formData.append("document_kind", "resume_source");

  options?.onStageChange?.("uploading");
  options?.onProgress?.(35);
  const completed = await requestJson<CompleteDocumentUploadResponse>(
    "/api/v1/documents/upload",
    {
      method: "POST",
      body: formData,
      signal: options?.signal,
    },
    "Encrypted document upload failed",
  );
  options?.onStageChange?.("verifying");
  options?.onProgress?.(100);
  return completed;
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
  clearHostedCsrfToken();
  return res;
}

export function isHostedSessionResponse(
  payload: HostedSessionStatusResponse | LocalSessionStatusResponse,
): payload is HostedSessionStatusResponse {
  return "auth_mode" in payload && payload.auth_mode === "hosted_oidc";
}

export async function getHostedSessionStatus(
  signal?: AbortSignal,
): Promise<HostedSessionStatusResponse> {
  const res = await requestJson<HostedSessionStatusResponse>(
    "/api/v1/auth/session",
    { method: "GET", credentials: "include", signal },
    "Failed to load hosted authentication session",
  );
  hostedCookieAuthEnabled = true;
  setHostedCsrfToken(res.csrf_token);
  return res;
}

export async function rotateHostedSession(
  signal?: AbortSignal,
): Promise<HostedSessionStatusResponse> {
  const res = await requestJson<HostedSessionStatusResponse>(
    "/api/v1/auth/session/rotate",
    { method: "POST", credentials: "include", signal },
    "Failed to rotate hosted authentication session",
  );
  hostedCookieAuthEnabled = true;
  setHostedCsrfToken(res.csrf_token);
  return res;
}

export async function switchHostedTenant(
  tenantId: string,
  signal?: AbortSignal,
): Promise<HostedSessionStatusResponse> {
  const res = await requestJson<HostedSessionStatusResponse>(
    "/api/v1/auth/switch-tenant",
    {
      method: "POST",
      credentials: "include",
      body: JSON.stringify({ tenant_id: tenantId }),
      signal,
    },
    "Failed to switch active tenant",
  );
  hostedCookieAuthEnabled = true;
  setHostedCsrfToken(res.csrf_token);
  return res;
}

export interface CoordinatorDiscoveryRunSummary {
  run_id: string | null;
  owner_id: string;
  source_id: string | null;
  status: string;
  affected_job_ids: string[];
  employers_resolved: number;
  employers_researched: number;
  vacancies_verified: number;
  decisions_evaluated: number;
  warnings: string[];
  errors: string[];
  started_at: string;
  finished_at: string;
}

export interface CoordinatorProfileRunSummary {
  owner_id: string;
  profile_id: string;
  reason: string;
  status: string;
  vacancies_verified: number;
  vacancies_failed: number;
  decisions_evaluated: number;
  decisions_skipped_fresh: number;
  warnings: string[];
  errors: string[];
  started_at: string;
  finished_at: string;
}

export interface CoordinatorStatusSummary {
  processed_crawl_run_count: number;
  recent_discovery_runs: CoordinatorDiscoveryRunSummary[];
  recent_profile_runs: CoordinatorProfileRunSummary[];
}

export async function getCoordinatorStatus(
  signal?: AbortSignal,
): Promise<CoordinatorStatusSummary> {
  return requestJson<CoordinatorStatusSummary>(
    "/api/v1/coordinator/status",
    { method: "GET", signal },
    "Failed to load coordinator status",
  );
}

export async function refreshCoordinatorActionQueue(
  profileId: string,
  options: {
    forceRefresh?: boolean;
    verifyVacancies?: boolean;
    checkVacancyUrls?: boolean;
  } = {},
  signal?: AbortSignal,
): Promise<CoordinatorProfileRunSummary> {
  return requestJson<CoordinatorProfileRunSummary>(
    `/api/v1/coordinator/profiles/${encodeURIComponent(profileId)}/action-queue/refresh`,
    {
      method: "POST",
      body: JSON.stringify({
        force_refresh: options.forceRefresh ?? false,
        verify_vacancies: options.verifyVacancies ?? true,
        check_vacancy_urls: options.checkVacancyUrls ?? false,
      }),
      signal,
    },
    "Failed to refresh prioritized action queue",
  );
}

export async function logoutHostedSession(
  signal?: AbortSignal,
): Promise<HostedLogoutResponse> {
  const res = await requestJson<HostedLogoutResponse>(
    "/api/v1/auth/logout",
    { method: "POST", credentials: "include", signal },
    "Failed to log out of hosted session",
  );
  clearHostedCsrfToken();
  return res;
}

export async function getConsentPolicyCatalog(
  signal?: AbortSignal,
): Promise<ConsentPolicyCatalogResponse> {
  return requestJson<ConsentPolicyCatalogResponse>(
    "/api/v1/consent/policy",
    { method: "GET", signal },
    "Failed to load external AI consent policy catalog",
  );
}

export async function listConsentGrants(
  params?: { consent_purpose?: ConsentPurpose; status?: ConsentGrantStatus },
  signal?: AbortSignal,
): Promise<ConsentGrantListResponse> {
  const qs = new URLSearchParams();
  if (params?.consent_purpose) qs.set("consent_purpose", params.consent_purpose);
  if (params?.status) qs.set("status", params.status);
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<ConsentGrantListResponse>(
    `/api/v1/consent/grants${suffix}`,
    { method: "GET", signal },
    "Failed to load consent grants",
  );
}

export async function grantExternalAIConsent(
  payload: {
    consent_purpose: ConsentPurpose;
    provider?: "gemini";
    model_tiers?: GeminiModelTier[];
    allowed_model_ids?: string[];
    data_categories?: ConsentDataCategory[];
    include_document_content?: boolean;
    expires_in_days?: number | null;
    acknowledge_disclosure: boolean;
    grant_note?: string | null;
  },
  signal?: AbortSignal,
): Promise<GrantConsentResponse> {
  return requestJson<GrantConsentResponse>(
    "/api/v1/consent/grants",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to persist external AI consent grant",
  );
}

export async function revokeExternalAIConsent(
  grantId: string,
  reason?: string | null,
  signal?: AbortSignal,
): Promise<AIConsentGrantResponse> {
  return requestJson<AIConsentGrantResponse>(
    `/api/v1/consent/grants/${encodeURIComponent(grantId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({ reason: reason ?? null }),
      signal,
    },
    "Failed to revoke external AI consent grant",
  );
}

export async function listConsentEvents(
  limit = 50,
  signal?: AbortSignal,
): Promise<ConsentEventListResponse> {
  return requestJson<ConsentEventListResponse>(
    `/api/v1/consent/events?limit=${encodeURIComponent(String(limit))}`,
    { method: "GET", signal },
    "Failed to load AI consent audit events",
  );
}

export async function checkConsentReadiness(
  payload: {
    consent_purpose: ConsentPurpose;
    provider?: "gemini";
    model_tier?: GeminiModelTier;
    required_categories?: ConsentDataCategory[];
    include_document_content?: boolean;
  },
  signal?: AbortSignal,
): Promise<ConsentCheckResponse> {
  return requestJson<ConsentCheckResponse>(
    "/api/v1/consent/check",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to check external AI consent readiness",
  );
}

export async function listWorkflows(
  params?: {
    status?: WorkflowStatus;
    workflow_kind?: WorkflowKind;
    source_id?: string;
    profile_id?: string;
    limit?: number;
  },
  signal?: AbortSignal,
): Promise<WorkflowListResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status", params.status);
  if (params?.workflow_kind) qs.set("workflow_kind", params.workflow_kind);
  if (params?.source_id) qs.set("source_id", params.source_id);
  if (params?.profile_id) qs.set("profile_id", params.profile_id);
  if (typeof params?.limit === "number") qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<WorkflowListResponse>(
    `/api/v1/workflows${suffix}`,
    { method: "GET", signal },
    "Failed to load workflow history",
  );
}

export async function getWorkflow(
  workflowId: string,
  signal?: AbortSignal,
): Promise<WorkflowRunResponse> {
  return requestJson<WorkflowRunResponse>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}`,
    { method: "GET", signal },
    "Failed to load workflow status",
  );
}

export async function enqueueDiscoveryWorkflow(
  payload: { source_id: string; idempotency_key?: string | null; execute_now?: boolean },
  signal?: AbortSignal,
): Promise<WorkflowRunResponse> {
  return requestJson<WorkflowRunResponse>(
    "/api/v1/workflows/discovery/enqueue",
    {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    },
    "Failed to enqueue discovery workflow",
  );
}

export async function retryWorkflow(
  workflowId: string,
  executeNow = true,
  signal?: AbortSignal,
): Promise<WorkflowRunResponse> {
  return requestJson<WorkflowRunResponse>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}/retry`,
    {
      method: "POST",
      body: JSON.stringify({ execute_now: executeNow }),
      signal,
    },
    "Failed to retry workflow",
  );
}

export async function resumeWorkflow(
  workflowId: string,
  signal?: AbortSignal,
): Promise<WorkflowRunResponse> {
  return requestJson<WorkflowRunResponse>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}/resume`,
    { method: "POST", signal },
    "Failed to resume workflow",
  );
}

export async function cancelWorkflow(
  workflowId: string,
  signal?: AbortSignal,
): Promise<WorkflowRunResponse> {
  return requestJson<WorkflowRunResponse>(
    `/api/v1/workflows/${encodeURIComponent(workflowId)}/cancel`,
    { method: "POST", signal },
    "Failed to cancel workflow",
  );
}

export async function getAccountDeletionStatus(
  signal?: AbortSignal,
): Promise<AccountDeletionStatusResponse> {
  return requestJson<AccountDeletionStatusResponse>(
    "/api/v1/account/deletion-status",
    { method: "GET", signal },
    "Failed to load account deletion status",
  );
}

export async function deleteAuthenticatedAccount(
  confirmation: string,
  signal?: AbortSignal,
): Promise<AccountDeletionStatusResponse> {
  const res = await requestJson<AccountDeletionStatusResponse>(
    "/api/v1/account/delete",
    {
      method: "POST",
      body: JSON.stringify({ confirmation }),
      signal,
    },
    "Failed to delete account",
  );
  if (res.records_purged) {
    clearHostedCsrfToken();
  }
  return res;
}
