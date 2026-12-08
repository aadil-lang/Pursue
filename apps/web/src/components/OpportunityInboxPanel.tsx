"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  DecisionDetailResponse,
  DecisionListResponse,
  EvaluatedOpportunityResponse,
  FeedbackType,
  JobCredibilityResponse,
  OpportunityCategory,
  OpportunityListResponse,
  PursuitClassification,
  VacancyVerificationStatus,
  WorkArrangement,
} from "@pursue/contracts";
import {
  ApiClientError,
  evaluateOpportunitiesBatch,
  getDecisionDetail,
  getJobCredibility,
  getOpportunityDetail,
  listOpportunities,
  listPrioritizedDecisions,
  recordOpportunityFeedback,
  researchEmployer,
  reverseOpportunityFeedback,
  verifyJobVacancy,
} from "@/lib/api-client";
import {
  DEFAULT_INBOX_FILTERS,
  extractAvailableFilterOptions,
  filterAndSortInbox,
  hydrateInboxWithDecisions,
  type ClassificationFilterMode,
  type ExperienceFilterMode,
  type FreshnessFilterMode,
  type InboxFilterState,
  type InboxSortKey,
  type VerificationFilterMode,
} from "@/lib/opportunity-helpers";

interface OpportunityInboxPanelProps {
  profileId: string;
  refreshToken: number;
  isHostedMode?: boolean;
  compareJobIds?: string[];
  onToggleCompare?: (jobId: string) => void;
}

const CATEGORY_LABELS: Record<OpportunityCategory, string> = {
  strong_match: "Strong Match",
  adjacent_opportunity: "Adjacent Opportunity",
  flexible_opportunity: "Flexible Opportunity",
  stretch_opportunity: "Stretch Opportunity",
  not_suitable: "Not Suitable",
};

const CATEGORY_BADGE_CLASS: Record<OpportunityCategory, string> = {
  strong_match: "badge--ok",
  adjacent_opportunity: "badge--info",
  flexible_opportunity: "badge--warn",
  stretch_opportunity: "badge--neutral",
  not_suitable: "badge--err",
};

const CLASSIFICATION_BADGE_CLASS: Record<PursuitClassification, string> = {
  high_priority: "badge--ok",
  strategic_opportunity: "badge--info",
  worth_exploring: "badge--info",
  insufficient_information: "badge--warn",
  low_priority: "badge--neutral",
  do_not_pursue: "badge--err",
};

const VERIFICATION_BADGE_CLASS: Record<VacancyVerificationStatus, string> = {
  verified: "badge--ok",
  likely_valid: "badge--info",
  unverified: "badge--neutral",
  stale: "badge--warn",
  expired: "badge--err",
  conflicting_information: "badge--err",
};

const FEEDBACK_ACTIONS: { type: FeedbackType; label: string; hint: string }[] = [
  { type: "relevant", label: "Relevant (+)", hint: "Signals positive fit" },
  { type: "save_for_later", label: "Save for Later", hint: "Bookmarks role cleanly" },
  { type: "already_applied", label: "Already Applied", hint: "Marks application submitted" },
  { type: "not_interested", label: "Not Interested (-)", hint: "Lowers ranking softly" },
  { type: "not_relevant", label: "Not Relevant (-)", hint: "Signals weak alignment" },
  { type: "incorrectly_matched", label: "Incorrectly Matched", hint: "Flags mismatch" },
];

