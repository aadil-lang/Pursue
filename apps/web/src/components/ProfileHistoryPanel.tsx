"use client";

import { useCallback, useEffect, useState } from "react";
import type { ProfileVersionResponse } from "@pursue/contracts";
import { ApiClientError, getProfileVersions } from "@/lib/api-client";

interface ProfileHistoryPanelProps {
  profileId: string;
  refreshToken: number;
  isHostedMode?: boolean;
}

export function ProfileHistoryPanel({
  profileId,
  refreshToken,
  isHostedMode = false,
}: ProfileHistoryPanelProps) {
  const [versions, setVersions] = useState<ProfileVersionResponse[]>([]);
  const [selectedVersion, setSelectedVersion] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadVersions = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const res = await getProfileVersions(profileId, signal);
        const ordered = [...res.versions].sort(
          (a, b) => b.version_number - a.version_number,
        );
        setVersions(ordered);
        setSelectedVersion((prev) =>
          prev !== null && ordered.some((v) => v.version_number === prev)
            ? prev
            : (ordered[0]?.version_number ?? null),
        );
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load version history.",
        );
      } finally {
        setLoading(false);
      }
    },
    [profileId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadVersions(controller.signal);
    return () => controller.abort();
  }, [loadVersions, refreshToken]);

  const inspected = versions.find((v) => v.version_number === selectedVersion);

  return (
    <section className="card">
      <div className="card__header">
        <div>
          <h2 className="card__title">Profile Version History</h2>
          <p className="card__subtitle">
            {isHostedMode
              ? "Immutable snapshots of profile changes stored in encrypted PostgreSQL persistence."
              : "Immutable snapshots of profile changes stored in encrypted SQLCipher persistence."}
          </p>
        </div>
        <button
          type="button"
          className="button button--secondary"
          onClick={() => void loadVersions()}
          disabled={loading}
        >
          Refresh History
        </button>
      </div>

      {error && (
        <div className="alert" role="alert">
          <p className="alert__body">{error}</p>
        </div>
      )}

      {loading && <p className="muted">Loading profile versions...</p>}

      {!loading && versions.length === 0 && (
        <p className="muted">No version snapshots found.</p>
      )}

      {!loading && versions.length > 0 && (
        <div className="history-layout">
          <ul className="version-list">
            {versions.map((ver) => {
              const isSelected = ver.version_number === selectedVersion;
              return (
                <li key={ver.version_id}>
                  <button
                    type="button"
                    className={`version-item ${isSelected ? "version-item--active" : ""}`}
                    onClick={() => setSelectedVersion(ver.version_number)}
                  >
                    <div className="version-item__header">
                      <strong>Version {ver.version_number}</strong>
                      <span className="badge badge--neutral">
                        {ver.created_by_source}
                      </span>
                    </div>
                    <div className="entry-item__meta">
                      {new Date(ver.created_at).toLocaleString()}
                    </div>
                    {ver.change_reason && (
                      <div className="entry-item__meta">{ver.change_reason}</div>
                    )}
                    <div className="entry-item__meta">
                      Changed: {ver.changed_attributes.join(", ")}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>

          {inspected && (
            <div className="snapshot-panel">
              <h3 className="preview__heading">
                Snapshot at Version {inspected.version_number}
              </h3>
              <dl className="metrics">
                <div className="metric">
                  <dt>Headline</dt>
                  <dd>
                    {inspected.profile.identity.headline || "Unknown / not provided"}
                  </dd>
                </div>
                <div className="metric">
                  <dt>Has Resume</dt>
                  <dd>{inspected.profile.has_resume ? "Yes" : "No"}</dd>
                </div>
                <div className="metric">
                  <dt>Education / Work</dt>
                  <dd>
                    {inspected.profile.education.length} education,{" "}
                    {inspected.profile.work_experience.length} work entries
                  </dd>
                </div>
                <div className="metric">
                  <dt>Skills / Projects</dt>
                  <dd>
                    {inspected.profile.skills.length} skills,{" "}
                    {inspected.profile.projects.length} projects,{" "}
                    {inspected.profile.certifications.length} certifications
                  </dd>
                </div>
                <div className="metric">
                  <dt>Target Roles / Goals</dt>
                  <dd>
                    {inspected.profile.target_roles
                      .map((r) => r.title)
                      .join(", ") || "None"}
                    {inspected.profile.career_goals.length > 0
                      ? ` (${inspected.profile.career_goals.length} goals)`
                      : ""}
                  </dd>
                </div>
                <div className="metric">
                  <dt>Preferences / Availability</dt>
                  <dd>
                    Remote: {inspected.profile.preferences.remote_preference} |
                    Availability:{" "}
                    {inspected.profile.availability.availability_status}
                  </dd>
                </div>
              </dl>
              <details className="snapshot-raw">
                <summary>Inspect Full Snapshot JSON</summary>
                <pre className="preview__content">
                  {JSON.stringify(inspected.profile, null, 2)}
                </pre>
              </details>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
