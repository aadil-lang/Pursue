import type {
  AttributeTraceability,
  CandidateProfileData,
} from "@pursue/contracts";

export type SectionProvenanceKind =
  | "conflict"
  | "confirmed"
  | "unverified"
  | "entered"
  | "unknown";

export interface SectionProvenanceStatus {
  kind: SectionProvenanceKind;
  label: string;
}

export function createLocalItemId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `item-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

export function splitCommaList(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export function splitLineList(raw: string): string[] {
  return raw
    .split("\n")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

export function getSectionProvenanceStatus(
  attributePrefix: string,
  hasProvidedData: boolean,
  traceability: AttributeTraceability[],
): SectionProvenanceStatus {
  const matching = traceability.filter(
    (entry) =>
      entry.attribute_path === attributePrefix ||
      entry.attribute_path.startsWith(`${attributePrefix}.`) ||
      entry.attribute_path.startsWith(`${attributePrefix}[`),
  );

  if (matching.some((entry) => entry.has_conflicts)) {
    return { kind: "conflict", label: "Conflicting Evidence" };
  }

  const verifiedTotal = matching.reduce((acc, e) => acc + e.verified_count, 0);
  const unverifiedTotal = matching.reduce((acc, e) => acc + e.unverified_count, 0);

  if (unverifiedTotal > 0 && verifiedTotal === 0) {
    return { kind: "unverified", label: "Unverified Evidence" };
  }

  if (verifiedTotal > 0) {
    return { kind: "confirmed", label: "Confirmed Evidence" };
  }

  if (hasProvidedData) {
    return { kind: "entered", label: "Provided (No Evidence Link)" };
  }

  return { kind: "unknown", label: "Not Provided / Unknown" };
}

export function hasIdentityData(profile: CandidateProfileData): boolean {
  const id = profile.identity;
  return Boolean(
    id.headline ||
      id.summary ||
      id.current_title ||
      id.seniority_level ||
      id.years_of_experience !== null ||
      id.has_formal_work_experience !== null,
  );
}

export function hasPreferencesData(profile: CandidateProfileData): boolean {
  const pref = profile.preferences;
  return Boolean(
    pref.remote_preference !== "unknown" ||
      pref.willing_to_relocate !== null ||
      pref.preferred_locations.length > 0 ||
      pref.employment_types.length > 0 ||
      pref.work_authorizations.length > 0,
  );
}

export function hasCompensationData(profile: CandidateProfileData): boolean {
  const comp = profile.compensation;
  return Boolean(
    comp.currency ||
      comp.min_amount !== null ||
      comp.max_amount !== null ||
      comp.period !== "unknown" ||
      comp.equity_preference ||
      comp.notes,
  );
}

export function hasAvailabilityData(profile: CandidateProfileData): boolean {
  const avail = profile.availability;
  return Boolean(
    avail.availability_status !== "unknown" ||
      avail.earliest_start_date ||
      avail.notice_period_days !== null ||
      avail.weekly_hours_limit !== null ||
      avail.constraints.length > 0,
  );
}
