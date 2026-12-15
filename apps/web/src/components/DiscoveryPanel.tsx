"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  CrawlRunResponse,
  CrawlRunStatus,
  DiscoveredJobResponse,
  DiscoveryAdapterType,
  DiscoverySourceListResponse,
  RegisteredSourceResponse,
  SourceHealthStatus,
  WorkflowRunResponse,
  WorkflowStatus,
} from "@pursue/contracts";
import {
  cancelWorkflow,
  deleteDiscoverySource,
  getWorkflow,
  listDiscoveredJobs,
  listDiscoverySourceRuns,
  listDiscoverySources,
  listWorkflows,
  registerDiscoverySource,
  resumeWorkflow,
  retryWorkflow,
  triggerDiscoveryCrawl,
  updateDiscoverySource,
} from "@/lib/api-client";
import {
  buildDiscoveryOverview,
  formatCrawlDuration,
  formatDiscoveryError,
  formatPollInterval,
  isSourceCrawling,
  sourceToFormValues,
  validateSourceFormInput,
  type SourceFormValues,
} from "@/lib/discovery-helpers";

interface DiscoveryPanelProps {
  refreshToken: number;
  onDiscoveryUpdated?: () => void;
  isHostedMode?: boolean;
}

const ADAPTER_LABELS: Record<DiscoveryAdapterType, string> = {
  greenhouse: "Greenhouse ATS",
  lever: "Lever ATS",
  ashby: "Ashby ATS",
  career_page: "Employer Career Page",
};

const HEALTH_BADGE_CLASS: Record<SourceHealthStatus, string> = {
  healthy: "badge--ok",
  unverified: "badge--neutral",
  degraded: "badge--warn",
  failing: "badge--err",
};

const RUN_STATUS_BADGE_CLASS: Record<CrawlRunStatus, string> = {
  running: "badge--warn",
  succeeded: "badge--ok",
  failed: "badge--err",
  cancelled: "badge--neutral",
};

const WORKFLOW_STATUS_BADGE_CLASS: Record<WorkflowStatus, string> = {
  pending: "badge--neutral",
  running: "badge--warn",
  retrying: "badge--warn",
  completed: "badge--ok",
  failed: "badge--err",
  dead_lettered: "badge--err",
  cancelled: "badge--neutral",
};

const EMPTY_FORM: SourceFormValues = {
  adapter_type: "greenhouse",
  employer_name: "",
  board_identifier: "",
  career_page_url: "",
  poll_interval_seconds: "3600",
  enabled: true,
};

function formatTimestamp(iso: string | null): string {
  if (!iso) return "Never";
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return iso;
  return new Date(parsed).toLocaleString();
}

