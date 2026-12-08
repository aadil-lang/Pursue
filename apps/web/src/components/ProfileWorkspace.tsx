"use client";

import { useCallback, useEffect, useState } from "react";
import type {
  CandidateProfilePatch,
  CandidateProfileResponse,
  HostedSessionStatusResponse,
  ResumeExtractionResponse,
} from "@pursue/contracts";
import { AISuggestionWorkflow } from "@/components/AISuggestionWorkflow";
import { ApplicationWorkspacePanel } from "@/components/ApplicationWorkspacePanel";
import { BackendStatusCard } from "@/components/BackendStatusCard";
import { DiscoveryPanel } from "@/components/DiscoveryPanel";
import { EmployersPanel } from "@/components/EmployersPanel";
import { EvidenceReviewPanel } from "@/components/EvidenceReviewPanel";
import { GeminiSettingsCard } from "@/components/GeminiSettingsCard";
import { InterviewWorkspacePanel } from "@/components/InterviewWorkspacePanel";
import { OpportunityInboxPanel } from "@/components/OpportunityInboxPanel";
import { OpportunityStrategyCard } from "@/components/OpportunityStrategyCard";
import { PrioritizedOpportunitiesPanel } from "@/components/PrioritizedOpportunitiesPanel";
import { ProfileHistoryPanel } from "@/components/ProfileHistoryPanel";
import { ResumeUploadCard } from "@/components/ResumeUploadCard";
import {
  AvailabilitySectionCard,
  CompensationSectionCard,
  IdentitySectionCard,
  PreferencesSectionCard,
} from "@/components/profile/ScalarSectionCards";
import {
  CareerGoalsSectionCard,
  CertificationsSectionCard,
  DomainCapabilitiesSectionCard,
  EducationSectionCard,
  ProjectsSectionCard,
  SkillsSectionCard,
  TargetRolesSectionCard,
  WorkExperienceSectionCard,
} from "@/components/profile/ListSectionCards";
import {
  ApiClientError,
  AUTH_REQUIRED_EVENT,
  clearLocalApiToken,
  createCandidateProfile,
  fetchBackendHealth,
  getCandidateProfile,
  getHostedLoginUrl,
  getHostedSessionStatus,
  listCandidateProfiles,
  logoutHostedSession,
  setLocalApiToken,
  switchHostedTenant,
  updateCandidateProfile,
} from "@/lib/api-client";

type WorkspaceTab =
  | "profile"
  | "discovery"
  | "interviews"
  | "applications"
  | "priorities"
  | "opportunities"
  | "employers"
  | "strategy"
  | "evidence"
  | "history"
  | "resume"
  | "system";

const WORKSPACE_TAB_ORDER: WorkspaceTab[] = [
  "profile",
  "evidence",
  "history",
  "resume",
  "priorities",
  "applications",
  "interviews",
  "opportunities",
  "employers",
  "discovery",
  "strategy",
  "system",
];

