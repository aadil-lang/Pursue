export type ServiceHealthStatus = "ok" | "degraded";
export type DatabaseHealthStatus = "ok" | "error";
export type DatabaseBackend = "sqlite" | "vercel_staging" | "postgres";
export type AiProviderKind = "none" | "gemini";

export interface DatabaseStatusContract {
  status: DatabaseHealthStatus;
  backend: DatabaseBackend;
  encrypted: boolean;
}

export interface AiProviderStatusContract {
  provider: AiProviderKind;
  configured: boolean;
  active: boolean;
}

export interface HealthResponse {
  status: ServiceHealthStatus;
  service: string;
  version: string;
  environment: string;
  database: DatabaseStatusContract;
  ai: AiProviderStatusContract;
}

export interface ValidationIssue {
  location: string;
  message: string;
  type: string;
}

export interface ErrorEnvelope {
  code: string;
  message: string;
  request_id: string | null;
  details: ValidationIssue[] | Record<string, unknown> | null;
}

export interface ErrorResponse {
  error: ErrorEnvelope;
}

export type ResumeDocumentType = "pdf" | "docx";
export type ResumeExtractionStatus = "EXTRACTED" | "OCR_REQUIRED";

export interface ResumeDocumentMetadata {
  title: string | null;
  author: string | null;
  subject: string | null;
  creator: string | null;
}

export interface ResumeExtractionResponse {
  extraction_id: string;
  filename: string;
  document_type: ResumeDocumentType;
  extracted_text: string;
  character_count: number;
  page_count: number | null;
  status: ResumeExtractionStatus;
  warnings: string[];
  metadata: ResumeDocumentMetadata | null;
}

export type EvidenceSourceType =
  | "resume"
  | "user_provided"
  | "user_confirmed"
  | "external_document"
  | "ai_inferred";

export type EvidenceVerificationStatus =
  | "unverified"
  | "confirmed"
  | "disputed"
  | "rejected";

export interface ProfessionalIdentity {
  headline: string | null;
  summary: string | null;
  current_title: string | null;
  years_of_experience: number | null;
  seniority_level: string | null;
  has_formal_work_experience: boolean | null;
}

export interface EducationEntry {
  id: string;
  institution: string | null;
  degree: string | null;
  field_of_study: string | null;
  start_date: string | null;
  end_date: string | null;
  status: "completed" | "in_progress" | "incomplete" | "unknown";
  highlights: string[];
}

export interface WorkExperienceEntry {
  id: string;
  organization: string | null;
  title: string | null;
  employment_type: string | null;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  location: string | null;
  summary: string | null;
  achievements: string[];
}

export interface SkillEntry {
  id: string;
  name: string;
  category: string | null;
  proficiency: "beginner" | "intermediate" | "advanced" | "expert" | "unknown";
  years_used: number | null;
}

export interface DomainCapabilityEntry {
  id: string;
  name: string;
  kind: "domain_knowledge" | "transferable_capability";
  context: string | null;
  notes: string | null;
}

export interface ProjectEntry {
  id: string;
  title: string;
  role: string | null;
  organization_or_context: string | null;
  summary: string | null;
  outcomes: string[];
  technologies: string[];
  start_date: string | null;
  end_date: string | null;
}

export interface CertificationEntry {
  id: string;
  name: string;
  issuer: string | null;
  issued_date: string | null;
  expiry_date: string | null;
  credential_ref: string | null;
}

export interface TargetRoleEntry {
  id: string;
  title: string;
  priority: "primary" | "secondary" | "exploratory";
  rationale: string | null;
}

export interface EmploymentPreferences {
  preferred_locations: string[];
  remote_preference: "remote_only" | "hybrid" | "onsite" | "flexible" | "unknown";
  willing_to_relocate: boolean | null;
  employment_types: string[];
  work_authorizations: string[];
}

export interface CompensationExpectations {
  currency: string | null;
  min_amount: number | null;
  max_amount: number | null;
  period: "annual" | "monthly" | "hourly" | "unknown";
  equity_preference: string | null;
  notes: string | null;
}

export interface CareerGoalEntry {
  id: string;
  horizon: "short_term" | "medium_term" | "long_term" | "unspecified";
  description: string;
}

export interface AvailabilityConstraints {
  availability_status:
    | "immediate"
    | "notice_period"
    | "specific_date"
    | "passive"
    | "unknown";
  earliest_start_date: string | null;
  notice_period_days: number | null;
  weekly_hours_limit: number | null;
  constraints: string[];
}

export interface CandidateProfileData {
  has_resume: boolean;
  identity: ProfessionalIdentity;
  education: EducationEntry[];
  work_experience: WorkExperienceEntry[];
  skills: SkillEntry[];
  domain_capabilities: DomainCapabilityEntry[];
  projects: ProjectEntry[];
  certifications: CertificationEntry[];
  career_interests: string[];
  target_roles: TargetRoleEntry[];
  preferences: EmploymentPreferences;
  compensation: CompensationExpectations;
  career_goals: CareerGoalEntry[];
  availability: AvailabilityConstraints;
}

export interface AttributeTraceability {
  attribute_path: string;
  evidence_ids: string[];
  has_conflicts: boolean;
  verified_count: number;
  unverified_count: number;
}

export interface CandidateProfileResponse {
  profile_id: string;
  owner_id: string;
  current_version: number;
  profile: CandidateProfileData;
  traceability: AttributeTraceability[];
  created_at: string;
  updated_at: string;
}

export interface CandidateProfileListResponse {
  profiles: CandidateProfileResponse[];
}

export interface EvidenceCreateInput {
  attribute_path: string;
  claim: string;
  value: unknown;
  source_type: EvidenceSourceType;
  source_reference?: string | null;
  supporting_excerpt?: string | null;
  confidence?: number;
  verification_status?: EvidenceVerificationStatus | null;
  supersedes_evidence_id?: string | null;
}

export interface CandidateProfilePatch {
  has_resume?: boolean;
  identity?: Partial<ProfessionalIdentity>;
  education?: EducationEntry[];
  work_experience?: WorkExperienceEntry[];
  skills?: SkillEntry[];
  domain_capabilities?: DomainCapabilityEntry[];
  projects?: ProjectEntry[];
  certifications?: CertificationEntry[];
  career_interests?: string[];
  target_roles?: TargetRoleEntry[];
  preferences?: Partial<EmploymentPreferences>;
  compensation?: Partial<CompensationExpectations>;
  career_goals?: CareerGoalEntry[];
  availability?: Partial<AvailabilityConstraints>;
}

