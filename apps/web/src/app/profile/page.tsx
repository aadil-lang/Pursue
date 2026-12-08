import { Suspense } from "react";
import { ProfileRouteView } from "@/components/ProfileRouteView";

export default function ProfilePage() {
  return (
    <Suspense
      fallback={
        <div className="page">
          <div className="card">
            <p className="muted">Loading profile workspace...</p>
          </div>
        </div>
      }
    >
      <ProfileRouteView />
    </Suspense>
  );
}
