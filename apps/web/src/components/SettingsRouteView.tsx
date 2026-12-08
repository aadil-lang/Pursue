"use client";

import { AppShell } from "@/components/AppShell";
import { AccountDeletionCard } from "@/components/AccountDeletionCard";
import { AIConsentSettingsCard } from "@/components/AIConsentSettingsCard";
import { BackendStatusCard } from "@/components/BackendStatusCard";
import { GeminiSettingsCard } from "@/components/GeminiSettingsCard";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";

export function SettingsRouteView() {
  const { isHostedMode, loadExistingProfile } = useWorkspace();

  return (
    <AppShell
      breadcrumb="Settings & Privacy"
      title="System, Privacy & Integrations"
      subtitle="Manage session authentication, inspect backend encryption and database boundaries, and configure optional Gemini AI credentials."
    >
      <WorkspaceGate allowWhenLocked>
        {() => (
          <div className="stack">
            <AIConsentSettingsCard isHostedMode={isHostedMode} />
            <GeminiSettingsCard isHostedMode={isHostedMode} />
            <BackendStatusCard onSessionUpdated={() => void loadExistingProfile()} />
            <AccountDeletionCard
              isHostedMode={isHostedMode}
              onAccountDeleted={() => void loadExistingProfile()}
            />

            <section className="card" aria-labelledby="boundaries-heading">
              <h2 id="boundaries-heading" className="card__title">
                Architectural &amp; Privacy Boundaries
              </h2>
              {isHostedMode ? (
                <ul className="principles">
                  <li>
                    Candidate records are stored in tenant-isolated PostgreSQL schemas protected by
                    enforced Row-Level Security (<code>FORCE ROW LEVEL SECURITY</code>) and never
                    stored in browser <code>localStorage</code> or <code>sessionStorage</code>.
                  </li>
                  <li>
                    Candidate payloads are encrypted at rest with per-candidate AES-256-GCM envelope
                    encryption wrapped by Cloud KMS key-encryption keys.
                  </li>
                  <li>
                    Hosted authentication uses server-managed <code>HttpOnly</code> OIDC sessions
                    and verified tenant memberships; client-supplied <code>X-Owner-ID</code> headers
                    are rejected.
                  </li>
                  <li>
                    Optional Gemini AI actions remain disabled unless configured for the deployment
                    and explicitly authorized after outbound payload inspection; no background AI
                    calls occur without consent.
                  </li>
                </ul>
              ) : (
                <ul className="principles">
                  <li>
                    All candidate data stays local; no PURSUE-hosted server, cloud database, or
                    telemetry is connected, and profile data is never stored in browser localStorage.
                  </li>
                  <li>
                    Persistence uses local SQLite encrypted via SQLCipher with keys stored in the
                    operating system credential manager.
                  </li>
                  <li>
                    Current operation is single-user local mode; the <code>X-Owner-ID</code> header
                    provides logical partitioning only and is not user authentication.
                  </li>
                  <li>
                    Gemini AI integration remains disabled unless you configure an API key in your
                    OS credential store and explicitly inspect and consent to each outbound payload;
                    no background AI calls occur.
                  </li>
                </ul>
              )}
            </section>

            <section className="card" aria-labelledby="deferred-capabilities-heading">
              <h2 id="deferred-capabilities-heading" className="card__title">
                Account Lifecycle &amp; Automation Scope
              </h2>
              <p className="card__subtitle">
                Current capability status relative to upcoming hosted milestones.
              </p>
              <ul className="principles">
                <li>
                  <strong>Durable Discovery &amp; Cleanup Workflows:</strong> Hosted deployments use
                  PostgreSQL-backed step checkpoints (<code>FOR UPDATE SKIP LOCKED</code>) and
                  authenticated Vercel Cron triggers (<code>/api/v1/workflows/cron/tick</code>) for
                  scheduled discovery crawls, expired session/token/upload cleanup, and partial
                  deletion recovery.
                </li>
                <li>
                  <strong>Self-Service Account Crypto-Shredding Deletion:</strong> Authenticated
                  users can trigger immediate session revocation, tenant DEK crypto-shredding,
                  private storage object deletion, and Zone B record purge above after confirming
                  deletion and recent authentication.
                </li>
              </ul>
            </section>
          </div>
        )}
      </WorkspaceGate>
    </AppShell>
  );
}
