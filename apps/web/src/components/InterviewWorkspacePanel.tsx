"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import type {
  ConsentCheckResponse,
  ConsentDataCategory,
  DecisionListResponse,
  InsightSourceType,
  InterviewPrepWorkspaceResponse,
  InterviewQuestionOriginKind,
  InterviewTopicStatus,
  MockFocusArea,
  SuggestionPreviewResponse,
} from "@pursue/contracts";
import {
  addExternalInterviewInsight,
  ApiClientError,
  checkConsentReadiness,
  createInterviewWorkspace,
  finishMockInterviewSession,
  generateInterviewAI,
  getInterviewWorkspace,
  listInterviewWorkspaces,
  listPrioritizedDecisions,
  pauseMockInterviewSession,
  previewInterviewAI,
  resumeMockInterviewSession,
  startMockInterviewSession,
  submitMockInterviewAnswer,
  updateInterviewQuestionNotes,
  updateInterviewTopicStatus,
} from "@/lib/api-client";

interface InterviewWorkspacePanelProps {
  profileId: string;
  refreshToken: number;
  isHostedMode?: boolean;
  initialJobId?: string;
  initialPrepId?: string;
  onNavigateTab?: (tab: "discovery" | "priorities") => void;
}

const ORIGIN_LABELS: Record<InterviewQuestionOriginKind, { label: string; tone: string }> = {
  verified_employer_provided: { label: "Verified Employer Source", tone: "badge--ok" },
  publicly_reported_experience: { label: "Publicly Reported (Anecdotal)", tone: "badge--warn" },
  inferred_from_requirements: { label: "Predicted from Requirements", tone: "badge--neutral" },
  ai_generated_practice: { label: "AI Practice Question", tone: "badge--neutral" },
};

const FOCUS_OPTIONS: { value: MockFocusArea; label: string }[] = [
  { value: "mixed", label: "Mixed Focus" },
  { value: "technical", label: "Technical" },
  { value: "project_deep_dive", label: "Projects & Ownership" },
  { value: "behavioral", label: "Behavioral" },
  { value: "scenario", label: "System & Failure Scenarios" },
  { value: "weak_areas", label: "Revisit Weak Areas" },
];

