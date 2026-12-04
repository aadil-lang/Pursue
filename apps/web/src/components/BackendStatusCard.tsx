"use client";

import { useCallback, useEffect, useState } from "react";
import type { HealthResponse } from "@pursue/contracts";
import {
  ApiClientError,
  clearLocalApiToken,
  fetchBackendHealth,
  getApiBaseUrl,
  getLocalSessionStatus,
  hasLocalApiToken,
  invalidateLocalSessionToken,
  setLocalApiToken,
} from "@/lib/api-client";

type FetchState =
  | { kind: "loading" }
  | { kind: "loaded"; data: HealthResponse; checkedAt: string }
  | { kind: "error"; message: string; code: string };

export function BackendStatusCard() {
  const [state, setState] = useState<FetchState>({ kind: "loading" });
  const [tokenInput, setTokenInput] = useState("");
  const [sessionState, setSessionState] = useState<string>(
    hasLocalApiToken()
      ? "In-memory bearer token loaded"
      : "No session token loaded in browser memory",
  );

  const loadHealth = useCallback(async (signal?: AbortSignal) => {
    setState({ kind: "loading" });
    try {
      const data = await fetchBackendHealth(signal);
      setState({
        kind: "loaded",
        data,
        checkedAt: new Date().toLocaleTimeString(),
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      if (err instanceof ApiClientError) {
        setState({
          kind: "error",
          message: err.message,
          code: err.code,
        });
        return;
      }
      setState({
        kind: "error",
        message:
          "Cannot reach the local FastAPI backend. Ensure it is running on the configured local address.",
        code: "connection_failed",
      });
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadHealth(controller.signal);
    return () => controller.abort();
  }, [loadHealth]);

  const badgeClass =
    state.kind === "loaded"
      ? state.data.status === "ok"
        ? "badge badge--ok"
        : "badge badge--warn"
      : state.kind === "error"
        ? "badge badge--err"
        : "badge badge--neutral";

  const badgeLabel =
    state.kind === "loaded"
      ? state.data.status === "ok"
        ? "Backend Online"
        : "Backend Degraded"
      : state.kind === "error"
        ? "Backend Unreachable"
        : "Checking...";

  return (
    <section className="card" aria-labelledby="backend-status-heading">
      <div className="card__header">
        <div>
          <h2 id="backend-status-heading" className="card__title">
            Local Backend Connection
          </h2>
          <p className="card__subtitle">
            Target endpoint: <code>{getApiBaseUrl()}/health</code>
          </p>
        </div>
        <span className={badgeClass} role="status" aria-live="polite">
          {badgeLabel}
        </span>
      </div>

      {state.kind === "loading" && (
        <p className="muted">Connecting to local Candidate Intelligence Engine...</p>
      )}

      {state.kind === "error" && (
        <div className="alert" role="alert">
          <p className="alert__title">Connection Error ({state.code})</p>
          <p className="alert__body">{state.message}</p>
        </div>
      )}

      {state.kind === "loaded" && (
        <dl className="metrics">
          <div className="metric">
            <dt>Service</dt>
            <dd>
              {state.data.service} v{state.data.version}
            </dd>
          </div>
          <div className="metric">
            <dt>Environment</dt>
            <dd>{state.data.environment}</dd>
          </div>
          <div className="metric">
            <dt>Database Boundary</dt>
            <dd>
              {state.data.database.backend} ({state.data.database.status}) &mdash;{" "}
              {state.data.database.encrypted
                ? "Encrypted (SQLCipher)"
                : "Unencrypted"}
            </dd>
          </div>
          <div className="metric">
            <dt>AI Provider Boundary</dt>
            <dd>
              {state.data.ai.provider} (configured:{" "}
              {state.data.ai.configured ? "yes" : "no"}, active:{" "}
              {state.data.ai.active ? "yes" : "no"})
            </dd>
          </div>
          <div className="metric">
            <dt>Last Checked</dt>
            <dd>{state.checkedAt}</dd>
          </div>
        </dl>
      )}

      <div className="card__actions">
        <button
          type="button"
          className="button"
          onClick={() => void loadHealth()}
          disabled={state.kind === "loading"}
        >
          {state.kind === "loading" ? "Checking..." : "Refresh Status"}
        </button>
      </div>

      <hr />
      <div>
        <h3 className="card__title">Local API Session Authentication</h3>
        <p className="card__subtitle">
          {sessionState}. Stored strictly in JS memory — never saved in localStorage or sessionStorage.
          In local development, inspect OS Credential Manager (<code>pursue.local.api</code>) or{" "}
          <code>PURSUE_API_SESSION_TOKEN</code>.
        </p>
        <div className="form-grid">
          <label className="field field--full">
            <span className="field__label">Local API Bearer Token</span>
            <input
              type="password"
              className="input"
              autoComplete="off"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="Paste local session token..."
            />
          </label>
        </div>
        <div className="card__actions">
          <button
            type="button"
            className="button button--secondary"
            disabled={!tokenInput.trim()}
            onClick={async () => {
              setLocalApiToken(tokenInput);
              setTokenInput("");
              try {
                const st = await getLocalSessionStatus();
                setSessionState(`Authenticated (${st.storage})`);
              } catch (err) {
                clearLocalApiToken();
                setSessionState(
                  err instanceof ApiClientError
                    ? `Rejected (${err.code})`
                    : "Session verification failed",
                );
              }
            }}
          >
            Unlock Local Session
          </button>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => {
              clearLocalApiToken();
              setSessionState("Cleared in-memory bearer token");
            }}
          >
            Clear Browser Token
          </button>
          <button
            type="button"
            className="button button--secondary"
            onClick={async () => {
              try {
                await invalidateLocalSessionToken();
                setSessionState("Backend session invalidated");
              } catch {
                clearLocalApiToken();
                setSessionState("Cleared token");
              }
            }}
          >
            Invalidate Backend Session
          </button>
        </div>
      </div>
    </section>
  );
}
