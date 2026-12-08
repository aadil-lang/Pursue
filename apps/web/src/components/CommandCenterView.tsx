"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import type {
  ApplicationPrepWorkspaceResponse,
  CandidateProfileResponse,
  DiscoveredJobResponse,
  DecisionListResponse,
  EvidenceListResponse,
  InterviewPrepWorkspaceResponse,
  OpportunityListResponse,
  OpportunityStrategyResponse,
  RegisteredSourceResponse,
  WorkflowRunResponse,
} from "@pursue/contracts";
import { AppShell } from "@/components/AppShell";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";
import {
  ApiClientError,
  getCoordinatorStatus,
  getOpportunityStrategy,
  listApplicationWorkspaces,
  listDiscoveredJobs,
  listDiscoverySources,
  listInterviewWorkspaces,
  listOpportunities,
  listPrioritizedDecisions,
  listProfileEvidence,
  listWorkflows,
  refreshCoordinatorActionQueue,
  retryWorkflow,
  type CoordinatorStatusSummary,
} from "@/lib/api-client";
import {
  hasAvailabilityData,
  hasCompensationData,
  hasIdentityData,
  hasPreferencesData,
} from "@/lib/profile-helpers";

interface ProfileCompletenessItem {
  label: string;
  populated: boolean;
  anchor: string;
}

function computeProfileCompleteness(
  record: CandidateProfileResponse,
): ProfileCompletenessItem[] {
  const p = record.profile;
  return [
    { label: "Identity & Summary", populated: hasIdentityData(p), anchor: "/profile#section-identity" },
    { label: "Skills", populated: p.skills.length > 0, anchor: "/profile#section-skills" },
    { label: "Target Roles", populated: p.target_roles.length > 0, anchor: "/profile#section-targets" },
    { label: "Work Experience", populated: p.work_experience.length > 0, anchor: "/profile#section-experience" },
    { label: "Education", populated: p.education.length > 0, anchor: "/profile#section-education" },
    { label: "Projects", populated: p.projects.length > 0, anchor: "/profile#section-projects" },
    { label: "Domain Capabilities", populated: p.domain_capabilities.length > 0, anchor: "/profile#section-domains" },
    { label: "Certifications", populated: p.certifications.length > 0, anchor: "/profile#section-certifications" },
    { label: "Employment Preferences", populated: hasPreferencesData(p), anchor: "/profile#section-preferences" },
    { label: "Compensation", populated: hasCompensationData(p), anchor: "/profile#section-compensation" },
    { label: "Career Goals", populated: p.career_goals.length > 0, anchor: "/profile#section-goals" },
    { label: "Availability", populated: hasAvailabilityData(p), anchor: "/profile#section-availability" },
  ];
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const ts = Date.parse(iso);
  if (!Number.isFinite(ts)) return iso;
  return new Date(ts).toLocaleString();
}