export function InterviewWorkspacePanel({
  profileId,
  refreshToken,
  isHostedMode = false,
  initialJobId,
  initialPrepId,
  onNavigateTab,
}: InterviewWorkspacePanelProps) {
  const [workspaces, setWorkspaces] = useState<InterviewPrepWorkspaceResponse[]>([]);
  const [decisions, setDecisions] = useState<DecisionListResponse | null>(null);
  const [active, setActive] = useState<InterviewPrepWorkspaceResponse | null>(null);
  const [selectedJobId, setSelectedJobId] = useState<string>("");

  const [focusArea, setFocusArea] = useState<MockFocusArea>("mixed");
  const [mockAnswer, setMockAnswer] = useState("");
  const [questionNotes, setQuestionNotes] = useState<Record<string, string>>({});
  const [clarifications, setClarifications] = useState<Record<string, string>>({});

  const [insightTitle, setInsightTitle] = useState("");
  const [insightUrl, setInsightUrl] = useState("");
  const [insightSummary, setInsightSummary] = useState("");
  const [insightSourceType, setInsightSourceType] =
    useState<InsightSourceType>("third_party_public");
  const [fetchPublicUrl, setFetchPublicUrl] = useState(false);

  const [aiPreview, setAiPreview] = useState<SuggestionPreviewResponse | null>(null);
  const [includeHighlightsAI, setIncludeHighlightsAI] = useState(false);
  const [aiConsentCheck, setAiConsentCheck] = useState<ConsentCheckResponse | null>(null);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const cats: ConsentDataCategory[] = [
      "job_posting_context",
      "employer_public_summary",
      "target_role_titles",
      ...(includeHighlightsAI ? (["verified_profile_highlights"] as const) : []),
    ];
    void checkConsentReadiness(
      {
        consent_purpose: "interview_preparation",
        provider: "gemini",
        model_tier: "primary",
        required_categories: cats,
        include_document_content: false,
      },
      controller.signal,
    )
      .then(setAiConsentCheck)
      .catch(() => setAiConsentCheck(null));
    return () => controller.abort();
  }, [active?.prep_id, includeHighlightsAI]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const syncActive = useCallback((ws: InterviewPrepWorkspaceResponse) => {
    setActive(ws);
    const notesMap: Record<string, string> = {};
    const clarMap: Record<string, string> = {};
    for (const q of ws.questions) {
      notesMap[q.question_id] = q.preparation_notes ?? "";
      clarMap[q.question_id] = q.clarification_note ?? "";
    }
    setQuestionNotes(notesMap);
    setClarifications(clarMap);
  }, []);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [wsList, decRes] = await Promise.all([
          listInterviewWorkspaces(profileId, signal),
          listPrioritizedDecisions(profileId, { includeDoNotPursue: true }, signal),
        ]);
        setWorkspaces(wsList.interviews);
        setDecisions(decRes);
        if (wsList.interviews.length > 0) {
          setActive((prev) => {
            let target = prev
              ? wsList.interviews.find((w) => w.prep_id === prev.prep_id)
              : undefined;
            if (!target && initialPrepId) {
              target = wsList.interviews.find((w) => w.prep_id === initialPrepId);
            }
            if (!target && initialJobId) {
              target = wsList.interviews.find((w) => w.job_id === initialJobId);
            }
            const resolved = target ?? wsList.interviews[0];
            syncActive(resolved);
            return resolved;
          });
        } else {
          setActive(null);
        }
        if (decRes.decisions.length > 0) {
          setSelectedJobId(
            (prev) => initialJobId || prev || decRes.decisions[0].job_id,
          );
        } else if (initialJobId) {
          setSelectedJobId((prev) => prev || initialJobId);
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load interview preparation workspaces.",
        );
      } finally {
        setLoading(false);
      }
    },
    [initialJobId, initialPrepId, profileId, syncActive],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => controller.abort();
  }, [loadData, refreshToken]);

  const runAction = async (fn: () => Promise<InterviewPrepWorkspaceResponse>, msg: string) => {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const updated = await fn();
      syncActive(updated);
      setWorkspaces((prev) => {
        const idx = prev.findIndex((item) => item.prep_id === updated.prep_id);
        if (idx === -1) return [updated, ...prev];
        const copy = [...prev];
        copy[idx] = updated;
        return copy;
      });
      setBanner(msg);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Operation failed.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleOpenWorkspace = async () => {
    if (!selectedJobId) return;
    await runAction(
      () => createInterviewWorkspace(profileId, { job_id: selectedJobId }),
      "Local interview preparation workspace generated from verified profile, job, and employer evidence.",
    );
  };

  const handlePreviewAI = async () => {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const preview = await previewInterviewAI(profileId, active.prep_id, {
        includeVerifiedHighlights: includeHighlightsAI,
      });
      setAiPreview(preview);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Unable to prepare AI practice preview.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmGenerateAI = async () => {
    if (!active || !aiPreview) return;
    await runAction(
      () =>
        generateInterviewAI(profileId, active.prep_id, {
          consent_granted: true,
          consent_token: aiPreview.consent_token,
          outbound_text: aiPreview.outbound_text,
          included_context: aiPreview.included_context,
          model_tier: aiPreview.model_tier,
        }),
      "AI practice questions added (marked explicitly as unconfirmed practice items).",
    );
    setAiPreview(null);
  };

  const latestSession = active?.mock_sessions[0] ?? null;
  const activeUnansweredTurn =
    latestSession?.turns.find((t) => t.answer_text === null) ?? null;

  return (
    <div className="stack">
      <section className="card">
        <div className="card__header">
          <div>
            <h2 className="card__title">Interview Intelligence &amp; Preparation</h2>
            <p className="card__subtitle">
              Role-specific study plans, evidence-grounded project questions, public insight
              provenance, and adaptive mock interviews. Predicted questions are never presented as
              confirmed employer questions.
            </p>
          </div>
          <span className="badge badge--ok">
            {isHostedMode ? "PostgreSQL + KMS Protected" : "Local-First & SQLCipher Protected"}
          </span>
        </div>

        <div className="form-grid">
          <div className="field">
            <label className="field__label" htmlFor="interview-job-select">
              Opportunity
            </label>
            <select
              id="interview-job-select"
              className="input"
              value={selectedJobId}
              onChange={(e) => setSelectedJobId(e.target.value)}
            >
              <option value="">-- Select prioritized opportunity --</option>
              {decisions?.decisions.map((d) => (
                <option key={d.job_id} value={d.job_id}>
                  {d.job.title} — {d.employer?.canonical_name ?? d.job.employer_name ?? "Employer"} (
                  {d.pursuit_classification.replaceAll("_", " ")})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label className="field__label" htmlFor="interview-existing-select">
              Saved Interview Workspaces ({workspaces.length})
            </label>
            <select
              id="interview-existing-select"
              className="input"
              value={active?.prep_id ?? ""}
              onChange={(e) => {
                const targetId = e.target.value;
                if (!targetId) return;
                void runAction(
                  () => getInterviewWorkspace(profileId, targetId),
                  "Loaded saved interview workspace.",
                );
              }}
            >
              <option value="">Select workspace...</option>
              {workspaces.map((ws) => (
                <option key={ws.prep_id} value={ws.prep_id}>
                  {ws.job.title} ({ws.status} · {ws.progress.questions_attempted}/
                  {ws.progress.questions_total} attempted)
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="card__actions">
          <button
            type="button"
            className="button"
            disabled={busy || !selectedJobId}
            onClick={() => void handleOpenWorkspace()}
          >
            {busy ? "Working..." : "Prepare / Open Interview Workspace"}
          </button>
          {!loading && (decisions?.decisions.length ?? 0) === 0 && workspaces.length === 0 && (
            <>
              {onNavigateTab && (
                <>
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => onNavigateTab("discovery")}
                  >
                    Go to Discovery
                  </button>
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => onNavigateTab("priorities")}
                  >
                    Go to Action Queue
                  </button>
                </>
              )}
            </>
          )}
        </div>
        {!loading && (decisions?.decisions.length ?? 0) === 0 && workspaces.length === 0 && (
          <p className="muted status-note">
            No prioritized opportunities available yet. Register and crawl a job source in{" "}
            <strong>Discovery</strong>, then synthesize decisions in{" "}
            <strong>Action Queue</strong> to begin interview preparation.
          </p>
        )}
      </section>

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

      {loading && <p className="muted">Loading interview workspaces...</p>}

      {active && (
        <>
          <section className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">
                  {active.job.title} —{" "}
                  {active.employer?.canonical_name ?? active.job.employer_name ?? "Employer"}
                </h3>
                <p className="card__subtitle">
                  Linked App Prep: {active.app_prep_id ? <code>{active.app_prep_id}</code> : "None"}{" "}
                  &middot; Verification: <strong>{active.verification.status}</strong>
                </p>
              </div>
              <div className="badge-row">
                <span className="badge badge--neutral">
                  Questions: {active.progress.questions_attempted}/{active.progress.questions_total}
                </span>
                <span className="badge badge--ok">
                  Completed Topics: {active.progress.completed_topics}
                </span>
                <span className="badge badge--warn">
                  Weak Areas: {active.progress.weak_areas_count}
                </span>
                  <span className="badge badge--neutral">
                    Mock Turns Answered: {active.progress.total_turns_answered}
                  </span>
                  <Link
                    href={`/applications?jobId=${encodeURIComponent(active.job_id)}`}
                    className="button button--secondary button--sm"
                  >
                    Application Prep &rarr;
                  </Link>
                </div>
            </div>

            <div className="form-grid">
              <div>
                <h4>Confirmed vs. Inferred Technical Focus</h4>
                <ul>
                  {active.plan.technical_requirements.map((req, idx) => (
                    <li key={`${req.label}-${idx}`}>
                      <strong>{req.label}</strong> —{" "}
                      <span>
                        {req.confirmation_status === "confirmed_job_requirement"
                          ? "Confirmed Job Requirement"
                          : "Inferred Study Priority"}
                      </span>{" "}
                      ({req.candidate_status})
                    </li>
                  ))}
                </ul>

                <h4>Potential Skill &amp; Evidence Gaps</h4>
                {active.plan.potential_skill_gaps.length === 0 ? (
                  <p className="muted">No major skill gaps detected against verified profile.</p>
                ) : (
                  <ul>
                    {active.plan.potential_skill_gaps.map((gap, i) => (
                      <li key={`${gap.requirement}-${i}`}>
                        <strong>{gap.requirement}</strong> [{gap.priority}]: {gap.study_guidance}
                        <br />
                        <span className="muted">Clarify: {gap.clarifying_question}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div>
                <h4>Relevant Verified Skills &amp; Projects</h4>
                {active.plan.relevant_skills_and_projects.length === 0 ? (
                  <p className="muted">
                    Add verified work experience or project entries to link individual ownership details.
                  </p>
                ) : (
                  <ul>
                    {active.plan.relevant_skills_and_projects.map((item, i) => (
                      <li key={`${item.attribute_path}-${i}`}>
                        <strong>{item.title}</strong> ({item.kind} · {item.verification_status})
                        <br />
                        <span className="muted">{item.relevance_note}</span>
                        {item.missing_ownership_details.length > 0 && (
                          <div className="muted">
                            Missing info: {item.missing_ownership_details[0]}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}

                <h4>Questions to Ask the Interviewer</h4>
                <ul>
                  {active.plan.questions_to_ask_interviewer.map((q, i) => (
                    <li key={i}>
                      <strong>{q.question}</strong>
                      <br />
                      <span className="muted">
                        {q.purpose} ({q.grounded_in})
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            </div>

            <hr />
            <h4>Preparation Topics &amp; Weak-Area Tracking</h4>
            <div className="stack">
              {active.topics.map((topic) => (
                <div key={topic.topic_id} className="badge-row">
                  <span>
                    <strong>{topic.title}</strong> ({topic.status}
                    {topic.weak_area ? " · Weak Area" : ""} · {topic.attempts_count} attempts)
                  </span>
                  <button
                    type="button"
                    className="button button--secondary"
                    disabled={busy}
                    onClick={() => {
                      const nextStatus: InterviewTopicStatus =
                        topic.status === "completed" ? "needs_review" : "completed";
                      void runAction(
                        () =>
                          updateInterviewTopicStatus(profileId, active.prep_id, topic.topic_id, {
                            status: nextStatus,
                            weak_area: nextStatus === "needs_review",
                          }),
                        `Updated topic '${topic.title}' to ${nextStatus}.`,
                      );
                    }}
                  >
                    {topic.status === "completed" ? "Revisit as Weak Area" : "Mark Completed"}
                  </button>
                </div>
              ))}
            </div>
          </section>

          <section className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">Interactive Mock Interview</h3>
                <p className="card__subtitle">
                  Asks one question at a time, evaluates across 6 structured dimensions, and adapts
                  follow-up questions when ownership, depth, or unverified claims need sharpening.
                </p>
              </div>
            </div>

            <div className="form-grid">
              <div className="field">
                <label className="field__label" htmlFor="mock-focus-select">
                  Interview Focus
                </label>
                <select
                  id="mock-focus-select"
                  className="input"
                  value={focusArea}
                  onChange={(e) => setFocusArea(e.target.value as MockFocusArea)}
                >
                  {FOCUS_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="card__actions">
                <button
                  type="button"
                  className="button"
                  disabled={busy}
                  onClick={() =>
                    void runAction(
                      () => startMockInterviewSession(profileId, active.prep_id, { focus_area: focusArea }),
                      "Started new mock interview session.",
                    )
                  }
                >
                  Start New Mock Session
                </button>
              </div>
            </div>

            {latestSession && (
              <div className="stack">
                <div className="badge-row">
                  <span className="badge badge--neutral">
                    Session: {latestSession.status} ({latestSession.focus_area})
                  </span>
                  {latestSession.status === "in_progress" && (
                    <button
                      type="button"
                      className="button button--secondary"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => pauseMockInterviewSession(profileId, active.prep_id, latestSession.session_id),
                          "Mock interview session paused.",
                        )
                      }
                    >
                      Pause Session
                    </button>
                  )}
                  {latestSession.status === "paused" && (
                    <button
                      type="button"
                      className="button"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => resumeMockInterviewSession(profileId, active.prep_id, latestSession.session_id),
                          "Mock interview session resumed.",
                        )
                      }
                    >
                      Resume Session
                    </button>
                  )}
                  {latestSession.status !== "completed" && (
                    <button
                      type="button"
                      className="button button--secondary"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => finishMockInterviewSession(profileId, active.prep_id, latestSession.session_id),
                          "Mock interview session finished and saved to history.",
                        )
                      }
                    >
                      Finish Session
                    </button>
                  )}
                </div>

                {activeUnansweredTurn && latestSession.status === "in_progress" && (
                  <div className="card">
                    <p className="muted">
                      Turn {activeUnansweredTurn.turn_number} ({activeUnansweredTurn.question_category}
                      {activeUnansweredTurn.is_follow_up
                        ? ` · Adaptive Follow-up: ${activeUnansweredTurn.adaptation_reason}`
                        : ""}
                      )
                    </p>
                    <p>
                      <strong>{activeUnansweredTurn.question_text}</strong>
                    </p>
                    <textarea
                      className="input textarea"
                      rows={4}
                      value={mockAnswer}
                      onChange={(e) => setMockAnswer(e.target.value)}
                      placeholder="Write your concrete response: what you personally built/owned, architectural trade-offs, testing/validation, and results..."
                    />
                    <div className="card__actions">
                      <button
                        type="button"
                        className="button"
                        disabled={busy || !mockAnswer.trim()}
                        onClick={async () => {
                          const text = mockAnswer;
                          setMockAnswer("");
                          await runAction(
                            () =>
                              submitMockInterviewAnswer(
                                profileId,
                                active.prep_id,
                                latestSession.session_id,
                                text,
                              ),
                            "Answer evaluated and session progressed.",
                          );
                        }}
                      >
                        Submit Answer
                      </button>
                    </div>
                  </div>
                )}

                {latestSession.turns
                  .filter((t) => t.answer_text !== null)
                  .map((turn) => (
                    <div key={turn.turn_id} className="card">
                      <p>
                        <strong>
                          Turn {turn.turn_number}: {turn.question_text}
                        </strong>
                      </p>
                      <p className="muted">Your response: {turn.answer_text}</p>
                      {turn.evaluation && (
                        <div>
                          <p>
                            <strong>Guidance:</strong> {turn.evaluation.overall_guidance}
                          </p>
                          <div className="badge-row">
                            <span className="badge badge--neutral">
                              Relevance: {turn.evaluation.relevance.score}/5
                            </span>
                            <span className="badge badge--neutral">
                              Tech: {turn.evaluation.technical_correctness.assessable ? `${turn.evaluation.technical_correctness.score}/5` : "N/A"}
                            </span>
                            <span className="badge badge--neutral">
                              Clarity: {turn.evaluation.clarity.score}/5
                            </span>
                            <span className="badge badge--neutral">
                              Evidence: {turn.evaluation.evidence_and_examples.score}/5
                            </span>
                            <span className="badge badge--neutral">
                              Depth: {turn.evaluation.reasoning_and_depth.score}/5
                            </span>
                            <span className="badge badge--neutral">
                              Completeness: {turn.evaluation.completeness.score}/5
                            </span>
                          </div>
                          {turn.evaluation.suggested_improvements.length > 0 && (
                            <ul>
                              {turn.evaluation.suggested_improvements.map((imp, i) => (
                                <li key={i}>{imp}</li>
                              ))}
                            </ul>
                          )}
                          <p className="muted">{turn.evaluation.subjective_disclaimer}</p>
                        </div>
                      )}
                    </div>
                  ))}
              </div>
            )}
          </section>

          <section className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">
                  Question Intelligence &amp; Public Employer Insights ({active.questions.length})
                </h3>
                <p className="card__subtitle">
                  Every question retains provenance, missing-information prompts, and epistemic status.
                </p>
              </div>
              <div className="card__actions">
                <label>
                  <input
                    type="checkbox"
                    checked={includeHighlightsAI}
                    onChange={(e) => setIncludeHighlightsAI(e.target.checked)}
                  />{" "}
                  Include minimal verified skill titles in AI preview
                </label>
                <button
                  type="button"
                  className="button button--secondary"
                  disabled={busy}
                  onClick={() => void handlePreviewAI()}
                >
                  Preview Optional Gemini Practice Questions
                </button>
              </div>
            </div>

            {aiConsentCheck && !aiConsentCheck.satisfied && (
              <div className="warning-box status-note" role="status">
                <p className="warning-box__title">
                  External AI Permission Required ({aiConsentCheck.reason_code ?? "consent_required"})
                </p>
                <p className="muted">
                  {aiConsentCheck.reason_message ??
                    "Grant scoped interview preparation consent in Settings before transmitting practice context to Gemini."}
                </p>
                <p>
                  <Link href="/settings#ai-consent">Manage External AI Consent in Settings</Link>
                </p>
              </div>
            )}

            {aiPreview && (
              <div className="subform">
                <h4>Confirm Outbound Gemini Payload</h4>
                <p className="muted">
                  Destination: {aiPreview.destination} &middot; Model: {aiPreview.model_id} &middot;
                  Redactions: {aiPreview.redaction_count}
                </p>
                <pre className="preview__content">{aiPreview.outbound_text}</pre>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={busy || (aiConsentCheck !== null && !aiConsentCheck.satisfied)}
                    onClick={() => void handleConfirmGenerateAI()}
                  >
                    Grant Single-Use Consent &amp; Generate Practice Questions
                  </button>
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => setAiPreview(null)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}

            <div className="stack">
              {active.questions.map((q) => {
                const badge = ORIGIN_LABELS[q.origin_kind];
                return (
                  <div key={q.question_id} className="card">
                    <div className="badge-row">
                      <span className={`badge ${badge.tone}`}>{badge.label}</span>
                      <span className="badge badge--neutral">{q.question_category}</span>
                      {q.is_attempted && <span className="badge badge--ok">Attempted</span>}
                    </div>
                    <p>
                      <strong>{q.question_text}</strong>
                    </p>
                    <p className="muted">{q.confirmation_disclaimer}</p>
                    {q.missing_information.length > 0 && (
                      <div className="alert">
                        <p className="alert__title">Missing Profile Context (Do Not Guess)</p>
                        <ul>
                          {q.missing_information.map((m, idx) => (
                            <li key={idx}>{m}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    <div className="form-grid">
                      <div className="field">
                        <label className="field__label">Missing Details / Individual Scope Clarification</label>
                        <input
                          type="text"
                          className="input"
                          value={clarifications[q.question_id] ?? ""}
                          onChange={(e) =>
                            setClarifications((prev) => ({
                              ...prev,
                              [q.question_id]: e.target.value,
                            }))
                          }
                          placeholder="Clarify what you personally built, tested, or decided..."
                        />
                      </div>
                      <div className="field">
                        <label className="field__label">Preparation Notes</label>
                        <input
                          type="text"
                          className="input"
                          value={questionNotes[q.question_id] ?? ""}
                          onChange={(e) =>
                            setQuestionNotes((prev) => ({
                              ...prev,
                              [q.question_id]: e.target.value,
                            }))
                          }
                          placeholder="Talking points and key evidence..."
                        />
                      </div>
                    </div>
                    <div className="card__actions">
                      <button
                        type="button"
                        className="button button--secondary"
                        disabled={busy}
                        onClick={() =>
                          void runAction(
                            () =>
                              updateInterviewQuestionNotes(
                                profileId,
                                active.prep_id,
                                q.question_id,
                                {
                                  clarification_note: clarifications[q.question_id] ?? null,
                                  preparation_notes: questionNotes[q.question_id] ?? null,
                                },
                              ),
                            "Saved preparation notes locally.",
                          )
                        }
                      >
                        Save Notes
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>

            <hr />
            <h4>Record External Public Interview Insight</h4>
            <div className="form-grid">
              <div className="field">
                <label className="field__label">Insight Title</label>
                <input
                  type="text"
                  className="input"
                  value={insightTitle}
                  onChange={(e) => setInsightTitle(e.target.value)}
                  placeholder="e.g. Official Engineering Interview Guide / Public Post"
                />
              </div>
              <div className="field">
                <label className="field__label">Source URL (Public HTTP/HTTPS)</label>
                <input
                  type="url"
                  className="input"
                  value={insightUrl}
                  onChange={(e) => setInsightUrl(e.target.value)}
                  placeholder="https://..."
                />
              </div>
              <div className="field">
                <label className="field__label">Source Type</label>
                <select
                  className="input"
                  value={insightSourceType}
                  onChange={(e) => setInsightSourceType(e.target.value as InsightSourceType)}
                >
                  <option value="official_employer">Official Employer Source</option>
                  <option value="third_party_public">Third-Party Public Article</option>
                  <option value="anonymous_report">Anonymous Community Report (Anecdotal)</option>
                </select>
              </div>
              <div className="field">
                <label className="field__label">Summary</label>
                <input
                  type="text"
                  className="input"
                  value={insightSummary}
                  onChange={(e) => setInsightSummary(e.target.value)}
                  placeholder="Key focus or process step described..."
                />
              </div>
            </div>
            <div className="card__actions">
              <label>
                <input
                  type="checkbox"
                  checked={fetchPublicUrl}
                  onChange={(e) => setFetchPublicUrl(e.target.checked)}
                />{" "}
                Fetch public URL content safely (robots/SSRF checked)
              </label>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy || !insightTitle.trim()}
                onClick={async () => {
                  await runAction(
                    () =>
                      addExternalInterviewInsight(profileId, active.prep_id, {
                        title: insightTitle.trim(),
                        source_url: insightUrl.trim() || null,
                        summary: insightSummary.trim() || null,
                        source_type: insightSourceType,
                        fetch_public_url: fetchPublicUrl,
                      }),
                    "Added provenance-tracked interview insight.",
                  );
                  setInsightTitle("");
                  setInsightUrl("");
                  setInsightSummary("");
                }}
              >
                Add Interview Insight
              </button>
            </div>

            {active.insights.length > 0 && (
              <ul>
                {active.insights.map((ins) => (
                  <li key={ins.insight_id}>
                    <strong>{ins.title}</strong> ({ins.origin_kind} · confidence{" "}
                    {ins.confidence.toFixed(2)}
                    {ins.is_anecdotal ? " · ANECDOTAL" : ""}) — {ins.summary}
                    <br />
                    <span className="muted">
                      Source: {ins.source_url ?? "Employer profile"} &middot; Retrieved:{" "}
                      {ins.published_or_retrieved_at} &middot; {ins.anecdote_notice}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  );
}