export function OpportunityInboxPanel({
  profileId,
  refreshToken,
  isHostedMode = false,
  compareJobIds = [],
  onToggleCompare,
}: OpportunityInboxPanelProps) {
  const [filters, setFilters] = useState<InboxFilterState>(DEFAULT_INBOX_FILTERS);
  const [sortBy, setSortBy] = useState<InboxSortKey>("priority_desc");

  const [data, setData] = useState<OpportunityListResponse | null>(null);
  const [decisions, setDecisions] = useState<DecisionListResponse | null>(null);
  const [selected, setSelected] = useState<EvaluatedOpportunityResponse | null>(null);
  const [selectedDecision, setSelectedDecision] = useState<DecisionDetailResponse | null>(null);
  const [credibility, setCredibility] = useState<JobCredibilityResponse | null>(null);
  const [credibilityBusy, setCredibilityBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [evaluating, setEvaluating] = useState(false);
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackNote, setFeedbackNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadOpportunities = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [oppRes, decRes] = await Promise.all([
          listOpportunities(profileId, { includeUnsuitable: true }, signal),
          listPrioritizedDecisions(profileId, { includeDoNotPursue: true }, signal).catch(
            () => null,
          ),
        ]);
        setData(oppRes);
        setDecisions(decRes);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load evaluated opportunities.",
        );
      } finally {
        setLoading(false);
      }
    },
    [profileId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadOpportunities(controller.signal);
    return () => controller.abort();
  }, [loadOpportunities, refreshToken]);

  async function handleEvaluate(staleOnly: boolean) {
    setEvaluating(true);
    setError(null);
    setBanner(null);
    try {
      const summary = await evaluateOpportunitiesBatch(profileId, { staleOnly });
      setBanner(
        `Evaluated ${summary.evaluated_count} job(s) (skipped ${summary.skipped_fresh_count} fresh) using Strategy v${summary.strategy_version}.`,
      );
      await loadOpportunities();
      if (selected) {
        try {
          const [refreshed, refDec] = await Promise.all([
            getOpportunityDetail(profileId, selected.job_id),
            getDecisionDetail(profileId, selected.job_id).catch(() => null),
          ]);
          setSelected(refreshed);
          setSelectedDecision(refDec);
        } catch {
          // Ignore if detail no longer available
        }
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to run job evaluation.",
      );
    } finally {
      setEvaluating(false);
    }
  }

  async function handleInspect(jobId: string) {
    setError(null);
    setCredibility(null);
    setSelectedDecision(null);
    try {
      const [detail, cred, decDetail] = await Promise.all([
        getOpportunityDetail(profileId, jobId),
        getJobCredibility(jobId).catch(() => null),
        getDecisionDetail(profileId, jobId).catch(() => null),
      ]);
      setSelected(detail);
      setCredibility(cred);
      setSelectedDecision(decDetail);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to load opportunity explanation detail.",
      );
    }
  }

  async function handleVerifyVacancy(jobId: string) {
    setCredibilityBusy(true);
    setError(null);
    try {
      const updated = await verifyJobVacancy(jobId, true);
      setCredibility(updated);
      setBanner(
        `Vacancy verification status updated: ${updated.latest_verification.status.replaceAll("_", " ")}.`,
      );
      await loadOpportunities();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to verify vacancy.",
      );
    } finally {
      setCredibilityBusy(false);
    }
  }

  async function handleResearchEmployerForJob(employerId: string, jobId: string) {
    setCredibilityBusy(true);
    setError(null);
    try {
      await researchEmployer(employerId, { forceRefresh: true });
      const cred = await getJobCredibility(jobId);
      setCredibility(cred);
      setBanner("Refreshed public employer intelligence from permitted sources.");
      await loadOpportunities();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to research employer.",
      );
    } finally {
      setCredibilityBusy(false);
    }
  }

  async function handleRecordFeedback(jobId: string, feedbackType: FeedbackType) {
    setFeedbackBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await recordOpportunityFeedback(profileId, jobId, {
        feedback_type: feedbackType,
        note: feedbackNote.trim() || null,
      });
      setFeedbackNote("");
      setSelected(res.opportunity);
      setBanner(
        `Recorded reversible feedback '${feedbackType.replaceAll("_", " ")}' for ${res.opportunity.job.title}.`,
      );
      await loadOpportunities();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to record feedback.",
      );
    } finally {
      setFeedbackBusy(false);
    }
  }

  async function handleReverseFeedback(feedbackId: string) {
    setFeedbackBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await reverseOpportunityFeedback(profileId, feedbackId);
      setSelected(res.opportunity);
      setBanner("Reversed feedback and recalculated ranking.");
      await loadOpportunities();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to reverse feedback.",
      );
    } finally {
      setFeedbackBusy(false);
    }
  }

  const hydratedItems = useMemo(
    () => hydrateInboxWithDecisions(data?.opportunities ?? [], decisions),
    [data?.opportunities, decisions],
  );
  const availableOptions = useMemo(
    () => extractAvailableFilterOptions(data?.opportunities ?? []),
    [data?.opportunities],
  );
  const visibleItems = useMemo(
    () => filterAndSortInbox(hydratedItems, filters, sortBy),
    [filters, hydratedItems, sortBy],
  );

  const counts = data?.category_counts ?? {};
  const hasActiveFilter =
    filters.query !== "" ||
    filters.classification !== "all" ||
    filters.workArrangement !== "all" ||
    filters.location !== "all" ||
    filters.employmentType !== "all" ||
    filters.experience !== "all" ||
    filters.verification !== "all" ||
    filters.freshness !== "all";

  return (
    <div className="stack">
      <section className="card" aria-labelledby="inbox-heading">
        <div className="card__header">
          <div>
            <h2 id="inbox-heading" className="card__title">
              Candidate-Aware Opportunity Inbox
            </h2>
            <p className="card__subtitle">
              {isHostedMode
                ? "Deterministic evaluations run inside your isolated workspace using encrypted profile evidence, Opportunity Strategy, and shared job records."
                : "Deterministic evaluations execute strictly locally using your encrypted profile evidence, Opportunity Strategy, and discovered job records."}{" "}
              Unsuitable roles stay separated unless explicitly requested.
            </p>
          </div>
          <div className="card__actions">
            <button
              type="button"
              className="button"
              onClick={() => void handleEvaluate(false)}
              disabled={evaluating}
            >
              {evaluating ? "Evaluating..." : "Evaluate All Jobs"}
            </button>
            {data && data.stale_count > 0 && (
              <button
                type="button"
                className="button button--secondary"
                onClick={() => void handleEvaluate(true)}
                disabled={evaluating}
              >
                Re-evaluate {data.stale_count} Stale
              </button>
            )}
          </div>
        </div>

        {error && (
          <div className="alert" role="alert">
            <p className="alert__body">{error}</p>
          </div>
        )}

        {banner && (
          <div className="save-banner" role="status">
            <p>{banner}</p>
          </div>
        )}

        {data && (
          <div className="stat-grid">
            <div className="stat-box">
              <span className="stat-box__label">Strong Matches</span>
              <strong className="stat-box__value">{counts.strong_match ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Adjacent</span>
              <strong className="stat-box__value">{counts.adjacent_opportunity ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Flexible</span>
              <strong className="stat-box__value">{counts.flexible_opportunity ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Stretch</span>
              <strong className="stat-box__value">{counts.stretch_opportunity ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Separated Unsuitable</span>
              <strong className="stat-box__value">{counts.not_suitable ?? 0}</strong>
            </div>
          </div>
        )}

        {/* Primary Relevance Category Strip */}
        <div className="tabs status-note" role="tablist" aria-label="Opportunity category filter">
          <button
            type="button"
            role="tab"
            aria-selected={filters.category === "recommended"}
            className={`tab ${filters.category === "recommended" ? "tab--active" : ""}`}
            onClick={() => setFilters((prev) => ({ ...prev, category: "recommended" }))}
          >
            Recommended Feed
          </button>
          {(
            [
              "strong_match",
              "adjacent_opportunity",
              "flexible_opportunity",
              "stretch_opportunity",
              "not_suitable",
            ] as OpportunityCategory[]
          ).map((cat) => (
            <button
              key={cat}
              type="button"
              role="tab"
              aria-selected={filters.category === cat}
              className={`tab ${filters.category === cat ? "tab--active" : ""}`}
              onClick={() => setFilters((prev) => ({ ...prev, category: cat }))}
            >
              {CATEGORY_LABELS[cat]} ({counts[cat] ?? 0})
            </button>
          ))}
        </div>

        {/* Multi-Dimensional Search, Filter & Sort Controls (Real Contract Fields Only) */}
        <div className="inbox-filters status-note" role="search" aria-label="Filter and sort opportunities">
          <label className="field">
            <span className="field__label">Search Roles, Employers &amp; Skills</span>
            <input
              type="search"
              className="input"
              value={filters.query}
              onChange={(e) => setFilters((prev) => ({ ...prev, query: e.target.value }))}
              placeholder="Title, employer, skill, location..."
            />
          </label>

          <label className="field">
            <span className="field__label">Decision Classification</span>
            <select
              className="input"
              value={filters.classification}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  classification: e.target.value as ClassificationFilterMode,
                }))
              }
            >
              <option value="all">All Decisions</option>
              <option value="high_priority">High Priority</option>
              <option value="strategic_opportunity">Strategic Opportunity</option>
              <option value="worth_exploring">Worth Exploring</option>
              <option value="insufficient_information">Insufficient Info</option>
              <option value="low_priority">Low Priority</option>
              <option value="do_not_pursue">Do Not Pursue</option>
              <option value="not_decided">Not Prioritized Yet</option>
            </select>
          </label>

          <label className="field">
            <span className="field__label">Work Arrangement</span>
            <select
              className="input"
              value={filters.workArrangement}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  workArrangement: e.target.value as "all" | WorkArrangement,
                }))
              }
            >
              <option value="all">All Arrangements</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">Onsite</option>
              <option value="unknown">Unknown / Unspecified</option>
            </select>
          </label>

          <label className="field">
            <span className="field__label">Location</span>
            <select
              className="input"
              value={filters.location}
              onChange={(e) => setFilters((prev) => ({ ...prev, location: e.target.value }))}
            >
              <option value="all">All Locations</option>
              {availableOptions.locations.map((loc) => (
                <option key={loc} value={loc}>
                  {loc}
                </option>
              ))}
              {availableOptions.hasUnspecifiedLocation && (
                <option value="__unspecified__">Location Not Listed</option>
              )}
            </select>
          </label>

          <label className="field">
            <span className="field__label">Employment Type</span>
            <select
              className="input"
              value={filters.employmentType}
              onChange={(e) =>
                setFilters((prev) => ({ ...prev, employmentType: e.target.value }))
              }
            >
              <option value="all">All Types</option>
              {availableOptions.employmentTypes.map((et) => (
                <option key={et} value={et}>
                  {et.replaceAll("_", " ")}
                </option>
              ))}
              {availableOptions.hasUnspecifiedEmploymentType && (
                <option value="__unspecified__">Not Specified</option>
              )}
            </select>
          </label>

          <label className="field">
            <span className="field__label">Experience Requirement</span>
            <select
              className="input"
              value={filters.experience}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  experience: e.target.value as ExperienceFilterMode,
                }))
              }
            >
              <option value="all">All Listings</option>
              <option value="specified">Experience Explicitly Stated</option>
              <option value="unspecified">Experience Not Specified</option>
            </select>
          </label>

          <label className="field">
            <span className="field__label">Vacancy Verification</span>
            <select
              className="input"
              value={filters.verification}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  verification: e.target.value as VerificationFilterMode,
                }))
              }
            >
              <option value="all">All Verification States</option>
              <option value="verified">Verified</option>
              <option value="likely_valid">Likely Valid</option>
              <option value="unverified">Unverified</option>
              <option value="stale">Stale Verification</option>
              <option value="expired">Expired</option>
              <option value="conflicting_information">Conflicting Information</option>
              <option value="not_verified">Not Evaluated Yet</option>
            </select>
          </label>

          <label className="field">
            <span className="field__label">Freshness &amp; Listing State</span>
            <select
              className="input"
              value={filters.freshness}
              onChange={(e) =>
                setFilters((prev) => ({
                  ...prev,
                  freshness: e.target.value as FreshnessFilterMode,
                }))
              }
            >
              <option value="all">All States</option>
              <option value="fresh">Fresh Evaluations Only</option>
              <option value="stale">Stale Evaluations Only</option>
              <option value="active">Listing Active</option>
              <option value="updated">Listing Updated</option>
              <option value="reposted">Listing Reposted</option>
              <option value="expired">Listing Expired</option>
            </select>
          </label>

          <label className="field">
            <span className="field__label">Sort Order</span>
            <select
              className="input"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as InboxSortKey)}
            >
              <option value="priority_desc">Priority Score (Highest)</option>
              <option value="relevance_desc">Relevance Fit (Highest)</option>
              <option value="recent_desc">Most Recently Published / Seen</option>
              <option value="verified_desc">Most Recently Verified</option>
              <option value="title_asc">Role Title (A–Z)</option>
            </select>
          </label>
        </div>

        <div className="inbox-results-bar status-note">
          <span className="muted">
            Showing <strong>{visibleItems.length}</strong> of{" "}
            <strong>{hydratedItems.length}</strong> evaluated{" "}
            {hydratedItems.length === 1 ? "opportunity" : "opportunities"}
          </span>
          {hasActiveFilter && (
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={() => setFilters(DEFAULT_INBOX_FILTERS)}
            >
              Reset Filters
            </button>
          )}
        </div>

        {loading && <p className="muted status-note">Loading evaluations...</p>}

        {!loading && data && hydratedItems.length === 0 && (
          <p className="muted status-note">
            No opportunities evaluated yet. Add sources in{" "}
            <strong>Discovery Sources</strong> and click <strong>Evaluate All Jobs</strong>.
          </p>
        )}

        {!loading && hydratedItems.length > 0 && visibleItems.length === 0 && (
          <div className="warning-box status-note">
            <p className="warning-box__title">No opportunities match your active filters</p>
            <p className="muted">
              Try clearing search keywords or relaxing verification, arrangement, or classification
              filters.
            </p>
          </div>
        )}

        {!loading && visibleItems.length > 0 && (
          <div className="stack status-note">
            {visibleItems.map(({ opportunity: opp, decision }) => {
              const isCompared = compareJobIds.includes(opp.job_id);
              const uncertaintyCount =
                opp.result.missing_required_qualifications.length +
                opp.result.unverified_or_uncertain_requirements.length;
              const aiEvidenceCount = opp.result.supporting_evidence.filter(
                (ev) => ev.source_type === "ai_inferred",
              ).length;

              return (
                <article key={opp.evaluation_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <div>
                      <strong>{opp.job.title}</strong> —{" "}
                      {decision?.employer?.canonical_name ?? opp.job.employer_name}
                      {decision?.employer &&
                        decision.employer.employer_kind !== "direct_employer" && (
                          <span className="muted">
                            {" "}
                            ({decision.employer.employer_kind.replaceAll("_", " ")})
                          </span>
                        )}
                      <div className="muted">
                        {opp.job.work_arrangement.replaceAll("_", " ")}
                        {opp.job.location ? ` · ${opp.job.location}` : " · Location unspecified"}
                        {opp.job.employment_type
                          ? ` · ${opp.job.employment_type.replaceAll("_", " ")}`
                          : ""}
                        {opp.job.experience_requirements
                          ? ` · Exp: ${opp.job.experience_requirements}`
                          : " · Exp unspecified"}
                        {opp.job.compensation?.summary ? ` · ${opp.job.compensation.summary}` : ""}
                        {` · Source: ${opp.job.source_kind}`}
                      </div>
                    </div>

                    <div className="opportunity-badges">
                      <span className={`badge ${CATEGORY_BADGE_CLASS[opp.category]}`}>
                        {CATEGORY_LABELS[opp.category]} ({opp.composite_score.toFixed(1)})
                      </span>
                      {decision && (
                        <span
                          className={`badge ${CLASSIFICATION_BADGE_CLASS[decision.pursuit_classification]}`}
                        >
                          {decision.pursuit_classification.replaceAll("_", " ")}
                        </span>
                      )}
                      {decision && (
                        <span
                          className={`badge ${VERIFICATION_BADGE_CLASS[decision.verification.status]}`}
                        >
                          Vacancy: {decision.verification.status.replaceAll("_", " ")}
                        </span>
                      )}
                      {opp.job.status !== "active" && (
                        <span className="badge badge--warn">Listing {opp.job.status}</span>
                      )}
                      {(opp.is_stale || decision?.is_stale) && (
                        <span className="badge badge--warn">Eval Stale</span>
                      )}
                    </div>
                  </div>

                  <p className="muted">{opp.result.category_rationale}</p>

                  {opp.result.why_it_matches.length > 0 && (
                    <p>
                      <strong>Alignment signals:</strong>{" "}
                      {opp.result.why_it_matches.slice(0, 2).join(" · ")}
                    </p>
                  )}

                  {(uncertaintyCount > 0 || opp.result.hard_constraint_failures.length > 0) && (
                    <p className="muted">
                      <strong>Gaps &amp; uncertainty:</strong>{" "}
                      {opp.result.hard_constraint_failures.length > 0
                        ? `${opp.result.hard_constraint_failures.length} hard-constraint failure(s) · `
                        : ""}
                      {opp.result.missing_required_qualifications.length} missing required ·{" "}
                      {opp.result.unverified_or_uncertain_requirements.length} unverified/uncertain
                      {aiEvidenceCount > 0
                        ? ` · ${aiEvidenceCount} AI-inferred evidence ref(s)`
                        : ""}
                    </p>
                  )}

                  {opp.active_feedback.length > 0 && (
                    <div className="opportunity-badges">
                      {opp.active_feedback.map((fb) => (
                        <span key={fb.feedback_id} className="badge badge--info">
                          Feedback: {fb.feedback_type.replaceAll("_", " ")}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="card__actions">
                    <button
                      type="button"
                      className="button button--secondary"
                      onClick={() => void handleInspect(opp.job_id)}
                    >
                      Inspect Reasoning &amp; Verification
                    </button>
                    {onToggleCompare && (
                      <button
                        type="button"
                        className={`button button--sm ${
                          isCompared ? "button" : "button--secondary"
                        }`}
                        aria-pressed={isCompared}
                        onClick={() => onToggleCompare(opp.job_id)}
                      >
                        {isCompared ? "Comparing ✓" : "+ Compare"}
                      </button>
                    )}
                    <Link
                      href={`/applications?jobId=${encodeURIComponent(opp.job_id)}`}
                      className="button button--secondary"
                    >
                      Prepare Application &rarr;
                    </Link>
                    <Link
                      href={`/interviews?jobId=${encodeURIComponent(opp.job_id)}`}
                      className="button button--secondary"
                    >
                      Interview Prep &rarr;
                    </Link>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {selected && (
        <section className="card" aria-labelledby="opportunity-detail-heading">
          <div className="card__header">
            <div>
              <h3 id="opportunity-detail-heading" className="card__title">
                {selected.job.title} —{" "}
                {selectedDecision?.decision.employer?.canonical_name ?? selected.job.employer_name}
              </h3>
              <p className="card__subtitle">
                Deterministic Relevance Evaluation · Source: {selected.job.source_kind} · Profile v
                {selected.profile_version} · Strategy v{selected.strategy_version}
              </p>
            </div>
            <div className="opportunity-badges">
              <span className={`badge ${CATEGORY_BADGE_CLASS[selected.category]}`}>
                {CATEGORY_LABELS[selected.category]}
              </span>
              <span className="badge badge--neutral">
                Score {selected.composite_score.toFixed(1)} (Base {selected.base_score.toFixed(1)},
                Feedback {selected.feedback_adjustment >= 0 ? "+" : ""}
                {selected.feedback_adjustment.toFixed(1)})
              </span>
              {selectedDecision && (
                <span
                  className={`badge ${CLASSIFICATION_BADGE_CLASS[selectedDecision.decision.pursuit_classification]}`}
                >
                  Decision:{" "}
                  {selectedDecision.decision.pursuit_classification.replaceAll("_", " ")} (
                  {selectedDecision.decision.recommended_action.replaceAll("_", " ")})
                </span>
              )}
            </div>
          </div>

          {selected.is_stale && (
            <div className="warning-box">
              <p className="warning-box__title">Evaluation Needs Refresh (Stale)</p>
              <ul className="warning-box__list">
                {selected.stale_reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="stack">
            <div className="excerpt" role="note">
              <strong>Evaluation Transparency:</strong> Alignment and dimension scores are computed
              by the deterministic rules engine from verified profile attributes, stated job text,
              and public verification records. Any <code>ai_inferred</code> or{" "}
              <code>unverified</code> evidence items below are labeled explicitly so certainty is
              never overstated.
            </div>

            {selectedDecision && (
              <div className="subform">
                <div className="card__header">
                  <h4>Decision Synthesis &amp; Recommended Next Action</h4>
                  <span className="badge badge--info">
                    Next: {selectedDecision.decision.recommended_action.replaceAll("_", " ")} (Priority{" "}
                    {selectedDecision.decision.priority_score.toFixed(1)})
                  </span>
                </div>
                <p className="muted">
                  {selectedDecision.decision.result.priority_breakdown.disclaimer}
                </p>
                {selectedDecision.decision.result.why_it_matters.length > 0 && (
                  <ul className="principles">
                    {selectedDecision.decision.result.why_it_matters.map((m, idx) => (
                      <li key={idx}>{m}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            <div>
              <h4>Match Rationale</h4>
              <p>{selected.result.category_rationale}</p>
              {selected.result.why_it_matches.length > 0 && (
                <ul className="principles">
                  {selected.result.why_it_matches.map((line, idx) => (
                    <li key={idx}>{line}</li>
                  ))}
                </ul>
              )}
            </div>

            {selected.result.hard_constraint_failures.length > 0 && (
              <div className="alert">
                <p className="alert__title">Hard Constraint Failures</p>
                <ul className="warning-box__list">
                  {selected.result.hard_constraint_failures.map((f, idx) => (
                    <li key={idx}>{f}</li>
                  ))}
                </ul>
              </div>
            )}

            {selected.result.supporting_evidence.length > 0 && (
              <div>
                <h4>Supporting Candidate Evidence &amp; Origin</h4>
                <div className="stack">
                  {selected.result.supporting_evidence.map((ev) => {
                    const isAi = ev.source_type === "ai_inferred";
                    const isConfirmed = ev.verification_status === "confirmed";
                    return (
                      <div key={ev.evidence_id} className="evidence-card">
                        <div className="evidence-card__top">
                          <strong>{ev.claim}</strong>
                          <div className="opportunity-badges">
                            <span
                              className={`badge ${
                                isAi ? "badge--warn" : isConfirmed ? "badge--ok" : "badge--info"
                              }`}
                            >
                              {isAi ? "AI-Inferred (Verify)" : ev.source_type.replaceAll("_", " ")}
                            </span>
                            <span className="badge badge--neutral">{ev.verification_status}</span>
                          </div>
                        </div>
                        <p className="muted">
                          {ev.relevance_note} ({ev.attribute_path} · {ev.evidence_id})
                        </p>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {selected.result.matching_responsibilities_and_projects.length > 0 && (
              <div>
                <h4>Matching Responsibilities &amp; Projects</h4>
                <ul className="principles">
                  {selected.result.matching_responsibilities_and_projects.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            {(selected.result.missing_required_qualifications.length > 0 ||
              selected.result.missing_preferred_qualifications.length > 0) && (
              <div className="form-grid">
                <div>
                  <h4>Missing Required Qualifications</h4>
                  {selected.result.missing_required_qualifications.length === 0 ? (
                    <p className="muted">None detected.</p>
                  ) : (
                    <ul className="principles">
                      {selected.result.missing_required_qualifications.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <h4>Missing Preferred Qualifications</h4>
                  {selected.result.missing_preferred_qualifications.length === 0 ? (
                    <p className="muted">None detected.</p>
                  ) : (
                    <ul className="principles">
                      {selected.result.missing_preferred_qualifications.map((item, idx) => (
                        <li key={idx}>{item}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            )}

            {(selected.result.trade_offs.length > 0 ||
              selected.result.unverified_or_uncertain_requirements.length > 0) && (
              <div>
                <h4>Trade-offs &amp; Unverified/Unknown Details</h4>
                <ul className="principles">
                  {selected.result.trade_offs.map((t, idx) => (
                    <li key={`t-${idx}`}>Trade-off: {t}</li>
                  ))}
                  {selected.result.unverified_or_uncertain_requirements.map((u, idx) => (
                    <li key={`u-${idx}`}>Uncertainty: {u}</li>
                  ))}
                </ul>
              </div>
            )}

            <div>
              <h4>10-Dimension Breakdown</h4>
              <div className="stack">
                {selected.result.dimensions.map((dim) => (
                  <div key={dim.dimension} className="evidence-card">
                    <div className="evidence-card__top">
                      <strong>{dim.dimension.replaceAll("_", " ")}</strong>
                      <div className="opportunity-badges">
                        <span className="badge badge--neutral">{dim.status}</span>
                        <span className="badge badge--info">{dim.score.toFixed(0)}/100</span>
                      </div>
                    </div>
                    <p className="muted">{dim.rationale}</p>
                  </div>
                ))}
              </div>
            </div>

            {selected.job.description && (
              <div>
                <h4>Discovered Job Description</h4>
                <pre className="preview__content">{selected.job.description}</pre>
                <p className="muted">
                  Application URL:{" "}
                  <a href={selected.job.application_url} target="_blank" rel="noreferrer">
                    {selected.job.application_url}
                  </a>
                </p>
              </div>
            )}

            {credibility && (
              <div className="stack">
                <div className="subform">
                  <div className="card__header">
                    <h4>Vacancy Credibility &amp; Duplicate Intelligence</h4>
                    <div className="opportunity-badges">
                      <span
                        className={`badge ${VERIFICATION_BADGE_CLASS[credibility.latest_verification.status]}`}
                      >
                        {credibility.latest_verification.status.replaceAll("_", " ")}
                      </span>
                      <span className="badge badge--neutral">
                        Confidence {Math.round(credibility.latest_verification.confidence * 100)}%
                      </span>
                    </div>
                  </div>
                  <p>{credibility.latest_verification.rationale}</p>
                  <p className="muted">
                    Original Source: {credibility.job.source_kind} · Published:{" "}
                    {credibility.latest_verification.original_published_at ?? "Unknown"} · First
                    Seen: {new Date(credibility.latest_verification.first_seen_at).toLocaleString()}{" "}
                    · Last Verified:{" "}
                    {new Date(credibility.latest_verification.last_verified_at).toLocaleString()}
                  </p>
                  {credibility.latest_verification.conflicting_or_missing_notes.length > 0 && (
                    <ul className="principles">
                      {credibility.latest_verification.conflicting_or_missing_notes.map(
                        (note, idx) => (
                          <li key={idx}>{note}</li>
                        ),
                      )}
                    </ul>
                  )}
                  {credibility.duplicate_relations.length > 0 && (
                    <div className="warning-box">
                      <p className="warning-box__title">Duplicate / Repost Signals</p>
                      <ul className="warning-box__list">
                        {credibility.duplicate_relations.map((rel) => (
                          <li key={rel.relation_id}>
                            <strong>{rel.relationship_type.replaceAll("_", " ")}</strong> (
                            {Math.round(rel.confidence * 100)}%): {rel.rationale}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  <div className="card__actions">
                    <button
                      type="button"
                      className="button button--secondary"
                      disabled={credibilityBusy}
                      onClick={() => void handleVerifyVacancy(selected.job_id)}
                    >
                      {credibilityBusy ? "Verifying..." : "Verify Live Vacancy & URL"}
                    </button>
                  </div>
                </div>

                {credibility.employer && (
                  <div className="subform">
                    <div className="card__header">
                      <h4>Employer Profile: {credibility.employer.canonical_name}</h4>
                      <div className="opportunity-badges">
                        <span className="badge badge--info">
                          {credibility.employer.employer_kind.replaceAll("_", " ")}
                        </span>
                        <span className="badge badge--neutral">
                          {credibility.employer.identity_status.replaceAll("_", " ")}
                        </span>
                      </div>
                    </div>
                    <p>
                      {credibility.employer.summary ??
                        "No verified public company overview gathered yet."}
                    </p>
                    <p className="muted">
                      Website: {credibility.employer.official_website ?? "Unknown"} · Careers:{" "}
                      {credibility.employer.careers_page_url ?? "Unknown"} · Industry:{" "}
                      {credibility.employer.industry ?? "Unknown"}
                    </p>
                    <div className="card__actions">
                      <button
                        type="button"
                        className="button button--secondary"
                        disabled={credibilityBusy}
                        onClick={() =>
                          void handleResearchEmployerForJob(
                            credibility.employer!.employer_id,
                            selected.job_id,
                          )
                        }
                      >
                        Refresh Public Employer Research
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            <div className="subform">
              <h4>Candidate Feedback (Soft &amp; Reversible Ranking Signal)</h4>
              <p className="muted">
                Feedback adjusts ranking score gently and records your state, is{" "}
                <strong>100% reversible</strong>, and <strong>never relaxes or bypasses</strong>{" "}
                your Strategy Hard Constraints.
              </p>
              <label className="field">
                <span className="field__label">Optional Note</span>
                <input
                  className="input"
                  type="text"
                  value={feedbackNote}
                  onChange={(e) => setFeedbackNote(e.target.value)}
                  placeholder="Optional reason for future reference"
                />
              </label>
              <div className="card__actions">
                {FEEDBACK_ACTIONS.map((action) => (
                  <button
                    key={action.type}
                    type="button"
                    className="button button--secondary"
                    title={action.hint}
                    disabled={feedbackBusy}
                    onClick={() => void handleRecordFeedback(selected.job_id, action.type)}
                  >
                    {action.label}
                  </button>
                ))}
              </div>

              {selected.active_feedback.length > 0 && (
                <div className="stack status-note">
                  <h5>Active Feedback</h5>
                  {selected.active_feedback.map((fb) => (
                    <div key={fb.feedback_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <span>
                          <strong>{fb.feedback_type.replaceAll("_", " ")}</strong>
                          {fb.note ? ` — ${fb.note}` : ""}
                        </span>
                        <button
                          type="button"
                          className="button button--secondary button--sm"
                          disabled={feedbackBusy}
                          onClick={() => void handleReverseFeedback(fb.feedback_id)}
                        >
                          Undo / Reverse
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
