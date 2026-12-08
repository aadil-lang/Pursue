"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { InterviewWorkspacePanel } from "@/components/InterviewWorkspacePanel";
import { WorkspaceGate } from "@/components/WorkspaceGate";
import { useWorkspace } from "@/components/WorkspaceProvider";

export function InterviewsRouteView() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialJobId = searchParams.get("jobId") ?? undefined;
  const initialPrepId = searchParams.get("prepId") ?? undefined;

  const { isHostedMode, refreshToken } = useWorkspace();

  return (
    <AppShell
      breadcrumb="Interviews"
      title="Interview Intelligence & Mock Practice"
      subtitle="Build role-specific study plans, separate verified requirements from anecdotal insights, clarify ownership gaps, and run adaptive mock interviews."
      actions={
        <Link href="/applications" className="button button--secondary button--sm">
          Application Prep
        </Link>
      }
    >
      <WorkspaceGate requireProfile>
        {(profileId) =>
          profileId && (
            <InterviewWorkspacePanel
              profileId={profileId}
              refreshToken={refreshToken}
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
