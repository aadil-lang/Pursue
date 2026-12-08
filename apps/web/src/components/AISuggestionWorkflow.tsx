"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type {
  AcceptedSuggestionInput,
  ConsentCheckResponse,
  ConsentDataCategory,
  GeminiModelTier,
  GeminiStatusResponse,
  ResumeExtractionResponse,
  SuggestionExtractResponse,
  SuggestionPreviewResponse,
  ValidatedProfileSuggestion,
} from "@pursue/contracts";
import {
  ApiClientError,
  applyResumeSuggestions,
  checkConsentReadiness,
  extractResumeSuggestions,
  getGeminiStatus,
  previewResumeSuggestions,
} from "@/lib/api-client";

interface AISuggestionWorkflowProps {
  extraction: ResumeExtractionResponse;
  activeProfileId: string | null;
  onSuggestionsApplied: () => Promise<void>;
  isHostedMode?: boolean;
}

type SuggestionDecision = "pending" | "accepted" | "rejected";

interface EditableSuggestionState {
  decision: SuggestionDecision;
  editedClaim: string;
  editedValueText: string;
  overwriteExisting: boolean;
}

function formatSuggestionValueForEdit(value: unknown): string {
  if (typeof value === "string") return value;
  return JSON.stringify(value, null, 2);
}

function parseEditedValue(original: unknown, rawText: string): unknown {
  if (typeof original === "string") {
    return rawText.trim();
  }
  if (typeof original === "number") {
    const num = Number(rawText.trim());
    if (!Number.isFinite(num)) {
      throw new Error("Value must be a valid number.");
    }
    return num;
  }
  return JSON.parse(rawText);
}