export interface CreateCandidateProfileRequest {
  profile?: Partial<CandidateProfileData>;
  evidence?: EvidenceCreateInput[];
  change_reason?: string | null;
  source_type?: EvidenceSourceType;
}

export interface UpdateCandidateProfileRequest {
  profile?: CandidateProfilePatch;
  evidence?: EvidenceCreateInput[];
  change_reason?: string | null;
  source_type?: EvidenceSourceType;
}

export interface ReviewEvidenceRequest {
  verification_status: "confirmed" | "disputed" | "rejected";
  resolution_note?: string | null;
}

export type GeminiModelTier = "lightweight" | "primary" | "stronger";

export interface GeminiModelTiers {
  lightweight: string;
  primary: string;
  stronger: string;
}

export interface GeminiStatusResponse {
  provider: AiProviderKind;
  configured: boolean;
  active: boolean;
  model_tiers: GeminiModelTiers;
}

export interface DeleteGeminiCredentialResponse {
  removed: boolean;
  status: GeminiStatusResponse;
}

export interface GeminiVerifyResponse {
  provider: "gemini";
  verified: boolean;
  model_id: string;
  duration_ms: number;
  message: string;
}

export type SuggestionSection =
  | "identity"
  | "education"
  | "work_experience"
  | "skills"
  | "domain_capabilities"
  | "projects"
  | "certifications"
  | "target_roles"
  | "career_interests"
  | "preferences"
  | "career_goals"
  | "availability";

export type SuggestionClaimKind = "explicit_statement" | "inferred_capability";

export interface SuggestionPreviewRequest {
  source_text: string;
  source_reference?: string | null;
  redact_personal_identifiers?: boolean;
  include_candidate_context?: boolean;
  profile_id?: string | null;
  model_tier?: GeminiModelTier;
}

export interface SuggestionPreviewResponse {
  consent_token: string;
  destination: string;
  provider: "gemini";
  model_tier: GeminiModelTier;
  model_id: string;
  outbound_text: string;
  included_context: Record<string, unknown>;
  redacted_categories: string[];
  redaction_count: number;
  truncated: boolean;
  character_count: number;
  payload_sha256: string;
  expires_at: string;
}

export interface SuggestionExtractRequest {
  consent_granted: boolean;
  consent_token: string | null;
  outbound_text: string;
  included_context?: Record<string, unknown>;
  source_reference?: string | null;
  model_tier?: GeminiModelTier;
}

export interface ValidatedProfileSuggestion {
  suggestion_id: string;
  section: SuggestionSection;
  attribute_path: string;
  claim: string;
  proposed_value: unknown;
  claim_kind: SuggestionClaimKind;
  source_type: "ai_inferred";
  verification_status: "unverified";
  source_reference: string | null;
  supporting_excerpt: string;
  confidence: number;
  ambiguity_or_missing_info: string | null;
}

export interface SuggestionExtractResponse {
  batch_id: string;
  provider: "gemini";
  model_tier: GeminiModelTier;
  model_id: string;
  source_reference: string | null;
  suggestions: ValidatedProfileSuggestion[];
  rejected_invalid_count: number;
  warnings: string[];
}

export interface AcceptedSuggestionInput {
  section: SuggestionSection;
  attribute_path: string;
  claim: string;
  value: unknown;
  claim_kind: SuggestionClaimKind;
  source_reference?: string | null;
  supporting_excerpt?: string | null;
  confidence?: number;
  overwrite_existing?: boolean;
}

export interface ApplySuggestionsRequest {
  profile_id: string;
  accepted: AcceptedSuggestionInput[];
}

export type DiscoveryAdapterType = "greenhouse" | "lever" | "ashby" | "career_page";
export type SourceHealthStatus = "unverified" | "healthy" | "degraded" | "failing";
export type WorkArrangement = "remote" | "hybrid" | "onsite" | "flexible" | "unknown";
export type JobListingStatus = "active" | "updated" | "reposted" | "expired";
export type CrawlTriggerType = "manual" | "scheduled";
export type CrawlRunStatus = "running" | "succeeded" | "failed" | "cancelled";
export type ObservationEventType = "new" | "unchanged" | "updated" | "reposted" | "expired";

export interface JobCompensation {
  summary: string | null;
  currency: string | null;
  min_amount: number | null;
  max_amount: number | null;
  period: string | null;
}

export interface RegisteredSourceResponse {
  source_id: string;
  owner_id: string;
  adapter_type: DiscoveryAdapterType;
  employer_name: string;
  board_identifier: string | null;
  career_page_url: string | null;
  poll_interval_seconds: number;
  enabled: boolean;
  health_status: SourceHealthStatus;
  consecutive_failures: number;
  last_run_at: string | null;
  last_success_at: string | null;
  last_error_code: string | null;
  last_error_message: string | null;
  page_structure_fingerprint: string | null;
  created_at: string;
  updated_at: string;
}

export interface DiscoverySourceListResponse {
  scheduler_running: boolean;
  monitoring_scope: string;
  sources: RegisteredSourceResponse[];
}

export interface RegisterDiscoverySourceRequest {
  adapter_type: DiscoveryAdapterType;
  employer_name: string;
  board_identifier?: string | null;
  career_page_url?: string | null;
  poll_interval_seconds?: number;
  enabled?: boolean;
}

export interface UpdateDiscoverySourceRequest {
  employer_name?: string | null;
  board_identifier?: string | null;
  career_page_url?: string | null;
  poll_interval_seconds?: number | null;
  enabled?: boolean | null;
}

export interface DeleteDiscoverySourceResponse {
  source_id: string;
  deleted: boolean;
}

export interface CrawlRunListResponse {
  source_id: string;
  runs: CrawlRunResponse[];
}

