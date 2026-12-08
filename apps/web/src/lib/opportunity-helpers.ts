import type {
  DecisionListResponse,
  EvaluatedOpportunityResponse,
  JobListingStatus,
  OpportunityCategory,
  OpportunityDecisionSummary,
  PursuitClassification,
  VacancyVerificationStatus,
  WorkArrangement,
} from "@pursue/contracts";

export type CategoryFilterMode = "recommended" | "all" | OpportunityCategory;
export type ClassificationFilterMode = "all" | PursuitClassification | "not_decided";
export type VerificationFilterMode = "all" | VacancyVerificationStatus | "not_verified";
export type FreshnessFilterMode = "all" | "fresh" | "stale" | JobListingStatus;
export type ExperienceFilterMode = "all" | "specified" | "unspecified";

export type InboxSortKey =
  | "priority_desc"
  | "relevance_desc"
  | "recent_desc"
  | "verified_desc"
  | "title_asc";

export interface InboxFilterState {
  query: string;
  category: CategoryFilterMode;
  classification: ClassificationFilterMode;
  workArrangement: "all" | WorkArrangement;
  location: string;
  employmentType: string;
  experience: ExperienceFilterMode;
  verification: VerificationFilterMode;
  freshness: FreshnessFilterMode;
}

export const DEFAULT_INBOX_FILTERS: InboxFilterState = {
  query: "",
  category: "recommended",
  classification: "all",
  workArrangement: "all",
  location: "all",
  employmentType: "all",
  experience: "all",
  verification: "all",
  freshness: "all",
};

export interface HydratedInboxItem {
  opportunity: EvaluatedOpportunityResponse;
  decision: OpportunityDecisionSummary | null;
}

export interface AvailableFilterOptions {
  locations: string[];
  hasUnspecifiedLocation: boolean;
  employmentTypes: string[];
  hasUnspecifiedEmploymentType: boolean;
}

export interface ActionQueueGroup {
  id: "immediate" | "investigate" | "monitor" | "triaged" | "excluded";
  title: string;
  description: string;
  decisions: OpportunityDecisionSummary[];
}

export function hydrateInboxWithDecisions(
  opportunities: EvaluatedOpportunityResponse[],
  decisions: DecisionListResponse | null,
): HydratedInboxItem[] {
  const byJobId = new Map<string, OpportunityDecisionSummary>();
  if (decisions) {
    for (const dec of decisions.decisions) {
      byJobId.set(dec.job_id, dec);
    }
  }
  return opportunities.map((opportunity) => ({
    opportunity,
    decision: byJobId.get(opportunity.job_id) ?? null,
  }));
}

export function extractAvailableFilterOptions(
  opportunities: EvaluatedOpportunityResponse[],
): AvailableFilterOptions {
  const locSet = new Set<string>();
  const empTypeSet = new Set<string>();
  let hasUnspecifiedLocation = false;
  let hasUnspecifiedEmploymentType = false;

  for (const opp of opportunities) {
    const loc = opp.job.location?.trim();
    if (loc) {
      locSet.add(loc);
    } else {
      hasUnspecifiedLocation = true;
    }
    const emp = opp.job.employment_type?.trim();
    if (emp) {
      empTypeSet.add(emp);
    } else {
      hasUnspecifiedEmploymentType = true;
    }
  }

  return {
    locations: Array.from(locSet).sort((a, b) => a.localeCompare(b)),
    hasUnspecifiedLocation,
    employmentTypes: Array.from(empTypeSet).sort((a, b) => a.localeCompare(b)),
    hasUnspecifiedEmploymentType,
  };
}

function parseTimestamp(iso: string | null | undefined): number {
  if (!iso) return 0;
  const ts = Date.parse(iso);
  return Number.isFinite(ts) ? ts : 0;
}

