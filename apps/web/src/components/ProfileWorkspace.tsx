"use client";

import { useCallback, useEffect, useState } from "react";
import type {
  CandidateProfilePatch,
  CandidateProfileResponse,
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
  getCandidateProfile,
  listCandidateProfiles,
  setLocalApiToken,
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

export function ProfileWorkspace() {
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("profile");
  const [profileRecord, setProfileRecord] =
    useState<CandidateProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [savingSection, setSavingSection] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [authRequired, setAuthRequired] = useState(false);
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
      const res = await listCandidateProfiles(signal);
      setProfileRecord(res.profiles[0] ?? null);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") return;
      if (
        err instanceof ApiClientError &&
        (err.status === 401 ||
          err.code === "unauthorized" ||
          err.code === "session_invalidated")
      ) {
        setAuthRequired(true);
        return;
      }
      setLoadError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Unable to connect to the local PURSUE backend.",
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
        message: "Encrypted local candidate profile created (Version 1).",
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

  return (
    <div className="workspace">
      <nav className="tabs" aria-label="Candidate workspace navigation">
        <button
          type="button"
          className={`tab ${activeTab === "profile" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("profile")}
        >
          Candidate Profile
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "evidence" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("evidence")}
          disabled={!profileRecord}
        >
          Evidence Review
          {conflictCount > 0
            ? ` (${conflictCount} conflict${conflictCount > 1 ? "s" : ""})`
            : unverifiedCount > 0
              ? ` (${unverifiedCount} unverified)`
              : ""}
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "history" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("history")}
          disabled={!profileRecord}
        >
          Version History
          {profileRecord ? ` (v${profileRecord.current_version})` : ""}
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "resume" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("resume")}
        >
          Resume Ingestion
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "priorities" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("priorities")}
          disabled={!profileRecord}
        >
          Action Queue
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "applications" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("applications")}
          disabled={!profileRecord}
        >
          Application Prep
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "interviews" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("interviews")}
          disabled={!profileRecord}
        >
          Interview Prep
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "opportunities" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("opportunities")}
          disabled={!profileRecord}
        >
          Opportunities
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "employers" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("employers")}
        >
          Employers &amp; Verification
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "discovery" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("discovery")}
        >
          Discovery
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "strategy" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("strategy")}
          disabled={!profileRecord}
        >
          Opportunity Strategy
        </button>
        <button
          type="button"
          className={`tab ${activeTab === "system" ? "tab--active" : ""}`}
          onClick={() => setActiveTab("system")}
        >
          System &amp; Privacy
        </button>
      </nav>

      {authRequired && (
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
              type="button"
              className="button"
              disabled={!sessionTokenInput.trim()}
              onClick={() => {
                setLocalApiToken(sessionTokenInput);
                setSessionTokenInput("");
                setRefreshToken((n) => n + 1);
                void loadExistingProfile();
              }}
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

      {!authRequired && activeTab === "profile" && (
        <div className="stack">
          {loading && (
            <section className="card">
              <p className="muted">
                Loading candidate profile from encrypted local storage...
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
                Your profile is stored locally in an encrypted SQLCipher database
                and preserves full provenance and version history for every update.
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
                  onClick={() => setActiveTab("resume")}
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
                  <span className="badge badge--ok">SQLCipher Encrypted</span>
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

      {activeTab === "evidence" && profileRecord && (
        <EvidenceReviewPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          onEvidenceChanged={refreshActiveProfile}
        />
      )}

      {activeTab === "history" && profileRecord && (
        <ProfileHistoryPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
        />
      )}

      {activeTab === "resume" && (
        <div className="stack">
          <ResumeUploadCard
            activeProfileId={profileRecord?.profile_id ?? null}
            onExtractionComplete={setLatestExtraction}
            onLinkExtractionToProfile={
              profileRecord ? handleLinkExtractionToProfile : undefined
            }
          />
          {latestExtraction && (
            <AISuggestionWorkflow
              extraction={latestExtraction}
              activeProfileId={profileRecord?.profile_id ?? null}
              onSuggestionsApplied={refreshActiveProfile}
            />
          )}
        </div>
      )}

      {!authRequired && activeTab === "priorities" && profileRecord && (
        <PrioritizedOpportunitiesPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
        />
      )}

      {activeTab === "applications" && profileRecord && (
        <ApplicationWorkspacePanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          latestExtraction={latestExtraction}
        />
      )}

      {activeTab === "interviews" && profileRecord && (
        <InterviewWorkspacePanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
        />
      )}

      {activeTab === "opportunities" && profileRecord && (
        <OpportunityInboxPanel
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
        />
      )}

      {!authRequired && activeTab === "employers" && (
        <EmployersPanel refreshToken={refreshToken} />
      )}

      {!authRequired && activeTab === "discovery" && (
        <DiscoveryPanel
          refreshToken={refreshToken}
          onDiscoveryUpdated={() => setRefreshToken((n) => n + 1)}
        />
      )}

      {activeTab === "strategy" && profileRecord && (
        <OpportunityStrategyCard
          profileId={profileRecord.profile_id}
          refreshToken={refreshToken}
          onStrategyUpdated={refreshActiveProfile}
        />
      )}

      {activeTab === "system" && (
        <div className="stack">
          <GeminiSettingsCard />
          <BackendStatusCard />

          <section className="card" aria-labelledby="boundaries-heading">
            <h2 id="boundaries-heading" className="card__title">
              Architectural &amp; Privacy Boundaries
            </h2>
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
          </section>
        </div>
      )}
    </div>
  );
}
