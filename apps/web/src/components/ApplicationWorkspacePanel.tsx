"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import type {
  ApplicationPrepWorkspaceResponse,
  ApplicationQuestionType,
  ConsentCheckResponse,
  ConsentDataCategory,
  DecisionListResponse,
  ExportFormat,
  ResumeExtractionResponse,
  ReviewDecisionStatus,
  SuggestionPreviewResponse,
} from "@pursue/contracts";
import {
  answerApplicationQuestion,
  ApiClientError,
  approveApplicationPackage,
  checkConsentReadiness,
  confirmExternalSubmission,
  createApplicationWorkspace,
  downloadExportedPackageBinary,
  exportApplicationPackage,
  generateApplicationAI,
  generateCoverLetter,
  generateTailoredResume,
  getApplicationWorkspace,
  getDocumentStorageCapabilities,
  getExportDownloadUrl,
  listApplicationWorkspaces,
  listPrioritizedDecisions,
  previewApplicationAI,
  reviewTailoredResume,
  updateApplicationQuestion,
  updateCoverLetter,
} from "@/lib/api-client";

interface ApplicationWorkspacePanelProps {
  profileId: string;
  refreshToken: number;
  latestExtraction: ResumeExtractionResponse | null;
  isHostedMode?: boolean;
  initialJobId?: string;
  initialPrepId?: string;
  onNavigateTab?: (tab: "discovery" | "priorities") => void;
}

const QUESTION_TYPES: { value: ApplicationQuestionType; label: string }[] = [
  { value: "professional_introduction", label: "Professional Introduction" },
  { value: "relevant_experience", label: "Relevant Experience" },
  { value: "project_description", label: "Project Description" },
  { value: "technical_skills", label: "Technical Skills" },
  { value: "problem_solving", label: "Problem Solving" },
  { value: "career_motivation", label: "Career Motivation" },
  { value: "role_specific", label: "Role-Specific Question" },
  { value: "compensation_and_availability", label: "Compensation & Availability" },
];