export function DiscoveryPanel({
  refreshToken,
  onDiscoveryUpdated,
  isHostedMode = false,
}: DiscoveryPanelProps) {
  const [sourceList, setSourceList] =
    useState<DiscoverySourceListResponse | null>(null);
  const [jobs, setJobs] = useState<DiscoveredJobResponse[]>([]);
  const [runsBySource, setRunsBySource] = useState<
    Record<string, CrawlRunResponse[]>
  >({});
  const [workflows, setWorkflows] = useState<WorkflowRunResponse[]>([]);
  const [busyWorkflowIds, setBusyWorkflowIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [selectedSourceId, setSelectedSourceId] = useState<string | null>(null);
  const [editingSourceId, setEditingSourceId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [formValues, setFormValues] = useState<SourceFormValues>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [loadingRuns, setLoadingRuns] = useState(false);
  const [savingSource, setSavingSource] = useState(false);
  const [busySourceIds, setBusySourceIds] = useState<Set<string>>(
    () => new Set(),
  );
  const [pendingCrawlIds, setPendingCrawlIds] = useState<Set<string>>(
    () => new Set(),
  );

  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const loadRunsForSource = useCallback(
    async (sourceId: string, signal?: AbortSignal) => {
      setLoadingRuns(true);
      try {
        const res = await listDiscoverySourceRuns(sourceId, 20, signal);
        setRunsBySource((prev) => ({
          ...prev,
          [sourceId]: res.runs,
        }));
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        const formatted = formatDiscoveryError(err);
        setError(formatted.message);
      } finally {
        setLoadingRuns(false);
      }
    },
    [],
  );

  const loadWorkspaceData = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [sourcesRes, jobsRes, wfRes] = await Promise.all([
          listDiscoverySources(signal),
          listDiscoveredJobs({}, signal),
          listWorkflows({ limit: 15 }, signal).catch(() => ({ workflows: [] })),
        ]);
        setSourceList(sourcesRes);
        setJobs(jobsRes.jobs);
        setWorkflows(wfRes.workflows);

        const nextSelected =
          selectedSourceId &&
          sourcesRes.sources.some((s) => s.source_id === selectedSourceId)
            ? selectedSourceId
            : (sourcesRes.sources[0]?.source_id ?? null);
        setSelectedSourceId(nextSelected);

        if (nextSelected) {
          const runRes = await listDiscoverySourceRuns(nextSelected, 20, signal);
          setRunsBySource((prev) => ({
            ...prev,
            [nextSelected]: runRes.runs,
          }));
        }
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        const formatted = formatDiscoveryError(err);
        setError(formatted.message);
      } finally {
        setLoading(false);
      }
    },
    [selectedSourceId],
  );

  const crawlPollAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void loadWorkspaceData(controller.signal);
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshToken]);

  useEffect(() => {
    return () => {
      crawlPollAbortRef.current?.abort();
    };
  }, []);

  const overview = useMemo(
    () => buildDiscoveryOverview(sourceList, jobs, runsBySource),
    [sourceList, jobs, runsBySource],
  );

  const sources = sourceList?.sources ?? [];
  const selectedSource =
    sources.find((s) => s.source_id === selectedSourceId) ?? null;
  const selectedRuns = selectedSourceId
    ? (runsBySource[selectedSourceId] ?? [])
    : [];

  function resetFormToNew() {
    setEditingSourceId(null);
    setFormValues(EMPTY_FORM);
    setFormError(null);
  }

  function startEditingSource(source: RegisteredSourceResponse) {
    setEditingSourceId(source.source_id);
    setFormValues(sourceToFormValues(source));
    setFormError(null);
    setConfirmDeleteId(null);
  }

  async function handleSubmitSourceForm(e: React.FormEvent) {
    e.preventDefault();
    setFormError(null);
    setError(null);
    setBanner(null);

    const validation = validateSourceFormInput(formValues);
    if (!validation.valid) {
      setFormError(validation.error);
      return;
    }

    setSavingSource(true);
    try {
      if (editingSourceId) {
        const updated = await updateDiscoverySource(
          editingSourceId,
          validation.updatePayload,
        );
        setSourceList((prev) =>
          prev
            ? {
                ...prev,
                sources: prev.sources.map((s) =>
                  s.source_id === updated.source_id ? updated : s,
                ),
              }
            : prev,
        );
        setBanner(`Updated configuration for ${updated.employer_name}.`);
        resetFormToNew();
      } else {
        const created = await registerDiscoverySource(validation.registerPayload);
        setSourceList((prev) =>
          prev
            ? { ...prev, sources: [created, ...prev.sources] }
            : {
                scheduler_running: false,
                monitoring_scope: "local_agent_only",
                sources: [created],
              },
        );
        setSelectedSourceId(created.source_id);
        setBanner(
          `Registered ${ADAPTER_LABELS[created.adapter_type]} source for ${created.employer_name}.`,
        );
        resetFormToNew();
      }
      onDiscoveryUpdated?.();
    } catch (err) {
      const formatted = formatDiscoveryError(err);
      setFormError(formatted.message);
    } finally {
      setSavingSource(false);
    }
  }

  async function handleToggleEnabled(source: RegisteredSourceResponse) {
    setError(null);
    setBanner(null);
    setBusySourceIds((prev) => new Set(prev).add(source.source_id));
    try {
      const updated = await updateDiscoverySource(source.source_id, {
        enabled: !source.enabled,
      });
      setSourceList((prev) =>
        prev
          ? {
              ...prev,
              sources: prev.sources.map((s) =>
                s.source_id === updated.source_id ? updated : s,
              ),
            }
          : prev,
      );
      setBanner(
        `${updated.employer_name} is now ${updated.enabled ? "enabled" : "disabled"} for scheduled local polling.`,
      );
    } catch (err) {
      setError(formatDiscoveryError(err).message);
    } finally {
      setBusySourceIds((prev) => {
        const next = new Set(prev);
        next.delete(source.source_id);
        return next;
      });
    }
  }

  async function handleDeleteSource(source: RegisteredSourceResponse) {
    setError(null);
    setBanner(null);
    setBusySourceIds((prev) => new Set(prev).add(source.source_id));
    try {
      await deleteDiscoverySource(source.source_id);
      setConfirmDeleteId(null);
      if (editingSourceId === source.source_id) {
        resetFormToNew();
      }
      const nextSources = sources.filter((s) => s.source_id !== source.source_id);
      setSourceList((prev) => (prev ? { ...prev, sources: nextSources } : prev));
      setJobs((prev) => prev.filter((j) => j.source_id !== source.source_id));
      setRunsBySource((prev) => {
        const next = { ...prev };
        delete next[source.source_id];
        return next;
      });
      if (selectedSourceId === source.source_id) {
        setSelectedSourceId(nextSources[0]?.source_id ?? null);
      }
      setBanner(`Removed discovery source '${source.employer_name}'.`);
      onDiscoveryUpdated?.();
    } catch (err) {
      setError(formatDiscoveryError(err).message);
    } finally {
      setBusySourceIds((prev) => {
        const next = new Set(prev);
        next.delete(source.source_id);
        return next;
      });
    }
  }

  async function handleTriggerCrawl(source: RegisteredSourceResponse) {
    if (isSourceCrawling(source.source_id, pendingCrawlIds, runsBySource)) {
      return;
    }

    setError(null);
    setBanner(null);
    setSelectedSourceId(source.source_id);
    setPendingCrawlIds((prev) => new Set(prev).add(source.source_id));

    const refreshSourceState = async (signal?: AbortSignal) => {
      const [refreshedSources, refreshedJobs, refreshedRuns, refreshedWfs] = await Promise.all([
        listDiscoverySources(signal),
        listDiscoveredJobs(undefined, signal),
        listDiscoverySourceRuns(source.source_id, 20, signal),
        listWorkflows({ limit: 15 }, signal).catch(() => ({ workflows: [] })),
      ]);
      setSourceList(refreshedSources);
      setJobs(refreshedJobs.jobs);
      setWorkflows(refreshedWfs.workflows);
      setRunsBySource((prev) => ({
        ...prev,
        [source.source_id]: refreshedRuns.runs,
      }));
    };

    try {
      const crawlResult = await triggerDiscoveryCrawl(source.source_id);
      if ("accepted" in crawlResult && crawlResult.accepted) {
        await refreshSourceState();
        setBanner(
          `Discovery crawl accepted for ${source.employer_name} — durable workflow checkpoints persist on the server even if you close this tab.`,
        );

        crawlPollAbortRef.current?.abort();
        const pollController = new AbortController();
        crawlPollAbortRef.current = pollController;
        const delaysMs = [3000, 5000, 8000];
        let latestWf: WorkflowRunResponse | null = null;

        for (let attempt = 0; attempt < 25; attempt += 1) {
          if (pollController.signal.aborted) break;
          const waitMs = delaysMs[Math.min(attempt, delaysMs.length - 1)];
          await new Promise<void>((resolve) => {
            const timer = setTimeout(resolve, waitMs);
            pollController.signal.addEventListener(
              "abort",
              () => {
                clearTimeout(timer);
                resolve();
              },
              { once: true },
            );
          });
          if (pollController.signal.aborted) break;
          if (typeof document !== "undefined" && document.hidden) {
            continue;
          }
          latestWf = await getWorkflow(crawlResult.workflow_id, pollController.signal);
          setWorkflows((prev) => {
            const exists = prev.some((w) => w.workflow_id === latestWf!.workflow_id);
            return exists
              ? prev.map((w) => (w.workflow_id === latestWf!.workflow_id ? latestWf! : w))
              : [latestWf!, ...prev];
          });
          const leaseExpired =
            latestWf.status === "running" &&
            latestWf.lease_expires_at !== null &&
            Number.isFinite(Date.parse(latestWf.lease_expires_at)) &&
            Date.parse(latestWf.lease_expires_at) <= Date.now();
          if (
            ["completed", "failed", "dead_lettered", "cancelled"].includes(latestWf.status) ||
            leaseExpired
          ) {
            break;
          }
        }

        if (!pollController.signal.aborted) {
          await refreshSourceState(pollController.signal);
          if (latestWf?.status === "completed") {
            setBanner(
              `Crawl completed for ${source.employer_name}. Coordinated intelligence & Action Queue updated automatically.`,
            );
            onDiscoveryUpdated?.();
          } else if (
            latestWf &&
            ["failed", "dead_lettered", "cancelled"].includes(latestWf.status)
          ) {
            setError(
              `Crawl ${latestWf.status} for ${source.employer_name}: ${latestWf.last_error_message ?? latestWf.last_error_category ?? "Workflow execution failed"}.`,
            );
          } else {
            setBanner(
              `Discovery crawl for ${source.employer_name} is checkpointed in Durable Workflows. You can resume or monitor progress below anytime.`,
            );
            onDiscoveryUpdated?.();
          }
        }
        return;
      }

      const run = crawlResult as CrawlRunResponse;
      await refreshSourceState();
      if (run.status === "succeeded") {
        setBanner(
          `Crawl succeeded for ${source.employer_name}: ${run.jobs_seen} seen (${run.jobs_new} new, ${run.jobs_updated} updated, ${run.jobs_reposted} reposted, ${run.jobs_expired} expired). Coordinated intelligence & Action Queue updated automatically.`,
        );
      } else {
        setError(
          `Crawl ${run.status} for ${source.employer_name}: ${run.error_message ?? run.error_code ?? "Source fetch error"}. Previous valid jobs remain preserved.`,
        );
      }
      onDiscoveryUpdated?.();
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setError(formatDiscoveryError(err).message);
      await loadRunsForSource(source.source_id).catch(() => undefined);
    } finally {
      setPendingCrawlIds((prev) => {
        const next = new Set(prev);
        next.delete(source.source_id);
        return next;
      });
    }
  }

  async function handleWorkflowAction(
    workflowId: string,
    action: "retry" | "resume" | "cancel",
  ) {
    setBusyWorkflowIds((prev) => new Set(prev).add(workflowId));
    setError(null);
    setBanner(null);
    try {
      const updated =
        action === "retry"
          ? await retryWorkflow(workflowId, true)
          : action === "resume"
            ? await resumeWorkflow(workflowId)
            : await cancelWorkflow(workflowId);
      setWorkflows((prev) =>
        prev.map((w) => (w.workflow_id === updated.workflow_id ? updated : w)),
      );
      setBanner(
        `Workflow '${updated.workflow_kind}' updated to '${updated.status}'.`,
      );
      onDiscoveryUpdated?.();
    } catch (err) {
      setError(formatDiscoveryError(err).message);
    } finally {
      setBusyWorkflowIds((prev) => {
        const next = new Set(prev);
        next.delete(workflowId);
        return next;
      });
    }
  }

  async function handleSelectSourceForHistory(sourceId: string) {
    setSelectedSourceId(sourceId);
    setError(null);
    await loadRunsForSource(sourceId);
  }

  return (
    <div className="stack">
      {/* 1. Discovery Overview Card */}
      <section className="card" aria-labelledby="discovery-overview-heading">
        <div className="card__header">
          <div>
            <h2 id="discovery-overview-heading" className="card__title">
              Discovery Overview
            </h2>
            <p className="card__subtitle">
              Configure authorized ATS boards and public career pages, trigger
              manual crawls, and monitor discovery health.
            </p>
          </div>
          <div className="opportunity-badges">
            <span
              className={`badge ${
                overview.schedulerRunning ? "badge--ok" : "badge--neutral"
              }`}
            >
              Scheduler:{" "}
              {overview.schedulerRunning ? "Running Locally" : "Paused / Manual"}
            </span>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={() => void loadWorkspaceData()}
              disabled={loading}
            >
              {loading ? "Refreshing..." : "Refresh"}
            </button>
          </div>
        </div>

        <div className="stat-grid" aria-label="Discovery summary metrics">
          <div className="stat-box">
            <span className="stat-box__label">Enabled Sources</span>
            <strong className="stat-box__value">
              {overview.enabledSources} / {overview.totalSources}
            </strong>
          </div>
          <div className="stat-box">
            <span className="stat-box__label">Last Successful Crawl</span>
            <strong className="stat-box__value stat-box__value--sm">
              {formatTimestamp(overview.lastSuccessfulCrawlAt)}
            </strong>
          </div>
          <div className="stat-box">
            <span className="stat-box__label">Recent Failures</span>
            <strong className="stat-box__value">
              {overview.recentFailuresCount}
            </strong>
          </div>
          <div className="stat-box">
            <span className="stat-box__label">Active Jobs</span>
            <strong className="stat-box__value">
              {overview.activeOpportunities}
            </strong>
          </div>
          <div className="stat-box">
            <span className="stat-box__label">Updated / Reposted</span>
            <strong className="stat-box__value">
              {overview.updatedOrRepostedOpportunities}
            </strong>
          </div>
          <div className="stat-box">
            <span className="stat-box__label">Expired</span>
            <strong className="stat-box__value">
              {overview.expiredOpportunities}
            </strong>
          </div>
        </div>

        {isHostedMode ? (
          <div className="excerpt" role="note">
            <strong>Discovery Policy:</strong> Discovery crawls fetch only explicitly
            registered public ATS boards and career pages using SSRF- and{" "}
            <code>robots.txt</code>-guarded HTTP requests. Candidate profile data stays
            isolated inside encrypted PostgreSQL tenant storage and is never sent to
            discovery targets; external pages are parsed strictly as untrusted input.
          </div>
        ) : (
          <div className="excerpt" role="note">
            <strong>Local Discovery Policy:</strong> Scheduled discovery runs{" "}
            <strong>only while the local PURSUE backend is running</strong> — nothing
            crawls when your computer is off or the app is closed. Crawl timing depends on{" "}
            <code>robots.txt</code> policies, rate limits, and configured poll intervals,
            so real-time job detection is never guaranteed. Candidate profile data stays
            on-device and is never sent to discovery targets; external pages are parsed
            strictly as untrusted input.
          </div>
        )}
      </section>

      {error && (
        <div className="alert" role="alert">
          <p className="alert__title">Discovery Error</p>
          <p className="alert__body">{error}</p>
        </div>
      )}

      {banner && (
        <div className="save-banner" role="status" aria-live="polite">
          <p>{banner}</p>
        </div>
      )}

      {/* 2. Source Configuration Card (Registration & Editing) */}
      <section className="card" aria-labelledby="source-config-heading">
        <div className="card__header">
          <div>
            <h2 id="source-config-heading" className="card__title">
              {editingSourceId
                ? "Edit Discovery Source Configuration"
                : "Register Discovery Source"}
            </h2>
            <p className="card__subtitle">
              {editingSourceId
                ? "Update employer name, board slug or career URL, poll interval, or enabled status."
                : "Add an explicitly authorized ATS job board (Greenhouse, Lever, Ashby) or public company career page."}
            </p>
          </div>
          {editingSourceId && (
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={resetFormToNew}
            >
              Cancel Edit
            </button>
          )}
        </div>

        <form onSubmit={(e) => void handleSubmitSourceForm(e)} noValidate>
          <div className="form-grid">
            <label className="field">
              <span className="field__label">Source Provider / Adapter</span>
              <select
                className="input"
                value={formValues.adapter_type}
                disabled={Boolean(editingSourceId)}
                onChange={(e) =>
                  setFormValues((prev) => ({
                    ...prev,
                    adapter_type: e.target.value as DiscoveryAdapterType,
                  }))
                }
              >
                <option value="greenhouse">Greenhouse ATS</option>
                <option value="lever">Lever ATS</option>
                <option value="ashby">Ashby ATS</option>
                <option value="career_page">Employer Career Page</option>
              </select>
            </label>

            <label className="field">
              <span className="field__label">Employer Display Name</span>
              <input
                type="text"
                className="input"
                value={formValues.employer_name}
                placeholder="e.g. Acme Systems"
                onChange={(e) =>
                  setFormValues((prev) => ({
                    ...prev,
                    employer_name: e.target.value,
                  }))
                }
              />
            </label>

            {formValues.adapter_type !== "career_page" ? (
              <label className="field">
                <span className="field__label">ATS Board Identifier (slug)</span>
                <input
                  type="text"
                  className="input"
                  value={formValues.board_identifier}
                  placeholder="e.g. acme"
                  onChange={(e) =>
                    setFormValues((prev) => ({
                      ...prev,
                      board_identifier: e.target.value,
                    }))
                  }
                />
              </label>
            ) : (
              <label className="field field--full">
                <span className="field__label">Public Career Page URL</span>
                <input
                  type="url"
                  className="input"
                  value={formValues.career_page_url}
                  placeholder="https://company.example/careers"
                  onChange={(e) =>
                    setFormValues((prev) => ({
                      ...prev,
                      career_page_url: e.target.value,
                    }))
                  }
                />
              </label>
            )}

            <label className="field">
              <span className="field__label">Poll Interval (seconds, 60–604800)</span>
              <input
                type="number"
                min={60}
                max={604800}
                step={60}
                className="input"
                value={formValues.poll_interval_seconds}
                onChange={(e) =>
                  setFormValues((prev) => ({
                    ...prev,
                    poll_interval_seconds: e.target.value,
                  }))
                }
              />
            </label>

            <div className="field filter-bar__checkbox">
              <label className="checkbox-item">
                <input
                  type="checkbox"
                  checked={formValues.enabled}
                  onChange={(e) =>
                    setFormValues((prev) => ({
                      ...prev,
                      enabled: e.target.checked,
                    }))
                  }
                />
                <span>Enable automatic scheduled polling while backend runs</span>
              </label>
            </div>
          </div>

          {formError && (
            <p className="field-error" role="alert">
              {formError}
            </p>
          )}

          <div className="badge-row status-note">
            <span className="field__label">Quick Poll Presets:</span>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={() =>
                setFormValues((prev) => ({
                  ...prev,
                  poll_interval_seconds: "3600",
                }))
              }
            >
              1h Default
            </button>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={() =>
                setFormValues((prev) => ({
                  ...prev,
                  poll_interval_seconds: "21600",
                }))
              }
            >
              6h
            </button>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={() =>
                setFormValues((prev) => ({
                  ...prev,
                  poll_interval_seconds: "86400",
                }))
              }
            >
              24h
            </button>
          </div>

          <div className="card__actions">
            <button
              type="submit"
              className="button"
              disabled={savingSource}
            >
              {savingSource
                ? "Saving..."
                : editingSourceId
                  ? "Save Source Changes"
                  : "Register Source"}
            </button>
          </div>
        </form>
      </section>

      {/* 3. Configured Sources List */}
      <section className="card" aria-labelledby="configured-sources-heading">
        <div className="card__header">
          <div>
            <h2 id="configured-sources-heading" className="card__title">
              Configured Discovery Sources
            </h2>
            <p className="card__subtitle">
              {isHostedMode
                ? "Public discovery catalog and tenant subscriptions stored in PostgreSQL. Manual crawls automatically trigger Employer Intelligence, Vacancy Verification, Relevance, and Action Queue updates."
                : "Source settings stored locally in encrypted SQLCipher. Manual crawls automatically trigger Employer Intelligence, Vacancy Verification, Relevance, and Action Queue updates."}
            </p>
          </div>
          <span className="badge badge--neutral">
            {sources.length} Source{sources.length === 1 ? "" : "s"}
          </span>
        </div>

        {loading && (
          <p className="muted">Loading configured discovery sources...</p>
        )}

        {!loading && sources.length === 0 && (
          <p className="muted empty-state">
            No discovery sources registered yet. Add an ATS board or public career
            page above to start discovering opportunities.
          </p>
        )}

        {!loading && sources.length > 0 && (
          <ul className="entry-list">
            {sources.map((src) => {
              const crawling = isSourceCrawling(
                src.source_id,
                pendingCrawlIds,
                runsBySource,
              );
              const busy = busySourceIds.has(src.source_id);
              const isSelected = selectedSourceId === src.source_id;
              const srcJobsCount = jobs.filter(
                (j) => j.source_id === src.source_id && j.status !== "expired",
              ).length;

              return (
                <li key={src.source_id} className="entry-item">
                  <div className="entry-item__body">
                    <div className="opportunity-badges">
                      <strong>{src.employer_name}</strong>
                      <span className="badge badge--neutral">
                        {ADAPTER_LABELS[src.adapter_type]}
                      </span>
                      <span
                        className={`badge ${
                          src.enabled ? "badge--ok" : "badge--neutral"
                        }`}
                      >
                        {src.enabled ? "Enabled" : "Disabled"}
                      </span>
                      <span
                        className={`badge ${HEALTH_BADGE_CLASS[src.health_status]}`}
                      >
                        {src.health_status}
                      </span>
                      {crawling && (
                        <span className="badge badge--warn">Crawl Running</span>
                      )}
                    </div>

                    <div className="entry-item__meta">
                      {src.adapter_type === "career_page" ? (
                        <>
                          URL: <code>{src.career_page_url}</code>
                        </>
                      ) : (
                        <>
                          Board slug: <code>{src.board_identifier}</code>
                        </>
                      )}{" "}
                      · {formatPollInterval(src.poll_interval_seconds)} · Active jobs:{" "}
                      {srcJobsCount}
                    </div>

                    <div className="entry-item__meta">
                      Last crawl: {formatTimestamp(src.last_run_at)} · Last success:{" "}
                      {formatTimestamp(src.last_success_at)}
                    </div>

                    {src.last_error_message && (
                      <p className="field-error">
                        Latest error ({src.consecutive_failures} consecutive
                        failure{src.consecutive_failures === 1 ? "" : "s"}):{" "}
                        {src.last_error_message}
                      </p>
                    )}
                  </div>

                  <div className="entry-item__actions">
                    <button
                      type="button"
                      className="button button--sm"
                      disabled={crawling || busy}
                      onClick={() => void handleTriggerCrawl(src)}
                    >
                      {crawling ? "Running..." : "Run Crawl Now"}
                    </button>
                    <button
                      type="button"
                      className="button button--secondary button--sm"
                      onClick={() => void handleSelectSourceForHistory(src.source_id)}
                    >
                      {isSelected ? "Viewing History" : "Crawl History"}
                    </button>
                    <button
                      type="button"
                      className="button button--secondary button--sm"
                      disabled={crawling || busy}
                      onClick={() => void handleToggleEnabled(src)}
                    >
                      {src.enabled ? "Disable" : "Enable"}
                    </button>
                    <button
                      type="button"
                      className="button button--secondary button--sm"
                      disabled={crawling || busy}
                      onClick={() => startEditingSource(src)}
                    >
                      Edit
                    </button>

                    {confirmDeleteId === src.source_id ? (
                      <>
                        <button
                          type="button"
                          className="button button--danger button--sm"
                          disabled={crawling || busy}
                          onClick={() => void handleDeleteSource(src)}
                        >
                          Confirm Remove
                        </button>
                        <button
                          type="button"
                          className="button button--secondary button--sm"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="button button--danger button--sm"
                        disabled={crawling || busy}
                        onClick={() => setConfirmDeleteId(src.source_id)}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {/* 4. Crawl Execution History (Explicitly Separated from Configuration) */}
      <section className="card" aria-labelledby="crawl-history-heading">
        <div className="card__header">
          <div>
            <h2 id="crawl-history-heading" className="card__title">
              Crawl Execution History
            </h2>
            <p className="card__subtitle">
              {selectedSource
                ? `Recent crawl attempts, timings, lifecycle counts, and errors for ${selectedSource.employer_name}.`
                : "Select a configured source above to inspect recent crawl execution logs."}
            </p>
          </div>
          {selectedSource && (
            <button
              type="button"
              className="button button--secondary button--sm"
              disabled={loadingRuns}
              onClick={() => void loadRunsForSource(selectedSource.source_id)}
            >
              {loadingRuns ? "Loading..." : "Refresh History"}
            </button>
          )}
        </div>

        {!selectedSource && (
          <p className="muted empty-state">
            No source selected. Register or choose a source above to inspect its crawl
            history.
          </p>
        )}

        {selectedSource && loadingRuns && selectedRuns.length === 0 && (
          <p className="muted">Loading crawl history...</p>
        )}

        {selectedSource && !loadingRuns && selectedRuns.length === 0 && (
          <p className="muted empty-state">
            No crawls recorded yet for {selectedSource.employer_name}. Click &ldquo;Run
            Crawl Now&rdquo; to execute the first crawl.
          </p>
        )}

        {selectedSource && selectedRuns.length > 0 && (
          <ul className="entry-list">
            {selectedRuns.map((run) => (
              <li key={run.run_id} className="entry-item">
                <div className="entry-item__body">
                  <div className="opportunity-badges">
                    <span className={`badge ${RUN_STATUS_BADGE_CLASS[run.status]}`}>
                      {run.status}
                    </span>
                    <span className="badge badge--neutral">
                      {run.trigger_type}
                    </span>
                    <strong>{formatTimestamp(run.started_at)}</strong>
                    <span className="muted">
                      Duration: {formatCrawlDuration(run.started_at, run.finished_at)}
                    </span>
                  </div>

                  <div className="entry-item__meta">
                    Seen: {run.jobs_seen} · New: {run.jobs_new} · Updated:{" "}
                    {run.jobs_updated} · Reposted: {run.jobs_reposted} · Expired:{" "}
                    {run.jobs_expired} · Cross-source duplicates:{" "}
                    {run.duplicates_detected}
                  </div>

                  {run.error_message && (
                    <p className="field-error">
                      Error ({run.error_code ?? "crawl_error"}): {run.error_message}
                    </p>
                  )}

                  {run.warnings.length > 0 && (
                    <div className="warning-box">
                      <p className="warning-box__title">Crawl Warnings</p>
                      <ul className="warning-box__list">
                        {run.warnings.map((w, idx) => (
                          <li key={idx}>{w}</li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* 5. Durable Workflow Execution & Step Checkpoints */}
      <section className="card" aria-labelledby="workflow-activity-heading">
        <div className="card__header">
          <div>
            <h2 id="workflow-activity-heading" className="card__title">
              Durable Workflow Pipelines
            </h2>
            <p className="card__subtitle">
              Restart-safe discovery crawls, employer research, vacancy checks, and Action Queue refreshes.
            </p>
          </div>
          <button
            type="button"
            className="button button--secondary button--sm"
            onClick={() =>
              void listWorkflows({ limit: 15 }).then((res) => setWorkflows(res.workflows))
            }
          >
            Refresh Workflows
          </button>
        </div>

        {workflows.length === 0 ? (
          <p className="muted empty-state">
            No durable workflow executions recorded yet. Trigger a crawl or Action Queue refresh to inspect step checkpoints.
          </p>
        ) : (
          <ul className="entry-list">
            {workflows.map((wf) => {
              const wfBusy = busyWorkflowIds.has(wf.workflow_id);
              const isStalled =
                wf.status === "running" &&
                wf.lease_expires_at !== null &&
                Number.isFinite(Date.parse(wf.lease_expires_at)) &&
                Date.parse(wf.lease_expires_at) <= Date.now();
              const canRetry = ["failed", "dead_lettered", "cancelled"].includes(wf.status);
              const canResume = ["pending", "retrying"].includes(wf.status) || isStalled;
              const canCancel = ["pending", "running", "retrying"].includes(wf.status);
              return (
                <li key={wf.workflow_id} className="entry-item">
                  <div className="entry-item__body">
                    <div className="opportunity-badges">
                      <span className={`badge ${WORKFLOW_STATUS_BADGE_CLASS[wf.status]}`}>
                        {wf.status}
                      </span>
                      {isStalled && (
                        <span className="badge badge--warning">Stalled / Resumable</span>
                      )}
                      <span className="badge badge--neutral">{wf.trigger_type}</span>
                      <strong>{wf.workflow_kind}</strong>
                      <span className="muted">
                        Attempt {wf.attempt_count}/{wf.max_attempts} · Updated {formatTimestamp(wf.updated_at)}
                      </span>
                    </div>

                    <div className="entry-item__meta">
                      Steps:{" "}
                      {wf.steps.map((s) => `${s.step_name} (${s.status})`).join(" → ")}
                    </div>

                    {wf.next_retry_at && wf.status === "retrying" && (
                      <p className="muted">
                        Next scheduled retry: {formatTimestamp(wf.next_retry_at)}
                      </p>
                    )}

                    {wf.last_error_message && (
                      <p className="field-error">
                        Error ({wf.last_error_category ?? "workflow_error"}): {wf.last_error_message}
                      </p>
                    )}
                  </div>

                  <div className="entry-item__actions">
                    {canRetry && (
                      <button
                        type="button"
                        className="button button--sm"
                        disabled={wfBusy}
                        onClick={() => void handleWorkflowAction(wf.workflow_id, "retry")}
                      >
                        Retry
                      </button>
                    )}
                    {canResume && (
                      <button
                        type="button"
                        className="button button--secondary button--sm"
                        disabled={wfBusy}
                        onClick={() => void handleWorkflowAction(wf.workflow_id, "resume")}
                      >
                        {isStalled ? "Resume Checkpoint" : "Run Now"}
                      </button>
                    )}
                    {canCancel && (
                      <button
                        type="button"
                        className="button button--danger button--sm"
                        disabled={wfBusy}
                        onClick={() => void handleWorkflowAction(wf.workflow_id, "cancel")}
                      >
                        Cancel
                      </button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
