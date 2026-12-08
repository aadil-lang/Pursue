"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import type {
  EvidenceListResponse,
  EvidenceSourceType,
  EvidenceVerificationStatus,
} from "@pursue/contracts";
import {
  addProfileEvidence,
  ApiClientError,
  listProfileEvidence,
  reviewProfileEvidence,
} from "@/lib/api-client";

interface EvidenceReviewPanelProps {
  profileId: string;
  refreshToken: number;
  onEvidenceChanged: () => Promise<void>;
}

const STATUS_BADGE: Record<EvidenceVerificationStatus, string> = {
  confirmed: "badge badge--ok",
  unverified: "badge badge--warn",
  disputed: "badge badge--err",
  rejected: "badge badge--neutral",
};

function formatEvidenceValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null || value === undefined) return "null";
  return JSON.stringify(value);
}

export function EvidenceReviewPanel({
  profileId,
  refreshToken,
  onEvidenceChanged,
}: EvidenceReviewPanelProps) {
  const [data, setData] = useState<EvidenceListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [sourceFilter, setSourceFilter] = useState<string>("all");
  const [conflictsOnly, setConflictsOnly] = useState(false);
  const [notesById, setNotesById] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  // Manual evidence creation form
  const [attributePath, setAttributePath] = useState("");
  const [claim, setClaim] = useState("");
  const [claimValue, setClaimValue] = useState("");
  const [sourceType, setSourceType] =
    useState<Exclude<EvidenceSourceType, "ai_inferred">>("user_provided");
  const [sourceReference, setSourceReference] = useState("");
  const [supportingExcerpt, setSupportingExcerpt] = useState("");
  const [adding, setAdding] = useState(false);
  const [formFeedback, setFormFeedback] = useState<string | null>(null);

  const loadEvidence = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await listProfileEvidence(
          profileId,
          {
            verification_status:
              statusFilter !== "all"
                ? (statusFilter as EvidenceVerificationStatus)
                : undefined,
            source_type:
              sourceFilter !== "all"
                ? (sourceFilter as EvidenceSourceType)
                : undefined,
            conflicts_only: conflictsOnly,
          },
          signal,
        );
        setData(res);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load evidence records from local backend.",
        );
      } finally {
        setLoading(false);
      }
    },
    [profileId, statusFilter, sourceFilter, conflictsOnly],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadEvidence(controller.signal);
    return () => controller.abort();
  }, [loadEvidence, refreshToken]);

  const handleReview = async (
    evidenceId: string,
    decision: "confirmed" | "disputed" | "rejected",
  ) => {
    setBusyId(evidenceId);
    setError(null);
    try {
      await reviewProfileEvidence(profileId, evidenceId, {
        verification_status: decision,
        resolution_note: notesById[evidenceId]?.trim() || null,
      });
      await loadEvidence();
      await onEvidenceChanged();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to update evidence status.",
      );
    } finally {
      setBusyId(null);
    }
  };

  const handleAddEvidence = async (e: FormEvent) => {
    e.preventDefault();
    if (!attributePath.trim() || !claim.trim() || !claimValue.trim()) {
      setFormFeedback("Attribute path, claim, and value are required.");
      return;
    }
    setAdding(true);
    setFormFeedback(null);
    setError(null);
    try {
      await addProfileEvidence(profileId, {
        attribute_path: attributePath.trim(),
        claim: claim.trim(),
        value: claimValue.trim(),
        source_type: sourceType,
        source_reference: sourceReference.trim() || null,
        supporting_excerpt: supportingExcerpt.trim() || null,
        confidence: sourceType === "user_provided" ? 0.95 : 0.85,
      });
      setAttributePath("");
      setClaim("");
      setClaimValue("");
      setSourceReference("");
      setSupportingExcerpt("");
      setFormFeedback("Evidence claim recorded.");
      await loadEvidence();
      await onEvidenceChanged();
    } catch (err) {
      setFormFeedback(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to record evidence claim.",
      );
    } finally {
      setAdding(false);
    }
  };

  const conflictingSet = new Set(data?.conflicting_attribute_paths ?? []);

  return (
    <div className="stack">
      <section className="card">
        <div className="card__header">
          <div>
            <h2 className="card__title">Evidence Registry &amp; Claim Review</h2>
            <p className="card__subtitle">
              Inspect provenance for candidate claims. Conflicting and rejected
              records remain preserved for auditability.
            </p>
          </div>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void loadEvidence()}
            disabled={loading}
          >
            Refresh Evidence
          </button>
        </div>

        <div className="filter-bar">
          <label className="field">
            <span className="field__label">Verification Status</span>
            <select
              className="input"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="all">All statuses</option>
              <option value="unverified">Unverified</option>
              <option value="confirmed">Confirmed</option>
              <option value="disputed">Disputed</option>
              <option value="rejected">Rejected</option>
            </select>
          </label>
          <label className="field">
            <span className="field__label">Source Type</span>
            <select
              className="input"
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
            >
              <option value="all">All sources</option>
              <option value="user_provided">User Provided</option>
              <option value="user_confirmed">User Confirmed</option>
              <option value="resume">Resume</option>
              <option value="external_document">External Document</option>
              <option value="ai_inferred">AI Inferred</option>
            </select>
          </label>
          <label className="field field--checkbox filter-bar__checkbox">
            <input
              type="checkbox"
              checked={conflictsOnly}
              onChange={(e) => setConflictsOnly(e.target.checked)}
            />
            <span>Conflicts only</span>
          </label>
        </div>

        {conflictingSet.size > 0 && (
          <div className="warning-box status-note" role="status">
            <p className="warning-box__title">
              Conflicting Claims Detected ({conflictingSet.size})
            </p>
            <p className="entry-item__meta">
              Attributes with multiple non-rejected values:{" "}
              {Array.from(conflictingSet).join(", ")}. Review and confirm or reject
              claims below without losing history.
            </p>
          </div>
        )}

        {error && (
          <div className="alert status-note" role="alert">
            <p className="alert__body">{error}</p>
          </div>
        )}

        {loading && <p className="muted status-note">Loading evidence claims...</p>}

        {!loading && data && data.records.length === 0 && (
          <p className="muted empty-state status-note">
            No evidence records match the selected filters yet.
          </p>
        )}

        {!loading && data && data.records.length > 0 && (
          <ul className="evidence-list status-note">
            {data.records.map((rec) => {
              const isConflict = conflictingSet.has(rec.attribute_path);
              const isBusy = busyId === rec.evidence_id;
              return (
                <li key={rec.evidence_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <div>
                      <strong className="evidence-card__claim">{rec.claim}</strong>
                      <div className="entry-item__meta">
                        Attribute: <code>{rec.attribute_path}</code> &middot; Value:{" "}
                        <code>{formatEvidenceValue(rec.value)}</code>
                      </div>
                    </div>
                    <div className="badge-row">
                      {isConflict && (
                        <span className="badge badge--err">Conflict</span>
                      )}
                      <span className="badge badge--info">{rec.source_type}</span>
                      <span className={STATUS_BADGE[rec.verification_status]}>
                        {rec.verification_status}
                      </span>
                    </div>
                  </div>

                  {rec.source_type === "ai_inferred" &&
                    rec.verification_status !== "confirmed" && (
                      <p className="ai-notice">
                        AI-inferred claim — unverified until you explicitly confirm it.
                      </p>
                    )}

                  <div className="entry-item__meta">
                    Confidence: {Math.round(rec.confidence * 100)}%
                    {rec.source_reference
                      ? ` | Source ref: ${rec.source_reference}`
                      : ""}
                    {" | "}Updated: {new Date(rec.updated_at).toLocaleString()}
                  </div>

                  {rec.supporting_excerpt && (
                    <blockquote className="excerpt">
                      {rec.supporting_excerpt}
                    </blockquote>
                  )}

                  {rec.resolution_note && (
                    <p className="entry-item__meta">
                      Resolution note: {rec.resolution_note}
                    </p>
                  )}

                  <div className="evidence-card__controls">
                    <input
                      className="input input--sm"
                      type="text"
                      placeholder="Optional resolution note..."
                      value={notesById[rec.evidence_id] ?? ""}
                      onChange={(e) =>
                        setNotesById((prev) => ({
                          ...prev,
                          [rec.evidence_id]: e.target.value,
                        }))
                      }
                      disabled={isBusy}
                    />
                    <div className="evidence-card__buttons">
                      <button
                        type="button"
                        className="button button--sm"
                        onClick={() =>
                          void handleReview(rec.evidence_id, "confirmed")
                        }
                        disabled={isBusy}
                      >
                        Confirm
                      </button>
                      <button
                        type="button"
                        className="button button--secondary button--sm"
                        onClick={() =>
                          void handleReview(rec.evidence_id, "disputed")
                        }
                        disabled={isBusy}
                      >
                        Dispute
                      </button>
                      <button
                        type="button"
                        className="button button--danger button--sm"
                        onClick={() =>
                          void handleReview(rec.evidence_id, "rejected")
                        }
                        disabled={isBusy}
                      >
                        Reject
                      </button>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <form className="card" onSubmit={(e) => void handleAddEvidence(e)}>
        <h3 className="card__title">Record Supporting Evidence Claim</h3>
        <p className="card__subtitle">
          Attach explicit user-provided or document-backed provenance to a profile attribute.
        </p>

        <div className="form-grid status-note">
          <label className="field">
            <span className="field__label">Attribute Path *</span>
            <input
              className="input"
              value={attributePath}
              onChange={(e) => setAttributePath(e.target.value)}
              placeholder="e.g. skills[python], identity.headline"
            />
          </label>
          <label className="field">
            <span className="field__label">Source Type</span>
            <select
              className="input"
              value={sourceType}
              onChange={(e) =>
                setSourceType(
                  e.target.value as Exclude<EvidenceSourceType, "ai_inferred">,
                )
              }
            >
              <option value="user_provided">User Provided</option>
              <option value="user_confirmed">User Confirmed</option>
              <option value="resume">Resume</option>
              <option value="external_document">External Document</option>
            </select>
          </label>
          <label className="field">
            <span className="field__label">Claim *</span>
            <input
              className="input"
              value={claim}
              onChange={(e) => setClaim(e.target.value)}
              placeholder="e.g. 5 years Python backend experience"
            />
          </label>
          <label className="field">
            <span className="field__label">Value *</span>
            <input
              className="input"
              value={claimValue}
              onChange={(e) => setClaimValue(e.target.value)}
              placeholder="e.g. advanced"
            />
          </label>
          <label className="field">
            <span className="field__label">Source Reference</span>
            <input
              className="input"
              value={sourceReference}
              onChange={(e) => setSourceReference(e.target.value)}
              placeholder="Optional extraction ID or document reference"
            />
          </label>
          <label className="field">
            <span className="field__label">Supporting Excerpt</span>
            <input
              className="input"
              value={supportingExcerpt}
              onChange={(e) => setSupportingExcerpt(e.target.value)}
              placeholder="Optional quote or context"
            />
          </label>
        </div>

        {formFeedback && (
          <div className="save-banner status-note" role="status">
            <p>{formFeedback}</p>
          </div>
        )}

        <div className="card__actions">
          <button type="submit" className="button" disabled={adding}>
            {adding ? "Recording..." : "Add Evidence Claim"}
          </button>
        </div>
      </form>
    </div>
  );
}
