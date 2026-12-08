"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type {
  DecisionDetailResponse,
  EvaluatedOpportunityResponse,
  JobCredibilityResponse,
} from "@pursue/contracts";
import {
  ApiClientError,
  getDecisionDetail,
  getJobCredibility,
  getOpportunityDetail,
} from "@/lib/api-client";

interface ComparedOpportunityData {
  jobId: string;
  opportunity: EvaluatedOpportunityResponse;
  decisionDetail: DecisionDetailResponse | null;
  credibility: JobCredibilityResponse | null;
}

interface OpportunityCompareViewProps {
  profileId: string;
  selectedJobIds: string[];
  onRemoveJobId: (jobId: string) => void;
  onClearAll: () => void;
  onSwitchView: (view: "inbox" | "queue") => void;
}

export function OpportunityCompareView({
  profileId,
  selectedJobIds,
  onRemoveJobId,
  onClearAll,
  onSwitchView,
}: OpportunityCompareViewProps) {
  const [items, setItems] = useState<ComparedOpportunityData[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (selectedJobIds.length === 0) {
      setItems([]);
      setError(null);
      return;
    }

    const controller = new AbortController();
    setLoading(true);
    setError(null);

    void Promise.all(
      selectedJobIds.map(async (jobId) => {
        const [opportunity, decisionDetail, credibility] = await Promise.all([
          getOpportunityDetail(profileId, jobId, controller.signal),
          getDecisionDetail(profileId, jobId, controller.signal).catch(() => null),
          getJobCredibility(jobId, controller.signal).catch(() => null),
        ]);
        return { jobId, opportunity, decisionDetail, credibility };
      }),
    )
      .then((loaded) => {
        setItems(loaded);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load side-by-side comparison details.",
        );
      })
      .finally(() => {
        setLoading(false);
      });

    return () => controller.abort();
  }, [profileId, selectedJobIds]);

  if (selectedJobIds.length === 0) {
    return (
      <section className="card" aria-labelledby="compare-empty-heading">
        <div className="card__header">
          <div>
            <h2 id="compare-empty-heading" className="card__title">
              Side-by-Side Opportunity Comparison
            </h2>
            <p className="card__subtitle">
              Select 2 to 4 opportunities from the Evaluated Inbox or Action Queue to compare fit,
              verification confidence, missing evidence, compensation, and recommended next actions.
            </p>
          </div>
          <span className="badge badge--neutral">0 Selected</span>
        </div>
        <p className="muted">
          No opportunities are currently queued for comparison. Open either view below and toggle{" "}
          <strong>Add to Compare</strong> on the roles you want to weigh against each other.
        </p>
        <div className="card__actions">
          <button
            type="button"
            className="button"
            onClick={() => onSwitchView("inbox")}
          >
            Browse Evaluated Inbox
          </button>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => onSwitchView("queue")}
          >
            Open Action Queue
          </button>
        </div>
      </section>
    );
  }

  return (
    <div className="stack">
      <section className="card" aria-labelledby="compare-heading">
        <div className="card__header">
          <div>
            <h2 id="compare-heading" className="card__title">
              Comparing {selectedJobIds.length} Selected{" "}
              {selectedJobIds.length === 1 ? "Opportunity" : "Opportunities"}
            </h2>
            <p className="card__subtitle">
              Every comparison cell reflects live backend evaluation, employer/vacancy
              verification, and job metadata. Missing or undisclosed items remain explicitly marked.
            </p>
          </div>
          <div className="card__actions">
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={onClearAll}
            >
              Clear Selection
            </button>
          </div>
        </div>

        {error && (
          <div className="alert" role="alert">
            <p className="alert__body">{error}</p>
          </div>
        )}

        {loading && <p className="muted">Loading full comparison records...</p>}

        {!loading && items.length === 1 && (
          <p className="helper-note status-note">
            Only 1 opportunity is selected right now. Add at least 1 more from Inbox or Action
            Queue for full side-by-side comparison.
          </p>
        )}

        {!loading && items.length > 0 && (
          <>
            {/* Desktop & Tablet Side-by-Side Comparison Matrix */}
            <div className="compare-table-wrap">
              <table className="compare-table">
                <thead>
                  <tr>
                    <th scope="col">Comparison Dimension</th>
                    {items.map(({ jobId, opportunity, decisionDetail }) => {
                      const employerName =
                        decisionDetail?.decision.employer?.canonical_name ??
                        opportunity.job.employer_name;
                      return (
                        <th key={jobId} scope="col">
                          <div className="compare-col-head">
                            <strong>{opportunity.job.title}</strong>
                            <span className="muted">{employerName}</span>
                            <button
                              type="button"
                              className="button button--secondary button--sm"
                              onClick={() => onRemoveJobId(jobId)}
                            >
                              Remove
                            </button>
                          </div>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <th scope="row">Location &amp; Arrangement</th>
                    {items.map(({ jobId, opportunity }) => (
                      <td key={jobId}>
                        <strong>{opportunity.job.work_arrangement.replaceAll("_", " ")}</strong>
                        <div className="muted">
                          {opportunity.job.location ?? "Location not listed"}
                        </div>
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <th scope="row">Compensation</th>
                    {items.map(({ jobId, opportunity }) => (
                      <td key={jobId}>
                        {opportunity.job.compensation?.summary ?? (
                          <span className="muted">Not disclosed in posting</span>
                        )}
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <th scope="row">Experience &amp; Type</th>
                    {items.map(({ jobId, opportunity }) => (
                      <td key={jobId}>
                        <div>
                          {opportunity.job.experience_requirements ?? (
                            <span className="muted">Experience not specified</span>
                          )}
                        </div>
                        <div className="muted">
                          Type: {opportunity.job.employment_type ?? "Not specified"} · Source:{" "}
                          {opportunity.job.source_kind}
                        </div>
                      </td>
                    ))}
                  </tr>
                  <tr>
                    <th scope="row">Relevance &amp; Decision</th>
                    {items.map(({ jobId, opportunity, decisionDetail }) => {
                      const dec = decisionDetail?.decision;
                      return (
                        <td key={jobId}>
                          <div className="badge-row">
                            <span className="badge badge--info">
                              {opportunity.category.replaceAll("_", " ")} (
                              {opportunity.composite_score.toFixed(1)})
                            </span>
                            {dec ? (
                              <span className="badge badge--neutral">
                                {dec.pursuit_classification.replaceAll("_", " ")} (Priority{" "}
                                {dec.priority_score.toFixed(1)})
                              </span>
                            ) : (
                              <span className="badge badge--neutral">No decision yet</span>
                            )}
                          </div>
                          {(opportunity.is_stale || dec?.is_stale) && (
                            <div className="status-note">
                              <span className="badge badge--warn">Stale — Refresh Needed</span>
                            </div>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                  <tr>
                    <th scope="row">Employer &amp; Vacancy Verification</th>
                    {items.map(({ jobId, decisionDetail, credibility }) => {
                      const ver =
                        credibility?.latest_verification ?? decisionDetail?.decision.verification;
                      const emp = credibility?.employer ?? decisionDetail?.decision.employer;
                      return (
                        <td key={jobId}>
                          {ver ? (
                            <div>
                              <span className="badge badge--neutral">
                                {ver.status.replaceAll("_", " ")} (
                                {Math.round(ver.confidence * 100)}%)
                              </span>
                              <div className="muted status-note">
                                Employer:{" "}
                                {emp
                                  ? `${emp.employer_kind.replaceAll("_", " ")} (${emp.identity_status.replaceAll("_", " ")})`
                                  : "Unresolved"}
                              </div>
                            </div>
                          ) : (
                            <span className="muted">Not verified yet</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                  <tr>
                    <th scope="row">Positive Alignment Evidence</th>
                    {items.map(({ jobId, opportunity }) => {
                      const aiCount = opportunity.result.supporting_evidence.filter(
                        (e) => e.source_type === "ai_inferred",
                      ).length;
                      return (
                        <td key={jobId}>
                          {opportunity.result.why_it_matches.length > 0 ? (
                            <ul className="compare-list">
                              {opportunity.result.why_it_matches.slice(0, 3).map((line, i) => (
                                <li key={i}>{line}</li>
                              ))}
                            </ul>
                          ) : (
                            <span className="muted">No positive match highlights recorded.</span>
                          )}
                          <div className="muted">
                            Evidence links: {opportunity.result.supporting_evidence.length} total
                            {aiCount > 0 ? ` (${aiCount} AI-inferred)` : ""}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                  <tr>
                    <th scope="row">Gaps, Risks &amp; Uncertainty</th>
                    {items.map(({ jobId, opportunity, decisionDetail }) => {
                      const gaps = [
                        ...opportunity.result.hard_constraint_failures.map((x) => `Hard rule: ${x}`),
                        ...opportunity.result.missing_required_qualifications.map(
                          (x) => `Missing req: ${x}`,
                        ),
                        ...opportunity.result.unverified_or_uncertain_requirements.map(
                          (x) => `Uncertain: ${x}`,
                        ),
                        ...(decisionDetail?.decision.result.missing_information ?? []).map(
                          (x) => `Missing info: ${x}`,
                        ),
                      ];
                      return (
                        <td key={jobId}>
                          {gaps.length > 0 ? (
                            <ul className="compare-list">
                              {gaps.slice(0, 4).map((g, i) => (
                                <li key={i}>{g}</li>
                              ))}
                            </ul>
                          ) : (
                            <span className="muted">No major gaps flagged.</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                  <tr>
                    <th scope="row">Recommended Next Action</th>
                    {items.map(({ jobId, decisionDetail }) => {
                      const dec = decisionDetail?.decision;
                      return (
                        <td key={jobId}>
                          <div className="stack-tight">
                            <strong>
                              {dec
                                ? dec.recommended_action.replaceAll("_", " ")
                                : "Run Action Queue"}
                            </strong>
                            <div className="table-actions">
                              <Link
                                href={`/applications?jobId=${encodeURIComponent(jobId)}`}
                                className="button button--secondary button--sm"
                              >
                                Apply Prep
                              </Link>
                              <Link
                                href={`/interviews?jobId=${encodeURIComponent(jobId)}`}
                                className="button button--secondary button--sm"
                              >
                                Interview Prep
                              </Link>
                            </div>
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                </tbody>
              </table>
            </div>

            {/* Mobile Stacked Comparison Cards (< 768px) */}
            <div className="compare-mobile-cards">
              {items.map(({ jobId, opportunity, decisionDetail, credibility }) => {
                const ver =
                  credibility?.latest_verification ?? decisionDetail?.decision.verification;
                const dec = decisionDetail?.decision;
                return (
                  <article key={jobId} className="evidence-card">
                    <div className="evidence-card__top">
                      <div>
                        <strong>{opportunity.job.title}</strong>
                        <div className="muted">
                          {dec?.employer?.canonical_name ?? opportunity.job.employer_name} ·{" "}
                          {opportunity.job.work_arrangement}
                          {opportunity.job.location ? ` · ${opportunity.job.location}` : ""}
                        </div>
                      </div>
                      <button
                        type="button"
                        className="button button--secondary button--sm"
                        onClick={() => onRemoveJobId(jobId)}
                      >
                        Remove
                      </button>
                    </div>
                    <dl className="metrics">
                      <div className="metric">
                        <dt>Compensation</dt>
                        <dd>{opportunity.job.compensation?.summary ?? "Not disclosed"}</dd>
                      </div>
                      <div className="metric">
                        <dt>Experience</dt>
                        <dd>{opportunity.job.experience_requirements ?? "Not specified"}</dd>
                      </div>
                      <div className="metric">
                        <dt>Fit &amp; Priority</dt>
                        <dd>
                          {opportunity.category.replaceAll("_", " ")} (
                          {opportunity.composite_score.toFixed(1)})
                          {dec
                            ? ` · ${dec.pursuit_classification.replaceAll("_", " ")} (${dec.priority_score.toFixed(1)})`
                            : ""}
                        </dd>
                      </div>
                      <div className="metric">
                        <dt>Verification</dt>
                        <dd>
                          {ver
                            ? `${ver.status.replaceAll("_", " ")} (${Math.round(ver.confidence * 100)}%)`
                            : "Not verified yet"}
                        </dd>
                      </div>
                      <div className="metric">
                        <dt>Next Action</dt>
                        <dd>{dec ? dec.recommended_action.replaceAll("_", " ") : "Run Action Queue"}</dd>
                      </div>
                    </dl>
                    <div className="card__actions">
                      <Link
                        href={`/applications?jobId=${encodeURIComponent(jobId)}`}
                        className="button button--secondary button--sm"
                      >
                        Apply Prep
                      </Link>
                      <Link
                        href={`/interviews?jobId=${encodeURIComponent(jobId)}`}
                        className="button button--secondary button--sm"
                      >
                        Interview Prep
                      </Link>
                    </div>
                  </article>
                );
              })}
            </div>
          </>
        )}
      </section>
    </div>
  );
}
