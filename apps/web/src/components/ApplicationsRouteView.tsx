"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { ApplicationWorkspacePanel } from "@/components/ApplicationWorkspacePanel";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";

export function ApplicationsRouteView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialJobId = searchParams.get("jobId") ?? undefined;
  const initialPrepId = searchParams.get("prepId") ?? undefined;

  const { isHostedMode, refreshToken, latestExtraction } = useWorkspace();

  return (
    <AppShell
      breadcrumb="Applications"
      title="Application Preparation & Tracking"
      subtitle="Tailor evidence-grounded resumes and cover letters, verify claim integrity, answer application prompts, approve materials, and export."
      actions={
        <Link href="/opportunities?view=queue" className="button button--secondary button--sm">
          Browse Priority Queue
        </Link>
      }
    >
      <WorkspaceGate requireProfile>
        {(profileId) =>
          profileId && (
            <ApplicationWorkspacePanel
              profileId={profileId}
              refreshToken={refreshToken}
              latestExtraction={latestExtraction}
              isHostedMode={isHostedMode}
              initialJobId={initialJobId}
              initialPrepId={initialPrepId}
              onNavigateTab={(tab) =>
                router.push(
                  tab === "discovery"
                    ? "/opportunities?view=sources"
                    : "/opportunities?view=queue",
                )
              }
            />
          )
        }
      </WorkspaceGate>
    </AppShell>
  );
}
