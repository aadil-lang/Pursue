import type { SectionProvenanceStatus } from "@/lib/profile-helpers";

const KIND_CLASS: Record<SectionProvenanceStatus["kind"], string> = {
  conflict: "badge badge--err",
  confirmed: "badge badge--ok",
  unverified: "badge badge--warn",
  entered: "badge badge--info",
  unknown: "badge badge--neutral",
};

export function ProvenanceBadge({ status }: { status: SectionProvenanceStatus }) {
  return <span className={KIND_CLASS[status.kind]}>{status.label}</span>;
}