export interface CrawlRunResponse {
  run_id: string;
  source_id: string;
  owner_id: string;
  trigger_type: CrawlTriggerType;
  status: CrawlRunStatus;
  started_at: string;
  finished_at: string | null;
  jobs_seen: number;
  jobs_new: number;
  jobs_updated: number;
  jobs_reposted: number;
  jobs_expired: number;
  duplicates_detected: number;
  warnings: string[];
  error_code: string | null;
  error_message: string | null;
}

export interface CrawlTriggerAcceptedResponse {
  accepted: true;
  workflow_id: string;
  source_id: string;
  workflow_kind: string;
  status: WorkflowStatus;
  deduplicated: boolean;
  crawl_run_id: string | null;
}

export interface DiscoveredJobResponse {
  job_id: string;
  owner_id: string;
  source_id: string;
  source_kind: DiscoveryAdapterType;
  external_listing_id: string;
  canonical_dedup_key: string;
  employer_name: string;
  title: string;
  description: string | null;
  responsibilities: string[];
  qualifications: string[];
  location: string | null;
  work_arrangement: WorkArrangement;
  employment_type: string | null;
  experience_requirements: string | null;
  compensation: JobCompensation | null;
  application_url: string;
  source_published_at: string | null;
  first_seen_at: string;
  last_verified_at: string;
  last_changed_at: string;
  status: JobListingStatus;
  content_fingerprint: string;
  raw_metadata: Record<string, unknown>;
  cross_source_duplicate_count: number;
}

export interface DiscoveredJobListResponse {
  jobs: DiscoveredJobResponse[];
}

export interface JobObservationResponse {
  observation_id: string;
  job_id: string;
  crawl_run_id: string;
  event_type: ObservationEventType;
  content_fingerprint: string;
  snapshot: Record<string, unknown>;
  observed_at: string;
}

export interface DiscoveredJobDetailResponse {
  job: DiscoveredJobResponse;
  observations: JobObservationResponse[];
}