export function AISuggestionWorkflow({
  extraction,
  activeProfileId,
  onSuggestionsApplied,
  isHostedMode = false,
}: AISuggestionWorkflowProps) {
  const [geminiStatus, setGeminiStatus] = useState<GeminiStatusResponse | null>(
    null,
  );
  const [modelTier, setModelTier] = useState<GeminiModelTier>("primary");
  const [redactPii, setRedactPii] = useState(true);
  const [includeContext, setIncludeContext] = useState(false);

  const [preview, setPreview] = useState<SuggestionPreviewResponse | null>(null);
  const [consentChecked, setConsentChecked] = useState(false);
  const [batch, setBatch] = useState<SuggestionExtractResponse | null>(null);
  const [edits, setEdits] = useState<Record<string, EditableSuggestionState>>({});

  const [busyStep, setBusyStep] = useState<
    null | "preview" | "extract" | "apply"
  >(null);
  const [error, setError] = useState<string | null>(null);
  const [applySuccess, setApplySuccess] = useState<string | null>(null);
  const [consentCheck, setConsentCheck] = useState<ConsentCheckResponse | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void getGeminiStatus(controller.signal)
      .then(setGeminiStatus)
      .catch(() => setGeminiStatus(null));
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!geminiStatus?.configured) return;
    const controller = new AbortController();
    const cats: ConsentDataCategory[] = includeContext
      ? ["sanitized_resume_text", "target_role_titles"]
      : ["sanitized_resume_text"];
    void checkConsentReadiness(
      {
        consent_purpose: "resume_profile_extraction",
        provider: "gemini",
        model_tier: modelTier,
        required_categories: cats,
        include_document_content: true,
      },
      controller.signal,
    )
      .then(setConsentCheck)
      .catch(() => setConsentCheck(null));
    return () => controller.abort();
  }, [geminiStatus?.configured, includeContext, modelTier]);

  if (!extraction.extracted_text.trim()) {
    return null;
  }

  const handlePreparePreview = async () => {
    setBusyStep("preview");
    setError(null);
    setApplySuccess(null);
    setConsentChecked(false);
    setBatch(null);
    try {
      const res = await previewResumeSuggestions({
        source_text: extraction.extracted_text,
        source_reference: extraction.extraction_id,
        redact_personal_identifiers: redactPii,
        include_candidate_context: includeContext,
        profile_id: includeContext ? activeProfileId : null,
        model_tier: modelTier,
      });
      setPreview(res);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to prepare outbound payload preview.",
      );
    } finally {
      setBusyStep(null);
    }
  };

  const handleExtractWithConsent = async () => {
    if (!preview || !consentChecked) return;
    setBusyStep("extract");
    setError(null);
    setApplySuccess(null);
    try {
      const res = await extractResumeSuggestions({
        consent_granted: true,
        consent_token: preview.consent_token,
        outbound_text: preview.outbound_text,
        included_context: preview.included_context,
        source_reference: extraction.extraction_id,
        model_tier: preview.model_tier,
      });
      setBatch(res);
      setPreview(null);
      setConsentChecked(false);

      const initialEdits: Record<string, EditableSuggestionState> = {};
      for (const s of res.suggestions) {
        initialEdits[s.suggestion_id] = {
          decision: "pending",
          editedClaim: s.claim,
          editedValueText: formatSuggestionValueForEdit(s.proposed_value),
          overwriteExisting: false,
        };
      }
      setEdits(initialEdits);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Gemini extraction failed.",
      );
    } finally {
      setBusyStep(null);
    }
  };

  const updateDecision = (
    suggestion: ValidatedProfileSuggestion,
    decision: SuggestionDecision,
  ) => {
    setEdits((prev) => ({
      ...prev,
      [suggestion.suggestion_id]: {
        ...(prev[suggestion.suggestion_id] ?? {
          decision: "pending",
          editedClaim: suggestion.claim,
          editedValueText: formatSuggestionValueForEdit(
            suggestion.proposed_value,
          ),
          overwriteExisting: false,
        }),
        decision,
      },
    }));
  };

  const handleApplyAccepted = async () => {
    if (!activeProfileId || !batch) return;
    const acceptedPayloads: AcceptedSuggestionInput[] = [];

    try {
      for (const s of batch.suggestions) {
        const state = edits[s.suggestion_id];
        if (!state || state.decision !== "accepted") continue;
        const parsedValue = parseEditedValue(
          s.proposed_value,
          state.editedValueText,
        );
        acceptedPayloads.push({
          section: s.section,
          attribute_path: s.attribute_path,
          claim: state.editedClaim.trim() || s.claim,
          value: parsedValue,
          claim_kind: s.claim_kind,
          source_reference: s.source_reference,
          supporting_excerpt: s.supporting_excerpt,
          confidence: s.confidence,
          overwrite_existing: state.overwriteExisting,
        });
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? `Invalid edited JSON/value: ${err.message}`
          : "Invalid edited suggestion value.",
      );
      return;
    }

    if (acceptedPayloads.length === 0) {
      setError("Select Accept on at least one suggestion to apply.");
      return;
    }

    setBusyStep("apply");
    setError(null);
    try {
      const updated = await applyResumeSuggestions({
        profile_id: activeProfileId,
        accepted: acceptedPayloads,
      });
      await onSuggestionsApplied();
      setBatch(null);
      setApplySuccess(
        `Applied ${acceptedPayloads.length} approved suggestion(s) as unverified AI-inferred evidence (Profile Version ${updated.current_version}). Review or confirm them in Evidence Review.`,
      );
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to apply accepted suggestions.",
      );
    } finally {
      setBusyStep(null);
    }
  };

  const acceptedCount = batch
    ? batch.suggestions.filter(
        (s) => edits[s.suggestion_id]?.decision === "accepted",
      ).length
    : 0;

  return (
    <section className="card" aria-labelledby="ai-suggestions-heading">
      <div className="card__header">
        <div>
          <h3 id="ai-suggestions-heading" className="card__title">
            Optional AI-Assisted Profile Structuring (Gemini)
          </h3>
          <p className="card__subtitle">
            Requires explicit outbound payload inspection and consent. Suggestions
            always remain unverified (<code>ai_inferred</code>) until you
            confirm them.
          </p>
        </div>
        <span
          className={
            geminiStatus?.configured ? "badge badge--info" : "badge badge--neutral"
          }
        >
          {geminiStatus?.configured ? "Gemini Ready" : "Gemini Not Configured"}
        </span>
      </div>

      {!geminiStatus?.configured && (
        <p className="muted">
          {isHostedMode
            ? "Gemini AI structuring is not configured for this hosted deployment. Resume text extraction works without Gemini."
            : "Configure a Gemini API key in the System & Privacy tab to enable optional AI-assisted structuring. Local extraction works without Gemini."}
        </p>
      )}

      {geminiStatus?.configured && !activeProfileId && (
        <p className="muted">
          Create a candidate profile in the <strong>Candidate Profile</strong>{" "}
          tab before requesting AI suggestions.
        </p>
      )}

      {geminiStatus?.configured && activeProfileId && (
        <div className="stack">
          <div className="filter-bar">
            <label className="field">
              <span className="field__label">Model Tier</span>
              <select
                className="input"
                value={modelTier}
                onChange={(e) => {
                  setModelTier(e.target.value as GeminiModelTier);
                  setPreview(null);
                }}
                disabled={busyStep !== null}
              >
                <option value="lightweight">
                  Lightweight ({geminiStatus.model_tiers.lightweight})
                </option>
                <option value="primary">
                  Primary ({geminiStatus.model_tiers.primary})
                </option>
                <option value="stronger">
                  Stronger ({geminiStatus.model_tiers.stronger})
                </option>
              </select>
            </label>
            <label className="field field--checkbox filter-bar__checkbox">
              <input
                type="checkbox"
                checked={redactPii}
                onChange={(e) => {
                  setRedactPii(e.target.checked);
                  setPreview(null);
                }}
                disabled={busyStep !== null}
              />
              <span>Scrub name, email, phone, address</span>
            </label>
            <label className="field field--checkbox filter-bar__checkbox">
              <input
                type="checkbox"
                checked={includeContext}
                onChange={(e) => {
                  setIncludeContext(e.target.checked);
                  setPreview(null);
                }}
                disabled={busyStep !== null}
              />
              <span>Include target role titles only</span>
            </label>
          </div>

          <div className="card__actions">
            <button
              type="button"
              className="button"
              onClick={() => void handlePreparePreview()}
              disabled={busyStep !== null}
            >
              {busyStep === "preview"
                ? "Preparing Preview..."
                : "Preview Outbound Gemini Payload"}
            </button>
          </div>
          {consentCheck && !consentCheck.satisfied && (
            <div className="warning-box status-note" role="status">
              <p className="warning-box__title">
                External AI Permission Required ({consentCheck.reason_code ?? "consent_required"})
              </p>
              <p className="muted">
                {consentCheck.reason_message ??
                  "Grant scoped external AI consent in Settings before transmitting resume content to Gemini."}
              </p>
              <p>
                <Link href="/settings#ai-consent">Manage External AI Consent in Settings</Link>
              </p>
            </div>
          )}
        </div>
      )}

      {error && (
        <div className="alert status-note" role="alert">
          <p className="alert__body">{error}</p>
        </div>
      )}

      {applySuccess && (
        <div className="save-banner status-note" role="status">
          <p>{applySuccess}</p>
        </div>
      )}

      {preview && (
        <div className="subform">
          <h4 className="preview__heading">
            Step 1: Inspect Exact Outbound Payload &amp; Grant Consent
          </h4>
          <dl className="metrics">
            <div className="metric">
              <dt>Destination</dt>
              <dd>{preview.destination}</dd>
            </div>
            <div className="metric">
              <dt>Model</dt>
              <dd>
                <code>{preview.model_id}</code> ({preview.model_tier})
              </dd>
            </div>
            <div className="metric">
              <dt>Redactions Applied</dt>
              <dd>
                {preview.redaction_count > 0
                  ? `${preview.redaction_count} (${preview.redacted_categories.join(", ")})`
                  : "None detected"}
              </dd>
            </div>
            <div className="metric">
              <dt>Profile Context Sent</dt>
              <dd>
                {Object.keys(preview.included_context).length > 0
                  ? JSON.stringify(preview.included_context)
                  : "None (0 profile fields sent)"}
              </dd>
            </div>
          </dl>

          <div className="preview status-note">
            <h5 className="preview__heading">
              Exact Outbound Text ({preview.character_count} chars)
            </h5>
            <pre className="preview__content">{preview.outbound_text}</pre>
          </div>

          <label className="field field--checkbox status-note">
            <input
              type="checkbox"
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
              disabled={busyStep !== null}
            />
            <span>
              I have inspected the outbound payload above and explicitly consent
              to transmitting it to Google Gemini for structured profile
              suggestions.
            </span>
          </label>

          <div className="subform__actions">
            <button
              type="button"
              className="button"
              onClick={() => void handleExtractWithConsent()}
              disabled={
                !consentChecked ||
                busyStep !== null ||
                (consentCheck !== null && !consentCheck.satisfied)
              }
            >
              {busyStep === "extract"
                ? "Calling Gemini..."
                : "Confirm & Extract Suggestions"}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => {
                setPreview(null);
                setConsentChecked(false);
              }}
              disabled={busyStep !== null}
            >
              Cancel Transmission
            </button>
          </div>
        </div>
      )}

      {batch && (
        <div className="subform">
          <h4 className="preview__heading">
            Step 2: Review AI Suggestions ({batch.suggestions.length} proposed)
          </h4>
          <p className="entry-item__meta">
            Model: <code>{batch.model_id}</code> ({batch.model_tier}). Nothing is
            saved until you accept specific items below.
          </p>

          {batch.warnings.length > 0 && (
            <div className="warning-box status-note">
              <ul className="warning-box__list">
                {batch.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          <ul className="evidence-list">
            {batch.suggestions.map((s) => {
              const edit = edits[s.suggestion_id];
              const decision = edit?.decision ?? "pending";
              return (
                <li key={s.suggestion_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <div>
                      <strong>{s.claim}</strong>
                      <div className="entry-item__meta">
                        Target: <code>{s.attribute_path}</code> ({s.section})
                      </div>
                    </div>
                    <div className="badge-row">
                      <span className="badge badge--info">{s.claim_kind}</span>
                      <span className="badge badge--warn">
                        {s.source_type} / {s.verification_status}
                      </span>
                      <span className="badge badge--neutral">
                        {Math.round(s.confidence * 100)}%
                      </span>
                    </div>
                  </div>

                  <blockquote className="excerpt">
                    {s.supporting_excerpt}
                  </blockquote>

                  {s.ambiguity_or_missing_info && (
                    <p className="ai-notice">
                      Missing / ambiguous: {s.ambiguity_or_missing_info}
                    </p>
                  )}

                  <div className="form-grid">
                    <label className="field field--full">
                      <span className="field__label">Claim Label (editable)</span>
                      <input
                        className="input input--sm"
                        value={edit?.editedClaim ?? s.claim}
                        onChange={(e) =>
                          setEdits((prev) => ({
                            ...prev,
                            [s.suggestion_id]: {
                              ...prev[s.suggestion_id],
                              editedClaim: e.target.value,
                            },
                          }))
                        }
                      />
                    </label>
                    <label className="field field--full">
                      <span className="field__label">
                        Proposed Value (editable)
                      </span>
                      <textarea
                        className="input textarea input--sm"
                        rows={typeof s.proposed_value === "string" ? 1 : 3}
                        value={
                          edit?.editedValueText ??
                          formatSuggestionValueForEdit(s.proposed_value)
                        }
                        onChange={(e) =>
                          setEdits((prev) => ({
                            ...prev,
                            [s.suggestion_id]: {
                              ...prev[s.suggestion_id],
                              editedValueText: e.target.value,
                            },
                          }))
                        }
                      />
                    </label>
                  </div>

                  <div className="evidence-card__buttons">
                    <button
                      type="button"
                      className={`button button--sm ${decision === "accepted" ? "" : "button--secondary"}`}
                      onClick={() => updateDecision(s, "accepted")}
                    >
                      {decision === "accepted" ? "Accepted" : "Accept"}
                    </button>
                    <button
                      type="button"
                      className={`button button--sm ${decision === "rejected" ? "button--danger" : "button--secondary"}`}
                      onClick={() => updateDecision(s, "rejected")}
                    >
                      {decision === "rejected" ? "Rejected" : "Reject"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>

          <div className="subform__actions">
            <button
              type="button"
              className="button"
              onClick={() => void handleApplyAccepted()}
              disabled={acceptedCount === 0 || busyStep !== null}
            >
              {busyStep === "apply"
                ? "Applying..."
                : `Apply ${acceptedCount} Accepted Suggestion(s)`}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => setBatch(null)}
              disabled={busyStep !== null}
            >
              Discard Batch
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
