"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { getHostedLoginUrl } from "@/lib/api-client";
import { useWorkspace } from "@/components/WorkspaceProvider";

interface WorkspaceGateProps {
  requireProfile?: boolean;
  allowWhenLocked?: boolean;
  children: (profileId: string | null) => ReactNode;
}

export function WorkspaceGate({
  requireProfile = false,
  allowWhenLocked = false,
  children,
}: WorkspaceGateProps) {
  const {
    loading,
    authRequired,
    isHostedMode,
    loadError,
    profileRecord,
    creatingProfile,
    saveFeedback,
    loadExistingProfile,
    unlockLocalSession,
    clearLocalSession,
    createEmptyProfile,
  } = useWorkspace();
  const [sessionTokenInput, setSessionTokenInput] = useState("");

  if (loadError && !allowWhenLocked) {
    return (
      <div className="alert" role="alert">
        <p className="alert__title">Backend Communication Error</p>
        <p className="alert__body">{loadError}</p>
        <div className="card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void loadExistingProfile()}
          >
            Retry Connection
          </button>
          <Link href="/settings" className="button button--secondary">
            Open System &amp; Privacy
          </Link>
        </div>
      </div>
    );
  }

  if (authRequired && !allowWhenLocked) {
    if (isHostedMode) {
      return (
        <section className="card" aria-labelledby="hosted-signin-heading">
          <div className="card__header">
            <div>
              <h2 id="hosted-signin-heading" className="card__title">
                Sign In to Your PURSUE Workspace
              </h2>
              <p className="card__subtitle">
                Hosted sessions are managed server-side with HttpOnly cookies and verified tenant
                membership. Provider tokens are never exposed to browser JavaScript.
              </p>
            </div>
            <span className="badge badge--warn">Signed Out</span>
          </div>
          <div className="card__actions">
            <a href={getHostedLoginUrl("/dashboard")} className="button">
              Sign In with OIDC
            </a>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => void loadExistingProfile()}
            >
              Retry Session Check
            </button>
          </div>
        </section>
      );
    }

    return (
      <section className="card" aria-labelledby="session-unlock-heading">
        <div className="card__header">
          <div>
            <h2 id="session-unlock-heading" className="card__title">
              Local API Session Required
            </h2>
            <p className="card__subtitle">
              Protected candidate routes require a local bearer session token. Tokens are kept
              strictly in browser memory (never in localStorage, sessionStorage, or URLs). Check{" "}
              <code>pursue.local.api</code> in your OS Credential Manager or{" "}
              <code>PURSUE_API_SESSION_TOKEN</code>.
            </p>
          </div>
          <span className="badge badge--warn">Locked</span>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!sessionTokenInput.trim()) return;
            const tok = sessionTokenInput;
            setSessionTokenInput("");
            unlockLocalSession(tok);
          }}
        >
          <div className="form-grid">
            <label className="field field--full">
              <span className="field__label">Local Session Bearer Token</span>
              <input
                type="password"
                className="input"
                autoComplete="off"
                value={sessionTokenInput}
                onChange={(e) => setSessionTokenInput(e.target.value)}
                placeholder="Paste local session token..."
              />
            </label>
          </div>
          <div className="card__actions">
            <button
              type="submit"
              className="button"
              disabled={!sessionTokenInput.trim()}
            >
              Unlock Session
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={() => {
                clearLocalSession();
                setSessionTokenInput("");
              }}
            >
              Clear
            </button>
          </div>
        </form>
      </section>
    );
  }

  if (loading && !allowWhenLocked) {
    return (
      <section className="card">
        <p className="muted">
          {isHostedMode
            ? "Loading encrypted workspace state..."
            : "Loading encrypted local workspace state..."}
        </p>
      </section>
    );
  }

  if (requireProfile && !profileRecord) {
    return (
      <section className="card">
        <div className="card__header">
          <div>
            <h2 className="card__title">Create Your Candidate Profile</h2>
            <p className="card__subtitle">
              This workspace builds on your candidate profile and evidence registry. Create an empty
              profile now or start by inspecting a resume.
            </p>
          </div>
          <span className="badge badge--neutral">No Profile Yet</span>
        </div>
        <p className="muted">
          {isHostedMode
            ? "Your profile is stored in tenant-isolated PostgreSQL storage with per-candidate envelope encryption and preserves full provenance and version history."
            : "Your profile is stored locally in an encrypted SQLCipher database and preserves full provenance and version history."}
        </p>
        <div className="card__actions">
          <button
            type="button"
            className="button"
            onClick={() => void createEmptyProfile()}
            disabled={creatingProfile}
          >
            {creatingProfile ? "Creating Encrypted Profile..." : "Create Empty Profile"}
          </button>
          <Link href="/profile?section=resume" className="button button--secondary">
            Upload &amp; Inspect a Resume
          </Link>
        </div>
      </section>
    );
  }

  return (
    <div className="stack">
      {saveFeedback && (
        <div
          className={saveFeedback.kind === "success" ? "save-banner" : "alert"}
          role="status"
          aria-live="polite"
        >
          <p className={saveFeedback.kind === "error" ? "alert__body" : ""}>
            {saveFeedback.message}
          </p>
        </div>
      )}
      {children(profileRecord?.profile_id ?? null)}
    </div>
  );
}
