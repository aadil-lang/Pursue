"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type {
  AIConsentEventResponse,
  AIConsentGrantResponse,
  ConsentDataCategory,
  ConsentPolicyCatalogResponse,
  ConsentPurpose,
  GeminiModelTier,
} from "@pursue/contracts";
import {
  ApiClientError,
  getConsentPolicyCatalog,
  grantExternalAIConsent,
  listConsentEvents,
  listConsentGrants,
  revokeExternalAIConsent,
} from "@/lib/api-client";

interface AIConsentSettingsCardProps {
  isHostedMode?: boolean;
}

const EXPIRY_OPTIONS: Array<{ label: string; value: number | null }> = [
  { label: "Until explicitly revoked", value: null },
  { label: "7 days", value: 7 },
  { label: "30 days", value: 30 },
  { label: "90 days", value: 90 },
];

const MODEL_TIER_OPTIONS: Array<{ tier: GeminiModelTier; label: string; note: string }> = [
  { tier: "lightweight", label: "Lightweight", note: "Low-cost fast tier" },
  { tier: "primary", label: "Primary", note: "Standard reasoning tier" },
  { tier: "stronger", label: "Stronger", note: "Broader/higher-capacity tier" },
];

function statusBadgeClass(status: string): string {
  if (status === "active") return "badge badge--ok";
  if (status === "revoked") return "badge badge--err";
  if (status === "expired") return "badge badge--warn";
  return "badge badge--neutral";
}

