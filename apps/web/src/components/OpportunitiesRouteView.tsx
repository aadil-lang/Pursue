"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { DiscoveryPanel } from "@/components/DiscoveryPanel";
import { EmployersPanel } from "@/components/EmployersPanel";
import { OpportunityCompareView } from "@/components/OpportunityCompareView";
import { OpportunityInboxPanel } from "@/components/OpportunityInboxPanel";
import { OpportunityStrategyCard } from "@/components/OpportunityStrategyCard";
import { PrioritizedOpportunitiesPanel } from "@/components/PrioritizedOpportunitiesPanel";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";

type OpportunitySubView =
  | "queue"
  | "inbox"
  | "compare"
  | "sources"
  | "employers"
  | "strategy";

const MAX_COMPARE_ITEMS = 4;

export function OpportunitiesRouteView() {
  const searchParams = useSearchParams();
  const viewParam = searchParams.get("view");
  const initialView: OpportunitySubView =
    viewParam === "inbox" ||
    viewParam === "compare" ||
    viewParam === "sources" ||
    viewParam === "employers" ||
    viewParam === "strategy"
      ? viewParam
      : "queue";

  const [subView, setSubView] = useState<OpportunitySubView>(initialView);
  const [compareJobIds, setCompareJobIds] = useState<string[]>([]);
  const [compareNotice, setCompareNotice] = useState<string | null>(null);

  const {
    profileRecord,
    isHostedMode,
    refreshToken,
    bumpRefresh,
    refreshActiveProfile,
    createEmptyProfile,
    creatingProfile,
  } = useWorkspace();

  useEffect(() => {
    const param = searchParams.get("view");
    if (
      param === "queue" ||
      param === "inbox" ||
      param === "compare" ||
      param === "sources" ||
      param === "employers" ||
      param === "strategy"
    ) {
      setSubView(param);
    }
  }, [searchParams]);

  const handleToggleCompare = useCallback((jobId: string) => {
    setCompareNotice(null);
    setCompareJobIds((prev) => {
      if (prev.includes(jobId)) {
        return prev.filter((id) => id !== jobId);
      }
      if (prev.length >= MAX_COMPARE_ITEMS) {
        setCompareNotice(
          `Up to ${MAX_COMPARE_ITEMS} opportunities can be compared side by side. Remove one first.`,
        );
        return prev;
      }
      return [...prev, jobId];
    });
  }, []);

  const needsProfile =
    subView === "queue" ||
    subView === "inbox" ||
    subView === "compare" ||
    subView === "strategy";

  return (
    <AppShell
      breadcrumb="Opportunities & Discovery"
      title="Opportunities, Discovery & Strategy"
      subtitle="Search and filter opportunities, inspect verified reasoning and uncertainty, compare roles side by side, and triage your Action Queue."
      actions={
        <Link href="/dashboard" className="button button--secondary button--sm">
          Back to Command Center
        </Link>
      }
    >
      <WorkspaceGate>
        {() => (
          <div className="stack">
            <div className="tabs" role="tablist" aria-label="Opportunity sub-workspaces">
              <button
                type="button"
                role="tab"
                aria-selected={subView === "queue"}
                className={`tab ${subView === "queue" ? "tab--active" : ""}`}
                onClick={() => setSubView("queue")}
              >
                Action Queue
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={subView === "inbox"}
                className={`tab ${subView === "inbox" ? "tab--active" : ""}`}
                onClick={() => setSubView("inbox")}
              >
                Evaluated Inbox
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={subView === "compare"}
                className={`tab ${subView === "compare" ? "tab--active" : ""}`}
                onClick={() => setSubView("compare")}
              >
                Compare ({compareJobIds.length})
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={subView === "sources"}
                className={`tab ${subView === "sources" ? "tab--active" : ""}`}
                onClick={() => setSubView("sources")}
              >
                Discovery Sources
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={subView === "employers"}
                className={`tab ${subView === "employers" ? "tab--active" : ""}`}
                onClick={() => setSubView("employers")}
              >
                Employers &amp; Credibility
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={subView === "strategy"}
                className={`tab ${subView === "strategy" ? "tab--active" : ""}`}
                onClick={() => setSubView("strategy")}
              >
                Search Strategy
              </button>
            </div>

            {compareNotice && (
              <div className="warning-box" role="status">
                <p className="warning-box__title">{compareNotice}</p>
              </div>
            )}

            {profileRecord && compareJobIds.length > 0 && subView !== "compare" && (
              <div className="compare-tray" role="region" aria-label="Comparison selection bar">
                <div>
                  <strong>{compareJobIds.length} selected for comparison</strong>{" "}
                  <span className="muted">(max {MAX_COMPARE_ITEMS})</span>
                </div>
                <div className="badge-row">
                  <button
                    type="button"
                    className="button button--sm"
                    onClick={() => setSubView("compare")}
                  >
                    Compare Side-by-Side ({compareJobIds.length})
                  </button>
                  <button
                    type="button"
                    className="button button--secondary button--sm"
                    onClick={() => setCompareJobIds([])}
                  >
                    Clear
                  </button>
                </div>
              </div>
            )}

            {needsProfile && !profileRecord && (
              <section className="card">
                <div className="card__header">
                  <div>
                    <h2 className="card__title">Candidate Profile Needed for Ranking &amp; Strategy</h2>
                    <p className="card__subtitle">
                      Discovery Sources and Employers work immediately, while Action Queue,
                      Evaluated Inbox, Compare, and Search Strategy score roles against an active
                      candidate profile.
                    </p>
                  </div>
                  <span className="badge badge--neutral">Profile Required</span>
                </div>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button"
                    disabled={creatingProfile}
                    onClick={() => void createEmptyProfile()}
                  >
                    {creatingProfile ? "Creating Profile..." : "Create Empty Profile"}
                  </button>
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => setSubView("sources")}
                  >
                    Configure Discovery Sources First
                  </button>
                </div>
              </section>
            )}

            {subView === "queue" && profileRecord && (
              <PrioritizedOpportunitiesPanel
                profileId={profileRecord.profile_id}
                refreshToken={refreshToken}
                isHostedMode={isHostedMode}
                compareJobIds={compareJobIds}
                onToggleCompare={handleToggleCompare}
              />
            )}

            {subView === "inbox" && profileRecord && (
              <OpportunityInboxPanel
                profileId={profileRecord.profile_id}
                refreshToken={refreshToken}
                isHostedMode={isHostedMode}
                compareJobIds={compareJobIds}
                onToggleCompare={handleToggleCompare}
              />
            )}

            {subView === "compare" && profileRecord && (
              <OpportunityCompareView
                profileId={profileRecord.profile_id}
                selectedJobIds={compareJobIds}
                onRemoveJobId={(id) =>
                  setCompareJobIds((prev) => prev.filter((item) => item !== id))
                }
                onClearAll={() => setCompareJobIds([])}
                onSwitchView={(target) => setSubView(target)}
              />
            )}

            {subView === "sources" && (
              <DiscoveryPanel
                refreshToken={refreshToken}
                onDiscoveryUpdated={bumpRefresh}
                isHostedMode={isHostedMode}
              />
            )}

            {subView === "employers" && (
              <EmployersPanel refreshToken={refreshToken} />
            )}

            {subView === "strategy" && profileRecord && (
              <OpportunityStrategyCard
                profileId={profileRecord.profile_id}
                refreshToken={refreshToken}
                onStrategyUpdated={refreshActiveProfile}
                isHostedMode={isHostedMode}
              />
            )}
          </div>
        )}
      </WorkspaceGate>
    </AppShell>
  );
}
