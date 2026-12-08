"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  DecisionDetailResponse,
  DecisionFeedbackType,
  DecisionListResponse,
  OpportunityDecisionSummary,
  PursuitClassification,
  RecommendedAction,
} from "@pursue/contracts";
import {
  ApiClientError,
  evaluateDecisionsBatch,
  getDecisionDetail,
  listPrioritizedDecisions,
  refreshSingleDecision,
  reverseDecisionFeedback,
  submitDecisionFeedback,
} from "@/lib/api-client";
import {
  groupDecisionsForQueue,
  isDecisionTriagedCompleteOrDismissed,
} from "@/lib/opportunity-helpers";

interface PrioritizedOpportunitiesPanelProps {
  profileId: string;
  refreshToken: number;
  isHostedMode?: boolean;
  compareJobIds?: string[];
  onToggleCompare?: (jobId: string) => void;
}

const CLASSIFICATION_LABELS: Record<PursuitClassification, string> = {
  high_priority: "High Priority",
  strategic_opportunity: "Strategic Opportunity",
  worth_exploring: "Worth Exploring",
  insufficient_information: "Insufficient Info",
  low_priority: "Low Priority",
  do_not_pursue: "Do Not Pursue",
};

const CLASSIFICATION_BADGE: Record<PursuitClassification, string> = {
  high_priority: "badge--ok",
  strategic_opportunity: "badge--info",
  worth_exploring: "badge--info",
  insufficient_information: "badge--warn",
  low_priority: "badge--neutral",
  do_not_pursue: "badge--err",
};

const ACTION_LABELS: Record<RecommendedAction, string> = {
  apply: "Apply",
  prepare_application: "Prepare Application",
  investigate_employer: "Investigate Employer",
  verify_vacancy: "Verify Vacancy",
  save_for_later: "Save for Later",
  monitor: "Monitor",
  skip: "Skip",
};

const QUICK_CONTROLS: { type: DecisionFeedbackType; label: string; hint: string }[] = [
  { type: "accept_recommendation", label: "Accept Recommendation", hint: "Confirms action priority" },
  { type: "save_for_later", label: "Save for Later", hint: "Keeps in queue without urgency" },
  { type: "already_applied", label: "Already Applied", hint: "Moves to Completed/Applied group" },
  { type: "dismiss_recommendation", label: "Dismiss", hint: "Moves to Dismissed group" },
  { type: "useful_recommendation", label: "Useful", hint: "Positive priority calibration" },
  { type: "incorrect_prioritization", label: "Incorrect Priority", hint: "Flags ranking calibration" },
];