export function AIConsentSettingsCard({
  isHostedMode = false,
}: AIConsentSettingsCardProps) {
  const [catalog, setCatalog] = useState<ConsentPolicyCatalogResponse | null>(null);
  const [grants, setGrants] = useState<AIConsentGrantResponse[]>([]);
  const [events, setEvents] = useState<AIConsentEventResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [authLocked, setAuthLocked] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; message: string } | null>(
    null,
  );

  // Scoped grant composer state
  const [selectedPurpose, setSelectedPurpose] = useState<ConsentPurpose>(
    "resume_profile_extraction",
  );
  const [selectedCategories, setSelectedCategories] = useState<ConsentDataCategory[]>([
    "sanitized_resume_text",
    "target_role_titles",
  ]);
  const [selectedTiers, setSelectedTiers] = useState<GeminiModelTier[]>(["lightweight", "primary"]);
  const [includeDocContent, setIncludeDocContent] = useState(true);
  const [expiresInDays, setExpiresInDays] = useState<number | null>(30);
  const [grantNote, setGrantNote] = useState("");
  const [reviewStepOpen, setReviewStepOpen] = useState(false);
  const [disclosureConfirmed, setDisclosureConfirmed] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [showEvents, setShowEvents] = useState(false);

  const loadConsentState = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    try {
      setAuthLocked(false);
      const [policyRes, grantsRes, eventsRes] = await Promise.all([
        getConsentPolicyCatalog(signal),
        listConsentGrants({}, signal),
        listConsentEvents(25, signal),
      ]);
      setCatalog(policyRes);
      setGrants(grantsRes.grants);
      setEvents(eventsRes.events);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (
        err instanceof ApiClientError &&
        (err.status === 401 ||
          err.code === "unauthorized" ||
          err.code === "authentication_required" ||
          err.code === "session_invalidated")
      ) {
        setAuthLocked(true);
        return;
      }
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Unable to inspect external AI consent state.",
      });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadConsentState(controller.signal);
    return () => controller.abort();
  }, [loadConsentState]);

  const currentPurposeSpec = useMemo(
    () =>
      catalog?.purposes.find((p) => p.consent_purpose === selectedPurpose) ??
      catalog?.purposes[0] ??
      null,
    [catalog, selectedPurpose],
  );

  const handlePurposeChange = (purpose: ConsentPurpose) => {
    setSelectedPurpose(purpose);
    setReviewStepOpen(false);
    setDisclosureConfirmed(false);
    const spec = catalog?.purposes.find((p) => p.consent_purpose === purpose);
    if (spec) {
      setSelectedCategories(
        spec.allowed_categories.filter((c) => c.is_default).map((c) => c.category),
      );
      setIncludeDocContent(spec.requires_document_content);
    }
  };

  const toggleCategory = (category: ConsentDataCategory) => {
    setReviewStepOpen(false);
    setDisclosureConfirmed(false);
    setSelectedCategories((prev) => {
      const exists = prev.includes(category);
      const next = exists ? prev.filter((c) => c !== category) : [...prev, category];
      if (category === "sanitized_resume_text" && !exists) {
        setIncludeDocContent(true);
      }
      return next;
    });
  };

  const toggleTier = (tier: GeminiModelTier) => {
    setReviewStepOpen(false);
    setDisclosureConfirmed(false);
    setSelectedTiers((prev) =>
      prev.includes(tier) ? prev.filter((t) => t !== tier) : [...prev, tier],
    );
  };

  const activeGrants = grants.filter((g) => g.status === "active");
  const historicalGrants = grants.filter((g) => g.status !== "active");

  const hasBroaderPermission =
    selectedTiers.includes("stronger") ||
    (includeDocContent && selectedPurpose === "application_tailoring") ||
    expiresInDays === null;

  const handleConfirmGrant = async () => {
    if (!disclosureConfirmed || !currentPurposeSpec) return;
    setBusy(true);
    setFeedback(null);
    try {
      const effectiveCategories = [...selectedCategories];
      if (includeDocContent && currentPurposeSpec.supports_document_content && !effectiveCategories.includes("sanitized_resume_text")) {
        effectiveCategories.push("sanitized_resume_text");
      }
      const res = await grantExternalAIConsent({
        consent_purpose: selectedPurpose,
        provider: "gemini",
        model_tiers: selectedTiers,
        data_categories: effectiveCategories,
        include_document_content: includeDocContent,
        expires_in_days: expiresInDays,
        acknowledge_disclosure: true,
        grant_note: grantNote.trim() ? grantNote.trim() : null,
      });
      setReviewStepOpen(false);
      setDisclosureConfirmed(false);
      setGrantNote("");
      await loadConsentState();
      setFeedback({
        kind: "ok",
        message: res.superseded_grant
          ? `Granted updated ${selectedPurpose.replaceAll("_", " ")} consent and superseded previous grant.`
          : `Granted scoped ${selectedPurpose.replaceAll("_", " ")} consent.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to persist external AI consent grant.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (grantId: string, purpose: ConsentPurpose) => {
    setBusy(true);
    setFeedback(null);
    try {
      await revokeExternalAIConsent(grantId, "Revoked by candidate in Settings");
      await loadConsentState();
      setFeedback({
        kind: "ok",
        message: `Revoked ${purpose.replaceAll("_", " ")} consent. External transmissions for this purpose are now blocked.`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to revoke consent grant.",
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      id="ai-consent"
      className="card"
      aria-labelledby="ai-consent-heading"
    >
      <div className="card__header">
        <div>
          <h2 id="ai-consent-heading" className="card__title">
            External AI Data Sharing &amp; Durable Consent
          </h2>
          <p className="card__subtitle">
            Control exactly which candidate data categories, model tiers, and purposes may be sent to
            external AI providers (<code>generativelanguage.googleapis.com</code>). Grants are
            narrowly scoped, auditable, revocable at any time, and persisted on the server—never in
            browser storage.
          </p>
        </div>
        <span className={activeGrants.length > 0 ? "badge badge--ok" : "badge badge--neutral"}>
          {loading
            ? "Loading..."
            : authLocked
              ? "Session Locked"
              : `${activeGrants.length} Active Grant${activeGrants.length === 1 ? "" : "s"}`}
        </span>
      </div>

      {authLocked && (
        <p className="muted status-note" role="status">
          Unlock your session to view, grant, or revoke persisted external AI consent records.
        </p>
      )}

      {!authLocked && catalog && (
        <div className="stack">
          <div className="warning-box">
            <p className="warning-box__title">
              {catalog.durable_enforcement_enabled || isHostedMode
                ? "Strict Hosted Enforcement Active"
                : "Local SQLCipher Consent Ledger Active"}
            </p>
            <p className="muted">
              {catalog.durable_enforcement_enabled || isHostedMode
                ? "External Gemini calls are blocked server-side unless both a matching active grant below AND a single-use payload preview confirmation exist."
                : "Consent grants and revocations are saved in your encrypted SQLCipher database. Even with an active grant, every AI call still requires per-operation outbound payload preview confirmation."}
            </p>
          </div>

          <div className="stack">
            <h3>Active Consent Grants</h3>
            {activeGrants.length === 0 ? (
              <p className="muted">
                No standing external AI consent grants are currently active.
              </p>
            ) : (
              activeGrants.map((grant) => (
                <div key={grant.grant_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <div>
                      <strong>{grant.consent_purpose.replaceAll("_", " ")}</strong> (
                      <code>{grant.permitted_operation}</code>)
                    </div>
                    <span className={statusBadgeClass(grant.status)}>{grant.status}</span>
                  </div>
                  <p className="muted">
                    Provider: <code>{grant.provider}</code> &middot; Model tiers:{" "}
                    <code>{grant.model_tiers.join(", ")}</code> &middot; Document text:{" "}
                    <strong>{grant.include_document_content ? "Allowed (PII-scrubbed)" : "Excluded"}</strong>
                  </p>
                  <p className="muted">
                    Data categories: {grant.data_categories.map((c) => c.replaceAll("_", " ")).join(", ")}
                  </p>
                  <p className="muted">
                    Granted: {new Date(grant.effective_at).toLocaleString()} &middot;{" "}
                    {grant.expires_at
                      ? `Expires: ${new Date(grant.expires_at).toLocaleString()}`
                      : "Expires: Never (until revoked)"}{" "}
                    &middot; Policy: <code>{grant.policy_version}</code>
                  </p>
                  <div className="card__actions">
                    <button
                      type="button"
                      className="button button--danger"
                      disabled={busy}
                      onClick={() => void handleRevoke(grant.grant_id, grant.consent_purpose)}
                    >
                      Revoke Consent
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {currentPurposeSpec && (
            <div className="subform">
              <h3>Grant or Update Scoped Consent</h3>
              <p className="muted">
                Each purpose is isolated: authorizing one workflow never grants permission for
                another.
              </p>

              <div className="form-grid">
                <label className="field">
                  <span className="field__label">AI Purpose &amp; Operation Scope</span>
                  <select
                    className="input"
                    value={selectedPurpose}
                    disabled={busy}
                    onChange={(e) => handlePurposeChange(e.target.value as ConsentPurpose)}
                  >
                    {catalog.purposes.map((p) => (
                      <option key={p.consent_purpose} value={p.consent_purpose}>
                        {p.title} ({p.permitted_operation})
                      </option>
                    ))}
                  </select>
                </label>

                <label className="field">
                  <span className="field__label">Expiration Window</span>
                  <select
                    className="input"
                    value={expiresInDays === null ? "never" : String(expiresInDays)}
                    disabled={busy}
                    onChange={(e) => {
                      setReviewStepOpen(false);
                      setDisclosureConfirmed(false);
                      setExpiresInDays(e.target.value === "never" ? null : Number(e.target.value));
                    }}
                  >
                    {EXPIRY_OPTIONS.map((opt) => (
                      <option
                        key={opt.label}
                        value={opt.value === null ? "never" : String(opt.value)}
                      >
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <p className="muted status-note">{currentPurposeSpec.summary}</p>

              <div className="form-grid">
                <div className="field field--full">
                  <span className="field__label">Permitted Candidate / Context Data Categories</span>
                  <div className="stack">
                    {currentPurposeSpec.allowed_categories.map((opt) => (
                      <label key={opt.category} className="checkbox-item">
                        <input
                          type="checkbox"
                          checked={selectedCategories.includes(opt.category)}
                          disabled={
                            busy ||
                            (currentPurposeSpec.requires_document_content &&
                              opt.category === "sanitized_resume_text")
                          }
                          onChange={() => toggleCategory(opt.category)}
                        />
                        <span>
                          {opt.label} (<code>{opt.category}</code>)
                        </span>
                      </label>
                    ))}
                  </div>
                </div>

                {currentPurposeSpec.supports_document_content && (
                  <div className="field field--full">
                    <label className="checkbox-item">
                      <input
                        type="checkbox"
                        checked={includeDocContent}
                        disabled={busy || currentPurposeSpec.requires_document_content}
                        onChange={(e) => {
                          setReviewStepOpen(false);
                          setDisclosureConfirmed(false);
                          const next = e.target.checked;
                          setIncludeDocContent(next);
                          if (!next) {
                            setSelectedCategories((prev) =>
                              prev.filter((c) => c !== "sanitized_resume_text"),
                            );
                          }
                        }}
                      />
                      <span>
                        Allow sending scrubbed resume document text (<code>include_document_content</code>)
                      </span>
                    </label>
                  </div>
                )}

                <div className="field field--full">
                  <span className="field__label">Permitted Gemini Model Tiers</span>
                  <div className="filter-bar">
                    {MODEL_TIER_OPTIONS.map((opt) => (
                      <label key={opt.tier} className="checkbox-item">
                        <input
                          type="checkbox"
                          checked={selectedTiers.includes(opt.tier)}
                          disabled={busy}
                          onChange={() => toggleTier(opt.tier)}
                        />
                        <span>
                          {opt.label} ({opt.note})
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              </div>

              {!reviewStepOpen ? (
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={
                      busy || selectedCategories.length === 0 || selectedTiers.length === 0
                    }
                    onClick={() => {
                      setDisclosureConfirmed(false);
                      setReviewStepOpen(true);
                    }}
                  >
                    Review Exact Disclosure Before Granting
                  </button>
                </div>
              ) : (
                <div className="warning-box status-note">
                  <p className="warning-box__title">
                    Confirm Scoped Disclosure ({catalog.policy_version})
                  </p>
                  {hasBroaderPermission && (
                    <p className="alert__body">
                      Notice: You selected broader permissions (
                      {[
                        selectedTiers.includes("stronger") ? "Stronger model tier" : null,
                        includeDocContent && selectedPurpose === "application_tailoring"
                          ? "Resume document text sharing"
                          : null,
                        expiresInDays === null ? "No automatic expiry" : null,
                      ]
                        .filter(Boolean)
                        .join(", ")}
                      ). Verify this narrower/broader boundary before confirming.
                    </p>
                  )}
                  <p>
                    <strong>Provider &amp; Destination:</strong> Google Gemini (
                    <code>{currentPurposeSpec.destination}</code>)
                  </p>
                  <p>
                    <strong>Operation Scope:</strong> {currentPurposeSpec.title} (
                    <code>{currentPurposeSpec.permitted_operation}</code>)
                  </p>
                  <p>
                    <strong>Data Included:</strong> {selectedCategories.join(", ")} &middot; Document
                    text: {includeDocContent ? "Yes (PII-scrubbed only)" : "No"}
                  </p>
                  <p className="muted">
                    Credentials, compensation targets, personal contact identifiers, and all other
                    PURSUE workflows remain excluded. Every individual AI request will still require
                    payload preview confirmation.
                  </p>
                  <label className="field field--full">
                    <span className="field__label">Optional Audit Note</span>
                    <input
                      type="text"
                      className="input"
                      maxLength={300}
                      value={grantNote}
                      onChange={(e) => setGrantNote(e.target.value)}
                      placeholder="e.g., Authorized for Q4 engineering applications"
                    />
                  </label>
                  <label className="checkbox-item">
                    <input
                      type="checkbox"
                      checked={disclosureConfirmed}
                      disabled={busy}
                      onChange={(e) => setDisclosureConfirmed(e.target.checked)}
                    />
                    <span>
                      I have reviewed the scope and disclosure above and explicitly grant consent.
                    </span>
                  </label>
                  <div className="card__actions">
                    <button
                      type="button"
                      className="button"
                      disabled={busy || !disclosureConfirmed}
                      onClick={() => void handleConfirmGrant()}
                    >
                      Confirm &amp; Persist Consent Grant
                    </button>
                    <button
                      type="button"
                      className="button button--secondary"
                      disabled={busy}
                      onClick={() => {
                        setReviewStepOpen(false);
                        setDisclosureConfirmed(false);
                      }}
                    >
                      Cancel Review
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          <div className="card__actions">
            {historicalGrants.length > 0 && (
              <button
                type="button"
                className="button button--secondary"
                onClick={() => setShowHistory((v) => !v)}
              >
                {showHistory
                  ? "Hide Historical Grants"
                  : `Show Historical / Revoked Grants (${historicalGrants.length})`}
              </button>
            )}
            <button
              type="button"
              className="button button--secondary"
              onClick={() => setShowEvents((v) => !v)}
            >
              {showEvents
                ? "Hide Consent Audit Log"
                : `Show Consent Audit Log (${events.length})`}
            </button>
          </div>

          {showHistory && historicalGrants.length > 0 && (
            <div className="stack">
              <h4>Historical Grants</h4>
              {historicalGrants.map((g) => (
                <div key={g.grant_id} className="evidence-card">
                  <div className="evidence-card__top">
                    <span>
                      <strong>{g.consent_purpose.replaceAll("_", " ")}</strong> (
                      <code>{g.model_tiers.join(", ")}</code>)
                    </span>
                    <span className={statusBadgeClass(g.status)}>{g.status}</span>
                  </div>
                  <p className="muted">
                    Created: {new Date(g.created_at).toLocaleString()}
                    {g.revoked_at ? ` · Revoked: ${new Date(g.revoked_at).toLocaleString()}` : ""}
                    {g.superseded_at
                      ? ` · Superseded: ${new Date(g.superseded_at).toLocaleString()}`
                      : ""}
                    {g.expires_at ? ` · Expired/Expires: ${new Date(g.expires_at).toLocaleString()}` : ""}
                  </p>
                </div>
              ))}
            </div>
          )}

          {showEvents && (
            <div className="stack">
              <h4>Immutable Consent &amp; Transmission Audit Log</h4>
              {events.length === 0 ? (
                <p className="muted">No consent lifecycle or AI enforcement events recorded yet.</p>
              ) : (
                events.map((ev) => (
                  <div key={ev.event_id} className="evidence-card">
                    <div className="evidence-card__top">
                      <span>
                        <strong>{ev.event_type}</strong> &middot;{" "}
                        {ev.consent_purpose.replaceAll("_", " ")} (
                        <code>{ev.permitted_operation}</code>)
                      </span>
                      <span
                        className={
                          ev.decision === "denied"
                            ? "badge badge--err"
                            : ev.decision === "allowed"
                              ? "badge badge--ok"
                              : "badge badge--neutral"
                        }
                      >
                        {ev.decision}
                      </span>
                    </div>
                    <p className="muted">
                      {new Date(ev.created_at).toLocaleString()} &middot; Provider:{" "}
                      <code>{ev.provider}</code>
                      {ev.model_tier ? ` (${ev.model_tier})` : ""}
                      {ev.reason_code ? ` · Reason: ${ev.reason_code}` : ""}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      )}

      {feedback && (
        <div
          className={
            feedback.kind === "ok" ? "save-banner status-note" : "alert status-note"
          }
          role="status"
        >
          <p className={feedback.kind === "err" ? "alert__body" : ""}>{feedback.message}</p>
        </div>
      )}
    </section>
  );
}