export function filterAndSortInbox(
  items: HydratedInboxItem[],
  filters: InboxFilterState,
  sortBy: InboxSortKey,
): HydratedInboxItem[] {
  const needle = filters.query.trim().toLowerCase();

  const filtered = items.filter(({ opportunity, decision }) => {
    const job = opportunity.job;

    if (filters.category === "recommended" && opportunity.category === "not_suitable") {
      return false;
    }
    if (
      filters.category !== "recommended" &&
      filters.category !== "all" &&
      opportunity.category !== filters.category
    ) {
      return false;
    }

    if (filters.classification === "not_decided") {
      if (decision !== null) return false;
    } else if (filters.classification !== "all") {
      if (decision?.pursuit_classification !== filters.classification) return false;
    }

    if (
      filters.workArrangement !== "all" &&
      job.work_arrangement !== filters.workArrangement
    ) {
      return false;
    }

    if (filters.location === "__unspecified__") {
      if (job.location?.trim()) return false;
    } else if (filters.location !== "all") {
      if ((job.location?.trim() ?? "") !== filters.location) return false;
    }

    if (filters.employmentType === "__unspecified__") {
      if (job.employment_type?.trim()) return false;
    } else if (filters.employmentType !== "all") {
      if ((job.employment_type?.trim() ?? "") !== filters.employmentType) return false;
    }

    const hasExp = Boolean(job.experience_requirements?.trim());
    if (filters.experience === "specified" && !hasExp) return false;
    if (filters.experience === "unspecified" && hasExp) return false;

    if (filters.verification === "not_verified") {
      if (decision !== null) return false;
    } else if (filters.verification !== "all") {
      if (decision?.verification.status !== filters.verification) return false;
    }

    if (filters.freshness === "fresh") {
      if (opportunity.is_stale || decision?.is_stale) return false;
    } else if (filters.freshness === "stale") {
      if (!opportunity.is_stale && !decision?.is_stale) return false;
    } else if (filters.freshness !== "all") {
      if (job.status !== filters.freshness) return false;
    }

    if (needle) {
      const haystack = [
        job.title,
        job.employer_name,
        decision?.employer?.canonical_name ?? "",
        job.location ?? "",
        job.experience_requirements ?? "",
        job.employment_type ?? "",
        job.source_kind,
        opportunity.result.category_rationale,
        ...opportunity.result.why_it_matches,
        ...job.qualifications,
      ]
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(needle)) return false;
    }

    return true;
  });

  const sorted = [...filtered];
  sorted.sort((a, b) => {
    switch (sortBy) {
      case "priority_desc": {
        const pa = a.decision?.priority_score ?? -1;
        const pb = b.decision?.priority_score ?? -1;
        if (pb !== pa) return pb - pa;
        return b.opportunity.composite_score - a.opportunity.composite_score;
      }
      case "relevance_desc":
        return b.opportunity.composite_score - a.opportunity.composite_score;
      case "recent_desc": {
        const ta = parseTimestamp(
          a.opportunity.job.source_published_at ||
            a.opportunity.job.first_seen_at ||
            a.opportunity.evaluated_at,
        );
        const tb = parseTimestamp(
          b.opportunity.job.source_published_at ||
            b.opportunity.job.first_seen_at ||
            b.opportunity.evaluated_at,
        );
        return tb - ta;
      }
      case "verified_desc": {
        const va = parseTimestamp(
          a.decision?.verification.last_verified_at || a.opportunity.job.last_verified_at,
        );
        const vb = parseTimestamp(
          b.decision?.verification.last_verified_at || b.opportunity.job.last_verified_at,
        );
        return vb - va;
      }
      case "title_asc":
        return a.opportunity.job.title.localeCompare(b.opportunity.job.title);
    }
  });

  return sorted;
}

export function isDecisionTriagedCompleteOrDismissed(
  dec: OpportunityDecisionSummary,
): boolean {
  return dec.active_feedback.some(
    (fb) =>
      fb.feedback_type === "already_applied" ||
      fb.feedback_type === "dismiss_recommendation" ||
      fb.feedback_type === "not_interested",
  );
}

export function groupDecisionsForQueue(
  decisions: OpportunityDecisionSummary[],
): ActionQueueGroup[] {
  const immediate: OpportunityDecisionSummary[] = [];
  const investigate: OpportunityDecisionSummary[] = [];
  const monitor: OpportunityDecisionSummary[] = [];
  const triaged: OpportunityDecisionSummary[] = [];
  const excluded: OpportunityDecisionSummary[] = [];

  for (const dec of decisions) {
    if (isDecisionTriagedCompleteOrDismissed(dec)) {
      triaged.push(dec);
      continue;
    }
    if (dec.pursuit_classification === "do_not_pursue") {
      excluded.push(dec);
      continue;
    }
    if (
      dec.recommended_action === "apply" ||
      dec.recommended_action === "prepare_application" ||
      dec.pursuit_classification === "high_priority"
    ) {
      immediate.push(dec);
      continue;
    }
    if (
      dec.recommended_action === "verify_vacancy" ||
      dec.recommended_action === "investigate_employer" ||
      dec.pursuit_classification === "insufficient_information"
    ) {
      investigate.push(dec);
      continue;
    }
    monitor.push(dec);
  }

  const groups: ActionQueueGroup[] = [
    {
      id: "immediate",
      title: "Immediate Attention",
      description:
        "High-priority matches or roles whose recommended next step is preparing/submitting an application.",
      decisions: immediate,
    },
    {
      id: "investigate",
      title: "Verify & Investigate First",
      description:
        "Roles requiring employer identity clarity, intermediary checks, or live vacancy verification before investing application effort.",
      decisions: investigate,
    },
    {
      id: "monitor",
      title: "Strategic, Saved & Explore",
      description:
        "Adjacent/stretch opportunities, lower-urgency roles, or roles saved for monitoring.",
      decisions: monitor,
    },
    {
      id: "triaged",
      title: "Completed or Dismissed by You",
      description:
        "Opportunities you marked as Already Applied, Dismissed, or Not Interested (reversible at any time).",
      decisions: triaged,
    },
    {
      id: "excluded",
      title: "Excluded (Do Not Pursue)",
      description:
        "Roles failing hard constraints or marked Do Not Pursue.",
      decisions: excluded,
    },
  ];

  return groups.filter((g) => g.decisions.length > 0);
}
