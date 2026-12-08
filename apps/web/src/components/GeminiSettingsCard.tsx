"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import type { GeminiStatusResponse } from "@pursue/contracts";
import {
  ApiClientError,
  deleteGeminiCredential,
  getGeminiStatus,
  setGeminiCredential,
  verifyGeminiConnection,
} from "@/lib/api-client";

interface GeminiSettingsCardProps {
  onStatusChanged?: (status: GeminiStatusResponse) => void;
  isHostedMode?: boolean;
}

export function GeminiSettingsCard({
  onStatusChanged,
  isHostedMode = false,
}: GeminiSettingsCardProps) {
  const [status, setStatus] = useState<GeminiStatusResponse | null>(null);
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [authLocked, setAuthLocked] = useState(false);
  const [feedback, setFeedback] = useState<{
    kind: "ok" | "err";
    message: string;
  } | null>(null);

  const loadStatus = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        setAuthLocked(false);
        const res = await getGeminiStatus(signal);
        setStatus(res);
        onStatusChanged?.(res);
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
              : "Unable to load Gemini provider status.",
        });
      } finally {
        setLoading(false);
      }
    },
    [onStatusChanged],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadStatus(controller.signal);
    return () => controller.abort();
  }, [loadStatus]);

  const handleSaveKey = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = apiKeyInput.trim();
    if (!trimmed) {
      setFeedback({ kind: "err", message: "Enter a Gemini API key first." });
      return;
    }
    setBusy(true);
    setFeedback(null);
    try {
      const updated = await setGeminiCredential(trimmed);
      // Clear key from React memory immediately; never store in browser storage.
      setApiKeyInput("");
      setStatus(updated);
      onStatusChanged?.(updated);
      setFeedback({
        kind: "ok",
        message:
          "Gemini API key stored in your OS credential manager (not exposed to the browser).",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to store Gemini API key.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleVerify = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await verifyGeminiConnection();
      setFeedback({
        kind: "ok",
        message: `${res.message} Verified model ${res.model_id} in ${res.duration_ms} ms (zero candidate data sent).`,
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Gemini connection verification failed.",
      });
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await deleteGeminiCredential();
      setStatus(res.status);
      onStatusChanged?.(res.status);
      setFeedback({
        kind: "ok",
        message: res.removed
          ? "Gemini API credential removed from your OS credential manager."
          : "No stored Gemini API credential was found.",
      });
    } catch (err) {
      setFeedback({
        kind: "err",
        message:
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to remove Gemini credential.",
      });
    } finally {
      setBusy(false);
    }
  };

  const badgeClass = authLocked
    ? "badge badge--warn"
    : status?.configured
      ? "badge badge--ok"
      : "badge badge--neutral";
  const badgeText = loading
    ? "Checking..."
    : authLocked
      ? "Session Locked"
      : status?.configured
        ? "Credential Configured"
        : "Disabled (No Key)";

  return (
    <section className="card" aria-labelledby="gemini-settings-heading">
      <div className="card__header">
        <div>
          <h2 id="gemini-settings-heading" className="card__title">
            Gemini AI Provider &amp; Credential Security
          </h2>
          <p className="card__subtitle">
            {isHostedMode
              ? "Optional Gemini API configuration managed server-side on your hosted deployment."
              : "Optional user-provided API key stored exclusively in your OS credential manager (Windows Credential Manager / macOS Keychain / Linux Secret Service)."}
          </p>
        </div>
        <span className={badgeClass}>{badgeText}</span>
      </div>

      {authLocked && (
        <p className="muted status-note" role="status">
          Session is currently locked. Unlock your session above or in Backend Connection below to
          inspect or update Gemini AI configuration.
        </p>
      )}

      {status && (
        <dl className="metrics">
          <div className="metric">
            <dt>Provider State</dt>
            <dd>
              {status.provider} (configured: {status.configured ? "yes" : "no"},
              active: {status.active ? "yes" : "no"})
            </dd>
          </div>
          <div className="metric">
            <dt>Model Tiers</dt>
            <dd>
              Lightweight: <code>{status.model_tiers.lightweight}</code> &middot;
              Primary: <code>{status.model_tiers.primary}</code> &middot;
              Stronger: <code>{status.model_tiers.stronger}</code>
            </dd>
          </div>
          <div className="metric">
            <dt>Outbound Data Boundary</dt>
            <dd>
              When you explicitly consent to an AI operation, only the inspected
              sanitized text is transmitted to{" "}
              <code>generativelanguage.googleapis.com</code>.{" "}
              {isHostedMode
                ? "Encrypted PostgreSQL candidate data and credentials never transmit automatically."
                : "Local SQLCipher data and credentials stay on-device."}
            </dd>
          </div>
        </dl>
      )}

      {!isHostedMode && !authLocked && (
        <form className="subform" onSubmit={(e) => void handleSaveKey(e)}>
          <div className="form-grid">
            <label className="field field--full">
              <span className="field__label">
                Gemini API Key (stored in OS credential store, never returned to UI)
              </span>
              <input
                className="input"
                type="password"
                autoComplete="off"
                value={apiKeyInput}
                onChange={(e) => setApiKeyInput(e.target.value)}
                placeholder="Paste your Gemini API key..."
                disabled={busy}
              />
            </label>
          </div>
          <div className="subform__actions">
            <button type="submit" className="button" disabled={busy}>
              Save Key to OS Credential Store
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => void handleVerify()}
              disabled={busy || !status?.configured}
            >
              Verify Connection
            </button>
            <button
              type="button"
              className="button button--danger"
              onClick={() => void handleRemove()}
              disabled={busy || !status?.configured}
            >
              Remove Key
            </button>
          </div>
        </form>
      )}

      {feedback && (
        <div
          className={
            feedback.kind === "ok"
              ? "save-banner status-note"
              : "alert status-note"
          }
          role="status"
        >
          <p className={feedback.kind === "err" ? "alert__body" : ""}>
            {feedback.message}
          </p>
        </div>
      )}
    </section>
  );
}
