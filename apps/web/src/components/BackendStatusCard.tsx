"use client";

import { useCallback, useEffect, useState } from "react";
import type { HealthResponse, HostedSessionStatusResponse } from "@pursue/contracts";
import {
  ApiClientError,
  clearLocalApiToken,
  fetchBackendHealth,
  getApiBaseUrl,
  getHostedLoginUrl,
  getHostedSessionStatus,
  getLocalSessionStatus,
  hasLocalApiToken,
  invalidateLocalSessionToken,
  logoutHostedSession,
  rotateHostedSession,
  setLocalApiToken,
  switchHostedTenant,
} from "@/lib/api-client";

type FetchState =
  | { kind: "loading" }
  | { kind: "loaded"; data: HealthResponse; checkedAt: string }
  | { kind: "error"; message: string; code: string };

interface BackendStatusCardProps {
  onSessionUpdated?: () => void;
}

export function BackendStatusCard({ onSessionUpdated }: BackendStatusCardProps = {}) {
  const [state, setState] = useState<FetchState>({ kind: "loading" });
  const [tokenInput, setTokenInput] = useState("");
  const [hostedSession, setHostedSession] = useState<HostedSessionStatusResponse | null>(null);
  const [tokenLoaded, setTokenLoaded] = useState<boolean>(hasLocalApiToken());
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
      if (data.database.backend === "postgres") {
        try {
          const hs = await getHostedSessionStatus(signal);
          setHostedSession(hs);
          setSessionState(`Hosted OIDC session active (tenant ${hs.tenant_id})`);
        } catch {
          setHostedSession(null);
          setSessionState("Not signed in (hosted OIDC cookie required)");
        }
      }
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
          "Cannot reach the PURSUE FastAPI backend. Ensure it is running on the configured address.",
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

  const isHostedBackend =
    state.kind === "loaded" && state.data.database.backend === "postgres";

  return (
    <section className="card" aria-labelledby="backend-status-heading">
      <div className="card__header">
        <div>
          <h2 id="backend-status-heading" className="card__title">
            {isHostedBackend ? "Hosted Backend Connection" : "Local Backend Connection"}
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
              {state.data.database.backend === "postgres"
                ? "PostgreSQL (RLS + Envelope KMS)"
                : state.data.database.encrypted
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
      {state.kind === "loaded" && state.data.database.backend === "postgres" ? (
        <div>
          <h3 className="card__title">Hosted OIDC &amp; Server Session</h3>
          <p className="card__subtitle">
            {sessionState}. Authentication uses server-managed HttpOnly cookies and verified
            tenant memberships; provider tokens are never exposed to browser JavaScript.
          </p>
          {hostedSession?.authenticated ? (
            <div className="stack">
              <dl className="metrics">
                <div className="metric">
                  <dt>User</dt>
                  <dd>{hostedSession.primary_email ?? hostedSession.user_id}</dd>
                </div>
                <div className="metric">
                  <dt>Active Tenant</dt>
                  <dd>
                    <code>{hostedSession.tenant_id}</code> ({hostedSession.role})
                  </dd>
                </div>
              </dl>
              <div className="card__actions">
                <button
                  type="button"
                  className="button button--secondary"
                  onClick={async () => {
                    const rotated = await rotateHostedSession();
                    setHostedSession(rotated);
                    setSessionState(`Session rotated cleanly (tenant ${rotated.tenant_id})`);
                  }}
                >
                  Rotate Cookie Session
                </button>
                {hostedSession.memberships.length > 1 && (
                  <select
                    aria-label="Switch active tenant"
                    className="input"
                    value={hostedSession.tenant_id ?? ""}
                    onChange={async (e) => {
                      const nextTenant = e.target.value;
                      if (!nextTenant) return;
                      const switched = await switchHostedTenant(nextTenant);
                      setHostedSession(switched);
                      setSessionState(`Switched tenant to ${switched.tenant_id}`);
                    }}
                  >
                    {hostedSession.memberships.map((m) => (
                      <option key={m.tenant_id} value={m.tenant_id}>
                        {m.tenant_id} ({m.role})
                      </option>
                    ))}
                  </select>
                )}
                <button
                  type="button"
                  className="button button--secondary"
                  onClick={async () => {
                    await logoutHostedSession();
                    setHostedSession(null);
                    setSessionState("Signed out and server session revoked");
                    onSessionUpdated?.();
                  }}
                >
                  Sign Out
                </button>
              </div>
            </div>
          ) : (
            <div className="card__actions">
              <a href={getHostedLoginUrl("/")} className="button">
                Sign In with OIDC
              </a>
            </div>
          )}
        </div>
      ) : (
        <div>
          <h3 className="card__title">Local API Session Authentication</h3>
          <p className="card__subtitle">
            {sessionState}. Stored strictly in JS memory — never saved in localStorage or sessionStorage.
            In local development, inspect OS Credential Manager (<code>pursue.local.api</code>) or{" "}
            <code>PURSUE_API_SESSION_TOKEN</code>.
          </p>
          <form
            className="status-note"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!tokenInput.trim()) return;
              setLocalApiToken(tokenInput);
              setTokenInput("");
              setTokenLoaded(true);
              try {
                const st = await getLocalSessionStatus();
                setSessionState(`Authenticated (${st.storage})`);
                onSessionUpdated?.();
              } catch (err) {
                clearLocalApiToken();
                setTokenLoaded(false);
                setSessionState(
                  err instanceof ApiClientError
                    ? `Rejected (${err.code})`
                    : "Session verification failed",
                );
              }
            }}
          >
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
                type="submit"
                className="button button--secondary"
                disabled={!tokenInput.trim()}
              >
                Unlock Local Session
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={!tokenLoaded}
                onClick={() => {
                  clearLocalApiToken();
                  setTokenLoaded(false);
                  setSessionState("Cleared in-memory bearer token");
                  onSessionUpdated?.();
                }}
              >
                Clear Browser Token
              </button>
              <button
                type="button"
                className="button button--secondary"
                disabled={!tokenLoaded}
                onClick={async () => {
                  try {
                    await invalidateLocalSessionToken();
                    setTokenLoaded(false);
                    setSessionState("Backend session invalidated");
                    onSessionUpdated?.();
                  } catch {
                    clearLocalApiToken();
                    setTokenLoaded(false);
                    setSessionState("Cleared token");
                    onSessionUpdated?.();
                  }
                }}
              >
                Invalidate Backend Session
              </button>
            </div>
          </form>
        </div>
      )}
    </section>
  );
}