function DashboardBody({ profileId }: { profileId: string | null }) {
  const { profileRecord, refreshToken, bumpRefresh, isHostedMode } = useWorkspace();

  const [loadingData, setLoadingData] = useState(true);
  const [refreshingQueue, setRefreshingQueue] = useState(false);
  const [actionBanner, setActionBanner] = useState<string | null>(null);
  const [partialErrors, setPartialErrors] = useState<string[]>([]);

  const [sources, setSources] = useState<RegisteredSourceResponse[]>([]);
  const [jobs, setJobs] = useState<DiscoveredJobResponse[]>([]);
  const [evidence, setEvidence] = useState<EvidenceListResponse | null>(null);
  const [strategy, setStrategy] = useState<OpportunityStrategyResponse | null>(null);
  const [opportunities, setOpportunities] = useState<OpportunityListResponse | null>(null);
  const [decisions, setDecisions] = useState<DecisionListResponse | null>(null);
  const [applications, setApplications] = useState<ApplicationPrepWorkspaceResponse[]>([]);
  const [interviews, setInterviews] = useState<InterviewPrepWorkspaceResponse[]>([]);
  const [coordinatorStatus, setCoordinatorStatus] = useState<CoordinatorStatusSummary | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowRunResponse[]>([]);

  const loadCommandCenter = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingData(true);
      const errors: string[] = [];

      const safeFetch = async <T,>(label: string, fn: () => Promise<T>): Promise<T | null> => {
        try {
          return await fn();
        } catch (err) {
          if (err instanceof DOMException && err.name === "AbortError") throw err;
          const msg =
            err instanceof ApiClientError ? `${err.message} (${err.code})` : "Unavailable";
          errors.push(`${label}: ${msg}`);
          return null;
        }
      };

      try {
        const [srcRes, jobsRes, coordRes, wfRes] = await Promise.all([
          safeFetch("Discovery sources", () => listDiscoverySources(signal)),
          safeFetch("Discovered jobs", () => listDiscoveredJobs({}, signal)),
          safeFetch("Coordinator diagnostics", () => getCoordinatorStatus(signal)),
          safeFetch("Durable workflows", () => listWorkflows({ limit: 8 }, signal)),
        ]);

        setSources(srcRes?.sources ?? []);
        setJobs(jobsRes?.jobs ?? []);
        setCoordinatorStatus(coordRes);
        setWorkflows(wfRes?.workflows ?? []);

        if (profileId) {
          const [evRes, stratRes, oppRes, decRes, appRes, intRes] = await Promise.all([
            safeFetch("Evidence registry", () => listProfileEvidence(profileId, {}, signal)),
            safeFetch("Opportunity strategy", () => getOpportunityStrategy(profileId, signal)),
            safeFetch("Opportunity evaluations", () =>
              listOpportunities(profileId, { includeUnsuitable: false }, signal),
            ),
            safeFetch("Action queue", () =>
              listPrioritizedDecisions(profileId, { includeDoNotPursue: false }, signal),
            ),
            safeFetch("Application workspaces", () =>
              listApplicationWorkspaces(profileId, signal),
            ),
            safeFetch("Interview workspaces", () =>
              listInterviewWorkspaces(profileId, signal),
            ),
          ]);
          setEvidence(evRes);
          setStrategy(stratRes);
          setOpportunities(oppRes);
          setDecisions(decRes);
          setApplications(appRes?.applications ?? []);
          setInterviews(intRes?.interviews ?? []);
        } else {
          setEvidence(null);
          setStrategy(null);
          setOpportunities(null);
          setDecisions(null);
          setApplications([]);
          setInterviews([]);
        }
        setPartialErrors(errors);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
      } finally {
        setLoadingData(false);
      }
    },
    [profileId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadCommandCenter(controller.signal);
    return () => controller.abort();
  }, [loadCommandCenter, refreshToken]);

  async function handleRefreshActionQueue() {
    if (!profileId) return;
    setRefreshingQueue(true);
    setActionBanner(null);
    try {
      const summary = await refreshCoordinatorActionQueue(profileId, {
        forceRefresh: false,
        verifyVacancies: true,
        checkVacancyUrls: false,
      });
      setActionBanner(
        `Action queue refresh (${summary.status}): ${summary.decisions_evaluated} decision(s) evaluated, ${summary.vacancies_verified} vacancy verification(s).`,
      );
      bumpRefresh();
      await loadCommandCenter();
    } catch (err) {
      setActionBanner(
        err instanceof ApiClientError
          ? `Action queue refresh failed: ${err.message} (${err.code})`
          : "Failed to refresh Action Queue via coordinator.",
      );
    } finally {
      setRefreshingQueue(false);
    }
  }

  const completenessItems = profileRecord ? computeProfileCompleteness(profileRecord) : [];
  const populatedCount = completenessItems.filter((c) => c.populated).length;
  const unverifiedCount =
    evidence?.records.filter((r) => r.verification_status === "unverified").length ?? 0;
  const conflictCount = evidence?.conflicting_attribute_paths.length ?? 0;

  const enabledSources = sources.filter((s) => s.enabled);
  const failingSources = sources.filter(
    (s) => s.health_status === "failing" || s.health_status === "degraded",
  );
  const activeJobs = jobs.filter((j) => j.status !== "expired");
  const latestSuccessAt =
    sources
      .map((s) => s.last_success_at)
      .filter((d): d is string => Boolean(d))
      .sort()
      .reverse()[0] ?? null;

  const topDecisions = decisions?.decisions.slice(0, 6) ?? [];
  const highPriorityCount = decisions?.classification_counts.high_priority ?? 0;
  const strategicCount = decisions?.classification_counts.strategic_opportunity ?? 0;
  const actionableCount = decisions?.decisions.length ?? 0;
  const staleEvalCount = opportunities?.stale_count ?? 0;

  const pendingApps = applications.filter((a) => a.status !== "submitted_externally");
  const incompleteInterviews = interviews.filter(
    (i) =>
      i.progress.questions_attempted < i.progress.questions_total ||
      i.progress.weak_areas_count > 0 ||
      i.mock_sessions.some((s) => s.status === "in_progress" || s.status === "paused"),
  );

  // Derive strictly factual next-step focus statement from actual backend data.
  let nextActionHeadline = "All active career workspaces are up to date.";
  let nextActionCta: { href: string; label: string } = {
    href: "/opportunities",
    label: "Review Opportunities",
  };

  if (!profileRecord) {
    nextActionHeadline =
      "Create your candidate profile or upload a resume so PURSUE can evaluate opportunities against verified evidence.";
    nextActionCta = { href: "/profile", label: "Start Candidate Profile" };
  } else if (sources.length === 0) {
    nextActionHeadline =
      "Register at least one ATS board or career page in Opportunities & Discovery to begin collecting real job postings.";
    nextActionCta = { href: "/opportunities?view=sources", label: "Add Discovery Source" };
  } else if (activeJobs.length === 0) {
    nextActionHeadline =
      "Sources are configured, but zero active job postings have been collected yet. Run a crawl in Discovery Sources.";
    nextActionCta = { href: "/opportunities?view=sources", label: "Run Discovery Crawl" };
  } else if (staleEvalCount > 0 || (activeJobs.length > 0 && actionableCount === 0)) {
    nextActionHeadline = `${staleEvalCount > 0 ? `${staleEvalCount} evaluation(s) are stale` : `${activeJobs.length} discovered job(s) have not been triaged yet`}. Refresh your Action Queue.`;
    nextActionCta = { href: "/opportunities?view=queue", label: "Open Action Queue" };
  } else if (conflictCount > 0) {
    nextActionHeadline = `${conflictCount} conflicting evidence attribute(s) need resolution in Profile & Evidence.`;
    nextActionCta = { href: "/profile?section=evidence", label: "Resolve Evidence" };
  } else if (highPriorityCount + strategicCount > 0) {
    nextActionHeadline = `${highPriorityCount + strategicCount} priority opportunity decision(s) deserve attention — open Application or Interview Prep.`;
    nextActionCta = { href: "/opportunities?view=queue", label: "Inspect Priority Queue" };
  } else if (pendingApps.length > 0) {
    nextActionHeadline = `${pendingApps.length} in-progress application package(s) awaiting review or approval.`;
    nextActionCta = { href: "/applications", label: "Continue Application Prep" };
  } else if (incompleteInterviews.length > 0) {
    nextActionHeadline = `${incompleteInterviews.length} interview preparation workspace(s) have remaining questions or weak areas.`;
    nextActionCta = { href: "/interviews", label: "Resume Interview Prep" };
  }

  return (
    <div className="stack">
      {actionBanner && (
        <div className="save-banner" role="status">
          <p>{actionBanner}</p>
        </div>
      )}

      {partialErrors.length > 0 && (
        <div className="warning-box" role="alert">
          <p className="warning-box__title">Some dashboard signals could not be loaded</p>
          <ul className="warning-box__list">
            {partialErrors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {/* 1. Operational Briefing & Next Recommended Step */}
      <section className="command-briefing" aria-labelledby="briefing-heading">
        <div>
          <p className="eyebrow">Current Career Search Focus</p>
          <h2 id="briefing-heading" className="command-briefing__title">
            {nextActionHeadline}
          </h2>
          {strategy && (
            <p className="command-briefing__meta">
              Strategy v{strategy.version} &middot; Breadth:{" "}
              <strong>{strategy.search_breadth}</strong> &middot; Work posture:{" "}
              <strong>{strategy.location_strategy.replaceAll("_", " ")}</strong>
              {strategy.temporary_mode !== "none" && (
                <>
                  {" "}
                  &middot;{" "}
                  <span className="badge badge--warn">
                    Temp Mode: {strategy.temporary_mode.replaceAll("_", " ")}
                  </span>
                </>
              )}
            </p>
          )}
        </div>
        <div className="command-briefing__actions">
          <Link href={nextActionCta.href} className="button">
            {nextActionCta.label}
          </Link>
          {profileId && activeJobs.length > 0 && (
            <button
              type="button"
              className="button button--secondary"
              disabled={refreshingQueue}
              onClick={() => void handleRefreshActionQueue()}
            >
              {refreshingQueue ? "Refreshing Queue..." : "Refresh Action Queue"}
            </button>
          )}
        </div>
      </section>

      {/* 2. Concise 4-Column Position KPI Strip */}
      <section className="command-kpis" aria-label="Career search position summary">
        <div className="kpi-tile">
          <div className="kpi-tile__top">
            <span className="kpi-tile__label">Profile &amp; Evidence</span>
            <Link href="/profile" className="kpi-tile__link">
              Edit &rarr;
            </Link>
          </div>
          <div className="kpi-tile__value">
            {profileRecord ? `${populatedCount} / ${completenessItems.length} sections` : "No profile"}
          </div>
          <div className="kpi-tile__detail">
            {profileRecord
              ? `${profileRecord.profile.has_resume ? "Resume linked" : "No resume"} · ${
                  conflictCount > 0
                    ? `${conflictCount} conflict(s)`
                    : `${unverifiedCount} unverified claim(s)`
                }`
              : "Create profile or inspect resume to unlock workflows"}
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile__top">
            <span className="kpi-tile__label">Discovery Coverage</span>
            <Link href="/opportunities?view=sources" className="kpi-tile__link">
              Sources &rarr;
            </Link>
          </div>
          <div className="kpi-tile__value">
            {enabledSources.length} / {sources.length} active
          </div>
          <div className="kpi-tile__detail">
            {activeJobs.length} active job(s) &middot; Last success:{" "}
            {formatDateTime(latestSuccessAt)}
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile__top">
            <span className="kpi-tile__label">Priority Queue</span>
            <Link href="/opportunities?view=queue" className="kpi-tile__link">
              Queue &rarr;
            </Link>
          </div>
          <div className="kpi-tile__value">
            {profileId ? `${actionableCount} actionable` : "Locked"}
          </div>
          <div className="kpi-tile__detail">
            {profileId
              ? `${highPriorityCount} high priority · ${strategicCount} strategic${
                  staleEvalCount > 0 ? ` · ${staleEvalCount} stale` : ""
                }`
              : "Requires candidate profile"}
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-tile__top">
            <span className="kpi-tile__label">Active Prep Work</span>
            <Link href="/applications" className="kpi-tile__link">
              Workspaces &rarr;
            </Link>
          </div>
          <div className="kpi-tile__value">
            {pendingApps.length} apps &middot; {incompleteInterviews.length} interviews
          </div>
          <div className="kpi-tile__detail">
            {applications.filter((a) => a.status === "submitted_externally").length} external
            submission(s) confirmed
          </div>
        </div>
      </section>

      {/* 3. Main Command Grid: Priority Queue Table + Prep Work + Readiness */}
      <div className="command-grid">
        {/* Left: Priority Opportunities Table */}
        <section className="panel" aria-labelledby="priority-table-heading">
          <div className="panel__header">
            <div>
              <h2 id="priority-table-heading" className="panel__title">
                Priority Opportunities &amp; Next Actions
              </h2>
              <p className="panel__subtitle">
                Ranked from discovered jobs, employer credibility, and your Opportunity Strategy.
              </p>
            </div>
            <Link href="/opportunities?view=queue" className="button button--secondary button--sm">
              Full Action Queue
            </Link>
          </div>

          {loadingData && <p className="muted">Loading prioritized decisions...</p>}

          {!loadingData && !profileId && (
            <p className="muted">
              Create your candidate profile to unlock relevance scoring and pursuit rankings.
            </p>
          )}

          {!loadingData && profileId && topDecisions.length === 0 && (
            <div className="empty-panel">
              <p className="muted">
                No prioritized opportunities yet. Add job sources in{" "}
                <Link href="/opportunities?view=sources">Discovery Sources</Link> and run evaluation
                to populate your queue.
              </p>
            </div>
          )}

          {!loadingData && topDecisions.length > 0 && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Role &amp; Employer</th>
                    <th>Classification</th>
                    <th>Next Step</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {topDecisions.map((dec) => (
                    <tr key={dec.decision_id}>
                      <td>
                        <div className="table-primary">{dec.job.title}</div>
                        <div className="table-secondary">
                          {dec.employer?.canonical_name ?? dec.job.employer_name ?? "Employer"} ·{" "}
                          {dec.job.work_arrangement}
                          {dec.is_stale ? " · Stale" : ""}
                        </div>
                      </td>
                      <td>
                        <span
                          className={`badge ${
                            dec.pursuit_classification === "high_priority"
                              ? "badge--ok"
                              : dec.pursuit_classification === "insufficient_information"
                                ? "badge--warn"
                                : "badge--info"
                          }`}
                        >
                          {dec.pursuit_classification.replaceAll("_", " ")}
                        </span>
                      </td>
                      <td>
                        <span className="badge badge--neutral">
                          {dec.recommended_action.replaceAll("_", " ")}
                        </span>
                      </td>
                      <td>
                        <div className="table-actions">
                          <Link
                            href={`/applications?jobId=${encodeURIComponent(dec.job_id)}`}
                            className="button button--secondary button--sm"
                          >
                            Apply Prep
                          </Link>
                          <Link
                            href={`/interviews?jobId=${encodeURIComponent(dec.job_id)}`}
                            className="button button--secondary button--sm"
                          >
                            Interview
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Right: Active Applications & Interview Prep */}
        <div className="stack">
          <section className="panel" aria-labelledby="pending-apps-heading">
            <div className="panel__header">
              <div>
                <h2 id="pending-apps-heading" className="panel__title">
                  Application Preparation Work
                </h2>
                <p className="panel__subtitle">
                  Drafts requiring human review, approval, or export.
                </p>
              </div>
              <Link href="/applications" className="button button--secondary button--sm">
                Open Workspace
              </Link>
            </div>

            {!profileId ? (
              <p className="muted">Requires candidate profile.</p>
            ) : pendingApps.length === 0 ? (
              <p className="muted">
                No active application drafts yet. Choose an opportunity to start tailored materials.
              </p>
            ) : (
              <ul className="compact-list">
                {pendingApps.slice(0, 5).map((app) => (
                  <li key={app.prep_id} className="compact-list__item">
                    <div>
                      <div className="table-primary">
                        {app.job.title} &mdash; {app.job.employer_name}
                      </div>
                      <div className="table-secondary">
                        Status: {app.status.replaceAll("_", " ")} &middot;{" "}
                        {app.resume_versions.length} resume ver &middot;{" "}
                        {app.question_responses.length} Q&amp;A
                      </div>
                    </div>
                    <Link
                      href={`/applications?prepId=${encodeURIComponent(app.prep_id)}`}
                      className="button button--secondary button--sm"
                    >
                      Continue
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel" aria-labelledby="pending-interviews-heading">
            <div className="panel__header">
              <div>
                <h2 id="pending-interviews-heading" className="panel__title">
                  Interview Preparation &amp; Mock Practice
                </h2>
                <p className="panel__subtitle">
                  Incomplete study topics, weak areas, or active mock interviews.
                </p>
              </div>
              <Link href="/interviews" className="button button--secondary button--sm">
                Open Workspace
              </Link>
            </div>

            {!profileId ? (
              <p className="muted">Requires candidate profile.</p>
            ) : interviews.length === 0 ? (
              <p className="muted">
                No interview preparation workspaces created yet.
              </p>
            ) : (
              <ul className="compact-list">
                {interviews.slice(0, 5).map((iv) => {
                  const activeMock = iv.mock_sessions.find(
                    (m) => m.status === "in_progress" || m.status === "paused",
                  );
                  return (
                    <li key={iv.prep_id} className="compact-list__item">
                      <div>
                        <div className="table-primary">
                          {iv.job.title} &mdash; {iv.job.employer_name}
                        </div>
                        <div className="table-secondary">
                          {iv.progress.questions_attempted}/{iv.progress.questions_total} Qs
                          attempted &middot; {iv.progress.weak_areas_count} weak area(s)
                          {activeMock ? ` · Mock ${activeMock.status.replace("_", " ")}` : ""}
                        </div>
                      </div>
                      <Link
                        href={`/interviews?prepId=${encodeURIComponent(iv.prep_id)}`}
                        className="button button--secondary button--sm"
                      >
                        Resume
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>
      </div>

      {/* 4. Bottom Grid: Profile Readiness + Discovery & Coordinator Diagnostics */}
      <div className="command-grid">
        <section className="panel" aria-labelledby="readiness-heading">
          <div className="panel__header">
            <div>
              <h2 id="readiness-heading" className="panel__title">
                Profile Completeness &amp; Evidence
              </h2>
              <p className="panel__subtitle">
                Factual section population from your active encrypted profile.
              </p>
            </div>
            <Link href="/profile" className="button button--secondary button--sm">
              Manage Profile
            </Link>
          </div>

          {!profileRecord ? (
            <p className="muted">Profile has not been initialized yet.</p>
          ) : (
            <div className="checklist-grid">
              {completenessItems.map((item) => (
                <Link key={item.label} href={item.anchor} className="checklist-chip">
                  <span>{item.label}</span>
                  <span
                    className={`badge ${item.populated ? "badge--ok" : "badge--neutral"}`}
                  >
                    {item.populated ? "Present" : "Empty"}
                  </span>
                </Link>
              ))}
            </div>
          )}
        </section>

        <section className="panel" aria-labelledby="discovery-health-heading">
          <div className="panel__header">
            <div>
              <h2 id="discovery-health-heading" className="panel__title">
                Discovery Activity &amp; Coordinator Status
              </h2>
              <p className="panel__subtitle">
                Configured board status and current runtime coordination log.
              </p>
            </div>
            <Link
              href="/opportunities?view=sources"
              className="button button--secondary button--sm"
            >
              Manage Sources
            </Link>
          </div>

          {sources.length === 0 ? (
            <p className="muted">No discovery sources registered yet.</p>
          ) : (
            <ul className="compact-list">
              {sources.slice(0, 4).map((src) => (
                <li key={src.source_id} className="compact-list__item">
                  <div>
                    <div className="table-primary">{src.employer_name}</div>
                    <div className="table-secondary">
                      {src.adapter_type} &middot; Last crawl: {formatDateTime(src.last_run_at)}
                    </div>
                  </div>
                  <span
                    className={`badge ${
                      src.health_status === "healthy"
                        ? "badge--ok"
                        : src.health_status === "failing" || src.health_status === "degraded"
                          ? "badge--err"
                          : "badge--neutral"
                    }`}
                  >
                    {src.health_status}
                  </span>
                </li>
              ))}
            </ul>
          )}

          {failingSources.length > 0 && (
            <p className="field-error">
              {failingSources.length} source(s) report degraded or failing crawls.
            </p>
          )}

          <div className="excerpt status-note" role="note">
            <strong>Durable Workflow & Coordinator Status:</strong>{" "}
            {workflows.length > 0 ? (
              <>
                {workflows.filter((w) => ["pending", "running", "retrying"].includes(w.status)).length}{" "}
                active/retrying,{" "}
                {workflows.filter((w) => w.status === "completed").length} completed, and{" "}
                {
                  workflows.filter((w) =>
                    ["failed", "dead_lettered", "cancelled"].includes(w.status),
                  ).length
                }{" "}
                stopped workflow run(s) recorded persistently.{" "}
                Latest: <code>{workflows[0].workflow_kind}</code> ({workflows[0].status}) at{" "}
                {formatDateTime(workflows[0].updated_at)}.
              </>
            ) : coordinatorStatus ? (
              <>
                Processed {coordinatorStatus.processed_crawl_run_count} crawl run(s),{" "}
                {coordinatorStatus.recent_profile_runs.length} action-queue refresh run(s).
              </>
            ) : (
              "Workflow diagnostics unavailable."
            )}{" "}
            {isHostedMode
              ? "Hosted workflows persist across restarts via PostgreSQL checkpoints and scheduled Vercel Cron discovery ticks."
              : "Local automated discovery runs only while enabled; workflow state is tracked across runs."}
            {workflows.some((w) => ["failed", "dead_lettered"].includes(w.status)) && (
              <div className="entry-item__actions" style={{ marginTop: "0.5rem" }}>
                {workflows
                  .filter((w) => ["failed", "dead_lettered"].includes(w.status))
                  .slice(0, 2)
                  .map((wf) => (
                    <button
                      key={wf.workflow_id}
                      type="button"
                      className="button button--secondary button--sm"
                      onClick={() =>
                        void retryWorkflow(wf.workflow_id, true).then(() =>
                          loadCommandCenter(),
                        )
                      }
                    >
                      Retry {wf.workflow_kind}
                    </button>
                  ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

export function CommandCenterView() {
  return (
    <AppShell
      breadcrumb="Career Command Center"
      title="Career Command Center"
      subtitle="Grounded overview of your profile readiness, discovered opportunities, pending applications, and interview preparation."
    >
      <WorkspaceGate>
        {(profileId) => <DashboardBody profileId={profileId} />}
      </WorkspaceGate>
    </AppShell>
  );
}