export function PrioritizedOpportunitiesPanel({
  profileId,
  refreshToken,
  isHostedMode = false,
  compareJobIds = [],
  onToggleCompare,
}: PrioritizedOpportunitiesPanelProps) {
  const [classFilter, setClassFilter] = useState<"focused" | PursuitClassification>("focused");
  const [actionFilter, setActionFilter] = useState<"all" | RecommendedAction>("all");
  const [data, setData] = useState<DecisionListResponse | null>(null);
  const [detail, setDetail] = useState<DecisionDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [feedbackNote, setFeedbackNote] = useState("");
  const [correctedClass, setCorrectedClass] = useState<"" | PursuitClassification>("");
  const [correctedAction, setCorrectedAction] = useState<"" | RecommendedAction>("");
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadDecisions = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await listPrioritizedDecisions(
          profileId,
          {
            classification: classFilter === "focused" ? undefined : classFilter,
            action: actionFilter === "all" ? undefined : actionFilter,
            includeDoNotPursue: classFilter === "do_not_pursue",
          },
          signal,
        );
        setData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load prioritized decisions.",
        );
      } finally {
        setLoading(false);
      }
    },
    [profileId, classFilter, actionFilter],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadDecisions(controller.signal);
    return () => controller.abort();
  }, [loadDecisions, refreshToken]);

  async function handleEvaluateAll(forceRefresh: boolean) {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const batch = await evaluateDecisionsBatch(profileId, {
        staleOnly: !forceRefresh,
        forceRefresh,
      });
      setBanner(
        `Updated ${batch.evaluated_count} decision(s) (reused ${batch.skipped_fresh_count} fresh).`,
      );
      await loadDecisions();
      if (detail) {
        const refreshed = await getDecisionDetail(profileId, detail.decision.job_id);
        setDetail(refreshed);
      }
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to synthesize pursuit decisions.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleInspect(jobId: string) {
    setError(null);
    try {
      const loaded = await getDecisionDetail(profileId, jobId);
      setDetail(loaded);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to load decision detail.",
      );
    }
  }

  async function handleRefreshOne(jobId: string) {
    setBusy(true);
    setError(null);
    try {
      await refreshSingleDecision(profileId, jobId, true);
      const loaded = await getDecisionDetail(profileId, jobId);
      setDetail(loaded);
      await loadDecisions();
      setBanner("Refreshed decision and preserved historical snapshot.");
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to refresh decision.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleFeedback(jobId: string, feedbackType: DecisionFeedbackType) {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await submitDecisionFeedback(profileId, jobId, {
        feedback_type: feedbackType,
        corrected_classification: correctedClass || null,
        corrected_action: correctedAction || null,
        note: feedbackNote.trim() || null,
      });
      setFeedbackNote("");
      setCorrectedClass("");
      setCorrectedAction("");
      const loaded = await getDecisionDetail(profileId, jobId);
      setDetail(loaded);
      await loadDecisions();
      setBanner(`Recorded reversible decision feedback (${feedbackType.replaceAll("_", " ")}).`);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to submit decision feedback.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleReverseFeedback(feedbackId: string, jobId: string) {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      await reverseDecisionFeedback(profileId, feedbackId);
      const loaded = await getDecisionDetail(profileId, jobId);
      setDetail(loaded);
      await loadDecisions();
      setBanner("Reversed decision feedback and recalculated priority.");
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to reverse decision feedback.",
      );
    } finally {
      setBusy(false);
    }
  }

  const counts = data?.classification_counts ?? {};
  const groupedDecisions = useMemo(
    () => groupDecisionsForQueue(data?.decisions ?? []),
    [data?.decisions],
  );

  function renderDecisionCard(dec: OpportunityDecisionSummary) {
    const isCompared = compareJobIds.includes(dec.job_id);
    const triaged = isDecisionTriagedCompleteOrDismissed(dec);
    const primaryIsPrep =
      dec.recommended_action === "apply" || dec.recommended_action === "prepare_application";

    return (
      <article key={dec.decision_id} className="evidence-card">
        <div className="evidence-card__top">
          <div>
            <strong>{dec.job.title}</strong> —{" "}
            {dec.employer?.canonical_name ?? dec.job.employer_name}
            <div className="muted">
              {dec.job.work_arrangement.replaceAll("_", " ")}
              {dec.job.location ? ` · ${dec.job.location}` : ""} · Vacancy:{" "}
              {dec.verification.status.replaceAll("_", " ")} (
              {Math.round(dec.verification.confidence * 100)}%)
            </div>
          </div>
          <div className="opportunity-badges">
            <span className={`badge ${CLASSIFICATION_BADGE[dec.pursuit_classification]}`}>
              {CLASSIFICATION_LABELS[dec.pursuit_classification]}
            </span>
            <span className={`badge ${triaged ? "badge--neutral" : "badge--info"}`}>
              {triaged
                ? "Marked Done / Dismissed"
                : `Next: ${ACTION_LABELS[dec.recommended_action]}`}
            </span>
            <span
              className="badge badge--neutral"
              title={dec.result.priority_breakdown.disclaimer}
            >
              Priority {dec.priority_score.toFixed(1)}
            </span>
            {dec.is_stale && <span className="badge badge--warn">Stale</span>}
          </div>
        </div>

        {dec.result.why_it_matters.length > 0 && (
          <p>
            <strong>Why in queue:</strong> {dec.result.why_it_matters[0]}
          </p>
        )}

        {(dec.result.missing_information.length > 0 ||
          dec.result.risks_and_uncertainties.length > 0) && (
          <p className="muted">
            <strong>Uncertainty:</strong> {dec.result.missing_information.length} missing info
            item(s) · {dec.result.risks_and_uncertainties.length} risk note(s)
          </p>
        )}

        <p className="muted">
          Sorting components — Alignment:{" "}
          {dec.result.priority_breakdown.candidate_alignment_score.toFixed(0)}, Quality:{" "}
          {dec.result.priority_breakdown.opportunity_quality_score.toFixed(0)}, Strategy:{" "}
          {dec.result.priority_breakdown.candidate_strategy_score.toFixed(0)}, Career Value:{" "}
          {dec.result.priority_breakdown.career_value_score.toFixed(0)} (not a hiring probability).
        </p>

        <div className="card__actions">
          <Link
            href={`/applications?jobId=${encodeURIComponent(dec.job_id)}`}
            className={`button ${primaryIsPrep && !triaged ? "" : "button--secondary"}`}
          >
            Prepare Application &rarr;
          </Link>
          <Link
            href={`/interviews?jobId=${encodeURIComponent(dec.job_id)}`}
            className="button button--secondary"
          >
            Interview Prep &rarr;
          </Link>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void handleInspect(dec.job_id)}
          >
            Inspect Decision &amp; Controls
          </button>
          {onToggleCompare && (
            <button
              type="button"
              className={`button button--sm ${isCompared ? "button" : "button--secondary"}`}
              aria-pressed={isCompared}
              onClick={() => onToggleCompare(dec.job_id)}
            >
              {isCompared ? "Comparing ✓" : "+ Compare"}
            </button>
          )}
        </div>
      </article>
    );
  }

  return (
    <div className="stack">
      <section className="card" aria-labelledby="priorities-heading">
        <div className="card__header">
          <div>
            <h2 id="priorities-heading" className="card__title">
              Prioritized Opportunity Decisions
            </h2>
            <p className="card__subtitle">
              Synthesizes candidate relevance, employer &amp; vacancy credibility, hard
              constraints, and career value{" "}
              {isHostedMode ? "using your isolated workspace" : "strictly locally"} into grouped
              next actions. Roles marked <em>Do Not Pursue</em> remain excluded from default focus.
            </p>
          </div>
          <div className="card__actions">
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void handleEvaluateAll(false)}
            >
              {busy ? "Evaluating..." : "Update Prioritized Queue"}
            </button>
            <button
              type="button"
              className="button button--secondary"
              disabled={busy}
              onClick={() => void handleEvaluateAll(true)}
            >
              Recompute All
            </button>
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
              <span className="stat-box__label">High Priority</span>
              <strong className="stat-box__value">{counts.high_priority ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Strategic</span>
              <strong className="stat-box__value">{counts.strategic_opportunity ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Worth Exploring</span>
              <strong className="stat-box__value">{counts.worth_exploring ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Needs Info / Check</span>
              <strong className="stat-box__value">{counts.insufficient_information ?? 0}</strong>
            </div>
            <div className="stat-box">
              <span className="stat-box__label">Excluded (Do Not Pursue)</span>
              <strong className="stat-box__value">{counts.do_not_pursue ?? 0}</strong>
            </div>
          </div>
        )}

        <div className="filter-toolbar status-note">
          <div className="tabs" role="tablist" aria-label="Pursuit classification filter">
            <button
              type="button"
              role="tab"
              aria-selected={classFilter === "focused"}
              className={`tab ${classFilter === "focused" ? "tab--active" : ""}`}
              onClick={() => setClassFilter("focused")}
            >
              Actionable Focus
            </button>
            {(
              [
                "high_priority",
                "strategic_opportunity",
                "worth_exploring",
                "insufficient_information",
                "low_priority",
                "do_not_pursue",
              ] as PursuitClassification[]
            ).map((cls) => (
              <button
                key={cls}
                type="button"
                role="tab"
                aria-selected={classFilter === cls}
                className={`tab ${classFilter === cls ? "tab--active" : ""}`}
                onClick={() => setClassFilter(cls)}
              >
                {CLASSIFICATION_LABELS[cls]} ({counts[cls] ?? 0})
              </button>
            ))}
          </div>
          <div className="form-grid">
            <label className="field">
              <span className="field__label">Filter by Action</span>
              <select
                className="input"
                value={actionFilter}
                onChange={(e) => setActionFilter(e.target.value as "all" | RecommendedAction)}
              >
                <option value="all">All Actions</option>
                {(Object.keys(ACTION_LABELS) as RecommendedAction[]).map((act) => (
                  <option key={act} value={act}>
                    {ACTION_LABELS[act]}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>

        {loading && <p className="muted status-note">Loading prioritized decisions...</p>}

        {!loading && data && data.decisions.length === 0 && (
          <p className="muted status-note">
            No decisions in this view yet. Click <strong>Update Prioritized Queue</strong> to
            synthesize recommendations from your discovered jobs and strategy.
          </p>
        )}

        {!loading && groupedDecisions.length > 0 && (
          <div className="stack status-note">
            {groupedDecisions.map((group) => (
              <div key={group.id} className="queue-group">
                <div className="queue-group__header">
                  <h3 className="queue-group__title">
                    {group.title} ({group.decisions.length})
                  </h3>
                  <span className="muted">{group.description}</span>
                </div>
                <div className="stack-tight">{group.decisions.map(renderDecisionCard)}</div>
              </div>
            ))}
          </div>
        )}
      </section>

      {detail && (
        <section className="card" aria-labelledby="decision-detail-heading">
          <div className="card__header">
            <div>
              <h3 id="decision-detail-heading" className="card__title">
                {detail.decision.job.title} —{" "}
                {detail.decision.employer?.canonical_name ?? detail.decision.job.employer_name}
              </h3>
              <p className="card__subtitle">
                Profile v{detail.decision.profile_version} · Strategy v
                {detail.decision.strategy_version} · Relevance ID{" "}
                {detail.decision.relevance_evaluation_id.slice(0, 8)}
              </p>
            </div>
            <div className="opportunity-badges">
              <span
                className={`badge ${CLASSIFICATION_BADGE[detail.decision.pursuit_classification]}`}
              >
                {CLASSIFICATION_LABELS[detail.decision.pursuit_classification]}
              </span>
              <span className="badge badge--info">
                Next: {ACTION_LABELS[detail.decision.recommended_action]}
              </span>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy}
                onClick={() => void handleRefreshOne(detail.decision.job_id)}
              >
                Refresh Decision
              </button>
            </div>
          </div>

          {detail.decision.is_stale && (
            <div className="warning-box">
              <p className="warning-box__title">Decision Inputs Changed (Stale)</p>
              <ul className="warning-box__list">
                {detail.decision.stale_reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="stack">
            <div className="subform">
              <h4>Why This Matters &amp; Priority Breakdown</h4>
              <ul className="principles">
                {detail.decision.result.why_it_matters.map((line, i) => (
                  <li key={`w-${i}`}>{line}</li>
                ))}
                {detail.decision.result.supporting_reasons.map((line, i) => (
                  <li key={`s-${i}`}>{line}</li>
                ))}
              </ul>
              <p className="muted">{detail.decision.result.priority_breakdown.disclaimer}</p>
              <dl className="metrics">
                {detail.decision.result.dimensions.map((dim) => (
                  <div key={dim.dimension} className="metric">
                    <dt>{dim.dimension.replaceAll("_", " ")}</dt>
                    <dd>
                      {dim.score.toFixed(0)}/100 ({dim.status})
                    </dd>
                  </div>
                ))}
              </dl>
            </div>

            <div className="subform">
              <h4>Evidence Across Alignment, Credibility &amp; Employer Intelligence</h4>
              {detail.decision.result.dimensions.map((dim) => (
                <div key={dim.dimension} className="evidence-card">
                  <div className="evidence-card__top">
                    <strong>{dim.dimension.replaceAll("_", " ")}</strong>
                    <span className="badge badge--neutral">{dim.status}</span>
                  </div>
                  <p className="muted">{dim.rationale}</p>
                </div>
              ))}
              {detail.decision.result.evidence_references.length > 0 && (
                <ul className="principles">
                  {detail.decision.result.evidence_references.slice(0, 8).map((ref, idx) => (
                    <li key={idx}>
                      [{ref.source_layer}] {ref.summary} ({ref.verification_status})
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="subform">
              <h4>Trade-offs, Gaps, Risks &amp; Career Value</h4>
              <ul className="principles">
                {detail.decision.result.skill_gaps.map((g, idx) => (
                  <li key={`g-${idx}`}>Skill gap: {g}</li>
                ))}
                {detail.decision.result.trade_offs.map((t, idx) => (
                  <li key={`t-${idx}`}>Trade-off: {t}</li>
                ))}
                {detail.decision.result.risks_and_uncertainties.map((r, idx) => (
                  <li key={`r-${idx}`}>Risk/Uncertainty: {r}</li>
                ))}
                {detail.decision.result.missing_information.map((m, idx) => (
                  <li key={`m-${idx}`}>Missing info: {m}</li>
                ))}
                {detail.decision.result.career_value_notes.map((c, idx) => (
                  <li key={`c-${idx}`}>Career value: {c}</li>
                ))}
              </ul>
            </div>

            <div className="subform">
              <h4>Candidate Decision Controls &amp; Reversible Feedback</h4>
              <p className="muted">
                Feedback adjusts prioritization smoothly or marks an opportunity as applied or
                dismissed. Every action is <strong>100% reversible</strong> and{" "}
                <strong>never overrides or weakens Hard Constraints</strong> in your Opportunity
                Strategy.
              </p>
              <div className="form-grid">
                <label className="field">
                  <span className="field__label">Override Classification (optional)</span>
                  <select
                    className="input"
                    value={correctedClass}
                    onChange={(e) =>
                      setCorrectedClass(e.target.value as "" | PursuitClassification)
                    }
                  >
                    <option value="">Keep engine classification</option>
                    {(Object.keys(CLASSIFICATION_LABELS) as PursuitClassification[]).map((cls) => (
                      <option key={cls} value={cls}>
                        {CLASSIFICATION_LABELS[cls]}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field">
                  <span className="field__label">Override Next Action (optional)</span>
                  <select
                    className="input"
                    value={correctedAction}
                    onChange={(e) => setCorrectedAction(e.target.value as "" | RecommendedAction)}
                  >
                    <option value="">Keep recommended action</option>
                    {(Object.keys(ACTION_LABELS) as RecommendedAction[]).map((act) => (
                      <option key={act} value={act}>
                        {ACTION_LABELS[act]}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field field--full">
                  <span className="field__label">Feedback / Correction Note (optional)</span>
                  <input
                    className="input"
                    type="text"
                    value={feedbackNote}
                    onChange={(e) => setFeedbackNote(e.target.value)}
                    placeholder="Explain what should change or why trade-offs are acceptable/unacceptable"
                  />
                </label>
              </div>

              <div className="card__actions">
                {QUICK_CONTROLS.map((ctrl) => (
                  <button
                    key={ctrl.type}
                    type="button"
                    className="button button--secondary"
                    title={ctrl.hint}
                    disabled={busy}
                    onClick={() => void handleFeedback(detail.decision.job_id, ctrl.type)}
                  >
                    {ctrl.label}
                  </button>
                ))}
                {(correctedClass || correctedAction) && (
                  <button
                    type="button"
                    className="button"
                    disabled={busy}
                    onClick={() =>
                      void handleFeedback(
                        detail.decision.job_id,
                        correctedAction ? "wrong_next_action" : "incorrect_prioritization",
                      )
                    }
                  >
                    Apply Correction
                  </button>
                )}
              </div>

              {detail.decision.result.feedback_influence_notes.length > 0 && (
                <ul className="principles">
                  {detail.decision.result.feedback_influence_notes.map((n, idx) => (
                    <li key={idx}>{n}</li>
                  ))}
                </ul>
              )}

              {detail.decision.active_feedback.length > 0 && (
                <div className="stack status-note">
                  <h5>Active Feedback Controls</h5>
                  {detail.decision.active_feedback.map((fb) => (
                    <div key={fb.feedback_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <span>
                          <strong>{fb.feedback_type.replaceAll("_", " ")}</strong>
                          {fb.note ? ` — ${fb.note}` : ""}
                        </span>
                        <button
                          type="button"
                          className="button button--secondary button--sm"
                          disabled={busy}
                          onClick={() =>
                            void handleReverseFeedback(fb.feedback_id, detail.decision.job_id)
                          }
                        >
                          Reverse / Undo
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {detail.history.length > 0 && (
              <div>
                <h4>Decision Change History</h4>
                <div className="stack">
                  {detail.history.slice(0, 6).map((h) => (
                    <div key={h.history_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <strong>
                          {CLASSIFICATION_LABELS[h.pursuit_classification]} ·{" "}
                          {ACTION_LABELS[h.recommended_action]} ({h.priority_score.toFixed(1)})
                        </strong>
                        <span className="muted">{new Date(h.created_at).toLocaleString()}</span>
                      </div>
                      <p className="muted">{h.change_reason}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
