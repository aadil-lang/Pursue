import { Suspense } from "react";
import { ApplicationsRouteView } from "@/components/ApplicationsRouteView";

export default function ApplicationsPage() {
  return (
    <Suspense
      fallback={
        <div className="page">
          <div className="card">
            <p className="muted">Loading applications workspace...</p>
          </div>
        </div>
      }
    >
      <ApplicationsRouteView />
    </Suspense>
  );
}
