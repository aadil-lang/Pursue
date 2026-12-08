"use client";

import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { AISuggestionWorkflow } from "@/components/AISuggestionWorkflow";
import { AppShell } from "@/components/AppShell";
import { EvidenceReviewPanel } from "@/components/EvidenceReviewPanel";
import { ProfileHistoryPanel } from "@/components/ProfileHistoryPanel";
import { ResumeUploadCard } from "@/components/ResumeUploadCard";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";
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

type ProfileSectionTab = "builder" | "resume" | "evidence" | "history";

export function ProfileRouteView() {
  const searchParams = useSearchParams();
  const initialSectionParam = searchParams.get("section");
  const resolvedInitial: ProfileSectionTab =
    initialSectionParam === "resume" ||
    initialSectionParam === "evidence" ||
    initialSectionParam === "history"
      ? initialSectionParam
      : "builder";

  const [section, setSection] = useState<ProfileSectionTab>(resolvedInitial);
  const {
    profileRecord,
    isHostedMode,
    savingSection,
    refreshToken,
    latestExtraction,
    setLatestExtraction,
    setSaveFeedback,
    refreshActiveProfile,
    handleSavePatch,
    handleLinkExtractionToProfile,
  } = useWorkspace();

  useEffect(() => {
    const param = searchParams.get("section");
    if (
      param === "builder" ||
      param === "resume" ||
      param === "evidence" ||
      param === "history"
    ) {
      setSection(param);
    }
  }, [searchParams]);

  const conflictCount =
    profileRecord?.traceability.filter((t) => t.has_conflicts).length ?? 0;
  const unverifiedCount =
    profileRecord?.traceability.reduce((sum, t) => sum + t.unverified_count, 0) ?? 0;

  const selectSection = (next: ProfileSectionTab) => {
    setSection(next);
    setSaveFeedback(null);
  };

  return (
    <AppShell
      breadcrumb="Profile & Evidence"
      title="Candidate Profile & Provenance"
      subtitle="Build your 12-dimension candidate record, ingest resumes without overwriting manual data, audit evidence claims, and inspect immutable version history."
    >
      <WorkspaceGate requireProfile={section !== "resume"}>
        {() => (
          <div className="stack">
            <div className="tabs" role="tablist" aria-label="Profile workspace views">
              <button
                type="button"
                role="tab"
                aria-selected={section === "builder"}
                className={`tab ${section === "builder" ? "tab--active" : ""}`}
                onClick={() => selectSection("builder")}
              >
                Profile Builder (12 Sections)
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={section === "resume"}
                className={`tab ${section === "resume" ? "tab--active" : ""}`}
                onClick={() => selectSection("resume")}
              >
                Resume &amp; AI Extraction
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={section === "evidence"}
                disabled={!profileRecord}
                className={`tab ${section === "evidence" ? "tab--active" : ""}`}
                onClick={() => selectSection("evidence")}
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
                role="tab"
                aria-selected={section === "history"}
                disabled={!profileRecord}
                className={`tab ${section === "history" ? "tab--active" : ""}`}
                onClick={() => selectSection("history")}
              >
                Version History{profileRecord ? ` (v${profileRecord.current_version})` : ""}
              </button>
            </div>

            {section === "builder" && profileRecord && (
              <div className="stack">
                <section className="card profile-summary-bar">
                  <div>
                    <h2 className="card__title">Active Candidate Profile</h2>
                    <p className="card__subtitle">
                      ID: <code>{profileRecord.profile_id}</code> &middot; Version{" "}
                      <strong>{profileRecord.current_version}</strong> &middot; Resume linked:{" "}
                      <strong>{profileRecord.profile.has_resume ? "Yes" : "No"}</strong> &middot;
                      Updated {new Date(profileRecord.updated_at).toLocaleString()}
                    </p>
                  </div>
                  <div className="badge-row">
                    {conflictCount > 0 && (
                      <span className="badge badge--err">
                        {conflictCount} Attribute Conflict{conflictCount > 1 ? "s" : ""}
                      </span>
                    )}
                    <span className="badge badge--ok">
                      {isHostedMode ? "PostgreSQL + KMS Encrypted" : "SQLCipher Encrypted"}
                    </span>
                  </div>
                </section>

                <nav className="anchor-bar" aria-label="Profile section quick jump">
                  <a href="#section-identity" className="anchor-pill">Identity</a>
                  <a href="#section-education" className="anchor-pill">Education</a>
                  <a href="#section-experience" className="anchor-pill">Work Experience</a>
                  <a href="#section-skills" className="anchor-pill">Skills</a>
                  <a href="#section-domains" className="anchor-pill">Domains</a>
                  <a href="#section-projects" className="anchor-pill">Projects</a>
                  <a href="#section-certifications" className="anchor-pill">Certifications</a>
                  <a href="#section-targets" className="anchor-pill">Target Roles</a>
                  <a href="#section-preferences" className="anchor-pill">Preferences</a>
                  <a href="#section-compensation" className="anchor-pill">Compensation</a>
                  <a href="#section-goals" className="anchor-pill">Career Goals</a>
                  <a href="#section-availability" className="anchor-pill">Availability</a>
                </nav>

                <div id="section-identity">
                  <IdentitySectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-education">
                  <EducationSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-experience">
                  <WorkExperienceSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-skills">
                  <SkillsSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-domains">
                  <DomainCapabilitiesSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-projects">
                  <ProjectsSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-certifications">
                  <CertificationsSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-targets">
                  <TargetRolesSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-preferences">
                  <PreferencesSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-compensation">
                  <CompensationSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                    isHostedMode={isHostedMode}
                  />
                </div>
                <div id="section-goals">
                  <CareerGoalsSectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
                <div id="section-availability">
                  <AvailabilitySectionCard
                    profile={profileRecord.profile}
                    traceability={profileRecord.traceability}
                    savingSection={savingSection}
                    onSavePatch={handleSavePatch}
                  />
                </div>
              </div>
            )}

            {section === "resume" && (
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

            {section === "evidence" && profileRecord && (
              <EvidenceReviewPanel
                profileId={profileRecord.profile_id}
                refreshToken={refreshToken}
                onEvidenceChanged={refreshActiveProfile}
              />
            )}

            {section === "history" && profileRecord && (
              <ProfileHistoryPanel
                profileId={profileRecord.profile_id}
                refreshToken={refreshToken}
                isHostedMode={isHostedMode}
              />
            )}
          </div>
        )}
      </WorkspaceGate>
    </AppShell>
  );
}
