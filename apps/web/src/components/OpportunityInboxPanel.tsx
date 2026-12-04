"use client";

import { useCallback, useEffect, useState } from "react";
import type {
  EvaluatedOpportunityResponse,
  FeedbackType,
  JobCredibilityResponse,
  OpportunityCategory,
  OpportunityListResponse,
  VacancyVerificationStatus,
} from "@pursue/contracts";
import {
  ApiClientError,
  evaluateOpportunitiesBatch,
  getJobCredibility,
  getOpportunityDetail,
  listOpportunities,
  recordOpportunityFeedback,
  researchEmployer,
  reverseOpportunityFeedback,
  verifyJobVacancy,
} from "@/lib/api-client";

interface OpportunityInboxPanelProps {
  profileId: string;
  refreshToken: number;
}

type CategoryFilter = "recommended" | OpportunityCategory;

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

const VERIFICATION_BADGE_CLASS: Record<VacancyVerificationStatus, string> = {
  verified: "badge--ok",
  likely_valid: "badge--info",
  unverified: "badge--neutral",
  stale: "badge--warn",
  expired: "badge--err",
  conflicting_information: "badge--err",
};

const FEEDBACK_ACTIONS: { type: FeedbackType; label: string }[] = [
  { type: "relevant", label: "Relevant" },
  { type: "save_for_later", label: "Save for Later" },
  { type: "already_applied", label: "Already Applied" },
  { type: "not_interested", label: "Not Interested" },
  { type: "not_relevant", label: "Not Relevant" },
  { type: "incorrectly_matched", label: "Incorrectly Matched" },
];

