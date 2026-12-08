import { Suspense } from "react";
import { InterviewsRouteView } from "@/components/InterviewsRouteView";

export default function InterviewsPage() {
  return (
    <Suspense
      fallback={
        <div className="page">
          <div className="card">
            <p className="muted">Loading interviews workspace...</p>
          </div>
        </div>
      }
    >
      <InterviewsRouteView />
    </Suspense>
  );
}
