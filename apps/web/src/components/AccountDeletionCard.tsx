"use client";

import { useState } from "react";
import type { AccountDeletionStatusResponse } from "@pursue/contracts";
import {
  ApiClientError,
  deleteAuthenticatedAccount,
  getHostedLoginUrl,
} from "@/lib/api-client";

const CONFIRMATION_PHRASE = "DELETE MY ACCOUNT";

interface AccountDeletionCardProps {
  isHostedMode: boolean;
  onAccountDeleted?: () => void;
}

export function AccountDeletionCard({
  isHostedMode,
  onAccountDeleted,
}: AccountDeletionCardProps) {
  const [confirmation, setConfirmation] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [needsReauth, setNeedsReauth] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<AccountDeletionStatusResponse | null>(null);

  const phraseMatches = confirmation.trim() === CONFIRMATION_PHRASE;

  async function handleDeleteAccount(e: React.FormEvent) {
    e.preventDefault();
    if (!phraseMatches) {
      setError(`Type '${CONFIRMATION_PHRASE}' exactly to confirm permanent deletion.`);
      return;
    }

    setSubmitting(true);
    setError(null);
    setNeedsReauth(false);
    try {
      const result = await deleteAuthenticatedAccount(confirmation.trim());
      setReceipt(result);
      setConfirmation("");
      onAccountDeleted?.();
    } catch (err) {
      if (err instanceof ApiClientError) {
        if (err.code === "reauthentication_required") {
          setNeedsReauth(true);
          setError(err.message);
        } else {
          setError(`${err.message} (${err.code})`);
        }
      } else {
        setError("Failed to delete account.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="card" aria-labelledby="account-deletion-heading">
      <div className="card__header">
        <div>
          <h2 id="account-deletion-heading" className="card__title">
            Delete Account &amp; Crypto-Shred Data
          </h2>
          <p className="card__subtitle">
            Permanently revoke sessions, destroy tenant encryption keys, delete private storage
            files, and purge candidate records.
          </p>
        </div>
        <span className="badge badge--err">Irreversible</span>
      </div>

      <div className="excerpt status-note" role="note">
        <p>
          <strong>Scope of deletion:</strong> Deleting your account revokes active sessions,{" "}
          {isHostedMode
            ? "crypto-shreds your tenant DEK(s), deletes uploaded resumes and exports from private object storage, and purges your tenant profiles, applications, interviews, consent history, and workflow records."
            : "deletes your local profiles, uploaded/exported documents, AI consent history, applications, interviews, and workflow history."}{" "}
          Shared public job listings and public employer research remain intact.
        </p>
        <p className="muted" style={{ marginTop: "0.4rem" }}>
          <strong>Backup retention limitation:</strong> Point-in-time database backups and logs
          previously received by external AI providers expire on provider backup retention
          schedules rather than instantaneously when active records are deleted.
        </p>
      </div>

      {receipt ? (
        <div className="status-note" role="status" style={{ marginTop: "0.75rem" }}>
          <p>
            <strong>Account Deletion Status:</strong>{" "}
            <span className="badge badge--neutral">{receipt.status}</span> (ID:{" "}
            <code>{receipt.deletion_id}</code>)
          </p>
          <p className="muted">
            Keys revoked: {receipt.keys_revoked_count} · Storage objects deleted:{" "}
            {receipt.objects_deleted_count} · Remaining pending objects:{" "}
            {receipt.pending_objects_count} · Records purged:{" "}
            {receipt.records_purged ? "Yes" : "Pending retry"}
          </p>
          <p className="muted">{receipt.backup_retention_disclosure}</p>
        </div>
      ) : (
        <form
          onSubmit={(e) => void handleDeleteAccount(e)}
          className="stack"
          style={{ marginTop: "0.75rem" }}
          noValidate
        >
          <label className="field">
            <span className="field__label">
              Type <code>{CONFIRMATION_PHRASE}</code> to confirm permanent deletion
            </span>
            <input
              type="text"
              className="input"
              value={confirmation}
              placeholder={CONFIRMATION_PHRASE}
              disabled={submitting}
              onChange={(e) => setConfirmation(e.target.value)}
            />
          </label>

          {error && <p className="field-error">{error}</p>}

          <div className="entry-item__actions">
            <button
              type="submit"
              className="button button--danger"
              disabled={!phraseMatches || submitting}
            >
              {submitting ? "Deleting Account..." : "Permanently Delete Account"}
            </button>
            {needsReauth && isHostedMode && (
              <a
                href={getHostedLoginUrl("/settings")}
                className="button button--secondary"
              >
                Re-authenticate via OIDC
              </a>
            )}
          </div>
        </form>
      )}
    </section>
  );
}
