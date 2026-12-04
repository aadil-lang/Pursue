"use client";

import { useCallback, useEffect, useState } from "react";
import type {
  EmployerDetailResponse,
  EmployerSummaryResponse,
} from "@pursue/contracts";
import {
  ApiClientError,
  getEmployerDetail,
  listEmployers,
  researchEmployer,
  resolveEmployers,
  reviewEmployerAlias,
} from "@/lib/api-client";

interface EmployersPanelProps {
  refreshToken: number;
}

export function EmployersPanel({ refreshToken }: EmployersPanelProps) {
  const [employers, setEmployers] = useState<EmployerSummaryResponse[]>([]);
  const [detail, setDetail] = useState<EmployerDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [websiteHint, setWebsiteHint] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadEmployers = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await listEmployers(signal);
      setEmployers(res.employers);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to load resolved employers.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadEmployers(controller.signal);
    return () => controller.abort();
  }, [loadEmployers, refreshToken]);

  async function handleResolveAll() {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const res = await resolveEmployers();
      setEmployers(res.employers);
      setBanner(
        `Resolved ${res.employer_count} employer(s) and detected ${res.duplicate_relations_detected} duplicate/repost relation(s).`,
      );
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to resolve employers.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleSelectEmployer(employerId: string) {
    setError(null);
    try {
      const loaded = await getEmployerDetail(employerId);
      setDetail(loaded);
      setWebsiteHint(loaded.employer.official_website ?? "");
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to load employer profile.",
      );
    }
  }

  async function handleResearch(employerId: string) {
    setBusy(true);
    setError(null);
    setBanner(null);
    try {
      const updated = await researchEmployer(employerId, {
        forceRefresh: true,
        websiteUrl: websiteHint.trim() || null,
      });
      setDetail(updated);
      await loadEmployers();
      setBanner(`Public employer research completed for ${updated.employer.canonical_name}.`);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to research employer website.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleReviewAlias(
    employerId: string,
    aliasId: string,
    decision: "confirmed" | "rejected",
  ) {
    setBusy(true);
    setError(null);
    try {
      await reviewEmployerAlias(employerId, aliasId, { decision });
      const reloaded = await getEmployerDetail(employerId);
      setDetail(reloaded);
      await loadEmployers();
      setBanner(`Alias review recorded (${decision}).`);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to review employer alias.",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <section className="card" aria-labelledby="employers-heading">
        <div className="card__header">
          <div>
            <h2 id="employers-heading" className="card__title">
              Employer Intelligence &amp; Identity Resolution
            </h2>
            <p className="card__subtitle">
              Public employer profiles, alias resolution, official vs. third-party evidence, and
              recruitment intermediary indicators. Operates strictly on public data with zero
              candidate information transmitted.
            </p>
          </div>
          <div className="card__actions">
            <button
              type="button"
              className="button"
              disabled={busy}
              onClick={() => void handleResolveAll()}
            >
              {busy ? "Resolving..." : "Resolve from Discovered Jobs"}
            </button>
          </div>
        </div>

        {error && (
          <div className="alert" role="alert">
            <p className="alert__body">{error}</p>
          </div>
        )}

        {banner && (
          <div className="save-banner" role="status">
            <p>{banner}</p>
          </div>
        )}

        {loading && <p className="muted">Loading employer records...</p>}

        {!loading && employers.length === 0 && (
          <p className="muted">
            No resolved employers yet. Crawl a discovery source or click{" "}
            <strong>Resolve from Discovered Jobs</strong>.
          </p>
        )}

        {!loading && employers.length > 0 && (
          <div className="stack">
            {employers.map((emp) => (
              <article key={emp.employer_id} className="evidence-card">
                <div className="evidence-card__top">
                  <div>
                    <strong>{emp.canonical_name}</strong>
                    <div className="muted">
                      {emp.official_website ?? emp.official_domain ?? "No verified domain yet"} ·{" "}
                      {emp.linked_job_count} linked job(s)
                    </div>
                  </div>
                  <div className="opportunity-badges">
                    <span className="badge badge--info">
                      {emp.employer_kind.replaceAll("_", " ")}
                    </span>
                    <span
                      className={`badge ${
                        emp.identity_status === "resolved" ? "badge--ok" : "badge--warn"
                      }`}
                    >
                      {emp.identity_status.replaceAll("_", " ")}
                    </span>
                    {emp.ambiguous_alias_count > 0 && (
                      <span className="badge badge--warn">
                        {emp.ambiguous_alias_count} ambiguous alias(es)
                      </span>
                    )}
                  </div>
                </div>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => void handleSelectEmployer(emp.employer_id)}
                  >
                    Inspect Employer &amp; Evidence
                  </button>
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {detail && (
        <section className="card" aria-labelledby="employer-detail-heading">
          <div className="card__header">
            <div>
              <h3 id="employer-detail-heading" className="card__title">
                {detail.employer.canonical_name}
              </h3>
              <p className="card__subtitle">
                Identity confidence: {Math.round(detail.employer.identity_confidence * 100)}% ·
                Normalized: {detail.employer.normalized_name}
              </p>
            </div>
            <span className="badge badge--neutral">
              {detail.employer.is_stale ? "Research Stale / Pending" : "Research Fresh"}
            </span>
          </div>

          <div className="stack">
            <div className="form-grid">
              <label className="field field--full">
                <span className="field__label">Official Public Website URL (for research)</span>
                <input
                  className="input"
                  type="url"
                  value={websiteHint}
                  onChange={(e) => setWebsiteHint(e.target.value)}
                  placeholder="https://example.com"
                />
              </label>
            </div>
            <div className="card__actions">
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void handleResearch(detail.employer.employer_id)}
              >
                {busy ? "Researching..." : "Run Permitted Public Research"}
              </button>
            </div>

            {detail.aliases.length > 0 && (
              <div>
                <h4>Aliases &amp; Source References</h4>
                <div className="stack">
                  {detail.aliases.map((a) => (
                    <div key={a.alias_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <strong>
                          {a.alias_name} ({a.alias_kind})
                        </strong>
                        <span
                          className={`badge ${
                            a.resolution_status === "confirmed"
                              ? "badge--ok"
                              : a.resolution_status === "rejected"
                                ? "badge--err"
                                : "badge--warn"
                          }`}
                        >
                          {a.resolution_status} · {Math.round(a.confidence * 100)}%
                        </span>
                      </div>
                      <p className="muted">{a.rationale}</p>
                      {a.resolution_status === "ambiguous" && (
                        <div className="card__actions">
                          <button
                            type="button"
                            className="button button--secondary"
                            disabled={busy}
                            onClick={() =>
                              void handleReviewAlias(
                                detail.employer.employer_id,
                                a.alias_id,
                                "confirmed",
                              )
                            }
                          >
                            Confirm Match
                          </button>
                          <button
                            type="button"
                            className="button button--secondary"
                            disabled={busy}
                            onClick={() =>
                              void handleReviewAlias(
                                detail.employer.employer_id,
                                a.alias_id,
                                "rejected",
                              )
                            }
                          >
                            Reject Match
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {detail.evidence.length > 0 && (
              <div>
                <h4>Recorded Public Evidence</h4>
                <div className="stack">
                  {detail.evidence.map((ev) => (
                    <div key={ev.evidence_id} className="evidence-card">
                      <div className="evidence-card__top">
                        <strong>{ev.claim}</strong>
                        <span
                          className={`badge ${
                            ev.verification_status === "verified_official"
                              ? "badge--ok"
                              : ev.verification_status === "conflicting"
                                ? "badge--err"
                                : "badge--neutral"
                          }`}
                        >
                          {ev.verification_status.replaceAll("_", " ")} ·{" "}
                          {Math.round(ev.confidence * 100)}%
                        </span>
                      </div>
                      <p className="muted">
                        {ev.source_type.replaceAll("_", " ")} · {ev.source_url} ·{" "}
                        {new Date(ev.retrieved_at).toLocaleString()}
                      </p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