export function ProfileWorkspace() {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("profile");
  const [profileRecord, setProfileRecord] =
    useState<CandidateProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [savingSection, setSavingSection] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
  const [isHostedMode, setIsHostedMode] = useState(false);
  const [hostedSession, setHostedSession] = useState<HostedSessionStatusResponse | null>(null);
  const [sessionTokenInput, setSessionTokenInput] = useState("");
  const [saveFeedback, setSaveFeedback] = useState<{
    kind: "success" | "error";
    message: string;
  } | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  const [latestExtraction, setLatestExtraction] =
    useState<ResumeExtractionResponse | null>(null);

  const loadExistingProfile = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError(null);
    setAuthRequired(false);
    try {
      const health = await fetchBackendHealth(signal).catch(() => null);
      const hosted = health?.database.backend === "postgres";
      setIsHostedMode(hosted);
      if (hosted) {
        try {
          const hs = await getHostedSessionStatus(signal);
          setHostedSession(hs);
        } catch (authErr) {
          if (authErr instanceof DOMException && authErr.name === "AbortError") return;
          if (
            authErr instanceof ApiClientError &&
            (authErr.status === 401 ||
              authErr.code === "authentication_required" ||
              authErr.code === "session_expired" ||
              authErr.code === "session_revoked")
          ) {
            setHostedSession(null);
            setAuthRequired(true);
            return;
          }
          throw authErr;
        }
      }
      const res = await listCandidateProfiles(signal);
      setProfileRecord(res.profiles[0] ?? null);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (
        err instanceof ApiClientError &&
        (err.status === 401 ||
          err.code === "unauthorized" ||
          err.code === "session_invalidated" ||
          err.code === "authentication_required" ||
          err.code === "session_expired" ||
          err.code === "session_revoked")
      ) {
        setAuthRequired(true);
        return;
      }
      setLoadError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Unable to connect to the PURSUE backend.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadExistingProfile(controller.signal);
    return () => controller.abort();
  }, [loadExistingProfile]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const handleAuthRequired = () => {
      setAuthRequired(true);
    };
    window.addEventListener(AUTH_REQUIRED_EVENT, handleAuthRequired);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, handleAuthRequired);
  }, []);

  const switchTab = useCallback((nextTab: WorkspaceTab) => {
    setActiveTab(nextTab);
    setSaveFeedback(null);
  }, []);

  const refreshActiveProfile = useCallback(async () => {
    if (!profileRecord) return;
    const latest = await getCandidateProfile(profileRecord.profile_id);
    setProfileRecord(latest);
    setRefreshToken((n) => n + 1);
  }, [profileRecord]);

  const handleCreateProfile = async () => {
    setCreating(true);
    setLoadError(null);
    setSaveFeedback(null);
    try {
      const created = await createCandidateProfile({
        profile: { has_resume: false },
        change_reason: "Initial candidate profile created from workspace",
        source_type: "user_provided",
      });
      setProfileRecord(created);
      setRefreshToken((n) => n + 1);
      setSaveFeedback({
        kind: "success",
        message: isHostedMode
          ? "Encrypted candidate profile created (Version 1)."
          : "Encrypted local candidate profile created (Version 1).",
      });
    } catch (err) {
      setLoadError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to create candidate profile.",
      );
    } finally {
      setCreating(false);
    }
  };

  const handleSavePatch = async (
    sectionKey: string,
    patch: CandidateProfilePatch,
    changeReason: string,
  ) => {
    if (!profileRecord) return;
    setSavingSection(sectionKey);
    setSaveFeedback(null);
    try {
      const updated = await updateCandidateProfile(profileRecord.profile_id, {
        profile: patch,
        change_reason: changeReason,
        source_type: "user_provided",
      });
      setProfileRecord(updated);
      setRefreshToken((n) => n + 1);
      setSaveFeedback({
        kind: "success",
        message: `Saved changes (${changeReason}) — Version ${updated.current_version}.`,
      });
    } catch (err) {
      setSaveFeedback({
        kind: "error",
        message:
          err instanceof ApiClientError
            ? `Failed to save changes: ${err.message} (${err.code})`
            : isHostedMode
              ? "Failed to save changes to the PURSUE backend."
              : "Failed to save changes to the local backend.",
      });
      throw err;
    } finally {
      setSavingSection(null);
    }
  };

  const handleLinkExtractionToProfile = async (
    result: ResumeExtractionResponse,
  ) => {
    if (!profileRecord) return;
    const updated = await updateCandidateProfile(profileRecord.profile_id, {
      profile: { has_resume: true },
      evidence: [
        {
          attribute_path: "has_resume",
          claim: "Candidate uploaded and reviewed a local resume document",
          value: result.filename,
          source_type: "resume",
          source_reference: result.extraction_id,
          supporting_excerpt: result.extracted_text
            ? result.extracted_text.slice(0, 280)
            : null,
          confidence: 0.9,
          verification_status: "unverified",
        },
      ],
      change_reason: `Linked local resume extraction (${result.document_type.toUpperCase()})`,
      source_type: "resume",
    });
    setProfileRecord(updated);
    setRefreshToken((n) => n + 1);
    setSaveFeedback({
      kind: "success",
      message: `Linked resume extraction reference (${result.filename}) without overwriting existing fields — Version ${updated.current_version}.`,
    });
  };

  const conflictCount =
    profileRecord?.traceability.filter((t) => t.has_conflicts).length ?? 0;
  const unverifiedCount =
    profileRecord?.traceability.reduce((sum, t) => sum + t.unverified_count, 0) ??
    0;

  const isTabDisabled = useCallback(
    (tabId: WorkspaceTab): boolean => {
      if (
        tabId === "evidence" ||
        tabId === "history" ||
        tabId === "priorities" ||
        tabId === "applications" ||
        tabId === "interviews" ||
        tabId === "opportunities" ||
        tabId === "strategy"
      ) {
        return !profileRecord;
      }
      return false;
    },
    [profileRecord],
  );

  const handleTabKeyDown = (
    event: React.KeyboardEvent<HTMLButtonElement>,
    currentTab: WorkspaceTab,
  ) => {
    const enabledTabs = WORKSPACE_TAB_ORDER.filter((t) => !isTabDisabled(t));
    const currentIndex = enabledTabs.indexOf(currentTab);
    if (currentIndex === -1) return;

    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % enabledTabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + enabledTabs.length) % enabledTabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = enabledTabs.length - 1;
    }

    if (nextIndex !== null) {
      event.preventDefault();
      const targetTab = enabledTabs[nextIndex];
      switchTab(targetTab);
      const targetBtn = document.getElementById(`workspace-tab-${targetTab}`);
      targetBtn?.focus();
    }
  };

  const disabledTabHint = !profileRecord
    ? "Create or load a candidate profile first to unlock this workspace."
    : undefined;

  return (
    <div className="workspace">
      <div
        className="tabs"
        role="tablist"
        aria-label="Candidate workspace navigation"
      >
        <button
          id="workspace-tab-profile"
          type="button"
          role="tab"
          aria-selected={activeTab === "profile"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "profile" ? 0 : -1}
          className={`tab ${activeTab === "profile" ? "tab--active" : ""}`}
          onClick={() => switchTab("profile")}
          onKeyDown={(e) => handleTabKeyDown(e, "profile")}
        >
          Candidate Profile
        </button>
        <button
          id="workspace-tab-evidence"
          type="button"
          role="tab"
          aria-selected={activeTab === "evidence"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "evidence" ? 0 : -1}
          className={`tab ${activeTab === "evidence" ? "tab--active" : ""}`}
          onClick={() => switchTab("evidence")}
          onKeyDown={(e) => handleTabKeyDown(e, "evidence")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Evidence Review
          {conflictCount > 0
            ? ` (${conflictCount} conflict${conflictCount > 1 ? "s" : ""})`
            : unverifiedCount > 0
              ? ` (${unverifiedCount} unverified)`
              : ""}
        </button>
        <button
          id="workspace-tab-history"
          type="button"
          role="tab"
          aria-selected={activeTab === "history"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "history" ? 0 : -1}
          className={`tab ${activeTab === "history" ? "tab--active" : ""}`}
          onClick={() => switchTab("history")}
          onKeyDown={(e) => handleTabKeyDown(e, "history")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Version History
          {profileRecord ? ` (v${profileRecord.current_version})` : ""}
        </button>
        <button
          id="workspace-tab-resume"
          type="button"
          role="tab"
          aria-selected={activeTab === "resume"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "resume" ? 0 : -1}
          className={`tab ${activeTab === "resume" ? "tab--active" : ""}`}
          onClick={() => switchTab("resume")}
          onKeyDown={(e) => handleTabKeyDown(e, "resume")}
        >
          Resume Ingestion
        </button>
        <button
          id="workspace-tab-priorities"
          type="button"
          role="tab"
          aria-selected={activeTab === "priorities"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "priorities" ? 0 : -1}
          className={`tab ${activeTab === "priorities" ? "tab--active" : ""}`}
          onClick={() => switchTab("priorities")}
          onKeyDown={(e) => handleTabKeyDown(e, "priorities")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Action Queue
        </button>
        <button
          id="workspace-tab-applications"
          type="button"
          role="tab"
          aria-selected={activeTab === "applications"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "applications" ? 0 : -1}
          className={`tab ${activeTab === "applications" ? "tab--active" : ""}`}
          onClick={() => switchTab("applications")}
          onKeyDown={(e) => handleTabKeyDown(e, "applications")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Application Prep
        </button>
        <button
          id="workspace-tab-interviews"
          type="button"
          role="tab"
          aria-selected={activeTab === "interviews"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "interviews" ? 0 : -1}
          className={`tab ${activeTab === "interviews" ? "tab--active" : ""}`}
          onClick={() => switchTab("interviews")}
          onKeyDown={(e) => handleTabKeyDown(e, "interviews")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Interview Prep
        </button>
        <button
          id="workspace-tab-opportunities"
          type="button"
          role="tab"
          aria-selected={activeTab === "opportunities"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "opportunities" ? 0 : -1}
          className={`tab ${activeTab === "opportunities" ? "tab--active" : ""}`}
          onClick={() => switchTab("opportunities")}
          onKeyDown={(e) => handleTabKeyDown(e, "opportunities")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Opportunities
        </button>
        <button
          id="workspace-tab-employers"
          type="button"
          role="tab"
          aria-selected={activeTab === "employers"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "employers" ? 0 : -1}
          className={`tab ${activeTab === "employers" ? "tab--active" : ""}`}
          onClick={() => switchTab("employers")}
          onKeyDown={(e) => handleTabKeyDown(e, "employers")}
        >
          Employers &amp; Verification
        </button>
        <button
          id="workspace-tab-discovery"
          type="button"
          role="tab"
          aria-selected={activeTab === "discovery"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "discovery" ? 0 : -1}
          className={`tab ${activeTab === "discovery" ? "tab--active" : ""}`}
          onClick={() => switchTab("discovery")}
          onKeyDown={(e) => handleTabKeyDown(e, "discovery")}
        >
          Discovery
        </button>
        <button
          id="workspace-tab-strategy"
          type="button"
          role="tab"
          aria-selected={activeTab === "strategy"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "strategy" ? 0 : -1}
          className={`tab ${activeTab === "strategy" ? "tab--active" : ""}`}
          onClick={() => switchTab("strategy")}
          onKeyDown={(e) => handleTabKeyDown(e, "strategy")}
          disabled={!profileRecord}
          title={disabledTabHint}
        >
          Opportunity Strategy
        </button>
        <button
          id="workspace-tab-system"
          type="button"
          role="tab"
          aria-selected={activeTab === "system"}
          aria-controls="workspace-tabpanel"
          tabIndex={activeTab === "system" ? 0 : -1}
          className={`tab ${activeTab === "system" ? "tab--active" : ""}`}
          onClick={() => switchTab("system")}
          onKeyDown={(e) => handleTabKeyDown(e, "system")}
        >
          System &amp; Privacy
        </button>
      </div>

      {!loading && !authRequired && !profileRecord && (
        <p className="helper-note" role="note">
          Disabled tabs (Evidence Review, Version History, Action Queue, Application Prep,
          Interview Prep, Opportunities, Strategy) unlock automatically once you create a
          candidate profile.
        </p>
      )}

      {isHostedMode && hostedSession?.authenticated && !authRequired && (
        <div className="save-banner" role="region" aria-label="Hosted session context">
          <span>
            Signed in as{" "}
            <strong>
              {hostedSession.display_name ??
                hostedSession.primary_email ??
                hostedSession.user_id}
            </strong>{" "}
            &mdash; Active tenant: <code>{hostedSession.tenant_id}</code> (
            {hostedSession.role})
          </span>
          <div className="card__actions">
            {hostedSession.memberships.length > 1 && (
              <select
                aria-label="Workspace tenant switcher"
                className="input"
                value={hostedSession.tenant_id ?? ""}
                onChange={async (e) => {
                  const nextTenant = e.target.value;
                  if (!nextTenant) return;
                  const switched = await switchHostedTenant(nextTenant);
                  setHostedSession(switched);
                  void loadExistingProfile();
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
                setProfileRecord(null);
                setAuthRequired(true);
              }}
            >
              Sign Out
            </button>
          </div>
        </div>
      )}

      {authRequired && isHostedMode && (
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
            <a href={getHostedLoginUrl("/")} className="button">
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
      )}

      {authRequired && !isHostedMode && (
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
              setLocalApiToken(sessionTokenInput);
              setSessionTokenInput("");
              setRefreshToken((n) => n + 1);
              void loadExistingProfile();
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
                  clearLocalApiToken();
                  setSessionTokenInput("");
                }}
              >
                Clear
              </button>
            </div>
          </form>
        </section>
      )}

      {loadError && (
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
          </div>
        </div>
      )}

      {saveFeedback && (
        <div
          className={
            saveFeedback.kind === "success" ? "save-banner" : "alert"
          }
          role="status"
          aria-live="polite"
        >
          <p className={saveFeedback.kind === "error" ? "alert__body" : ""}>
            {saveFeedback.message}
          </p>
        </div>
      )}

      <div
        id="workspace-tabpanel"
        role="tabpanel"
        aria-labelledby={`workspace-tab-${activeTab}`}
        className="stack"
      >
      {!authRequired && activeTab === "profile" && (
        <div className="stack">
          {loading && (
            <section className="card">
              <p className="muted">
                {isHostedMode
                  ? "Loading candidate profile from encrypted workspace storage..."
                  : "Loading candidate profile from encrypted local storage..."}
              </p>
            </section>
          )}

          {!loading && !profileRecord && !loadError && (
            <section className="card">
              <div className="card__header">
                <div>
                  <h2 className="card__title">Create Your Candidate Profile</h2>
                  <p className="card__subtitle">
                    Start with an empty profile and add only what is relevant to
                    you. No resume or prior formal work experience is required.
                  </p>
                </div>
                <span className="badge badge--neutral">No Profile Yet</span>
              </div>
              <p className="muted">
                {isHostedMode
                  ? "Your profile is stored in tenant-isolated PostgreSQL storage with per-candidate envelope encryption and preserves full provenance and version history for every update."
                  : "Your profile is stored locally in an encrypted SQLCipher database and preserves full provenance and version history for every update."}
              </p>
              <div className="card__actions">
                <button
                  type="button"
                  className="button"
                  onClick={() => void handleCreateProfile()}
                  disabled={creating}
                >
                  {creating
                    ? "Creating Encrypted Profile..."
                    : "Create Empty Profile"}
                </button>
                <button
                  type="button"
                  className="button button--secondary"
                  onClick={() => switchTab("resume")}
                >
                  Inspect a Resume First
                </button>
              </div>
            </section>
          )}

          {!loading && profileRecord && (
            <>
              <section className="card profile-summary-bar">
                <div>
                  <h2 className="card__title">Active Candidate Profile</h2>
                  <p className="card__subtitle">
                    ID: <code>{profileRecord.profile_id}</code> &middot; Version{" "}
                    <strong>{profileRecord.current_version}</strong> &middot;
                    Resume linked:{" "}
                    <strong>{profileRecord.profile.has_resume ? "Yes" : "No"}</strong>{" "}
                    &middot; Updated{" "}
                    {new Date(profileRecord.updated_at).toLocaleString()}
                  </p>
                </div>
                <div className="badge-row">
                  {conflictCount > 0 && (
                    <span className="badge badge--err">
                      {conflictCount} Attribute Conflict
                      {conflictCount > 1 ? "s" : ""}
                    </span>
                  )}
                  <span className="badge badge--ok">
                    {isHostedMode ? "PostgreSQL + KMS Encrypted" : "SQLCipher Encrypted"}
                  </span>
                </div>
              </section>

              <IdentitySectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <EducationSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <WorkExperienceSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <SkillsSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <DomainCapabilitiesSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <ProjectsSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <CertificationsSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <TargetRolesSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <PreferencesSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <CompensationSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
                isHostedMode={isHostedMode}
              />
              <CareerGoalsSectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
              <AvailabilitySectionCard
                profile={profileRecord.profile}
                traceability={profileRecord.traceability}
                savingSection={savingSection}
                onSavePatch={handleSavePatch}
              />
            </>
          )}
        </div>
      )}

      {!authRequired && activeTab === "evidence" && profileRecord && (
        <EvidenceReviewPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          onEvidenceChanged={refreshActiveProfile}
        />
      )}

      {!authRequired && activeTab === "history" && profileRecord && (
        <ProfileHistoryPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          isHostedMode={isHostedMode}
        />
      )}

      {!authRequired && activeTab === "resume" && (
        <div className="stack">
          <ResumeUploadCard
            activeProfileId={profileRecord?.profile_id ?? null}
            onExtractionComplete={setLatestExtraction}
            onLinkExtractionToProfile={
              profileRecord ? handleLinkExtractionToProfile : undefined
            }
            isHostedMode={isHostedMode}
          />
          {latestExtraction && (
            <AISuggestionWorkflow
              extraction={latestExtraction}
              activeProfileId={profileRecord?.profile_id ?? null}
              onSuggestionsApplied={refreshActiveProfile}
              isHostedMode={isHostedMode}
            />
          )}
        </div>
      )}

      {!authRequired && activeTab === "priorities" && profileRecord && (
        <PrioritizedOpportunitiesPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          isHostedMode={isHostedMode}
        />
      )}

      {!authRequired && activeTab === "applications" && profileRecord && (
        <ApplicationWorkspacePanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          latestExtraction={latestExtraction}
          isHostedMode={isHostedMode}
          onNavigateTab={(tab) => switchTab(tab)}
        />
      )}

      {!authRequired && activeTab === "interviews" && profileRecord && (
        <InterviewWorkspacePanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          isHostedMode={isHostedMode}
          onNavigateTab={(tab) => switchTab(tab)}
        />
      )}

      {!authRequired && activeTab === "opportunities" && profileRecord && (
        <OpportunityInboxPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          isHostedMode={isHostedMode}
        />
      )}

      {!authRequired && activeTab === "employers" && (
        <EmployersPanel refreshToken={refreshToken} />
      )}

      {!authRequired && activeTab === "discovery" && (
        <DiscoveryPanel
          refreshToken={refreshToken}
          onDiscoveryUpdated={() => setRefreshToken((n) => n + 1)}
          isHostedMode={isHostedMode}
        />
      )}

      {!authRequired && activeTab === "strategy" && profileRecord && (
        <OpportunityStrategyCard
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          onStrategyUpdated={refreshActiveProfile}
          isHostedMode={isHostedMode}
        />
      )}

      {activeTab === "system" && (
        <div className="stack">
          <GeminiSettingsCard isHostedMode={isHostedMode} />
          <BackendStatusCard />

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
                  Hosted authentication uses server-managed <code>HttpOnly</code> OIDC sessions and
                  verified tenant memberships; client-supplied <code>X-Owner-ID</code> headers are
                  rejected.
                </li>
                <li>
                  Optional Gemini AI actions remain disabled unless configured for the deployment
                  and explicitly authorized after outbound payload inspection; no background AI calls
                  occur without consent.
                </li>
              </ul>
            ) : (
              <ul className="principles">
                <li>
                  All candidate data stays local; no PURSUE-hosted server, cloud
                  database, or telemetry is connected, and profile data is never
                  stored in browser localStorage.
                </li>
                <li>
                  Persistence uses local SQLite encrypted via SQLCipher with keys
                  stored in the operating system credential manager.
                </li>
                <li>
                  Current operation is single-user local mode; the{" "}
                  <code>X-Owner-ID</code> header provides logical partitioning only
                  and is not user authentication.
                </li>
                <li>
                  Gemini AI integration remains disabled unless you configure an
                  API key in your OS credential store and explicitly inspect and
                  consent to each outbound payload; no background AI calls occur.
                </li>
              </ul>
            )}
          </section>
        </div>
      )}
      </div>
    </div>
  );
}
