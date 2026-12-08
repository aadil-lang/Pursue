import { Suspense } from "react";
import { OpportunitiesRouteView } from "@/components/OpportunitiesRouteView";

export default function OpportunitiesPage() {
  return (
    <Suspense
      fallback={
        <div className="page">
          <div className="card">
            <p className="muted">Loading opportunities workspace...</p>
          </div>
        </div>
      }
    >
      <OpportunitiesRouteView />
    </Suspense>
  );
}