export interface EvidenceRecordResponse {
  evidence_id: string;
  profile_id: string;
  owner_id: string;
  attribute_path: string;
  claim: string;
  value: unknown;
  source_type: EvidenceSourceType;
  source_reference: string | null;
  supporting_excerpt: string | null;
  confidence: number;
  verification_status: EvidenceVerificationStatus;
  supersedes_evidence_id: string | null;
  resolution_note: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvidenceListResponse {
  profile_id: string;
  records: EvidenceRecordResponse[];
  conflicting_attribute_paths: string[];
}

export interface ProfileVersionResponse {
  version_id: string;
  profile_id: string;
  version_number: number;
  profile: CandidateProfileData;
  changed_attributes: string[];
  change_reason: string | null;
  created_by_source: string;
  created_at: string;
}

export interface ProfileVersionHistoryResponse {
  profile_id: string;
  versions: ProfileVersionResponse[];
}

export type SearchBreadth = "focused" | "balanced" | "expanded";
export type ExperienceFlexibility = "exact" | "adjacent_lower" | "entry_or_transition";
export type CompensationFlexibility = "non_negotiable_min" | "flexible_range" | "wider_exploration";
export type LocationStrategy =
  | "remote_only"
  | "remote_or_hybrid"
  | "open_to_onsite"
  | "geographic_restricted";
export type CareerDirection =
  | "target_roles_priority"
  | "include_adjacent_technical"
  | "explore_transferable";
export type TemporarySearchMode =
  | "none"
  | "return_to_employment"
  | "stepping_stone"
  | "temporary_broaden";
export type OpportunityCategory =
  | "strong_match"
  | "adjacent_opportunity"
  | "flexible_opportunity"
  | "stretch_opportunity"
  | "not_suitable";
export type DimensionStatus =
  | "matched"
  | "partial"
  | "unknown"
  | "mismatch"
  | "not_applicable";
export type FeedbackType =
  | "relevant"
  | "not_relevant"
  | "already_applied"
  | "not_interested"
  | "incorrectly_matched"
  | "save_for_later";

export interface HardConstraintFlags {
  enforce_work_arrangement: boolean;
  enforce_location: boolean;
  enforce_compensation_floor: boolean;
  enforce_employment_type: boolean;
  enforce_mandatory_licenses_or_clearances: boolean;
}

export interface StrategyCoreSettings {
  search_breadth: SearchBreadth;
  experience_flexibility: ExperienceFlexibility;
  compensation_flexibility: CompensationFlexibility;
  compensation_min_override: number | null;
  compensation_target_override: number | null;
  compensation_currency_override: string | null;
  location_strategy: LocationStrategy;
  allowed_locations: string[];
  career_direction: CareerDirection;
  hard_constraints: HardConstraintFlags;
}

export interface OpportunityStrategyInput extends StrategyCoreSettings {
  temporary_mode: TemporarySearchMode;
  temporary_mode_expires_at: string | null;
  temporary_mode_reason: string | null;
}

export interface OpportunityStrategyResponse extends OpportunityStrategyInput {
  strategy_id: string;
  profile_id: string;
  owner_id: string;
  version: number;
  previous_settings_snapshot: StrategyCoreSettings | null;
  created_at: string;
  updated_at: string;
}

export interface UpdateStrategyRequest {
  strategy: OpportunityStrategyInput;
  change_summary?: string | null;
}

export interface StrategyVersionResponse {
  version_id: string;
  strategy_id: string;
  profile_id: string;
  version: number;
  strategy_snapshot: Record<string, unknown>;
  change_summary: string;
  created_at: string;
}

export interface StrategyVersionHistoryResponse {
  profile_id: string;
  versions: StrategyVersionResponse[];
}

export interface SupportingEvidenceRef {
  evidence_id: string;
  attribute_path: string;
  claim: string;
  source_type: string;
  verification_status: string;
  relevance_note: string;
}

export interface EvaluationDimensionResult {
  dimension: string;
  status: DimensionStatus;
  score: number;
  weight: number;
  rationale: string;
  hard_constraint_failed: boolean;
  matched_items: string[];
  missing_items: string[];
}

export interface JobEvaluationResult {
  category: OpportunityCategory;
  composite_score: number;
  base_score: number;
  feedback_adjustment: number;
  category_rationale: string;
  why_it_matches: string[];
  supporting_evidence: SupportingEvidenceRef[];
  matching_responsibilities_and_projects: string[];
  missing_required_qualifications: string[];
  missing_preferred_qualifications: string[];
  trade_offs: string[];
  unverified_or_uncertain_requirements: string[];
  hard_constraint_failures: string[];
  dimensions: EvaluationDimensionResult[];
  evidence_ids_used: string[];
  candidate_context_fingerprint: string;
}

export interface OpportunityFeedbackResponse {
  feedback_id: string;
  owner_id: string;
  profile_id: string;
  job_id: string;
  feedback_type: FeedbackType;
  note: string | null;
  job_title_snapshot: string;
  employer_name_snapshot: string;
  is_active: boolean;
  reversed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface EvaluatedOpportunityResponse {
  evaluation_id: string;
  profile_id: string;
  job_id: string;
  strategy_id: string;
  profile_version: number;
  strategy_version: number;
  job_content_fingerprint: string;
  category: OpportunityCategory;
  composite_score: number;
  base_score: number;
  feedback_adjustment: number;
  is_stale: boolean;
  stale_reasons: string[];
  evaluated_at: string;
  updated_at: string;
  result: JobEvaluationResult;
  job: DiscoveredJobResponse;
  active_feedback: OpportunityFeedbackResponse[];
  feedback_history: OpportunityFeedbackResponse[];
}

export interface OpportunityListResponse {
  profile_id: string;
  strategy: OpportunityStrategyResponse;
  category_counts: Record<string, number>;
  stale_count: number;
  opportunities: EvaluatedOpportunityResponse[];
}

export interface BatchEvaluationResponse {
  profile_id: string;
  strategy_version: number;
  evaluated_count: number;
  skipped_fresh_count: number;
  category_counts: Record<string, number>;
  opportunities: EvaluatedOpportunityResponse[];
}

export interface FeedbackMutationResponse {
  feedback: OpportunityFeedbackResponse;
  opportunity: EvaluatedOpportunityResponse;
}

export interface FeedbackListResponse {
  profile_id: string;
  feedback: OpportunityFeedbackResponse[];
}

export type EmployerKind =
  | "direct_employer"
  | "recruitment_agency"
  | "staffing_intermediary"
  | "unknown";
export type IdentityResolutionStatus =
  | "resolved"
  | "ambiguous_review_required"
  | "unresolved";
export type AliasResolutionStatus = "confirmed" | "ambiguous" | "rejected";
export type EmployerSourceType =
  | "official_website"
  | "official_careers_page"
  | "official_ats_board"
  | "third_party_public"
  | "system_inferred";
export type EvidenceTrustStatus =
  | "verified_official"
  | "reported_third_party"
  | "system_inferred"
  | "conflicting"
  | "unknown";
export type VacancyVerificationStatus =
  | "verified"
  | "likely_valid"
  | "unverified"
  | "stale"
  | "expired"
  | "conflicting_information";
export type DuplicateRelationshipType =
  | "cross_platform_same_vacancy"
  | "reposted_new_identifier"
  | "updated_description_or_link"
  | "ambiguous_similar_distinct_role";
export type ResearchRunStatus = "succeeded" | "partial" | "failed" | "skipped_fresh";

export interface EmployerSummaryResponse {
  employer_id: string;
  owner_id: string;
  canonical_name: string;
  normalized_name: string;
  employer_kind: EmployerKind;
  official_website: string | null;
  official_domain: string | null;
  careers_page_url: string | null;
  identity_status: IdentityResolutionStatus;
  identity_confidence: number;
  industry: string | null;
  summary: string | null;
  products_services: string[];
  engineering_focus: string[];
  locations: string[];
  public_hiring_notes: string | null;
  last_researched_at: string | null;
  stale_after_hours: number;
  is_stale: boolean;
  ambiguous_alias_count: number;
  linked_job_count: number;
  created_at: string;
  updated_at: string;
}

export interface EmployerAliasResponse {
  alias_id: string;
  employer_id: string;
  alias_name: string;
  normalized_alias: string;
  alias_kind: string;
  source_id: string | null;
  board_identifier: string | null;
  domain: string | null;
  confidence: number;
  resolution_status: AliasResolutionStatus;
  rationale: string;
  created_at: string;
  updated_at: string;
}

export interface EmployerEvidenceResponse {
  evidence_id: string;
  employer_id: string;
  field_name: string;
  claim: string;
  value_text: string | null;
  source_url: string;
  source_type: EmployerSourceType;
  retrieved_at: string;
  excerpt: string | null;
  confidence: number;
  verification_status: EvidenceTrustStatus;
  created_at: string;
}

export interface EmployerSnapshotResponse {
  snapshot_id: string;
  employer_id: string;
  overview: string | null;
  official_website: string | null;
  industry: string | null;
  products_and_services: string[];
  engineering_and_tech: string[];
  documented_locations: string[];
  careers_page_url: string | null;
  public_hiring_info: string | null;
  conflicting_fields: string[];
  source_urls: string[];
  retrieved_at: string;
}

export interface EmployerResearchRunResponse {
  run_id: string;
  employer_id: string;
  status: ResearchRunStatus;
  providers_queried: string[];
  evidence_added: number;
  warnings: string[];
  error_code: string | null;
  error_message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface VacancyVerificationResponse {
  verification_id: string;
  job_id: string;
  employer_id: string | null;
  status: VacancyVerificationStatus;
  confidence: number;
  originates_from_official_source: boolean;
  application_url_valid: boolean | null;
  application_url_belongs_to_employer: boolean | null;
  recently_verified: boolean;
  multi_source_confirmed: boolean;
  source_conflict_detected: boolean;
  employer_identity_established: boolean;
  original_published_at: string | null;
  first_seen_at: string;
  last_verified_at: string;
  checks_performed: string[];
  conflicting_or_missing_notes: string[];
  rationale: string;
  verified_at: string;
}

export interface DuplicateRepostRelationResponse {
  relation_id: string;
  job_id: string;
  related_job_id: string;
  employer_id: string | null;
  relationship_type: DuplicateRelationshipType;
  confidence: number;
  auto_merged: boolean;
  rationale: string;
  detected_at: string;
}

export interface EmployerListResponse {
  employers: EmployerSummaryResponse[];
}

export interface ResolveEmployersResponse {
  employer_count: number;
  duplicate_relations_detected: number;
  employers: EmployerSummaryResponse[];
}

export interface EmployerDetailResponse {
  employer: EmployerSummaryResponse;
  aliases: EmployerAliasResponse[];
  evidence: EmployerEvidenceResponse[];
  latest_snapshot: EmployerSnapshotResponse | null;
  research_runs: EmployerResearchRunResponse[];
  linked_jobs: DiscoveredJobResponse[];
}

export interface JobCredibilityResponse {
  job: DiscoveredJobResponse;
  employer: EmployerSummaryResponse | null;
  employer_evidence: EmployerEvidenceResponse[];
  latest_verification: VacancyVerificationResponse;
  verification_history: VacancyVerificationResponse[];
  duplicate_relations: DuplicateRepostRelationResponse[];
}

export type PursuitClassification =
  | "high_priority"
  | "worth_exploring"
  | "strategic_opportunity"
  | "low_priority"
  | "do_not_pursue"
  | "insufficient_information";

export type RecommendedAction =
  | "investigate_employer"
  | "verify_vacancy"
  | "prepare_application"
  | "apply"
  | "save_for_later"
  | "monitor"
  | "skip";

export type DecisionDimensionStatus =
  | "strong"
  | "acceptable"
  | "caution"
  | "blocker"
  | "unknown";

export type DecisionFeedbackType =
  | "useful_recommendation"
  | "incorrect_prioritization"
  | "interested"
  | "not_interested"
  | "career_alignment_off"
  | "acceptable_tradeoff"
  | "unacceptable_tradeoff"
  | "wrong_next_action"
  | "accept_recommendation"
  | "dismiss_recommendation"
  | "save_for_later"
  | "already_applied";

export interface DecisionDimensionAssessment {
  dimension:
    | "candidate_alignment"
    | "opportunity_quality"
    | "candidate_strategy"
    | "career_value";
  status: DecisionDimensionStatus;
  score: number;
  weight: number;
  rationale: string;
  evidence_notes: string[];
}

export interface PriorityScoreBreakdown {
  candidate_alignment_score: number;
  opportunity_quality_score: number;
  candidate_strategy_score: number;
  career_value_score: number;
  uncertainty_penalty: number;
  feedback_adjustment: number;
  weighted_priority_score: number;
  weights: Record<string, number>;
  disclaimer: string;
}

export interface DecisionEvidenceRef {
  source_layer: "candidate" | "vacancy_verification" | "employer";
  record_id: string;
  summary: string;
  verification_status: string;
}

export interface OpportunityDecisionResult {
  pursuit_classification: PursuitClassification;
  recommended_action: RecommendedAction;
  priority_breakdown: PriorityScoreBreakdown;
  dimensions: DecisionDimensionAssessment[];
  why_it_matters: string[];
  supporting_reasons: string[];
  satisfied_requirements: string[];
  risks_and_uncertainties: string[];
  trade_offs: string[];
  skill_gaps: string[];
  missing_information: string[];
  career_value_notes: string[];
  evidence_references: DecisionEvidenceRef[];
  feedback_influence_notes: string[];
  decision_input_fingerprint: string;
}

export interface DecisionFeedbackResponse {
  feedback_id: string;
  owner_id: string;
  profile_id: string;
  job_id: string;
  decision_id: string | null;
  feedback_type: DecisionFeedbackType;
  corrected_classification: PursuitClassification | null;
  corrected_action: RecommendedAction | null;
  note: string | null;
  is_active: boolean;
  reversed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface OpportunityDecisionSummary {
  decision_id: string;
  profile_id: string;
  job_id: string;
  employer_id: string | null;
  profile_version: number;
  strategy_version: number;
  job_content_fingerprint: string;
  relevance_evaluation_id: string;
  relevance_updated_at: string;
  vacancy_verification_id: string;
  employer_snapshot_id: string | null;
  pursuit_classification: PursuitClassification;
  recommended_action: RecommendedAction;
  priority_score: number;
  is_stale: boolean;
  stale_reasons: string[];
  evaluated_at: string;
  updated_at: string;
  result: OpportunityDecisionResult;
  job: DiscoveredJobResponse;
  employer: EmployerSummaryResponse | null;
  verification: VacancyVerificationResponse;
  active_feedback: DecisionFeedbackResponse[];
  feedback_history: DecisionFeedbackResponse[];
}

export interface OpportunityDecisionHistoryResponse {
  history_id: string;
  decision_id: string;
  job_id: string;
  pursuit_classification: PursuitClassification;
  recommended_action: RecommendedAction;
  priority_score: number;
  change_reason: string;
  input_versions: Record<string, unknown>;
  result: OpportunityDecisionResult;
  created_at: string;
}

export interface DecisionListResponse {
  profile_id: string;
  classification_counts: Record<string, number>;
  action_counts: Record<string, number>;
  stale_count: number;
  decisions: OpportunityDecisionSummary[];
}

export interface DecisionBatchResponse {
  profile_id: string;
  evaluated_count: number;
  skipped_fresh_count: number;
  classification_counts: Record<string, number>;
  action_counts: Record<string, number>;
  decisions: OpportunityDecisionSummary[];
}

export interface DecisionDetailResponse {
  decision: OpportunityDecisionSummary;
  history: OpportunityDecisionHistoryResponse[];
}

export interface DecisionFeedbackMutationResponse {
  feedback: DecisionFeedbackResponse;
  decision: OpportunityDecisionSummary;
}

export type ApplicationPrepStatus =
  | "draft"
  | "preparing"
  | "ready_for_review"
  | "approved"
  | "exported"
  | "submitted_externally"
  | "archived";

export type ReviewDecisionStatus = "pending" | "accepted" | "rejected" | "edited";

export type ApplicationQuestionType =
  | "professional_introduction"
  | "relevant_experience"
  | "project_description"
  | "technical_skills"
  | "problem_solving"
  | "career_motivation"
  | "role_specific"
  | "compensation_and_availability";

export type ExportFormat = "pdf" | "docx" | "markdown";
export type GenerationMode = "local_deterministic" | "gemini_consented" | "candidate_edited";

export interface ClaimTraceRecord {
  claim_id: string;
  claim_text: string;
  source_attribute_path: string | null;
  source_evidence_id: string | null;
  evidence_verification_status: string;
  candidate_edited: boolean;
  review_decision: ReviewDecisionStatus;
  relevant_job_requirement: string | null;
  partial_support: boolean;
  validation_flags: string[];
}

export interface ProposedResumeChange {
  change_id: string;
  section: string;
  title: string;
  original_excerpt: string | null;
  proposed_excerpt: string;
  rationale: string;
  evidence_ids: string[];
  review_decision: ReviewDecisionStatus;
  warnings: string[];
}

export interface TailoredResumeVersionResponse {
  version_id: string;
  prep_id: string;
  version_number: number;
  generation_mode: GenerationMode;
  summary_text: string | null;
  rendered_text: string;
  proposed_changes: ProposedResumeChange[];
  claims: ClaimTraceRecord[];
  warnings: string[];
  review_status: ReviewDecisionStatus;
  created_at: string;
}

export interface CoverLetterVersionResponse {
  version_id: string;
  prep_id: string;
  version_number: number;
  generation_mode: GenerationMode;
  letter_text: string;
  claims: ClaimTraceRecord[];
  warnings: string[];
  candidate_edited: boolean;
  review_status: ReviewDecisionStatus;
  created_at: string;
}

export interface ApplicationQuestionResponse {
  question_id: string;
  prep_id: string;
  question_type: ApplicationQuestionType;
  question_prompt: string;
  answer_text: string;
  concise_alternative: string | null;
  claims: ClaimTraceRecord[];
  missing_information: string[];
  warnings: string[];
  candidate_edited: boolean;
  review_status: ReviewDecisionStatus;
  generation_mode: GenerationMode;
  created_at: string;
  updated_at: string;
}

export interface ApplicationExportResponse {
  export_id: string;
  prep_id: string;
  resume_version_id: string | null;
  cover_letter_version_id: string | null;
  export_format: ExportFormat;
  filename: string;
  content_sha256: string;
  byte_size: number;
  exported_at: string;
  document_id?: string | null;
}

export interface ApplicationPrepWorkspaceResponse {
  prep_id: string;
  owner_id: string;
  profile_id: string;
  job_id: string;
  employer_id: string | null;
  decision_id: string | null;
  status: ApplicationPrepStatus;
  original_resume_reference: string | null;
  original_resume_text: string | null;
  candidate_approved_at: string | null;
  submitted_confirmed_at: string | null;
  submission_note: string | null;
  created_at: string;
  updated_at: string;
  job: DiscoveredJobResponse;
  employer: EmployerSummaryResponse | null;
  verification: VacancyVerificationResponse;
  decision: {
    decision_id: string;
    pursuit_classification: PursuitClassification;
    recommended_action: RecommendedAction;
    priority_score: number;
  } | null;
  resume_versions: TailoredResumeVersionResponse[];
  cover_letter_versions: CoverLetterVersionResponse[];
  question_responses: ApplicationQuestionResponse[];
  exports: ApplicationExportResponse[];
}

export interface ApplicationPrepListResponse {
  profile_id: string;
  applications: ApplicationPrepWorkspaceResponse[];
}

export type InterviewPrepStatus = "active" | "in_progress" | "completed" | "archived";
export type InterviewTopicStatus = "pending" | "in_progress" | "completed" | "needs_review";
export type RequirementConfirmationStatus =
  | "confirmed_job_requirement"
  | "inferred_priority";
export type InterviewQuestionCategory =
  | "technical"
  | "behavioral"
  | "project_deep_dive"
  | "scenario"
  | "employer_insight";
export type InterviewQuestionOriginKind =
  | "verified_employer_provided"
  | "publicly_reported_experience"
  | "inferred_from_requirements"
  | "ai_generated_practice";
export type InsightSourceType =
  | "official_employer"
  | "third_party_public"
  | "anonymous_report"
  | "employer_intelligence_snapshot";
export type MockFocusArea =
  | "mixed"
  | "technical"
  | "behavioral"
  | "project_deep_dive"
  | "scenario"
  | "weak_areas";
export type MockSessionStatus = "in_progress" | "paused" | "completed";

export interface InterviewTopicItem {
  topic_id: string;
  title: string;
  category: InterviewQuestionCategory;
  priority: "high" | "medium" | "low";
  confirmation_status: RequirementConfirmationStatus;
  status: InterviewTopicStatus;
  attempts_count: number;
  weak_area: boolean;
  rationale: string;
  updated_at: string;
}

export interface InterviewPlanRequirementItem {
  label: string;
  confirmation_status: RequirementConfirmationStatus;
  source_excerpt: string | null;
  candidate_status: "supported" | "partial" | "missing" | "unverified_ai_only";
}

export interface CandidateAlignmentItem {
  kind: "skill" | "project" | "experience";
  title: string;
  attribute_path: string;
  evidence_ids: string[];
  verification_status: string;
  relevance_note: string;
  missing_ownership_details: string[];
}

export interface SkillGapItem {
  requirement: string;
  gap_kind: "missing_from_profile" | "unverified_ai_inferred" | "depth_or_recency_gap";
  priority: "high" | "medium" | "low";
  study_guidance: string;
  clarifying_question: string;
}

export interface EmployerKnowledgeItem {
  topic: string;
  summary: string;
  source_url: string | null;
  source_type: string;
  verification_status: string;
}

export interface InterviewerQuestionSuggestion {
  question: string;
  purpose: string;
  grounded_in: string;
}

export interface InterviewPreparationPlan {
  technical_requirements: InterviewPlanRequirementItem[];
  relevant_skills_and_projects: CandidateAlignmentItem[];
  behavioral_competencies: InterviewPlanRequirementItem[];
  role_responsibilities: string[];
  potential_skill_gaps: SkillGapItem[];
  employer_and_product_knowledge: EmployerKnowledgeItem[];
  questions_to_ask_interviewer: InterviewerQuestionSuggestion[];
  generated_mode: "local_deterministic" | "gemini_consented";
  epistemic_note: string;
}

export interface MockEvaluationDimension {
  score: number;
  max_score: number;
  assessable: boolean;
  rationale: string;
}

export interface MockAnswerEvaluation {
  relevance: MockEvaluationDimension;
  technical_correctness: MockEvaluationDimension;
  clarity: MockEvaluationDimension;
  evidence_and_examples: MockEvaluationDimension;
  reasoning_and_depth: MockEvaluationDimension;
  completeness: MockEvaluationDimension;
  overall_guidance: string;
  strengths: string[];
  suggested_improvements: string[];
  weak_areas: string[];
  follow_up_recommended: boolean;
  follow_up_reason: string | null;
  subjective_disclaimer: string;
}

export interface InterviewInsightResponse {
  insight_id: string;
  prep_id: string;
  employer_id: string | null;
  title: string;
  summary: string;
  source_url: string | null;
  published_or_retrieved_at: string;
  source_type: InsightSourceType;
  origin_kind: "verified_employer_provided" | "publicly_reported_experience";
  confidence: number;
  is_anecdotal: boolean;
  anecdote_notice: string;
  excerpt: string | null;
  created_at: string;
}

export interface InterviewQuestionResponse {
  question_id: string;
  prep_id: string;
  question_category: InterviewQuestionCategory;
  origin_kind: InterviewQuestionOriginKind;
  question_text: string;
  topic_id: string | null;
  rationale: string;
  evidence_ids: string[];
  source_attribute_paths: string[];
  missing_information: string[];
  follow_up_angles: string[];
  preparation_notes: string | null;
  clarification_note: string | null;
  is_attempted: boolean;
  confirmation_disclaimer: string;
  created_at: string;
  updated_at: string;
}

export interface InterviewMockTurnResponse {
  turn_id: string;
  session_id: string;
  prep_id: string;
  turn_number: number;
  question_id: string | null;
  question_category: InterviewQuestionCategory;
  origin_kind: InterviewQuestionOriginKind;
  question_text: string;
  is_follow_up: boolean;
  parent_turn_id: string | null;
  adaptation_reason: string | null;
  answer_text: string | null;
  evaluation: MockAnswerEvaluation | null;
  answered_at: string | null;
  created_at: string;
}

export interface InterviewMockSessionResponse {
  session_id: string;
  prep_id: string;
  focus_area: MockFocusArea;
  topic_id: string | null;
  status: MockSessionStatus;
  current_question_index: number;
  started_at: string;
  paused_at: string | null;
  completed_at: string | null;
  updated_at: string;
  turns: InterviewMockTurnResponse[];
}

export interface InterviewProgressSummary {
  questions_total: number;
  questions_attempted: number;
  completed_topics: number;
  pending_topics: number;
  weak_areas_count: number;
  total_mock_sessions: number;
  total_turns_answered: number;
}

export interface InterviewPrepWorkspaceResponse {
  prep_id: string;
  owner_id: string;
  profile_id: string;
  job_id: string;
  employer_id: string | null;
  decision_id: string | null;
  app_prep_id: string | null;
  status: InterviewPrepStatus;
  created_at: string;
  updated_at: string;
  job: DiscoveredJobResponse;
  employer: EmployerSummaryResponse | null;
  verification: VacancyVerificationResponse;
  decision: {
    decision_id: string;
    pursuit_classification: PursuitClassification;
    recommended_action: RecommendedAction;
    priority_score: number;
  } | null;
  plan: InterviewPreparationPlan;
  topics: InterviewTopicItem[];
  insights: InterviewInsightResponse[];
  questions: InterviewQuestionResponse[];
  mock_sessions: InterviewMockSessionResponse[];
  progress: InterviewProgressSummary;
}

export interface InterviewPrepListResponse {
  profile_id: string;
  interviews: InterviewPrepWorkspaceResponse[];
}

export interface LocalSessionStatusResponse {
  authenticated: boolean;
  status: "active" | "invalidated";
  storage: "os_keyring" | "in_memory" | "env";
  owner_partition: string;
  rotated: boolean;
  invalidated: boolean;
}

export interface TenantMembershipSummary {
  tenant_id: string;
  role: string;
  status: string;
}

export interface HostedSessionStatusResponse {
  auth_mode: "hosted_oidc";
  authenticated: boolean;
  user_id: string | null;
  tenant_id: string | null;
  role: string | null;
  primary_email: string | null;
  display_name: string | null;
  csrf_token: string | null;
  memberships: TenantMembershipSummary[];
  idle_expires_at: string | null;
  absolute_expires_at: string | null;
  rotated: boolean;
  switched: boolean;
}

export interface HostedLogoutResponse {
  authenticated: boolean;
  logged_out: boolean;
}

export type DocumentKind =
  | "resume_source"
  | "application_export_pdf"
  | "application_export_docx"
  | "application_export_markdown";

export type DocumentUploadState =
  | "pending_upload"
  | "uploaded"
  | "verified"
  | "processing"
  | "processed"
  | "failed"
  | "expired"
  | "deleted";

export type ObjectStorageProviderName =
  | "none"
  | "local_filesystem"
  | "vercel_blob";

export interface DocumentStorageCapabilitiesResponse {
  configured: boolean;
  presigned_supported: boolean;
  provider: ObjectStorageProviderName;
  max_upload_size_bytes: number;
}

export interface DocumentAssetResponse {
  document_id: string;
  profile_id: string | null;
  prep_id: string | null;
  document_kind: DocumentKind;
  upload_state: DocumentUploadState;
  content_type: string;
  original_filename: string;
  expected_size_bytes: number | null;
  actual_size_bytes: number | null;
  actual_sha256: string | null;
  character_count: number | null;
  page_count: number | null;
  extraction_status: string | null;
  warnings: string[];
  extraction_metadata: ResumeDocumentMetadata | null;
  error_code: string | null;
  error_message: string | null;
  upload_intent_expires_at: string | null;
  verified_at: string | null;
  processed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PresignedUploadInstruction {
  url: string;
  method: "PUT";
  headers: Record<string, string>;
  expires_in_seconds: number;
  max_size_bytes: number;
}

export interface DocumentUploadIntentResponse {
  document: DocumentAssetResponse;
  upload: PresignedUploadInstruction;
}

export interface CompleteDocumentUploadResponse {
  document: DocumentAssetResponse;
  extraction: ResumeExtractionResponse | null;
}

export interface DocumentListResponse {
  documents: DocumentAssetResponse[];
}

export interface DocumentDownloadUrlResponse {
  document_id: string;
  filename: string;
  content_type: string;
  download_url: string;
  method: "GET";
  headers: Record<string, string>;
  expires_in_seconds: number;
}

export interface DocumentCleanupResponse {
  expired_intents: number;
  cleaned_staging_objects: number;
  cleaned_ephemeral_downloads: number;
  cleaned_deleted_objects: number;
}

export type ConsentPurpose =
  | "resume_profile_extraction"
  | "application_tailoring"
  | "interview_preparation";

export type PermittedAIOperation =
  | "extract_resume_suggestions"
  | "generate_application_drafts"
  | "generate_interview_practice";

export type ConsentDataCategory =
  | "sanitized_resume_text"
  | "target_role_titles"
  | "verified_profile_highlights"
  | "experience_and_project_summaries"
  | "job_posting_context"
  | "employer_public_summary";

export type ConsentGrantStatus =
  | "active"
  | "revoked"
  | "expired"
  | "superseded";

export type ConsentAuditEventType =
  | "granted"
  | "revoked"
  | "superseded"
  | "expired"
  | "transmission_authorized"
  | "transmission_blocked";

export type ConsentAuditDecision =
  | "allowed"
  | "denied"
  | "lifecycle_change";

export interface ConsentCategoryOption {
  category: ConsentDataCategory;
  label: string;
  is_default: boolean;
}

export interface ConsentPurposeCatalogItem {
  consent_purpose: ConsentPurpose;
  permitted_operation: PermittedAIOperation;
  title: string;
  summary: string;
  destination: string;
  allowed_categories: ConsentCategoryOption[];
  supports_document_content: boolean;
  requires_document_content: boolean;
  policy_version: string;
  sample_disclosure_text: string;
}

export interface ConsentPolicyCatalogResponse {
  durable_enforcement_enabled: boolean;
  policy_version: string;
  purposes: ConsentPurposeCatalogItem[];
}

export interface AIConsentGrantResponse {
  grant_id: string;
  consent_purpose: ConsentPurpose;
  permitted_operation: PermittedAIOperation;
  provider: "gemini";
  model_tiers: GeminiModelTier[];
  allowed_model_ids: string[];
  data_categories: ConsentDataCategory[];
  include_document_content: boolean;
  status: ConsentGrantStatus;
  policy_version: string;
  disclosure_text: string;
  disclosure_sha256: string;
  grant_note: string | null;
  revocation_reason: string | null;
  superseded_by_grant_id: string | null;
  granted_by_actor_id: string | null;
  revoked_by_actor_id: string | null;
  created_at: string;
  effective_at: string;
  expires_at: string | null;
  revoked_at: string | null;
  superseded_at: string | null;
  updated_at: string;
}

export interface ConsentGrantListResponse {
  durable_enforcement_enabled: boolean;
  grants: AIConsentGrantResponse[];
}

export interface GrantConsentResponse {
  grant: AIConsentGrantResponse;
  superseded_grant: AIConsentGrantResponse | null;
}

export interface AIConsentEventResponse {
  event_id: string;
  grant_id: string | null;
  consent_purpose: ConsentPurpose;
  permitted_operation: string;
  event_type: ConsentAuditEventType;
  provider: string;
  model_tier: string | null;
  model_id: string | null;
  data_categories: string[];
  include_document_content: boolean;
  decision: ConsentAuditDecision;
  reason_code: string | null;
  actor_id: string | null;
  request_id: string | null;
  policy_version: string | null;
  created_at: string;
}

export interface ConsentEventListResponse {
  events: AIConsentEventResponse[];
}

export interface ConsentCheckResponse {
  satisfied: boolean;
  mode_enforced: boolean;
  durable_enforcement_enabled: boolean;
  consent_purpose: ConsentPurpose;
  permitted_operation: PermittedAIOperation;
  provider: "gemini";
  reason_code: string | null;
  reason_message: string | null;
  missing_categories: ConsentDataCategory[];
  active_grant: AIConsentGrantResponse | null;
}

export type WorkflowKind =
  | "discovery_crawl_pipeline"
  | "post_discovery_pipeline"
  | "action_queue_refresh"
  | "opportunity_refresh"
  | "scheduled_discovery_tick"
  | "account_deletion"
  | "maintenance_cleanup";

export type WorkflowTriggerType = "manual" | "scheduled" | "cron" | "system_recovery";

export type WorkflowStatus =
  | "pending"
  | "running"
  | "retrying"
  | "completed"
  | "failed"
  | "dead_lettered"
  | "cancelled";

export type WorkflowStepStatus =
  | "pending"
  | "running"
  | "completed"
  | "skipped"
  | "failed"
  | "cancelled";

export interface WorkflowStepResponse {
  step_id: string;
  workflow_id: string;
  step_name: string;
  step_order: number;
  status: WorkflowStepStatus;
  attempt_count: number;
  last_error_category: string | null;
  last_error_message: string | null;
  output_summary: Record<string, unknown>;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface WorkflowRunResponse {
  workflow_id: string;
  owner_id: string;
  profile_id: string | null;
  workflow_kind: WorkflowKind;
  idempotency_key: string;
  trigger_type: WorkflowTriggerType;
  status: WorkflowStatus;
  current_step: string | null;
  attempt_count: number;
  max_attempts: number;
  next_retry_at: string | null;
  lease_expires_at: string | null;
  heartbeat_at: string | null;
  last_error_category: string | null;
  last_error_message: string | null;
  input_refs: Record<string, unknown>;
  result_summary: Record<string, unknown>;
  cancel_requested: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
  steps: WorkflowStepResponse[];
  deduplicated: boolean;
}

export interface WorkflowListResponse {
  workflows: WorkflowRunResponse[];
}

export interface EnqueueDiscoveryWorkflowRequest {
  source_id: string;
  idempotency_key?: string | null;
  execute_now?: boolean;
}

export interface AccountDeleteRequest {
  confirmation: string;
}

export interface AccountDeletionStatusResponse {
  deletion_id: string;
  status: string;
  workflow_id: string | null;
  keys_revoked_count: number;
  objects_deleted_count: number;
  pending_objects_count: number;
  records_purged: boolean;
  last_error_category: string | null;
  last_error_message: string | null;
  requested_at: string;
  completed_at: string | null;
  updated_at: string;
  backup_retention_disclosure: string;
  shared_catalog_preserved: boolean;
}
