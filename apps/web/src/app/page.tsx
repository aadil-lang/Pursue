import { ProfileWorkspace } from "@/components/ProfileWorkspace";

export default function HomePage() {
  return (
    <main className="page">
      <header className="hero">
        <p className="eyebrow">Phase 1 &middot; Candidate Intelligence Engine</p>
        <h1>PURSUE Candidate Profile Workspace</h1>
        <p className="lead">
          Local-first, evidence-backed career intelligence workspace backed by
          encrypted SQLCipher storage.
        </p>
      </header>

      <ProfileWorkspace />
    </main>
  );
}