export function OpportunityInboxPanel({
  profileId,
  refreshToken,
}: OpportunityInboxPanelProps) {
  const [filter, setFilter] = useState<CategoryFilter>("recommended");
  const [data, setData] = useState<OpportunityListResponse | null>(null);
  const [selected, setSelected] = useState<EvaluatedOpportunityResponse | null>(null);
  const [credibility, setCredibility] = useState<JobCredibilityResponse | null>(null);
  const [credibilityBusy, setCredibilityBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [evaluating, setEvaluating] = useState(false);
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackNote, setFeedbackNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadOpportunities = useCallback(
    async (activeFilter: CategoryFilter, signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await listOpportunities(
          profileId,
          activeFilter === "recommended"
            ? { includeUnsuitable: false }
            : {
                category: activeFilter,
                includeUnsuitable: activeFilter === "not_suitable",
              },
          signal,
        );
        setData(res);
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
    void loadOpportunities(filter, controller.signal);
    return () => controller.abort();
  }, [filter, loadOpportunities, refreshToken]);

  async function handleEvaluate(staleOnly: boolean) {
    setEvaluating(true);
    setError(null);
    setBanner(null);
    try {
      const summary = await evaluateOpportunitiesBatch(profileId, { staleOnly });
      setBanner(
        `Evaluated ${summary.evaluated_count} job(s) locally (skipped ${summary.skipped_fresh_count} fresh) using Strategy v${summary.strategy_version}.`,
      );
      await loadOpportunities(filter);
      if (selected) {
        try {
          const refreshed = await getOpportunityDetail(profileId, selected.job_id);
          setSelected(refreshed);
        } catch {
          // Ignore if detail no longer available
        }
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to run local job evaluation.",
      );
    } finally {
      setEvaluating(false);
    }
  }

  async function handleInspect(jobId: string) {
    setError(null);
    setCredibility(null);
    try {
      const [detail, cred] = await Promise.all([
        getOpportunityDetail(profileId, jobId),
        getJobCredibility(jobId).catch(() => null),
      ]);
      setSelected(detail);
      setCredibility(cred);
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
      await loadOpportunities(filter);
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
      setBanner("Reversed feedback and recalculated ranking locally.");
      await loadOpportunities(filter);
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

  const counts = data?.category_counts ?? {};

  return (
    <div className="stack">
      <section className="card" aria-labelledby="inbox-heading">
        <div className="card__header">
          <div>
            <h2 id="inbox-heading" className="card__title">
              Candidate-Aware Opportunity Inbox
            </h2>
            <p className="card__subtitle">
              All evaluations execute strictly locally using your encrypted profile evidence,
              Opportunity Strategy, and discovered job records. Unsuitable roles stay separated from
              the recommended feed.
            </p>
          </div>
          <div className="card__actions">
            <button
              type="button"
              className="button"
              onClick={() => void handleEvaluate(false)}
              disabled={evaluating}
            >
              {evaluating ? "Evaluating Locally..." : "Evaluate All Jobs"}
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
          <div className="metrics">
            <div className="metric">
              <span className="metric__label">Strong Matches</span>
              <span className="metric__value">{counts.strong_match ?? 0}</span>
            </div>
            <div className="metric">
              <span className="metric__label">Adjacent</span>
              <span className="metric__value">{counts.adjacent_opportunity ?? 0}</span>
            </div>
            <div className="metric">
              <span className="metric__label">Flexible</span>
              <span className="metric__value">{counts.flexible_opportunity ?? 0}</span>
            </div>
            <div className="metric">
              <span className="metric__label">Stretch</span>
              <span className="metric__value">{counts.stretch_opportunity ?? 0}</span>
            </div>
            <div className="metric">
              <span className="metric__label">Separated Unsuitable</span>
              <span className="metric__value">{counts.not_suitable ?? 0}</span>
            </div>
          </div>
        )}

        <div className="tabs" role="tablist" aria-label="Opportunity category filter">
          <button
            type="button"
            className={`tab ${filter === "recommended" ? "tab--active" : ""}`}
            onClick={() => setFilter("recommended")}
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
              className={`tab ${filter === cat ? "tab--active" : ""}`}
              onClick={() => setFilter(cat)}
            >
              {CATEGORY_LABELS[cat]} ({counts[cat] ?? 0})
            </button>
          ))}
        </div>

        {loading && <p className="muted">Loading local evaluations...</p>}

        {!loading && data && data.opportunities.length === 0 && (
          <p className="muted">
            No opportunities in this view yet. Run discovery to ingest jobs or click{" "}
            <strong>Evaluate All Jobs</strong> to evaluate discovered listings.
          </p>
        )}

        {!loading && data && data.opportunities.length > 0 && (
          <div className="stack">
            {data.opportunities.map((opp) => (
              <article key={opp.evaluation_id} className="evidence-card">
                <div className="evidence-card__top">
                  <div>
                    <strong>{opp.job.title}</strong> — {opp.job.employer_name}
                    <div className="muted">
                      {opp.job.work_arrangement}
                      {opp.job.location ? ` · ${opp.job.location}` : ""}
                      {opp.job.compensation?.summary
                        ? ` · ${opp.job.compensation.summary}`
                        : ""}
                    </div>
                  </div>
                  <div className="opportunity-badges">
                    <span className={`badge ${CATEGORY_BADGE_CLASS[opp.category]}`}>
                      {CATEGORY_LABELS[opp.category]}
                    </span>
                    <span className="badge badge--neutral">
                      Score {opp.composite_score.toFixed(1)}
                    </span>
                    {opp.is_stale && (
                      <span className="badge badge--warn">Stale</span>
                    )}
                  </div>
                </div>

                <p className="muted">{opp.result.category_rationale}</p>

                {opp.result.why_it_matches.length > 0 && (
                  <p>
                    <strong>Why it matches:</strong>{" "}
                    {opp.result.why_it_matches.slice(0, 2).join(" · ")}
                  </p>
                )}

                {opp.result.trade_offs.length > 0 && (
                  <p className="muted">
                    <strong>Trade-offs:</strong> {opp.result.trade_offs.slice(0, 2).join(" · ")}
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
                    Inspect Explanation &amp; Evidence
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {selected && (
        <section className="card" aria-labelledby="opportunity-detail-heading">
          <div className="card__header">
            <div>
              <h3 id="opportunity-detail-heading" className="card__title">
                {selected.job.title} — {selected.job.employer_name}
              </h3>
              <p className="card__subtitle">
                Source: {selected.job.source_kind} · Profile v{selected.profile_version} · Strategy v
                {selected.strategy_version}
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
                <h4>Supporting Candidate Evidence</h4>
                <div className="stack">
                  {selected.result.supporting_evidence.map((ev) => (
                    <div key={ev.evidence_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <strong>{ev.claim}</strong>
                        <span className="badge badge--info">
                          {ev.verification_status} · {ev.source_type}
                        </span>
                      </div>
                      <p className="muted">
                        {ev.relevance_note} ({ev.attribute_path} · {ev.evidence_id})
                      </p>
                    </div>
                  ))}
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
                    {credibility.employer.products_services.length > 0 && (
                      <p className="muted">
                        Products &amp; Focus: {credibility.employer.products_services.join(", ")}
                      </p>
                    )}
                    {credibility.employer.engineering_focus.length > 0 && (
                      <p className="muted">
                        Documented Tech Stack: {credibility.employer.engineering_focus.join(", ")}
                      </p>
                    )}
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

                    {credibility.employer_evidence.length > 0 && (
                      <div className="stack">
                        <h5>Employer Evidence &amp; Provenance</h5>
                        {credibility.employer_evidence.slice(0, 6).map((ev) => (
                          <div key={ev.evidence_id} className="evidence-card">
                            <div className="evidence-card__top">
                              <strong>{ev.claim}</strong>
                              <span
                                className={`badge ${
                                  ev.verification_status === "verified_official"
                                    ? "badge--ok"
                                    : ev.verification_status === "conflicting"
                                      ? "badge--err"
                                      : "badge--neutral"
                                }`}
                              >
                                {ev.verification_status.replaceAll("_", " ")} ·{" "}
                                {Math.round(ev.confidence * 100)}%
                              </span>
                            </div>
                            <p className="muted">
                              Source ({ev.source_type.replaceAll("_", " ")}): {ev.source_url} ·
                              Retrieved {new Date(ev.retrieved_at).toLocaleString()}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}

            <div className="subform">
              <h4>Candidate Feedback (Soft &amp; Reversible Ranking Signal)</h4>
              <p className="muted">
                Feedback influences ranking gently without changing your hard constraints or profile facts.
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
                    disabled={feedbackBusy}
                    onClick={() => void handleRecordFeedback(selected.job_id, action.type)}
                  >
                    {action.label}
                  </button>
                ))}
              </div>

              {selected.active_feedback.length > 0 && (
                <div className="stack">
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
                          className="button button--secondary"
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