export function ApplicationWorkspacePanel({
  profileId,
  refreshToken,
  latestExtraction,
  isHostedMode = false,
  initialJobId,
  initialPrepId,
  onNavigateTab,
}: ApplicationWorkspacePanelProps) {
  const [workspaces, setWorkspaces] = useState<ApplicationPrepWorkspaceResponse[]>([]);
  const [decisions, setDecisions] = useState<DecisionListResponse | null>(null);
  const [active, setActive] = useState<ApplicationPrepWorkspaceResponse | null>(null);
  const [selectedJobId, setSelectedJobId] = useState<string>("");

  const [resumeDraftText, setResumeDraftText] = useState("");
  const [coverDraftText, setCoverDraftText] = useState("");
  const [questionType, setQuestionType] =
    useState<ApplicationQuestionType>("professional_introduction");
  const [questionPrompt, setQuestionPrompt] = useState("Tell us about your relevant background.");
  const [questionEdits, setQuestionEdits] = useState<Record<string, string>>({});

  const [aiPreview, setAiPreview] = useState<SuggestionPreviewResponse | null>(null);
  const [includeOrigResumeAI, setIncludeOrigResumeAI] = useState(false);
  const [aiConsentCheck, setAiConsentCheck] = useState<ConsentCheckResponse | null>(null);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const cats: ConsentDataCategory[] = [
      "experience_and_project_summaries",
      "job_posting_context",
      "employer_public_summary",
      ...(includeOrigResumeAI ? (["sanitized_resume_text"] as const) : []),
    ];
    void checkConsentReadiness(
      {
        consent_purpose: "application_tailoring",
        provider: "gemini",
        model_tier: "primary",
        required_categories: cats,
        include_document_content: includeOrigResumeAI,
      },
      controller.signal,
    )
      .then(setAiConsentCheck)
      .catch(() => setAiConsentCheck(null));
    return () => controller.abort();
  }, [active?.prep_id, includeOrigResumeAI]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const syncActive = useCallback((ws: ApplicationPrepWorkspaceResponse) => {
    setActive(ws);
    setResumeDraftText(ws.resume_versions[0]?.rendered_text ?? "");
    setCoverDraftText(ws.cover_letter_versions[0]?.letter_text ?? "");
    const qMap: Record<string, string> = {};
    for (const q of ws.question_responses) {
      qMap[q.question_id] = q.answer_text;
    }
    setQuestionEdits(qMap);
  }, []);

  const loadAll = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [wsRes, decRes] = await Promise.all([
          listApplicationWorkspaces(profileId, signal),
          listPrioritizedDecisions(profileId, {}, signal).catch(() => null),
        ]);
        setWorkspaces(wsRes.applications);
        setDecisions(decRes);
        if (decRes && decRes.decisions.length > 0) {
          setSelectedJobId(
            (prev) => initialJobId || prev || decRes.decisions[0].job_id,
          );
        } else if (initialJobId) {
          setSelectedJobId((prev) => prev || initialJobId);
        }
        if (wsRes.applications.length > 0) {
          setActive((prev) => {
            if (initialPrepId) {
              const target = wsRes.applications.find((w) => w.prep_id === initialPrepId);
              if (target) {
                syncActive(target);
                return target;
              }
            }
            if (!prev) {
              if (initialJobId) {
                const byJob = wsRes.applications.find((w) => w.job_id === initialJobId);
                if (byJob) {
                  syncActive(byJob);
                  return byJob;
                }
              }
              syncActive(wsRes.applications[0]);
              return wsRes.applications[0];
            }
            const refreshed = wsRes.applications.find((w) => w.prep_id === prev.prep_id);
            if (refreshed) {
              syncActive(refreshed);
              return refreshed;
            }
            return prev;
          });
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load application workspaces.",
        );
      } finally {
        setLoading(false);
      }
    },
    [initialJobId, initialPrepId, profileId, syncActive],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadAll(controller.signal);
    return () => controller.abort();
  }, [loadAll, refreshToken]);

  async function handleCreateWorkspace(createNew = false) {
    if (!selectedJobId) {
      setError("Select a discovered or prioritized job first.");
      return;
    }
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const ws = await createApplicationWorkspace(profileId, {
        job_id: selectedJobId,
        original_resume_reference: latestExtraction?.extraction_id ?? null,
        original_resume_text: latestExtraction?.extracted_text ?? null,
        create_new: createNew,
      });
      syncActive(ws);
      const list = await listApplicationWorkspaces(profileId);
      setWorkspaces(list.applications);
      setBanner(`Opened application workspace for ${ws.job.title} — ${ws.job.employer_name}.`);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to create application workspace.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleSelectWorkspace(prepId: string) {
    setError(null);
    setAiPreview(null);
    try {
      const ws = await getApplicationWorkspace(profileId, prepId);
      syncActive(ws);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to load application workspace.",
      );
    }
  }

  async function handleGenerateLocalResume() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await generateTailoredResume(profileId, active.prep_id);
      syncActive(updated);
      setBanner("Generated local evidence-grounded resume draft (pending candidate review).");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Generation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleReviewResume(
    changeDecisions: Record<string, ReviewDecisionStatus> = {},
    saveText = false,
  ) {
    if (!active || !active.resume_versions[0]) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await reviewTailoredResume(
        profileId,
        active.prep_id,
        active.resume_versions[0].version_id,
        {
          edited_rendered_text: saveText ? resumeDraftText : null,
          change_decisions: changeDecisions,
        },
      );
      syncActive(updated);
      setBanner("Saved candidate resume review and claim integrity check.");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Review failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleGenerateCoverLetter() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await generateCoverLetter(profileId, active.prep_id);
      syncActive(updated);
      setBanner("Generated local cover letter draft grounded in verified evidence.");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Cover letter failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveCoverLetter(reviewStatus?: ReviewDecisionStatus) {
    if (!active || !active.cover_letter_versions[0]) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await updateCoverLetter(
        profileId,
        active.prep_id,
        active.cover_letter_versions[0].version_id,
        {
          letter_text: coverDraftText,
          review_status: reviewStatus ?? null,
        },
      );
      syncActive(updated);
      setBanner("Saved cover letter revision.");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Update failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleAnswerQuestion() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await answerApplicationQuestion(profileId, active.prep_id, {
        question_type: questionType,
        question_prompt: questionPrompt,
      });
      syncActive(updated);
      setBanner("Prepared grounded answer draft (any missing details are flagged).");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Question draft failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleUpdateQuestion(questionId: string, reviewStatus?: ReviewDecisionStatus) {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await updateApplicationQuestion(profileId, active.prep_id, questionId, {
        answer_text: questionEdits[questionId] ?? null,
        review_status: reviewStatus ?? null,
      });
      syncActive(updated);
      setBanner("Saved question response revision.");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Update failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreviewAI() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const preview = await previewApplicationAI(profileId, active.prep_id, {
        includeOriginalResume: includeOrigResumeAI,
      });
      setAiPreview(preview);
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Preview failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleGenerateConsentedAI() {
    if (!active || !aiPreview) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await generateApplicationAI(profileId, active.prep_id, {
        consent_granted: true,
        consent_token: aiPreview.consent_token,
        outbound_text: aiPreview.outbound_text,
        included_context: aiPreview.included_context,
        model_tier: aiPreview.model_tier,
      });
      setAiPreview(null);
      syncActive(updated);
      setBanner("Generated consented Gemini draft (flagged for candidate verification before approval).");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "AI generation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleApprovePackage() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await approveApplicationPackage(profileId, active.prep_id, true);
      syncActive(updated);
      setBanner("Candidate approved application package. Final export formats are now unlocked.");
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Approval failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleExport(fmt: ExportFormat) {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const blob = await exportApplicationPackage(profileId, active.prep_id, fmt);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      const ext = fmt === "markdown" ? "md" : fmt;
      a.download = `pursue_application.${ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      const refreshed = await getApplicationWorkspace(profileId, active.prep_id);
      syncActive(refreshed);
      setBanner(`Exported candidate-approved ${fmt.toUpperCase()} package.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? `${err.message} (${err.code})` : "Export failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDownloadStoredExport(
    exportId: string,
    filename: string,
    hasDocumentId: boolean,
  ) {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      if (isHostedMode && hasDocumentId) {
        const caps = await getDocumentStorageCapabilities().catch(() => null);
        if (caps?.presigned_supported) {
          const dl = await getExportDownloadUrl(profileId, active.prep_id, exportId);
          const a = document.createElement("a");
          a.href = dl.download_url;
          a.download = dl.filename;
          a.rel = "noopener noreferrer";
          document.body.appendChild(a);
          a.click();
          a.remove();
          setBanner(
            `Prepared short-lived encrypted download (${dl.expires_in_seconds}s) for ${dl.filename}.`,
          );
          return;
        }
      }

      const blob = await downloadExportedPackageBinary(profileId, active.prep_id, exportId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      setBanner(`Downloaded ${filename}.`);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Download failed or download link expired.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmSubmitted() {
    if (!active) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await confirmExternalSubmission(profileId, active.prep_id);
      syncActive(updated);
      setBanner("Marked application as submitted externally per candidate confirmation.");
    } catch (err) {
      setError(
        err instanceof ApiClientError ? `${err.message} (${err.code})` : "Confirmation failed.",
      );
    } finally {
      setBusy(false);
    }
  }

  const latestResume = active?.resume_versions[0] ?? null;
  const latestCover = active?.cover_letter_versions[0] ?? null;
  const isApproved =
    active?.status === "approved" ||
    active?.status === "exported" ||
    active?.status === "submitted_externally";

  return (
    <div className="stack">
      <section className="card" aria-labelledby="app-prep-heading">
        <div className="card__header">
          <div>
            <h2 id="app-prep-heading" className="card__title">
              Application Intelligence &amp; Preparation Workspace
            </h2>
            <p className="card__subtitle">
              Prepare truthful, evidence-backed application materials without inventing metrics or
              overwriting your original resume. Candidate approval is mandatory before exporting
              final materials.
            </p>
          </div>
          <span className="badge badge--ok">
            {isHostedMode ? "PostgreSQL + KMS Protected" : "Local-First & SQLCipher Protected"}
          </span>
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

        <div className="form-grid">
          <label className="field field--full">
            <span className="field__label">Target Opportunity</span>
            <select
              className="input"
              value={selectedJobId}
              onChange={(e) => setSelectedJobId(e.target.value)}
            >
              <option value="">-- Select prioritized opportunity --</option>
              {decisions?.decisions.map((d) => (
                <option key={d.job_id} value={d.job_id}>
                  {d.job.title} — {d.job.employer_name} ({d.pursuit_classification.replaceAll("_", " ")})
                </option>
              ))}
            </select>
          </label>
        </div>

        <div className="card__actions">
          <button
            type="button"
            className="button"
            disabled={busy || !selectedJobId}
            onClick={() => void handleCreateWorkspace(false)}
          >
            Open / Prepare Application
          </button>
          <button
            type="button"
            className="button button--secondary"
            disabled={busy || !selectedJobId}
            onClick={() => void handleCreateWorkspace(true)}
          >
            Start New Preparation Version
          </button>
          {!loading && (decisions?.decisions.length ?? 0) === 0 && workspaces.length === 0 && onNavigateTab && (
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
        </div>

        {!loading && (decisions?.decisions.length ?? 0) === 0 && workspaces.length === 0 && (
          <p className="muted status-note">
            No prioritized opportunities available yet. Register and crawl a job source in{" "}
            <strong>Discovery</strong>, then synthesize decisions in{" "}
            <strong>Action Queue</strong> to prepare an application package.
          </p>
        )}

        {!loading && workspaces.length > 0 && (
          <div className="tabs" aria-label="Saved application workspaces">
            {workspaces.map((ws) => (
              <button
                key={ws.prep_id}
                type="button"
                className={`tab ${active?.prep_id === ws.prep_id ? "tab--active" : ""}`}
                onClick={() => void handleSelectWorkspace(ws.prep_id)}
              >
                {ws.job.title} ({ws.status.replaceAll("_", " ")})
              </button>
            ))}
          </div>
        )}
      </section>

      {active && (
        <div className="stack">
          <section className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">
                  {active.job.title} — {active.job.employer_name}
                </h3>
                <p className="card__subtitle">
                  Status: <strong>{active.status.replaceAll("_", " ")}</strong> · Vacancy:{" "}
                  {active.verification.status.replaceAll("_", " ")}
                  {active.decision
                    ? ` · Pursuit: ${active.decision.pursuit_classification.replaceAll("_", " ")}`
                    : ""}
                </p>
              </div>
              <div className="opportunity-badges">
                <span className={`badge ${isApproved ? "badge--ok" : "badge--warn"}`}>
                  {isApproved ? "Candidate Approved" : "Draft / Pending Approval"}
                </span>
                {active.original_resume_reference && (
                  <span className="badge badge--neutral">Original Resume Linked</span>
                )}
              </div>
            </div>

            {active.employer?.summary && (
              <p className="muted">Employer Overview: {active.employer.summary}</p>
            )}

            <div className="card__actions">
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void handleApprovePackage()}
              >
                Approve Application Package
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy || !isApproved}
                onClick={() => void handleExport("pdf")}
              >
                Export Approved PDF
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy || !isApproved}
                onClick={() => void handleExport("docx")}
              >
                Export Approved DOCX
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy || !isApproved}
                onClick={() => void handleExport("markdown")}
              >
                Export Approved Markdown
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={busy || !isApproved}
                onClick={() => void handleConfirmSubmitted()}
              >
                Confirm Submitted Externally
              </button>
              <Link
                href={`/interviews?jobId=${encodeURIComponent(active.job_id)}`}
                className="button button--secondary"
              >
                Prepare Interview &rarr;
              </Link>
            </div>
          </section>

          <section className="card">
            <div className="card__header">
              <div>
                <h3 className="card__title">1. Tailored Resume Editor (Evidence-Grounded)</h3>
                <p className="card__subtitle">
                  Original resume content is preserved read-only. Generated drafts are never marked
                  approved by default.
                </p>
              </div>
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void handleGenerateLocalResume()}
              >
                Generate Local Tailored Draft
              </button>
            </div>

            {active.original_resume_text && (
              <details className="snapshot-raw">
                <summary>View Preserved Original Resume (Immutable)</summary>
                <pre className="preview__content">{active.original_resume_text}</pre>
              </details>
            )}

            {latestResume && (
              <div className="stack">
                <p className="muted">
                  Version v{latestResume.version_number} ({latestResume.generation_mode}) · Review:{" "}
                  <strong>{latestResume.review_status}</strong>
                </p>

                {latestResume.warnings.length > 0 && (
                  <div className="warning-box">
                    <p className="warning-box__title">Claim Integrity Warnings</p>
                    <ul className="warning-box__list">
                      {latestResume.warnings.map((w, idx) => (
                        <li key={idx}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {latestResume.proposed_changes.map((ch) => (
                  <div key={ch.change_id} className="evidence-card">
                    <div className="evidence-card__top">
                      <strong>{ch.title}</strong>
                      <span className="badge badge--info">{ch.review_decision}</span>
                    </div>
                    {ch.original_excerpt && (
                      <p className="muted">Original: {ch.original_excerpt}</p>
                    )}
                    <p>Proposed: {ch.proposed_excerpt}</p>
                    <p className="muted">{ch.rationale}</p>
                    <div className="card__actions">
                      <button
                        type="button"
                        className="button button--secondary"
                        disabled={busy}
                        onClick={() =>
                          void handleReviewResume({ [ch.change_id]: "accepted" }, false)
                        }
                      >
                        Accept Change
                      </button>
                      <button
                        type="button"
                        className="button button--secondary"
                        disabled={busy}
                        onClick={() =>
                          void handleReviewResume({ [ch.change_id]: "rejected" }, false)
                        }
                      >
                        Reject Change
                      </button>
                    </div>
                  </div>
                ))}

                <label className="field">
                  <span className="field__label">Editable Tailored Resume Text</span>
                  <textarea
                    className="input"
                    rows={10}
                    value={resumeDraftText}
                    onChange={(e) => setResumeDraftText(e.target.value)}
                  />
                </label>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={busy}
                    onClick={() => void handleReviewResume({}, true)}
                  >
                    Save Edited Resume &amp; Re-Validate Claims
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="card">
            <div className="card__header">
              <h3 className="card__title">2. Cover Letter Draft</h3>
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void handleGenerateCoverLetter()}
              >
                Generate Local Cover Letter
              </button>
            </div>
            {latestCover && (
              <div className="stack">
                {latestCover.warnings.length > 0 && (
                  <div className="warning-box">
                    <ul className="warning-box__list">
                      {latestCover.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
                <textarea
                  className="input"
                  rows={8}
                  value={coverDraftText}
                  onChange={(e) => setCoverDraftText(e.target.value)}
                />
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={busy}
                    onClick={() => void handleSaveCoverLetter()}
                  >
                    Save Cover Letter Edit
                  </button>
                </div>
              </div>
            )}
          </section>

          <section className="card">
            <h3 className="card__title">3. Application Question Assistant</h3>
            <div className="form-grid">
              <label className="field">
                <span className="field__label">Question Category</span>
                <select
                  className="input"
                  value={questionType}
                  onChange={(e) => setQuestionType(e.target.value as ApplicationQuestionType)}
                >
                  {QUESTION_TYPES.map((qt) => (
                    <option key={qt.value} value={qt.value}>
                      {qt.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span className="field__label">Question Prompt</span>
                <input
                  className="input"
                  type="text"
                  value={questionPrompt}
                  onChange={(e) => setQuestionPrompt(e.target.value)}
                />
              </label>
            </div>
            <div className="card__actions">
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void handleAnswerQuestion()}
              >
                Draft Local Grounded Answer
              </button>
            </div>
            {active.question_responses.map((q) => (
              <div key={q.question_id} className="evidence-card">
                <div className="evidence-card__top">
                  <strong>{q.question_prompt}</strong>
                  <span className="badge badge--info">{q.review_status}</span>
                </div>
                {q.missing_information.length > 0 && (
                  <div className="warning-box">
                    <p className="warning-box__title">Missing Information Required From Candidate</p>
                    <ul className="warning-box__list">
                      {q.missing_information.map((m, idx) => (
                        <li key={idx}>{m}</li>
                      ))}
                    </ul>
                  </div>
                )}
                <textarea
                  className="input"
                  rows={4}
                  value={questionEdits[q.question_id] ?? q.answer_text}
                  onChange={(e) =>
                    setQuestionEdits((prev) => ({ ...prev, [q.question_id]: e.target.value }))
                  }
                />
                <div className="card__actions">
                  <button
                    type="button"
                    className="button button--secondary"
                    disabled={busy}
                    onClick={() => void handleUpdateQuestion(q.question_id, "accepted")}
                  >
                    Save &amp; Accept Answer
                  </button>
                </div>
              </div>
            ))}
          </section>

          <section className="card">
            <h3 className="card__title">4. Optional Gemini Tailoring (Task 6 Consent Required)</h3>
            <p className="muted">
              Nothing leaves your machine unless you generate a PII-scrubbed outbound payload preview
              and explicitly confirm consent.
            </p>
            <label className="checkbox-item">
              <input
                type="checkbox"
                checked={includeOrigResumeAI}
                onChange={(e) => setIncludeOrigResumeAI(e.target.checked)}
              />
              <span>Include original resume text in outbound preview (still PII-scrubbed)</span>
            </label>
            <div className="card__actions">
              <button
                type="button"
                className="button button--secondary"
                disabled={busy}
                onClick={() => void handlePreviewAI()}
              >
                Preview Scrubbed Outbound Payload
              </button>
            </div>
            {aiConsentCheck && !aiConsentCheck.satisfied && (
              <div className="warning-box status-note" role="status">
                <p className="warning-box__title">
                  External AI Permission Required ({aiConsentCheck.reason_code ?? "consent_required"})
                </p>
                <p className="muted">
                  {aiConsentCheck.reason_message ??
                    "Grant scoped application tailoring consent in Settings before transmitting materials to Gemini."}
                </p>
                <p>
                  <Link href="/settings#ai-consent">Manage External AI Consent in Settings</Link>
                </p>
              </div>
            )}
            {aiPreview && (
              <div className="subform">
                <p className="muted">
                  Destination: {aiPreview.destination} · SHA-256:{" "}
                  <code>{aiPreview.payload_sha256.slice(0, 12)}...</code>
                </p>
                <pre className="preview__content">{aiPreview.outbound_text}</pre>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={busy || (aiConsentCheck !== null && !aiConsentCheck.satisfied)}
                    onClick={() => void handleGenerateConsentedAI()}
                  >
                    Confirm &amp; Generate Gemini Draft
                  </button>
                </div>
              </div>
            )}
          </section>

          {active.exports.length > 0 && (
            <section className="card">
              <h3 className="card__title">Export History</h3>
              {active.exports.map((exp) => (
                <div key={exp.export_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <div>
                      <strong>{exp.filename}</strong> ({exp.export_format.toUpperCase()} ·{" "}
                      {exp.byte_size} bytes · {new Date(exp.exported_at).toLocaleString()})
                    </div>
                    {exp.document_id && (
                      <button
                        type="button"
                        className="button button--secondary"
                        disabled={busy}
                        onClick={() =>
                          void handleDownloadStoredExport(
                            exp.export_id,
                            exp.filename,
                            Boolean(exp.document_id),
                          )
                        }
                      >
                        {isHostedMode ? "Download (Private Link)" : "Download"}
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </section>
          )}
        </div>
      )}
    </div>
  );
}
