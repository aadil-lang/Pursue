"use client";

import { useEffect, useState, type FormEvent } from "react";
import type {
  AttributeTraceability,
  AvailabilityConstraints,
  CandidateProfileData,
  CandidateProfilePatch,
  CompensationExpectations,
  EmploymentPreferences,
  ProfessionalIdentity,
} from "@pursue/contracts";
import { ProvenanceBadge } from "@/components/ProvenanceBadge";
import {
  getSectionProvenanceStatus,
  hasAvailabilityData,
  hasCompensationData,
  hasIdentityData,
  hasPreferencesData,
  splitCommaList,
  splitLineList,
} from "@/lib/profile-helpers";

interface ScalarSectionsProps {
  profile: CandidateProfileData;
  traceability: AttributeTraceability[];
  savingSection: string | null;
  onSavePatch: (
    sectionKey: string,
    patch: CandidateProfilePatch,
    changeReason: string,
  ) => Promise<void>;
  isHostedMode?: boolean;
}

function nullableBooleanToSelect(val: boolean | null): string {
  if (val === true) return "yes";
  if (val === false) return "no";
  return "unknown";
}

function selectToNullableBoolean(val: string): boolean | null {
  if (val === "yes") return true;
  if (val === "no") return false;
  return null;
}

function parseOptionalNumber(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
}

export function IdentitySectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ScalarSectionsProps) {
  const id = profile.identity;
  const [headline, setHeadline] = useState(id.headline ?? "");
  const [currentTitle, setCurrentTitle] = useState(id.current_title ?? "");
  const [seniorityLevel, setSeniorityLevel] = useState(id.seniority_level ?? "");
  const [yearsOfExp, setYearsOfExp] = useState(
    id.years_of_experience !== null ? String(id.years_of_experience) : "",
  );
  const [hasWorkExp, setHasWorkExp] = useState(
    nullableBooleanToSelect(id.has_formal_work_experience),
  );
  const [summary, setSummary] = useState(id.summary ?? "");

  useEffect(() => {
    setHeadline(id.headline ?? "");
    setCurrentTitle(id.current_title ?? "");
    setSeniorityLevel(id.seniority_level ?? "");
    setYearsOfExp(
      id.years_of_experience !== null ? String(id.years_of_experience) : "",
    );
    setHasWorkExp(nullableBooleanToSelect(id.has_formal_work_experience));
    setSummary(id.summary ?? "");
  }, [id]);

  const status = getSectionProvenanceStatus(
    "identity",
    hasIdentityData(profile),
    traceability,
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const diff: Partial<ProfessionalIdentity> = {};
    const nextHeadline = headline.trim() || null;
    const nextTitle = currentTitle.trim() || null;
    const nextSeniority = seniorityLevel.trim() || null;
    const nextYears = parseOptionalNumber(yearsOfExp);
    const nextHasWork = selectToNullableBoolean(hasWorkExp);
    const nextSummary = summary.trim() || null;

    if (nextHeadline !== id.headline) diff.headline = nextHeadline;
    if (nextTitle !== id.current_title) diff.current_title = nextTitle;
    if (nextSeniority !== id.seniority_level) diff.seniority_level = nextSeniority;
    if (nextYears !== id.years_of_experience) diff.years_of_experience = nextYears;
    if (nextHasWork !== id.has_formal_work_experience) {
      diff.has_formal_work_experience = nextHasWork;
    }
    if (nextSummary !== id.summary) diff.summary = nextSummary;

    if (Object.keys(diff).length === 0) return;

    await onSavePatch(
      "identity",
      { identity: diff },
      "Updated professional identity details",
    );
  };

  const isSaving = savingSection === "identity";

  return (
    <form className="card" onSubmit={(e) => void handleSubmit(e)}>
      <div className="card__header">
        <div>
          <h3 className="card__title">1. Professional Identity &amp; Summary</h3>
          <p className="card__subtitle">
            Optional positioning; candidates without formal work experience are fully supported.
          </p>
        </div>
        <ProvenanceBadge status={status} />
      </div>

      <div className="form-grid">
        <label className="field">
          <span className="field__label">Headline</span>
          <input
            className="input"
            type="text"
            value={headline}
            onChange={(e) => setHeadline(e.target.value)}
            placeholder="Unknown / not provided"
          />
        </label>
        <label className="field">
          <span className="field__label">Current or Recent Title</span>
          <input
            className="input"
            type="text"
            value={currentTitle}
            onChange={(e) => setCurrentTitle(e.target.value)}
            placeholder="Unknown / not applicable"
          />
        </label>
        <label className="field">
          <span className="field__label">Seniority Level</span>
          <input
            className="input"
            type="text"
            value={seniorityLevel}
            onChange={(e) => setSeniorityLevel(e.target.value)}
            placeholder="e.g. Entry, Mid, Senior, Career Switcher"
          />
        </label>
        <label className="field">
          <span className="field__label">Years of Experience</span>
          <input
            className="input"
            type="number"
            min="0"
            step="0.5"
            value={yearsOfExp}
            onChange={(e) => setYearsOfExp(e.target.value)}
            placeholder="Unknown"
          />
        </label>
        <label className="field">
          <span className="field__label">Formal Work Experience</span>
          <select
            className="input"
            value={hasWorkExp}
            onChange={(e) => setHasWorkExp(e.target.value)}
          >
            <option value="unknown">Unknown / Unspecified</option>
            <option value="yes">Yes</option>
            <option value="no">No formal work experience yet</option>
          </select>
        </label>
        <label className="field field--full">
          <span className="field__label">Summary</span>
          <textarea
            className="input textarea"
            rows={3}
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            placeholder="Unknown / not provided"
          />
        </label>
      </div>

      <div className="card__actions">
        <button type="submit" className="button" disabled={isSaving}>
          {isSaving ? "Saving..." : "Save Identity"}
        </button>
      </div>
    </form>
  );
}

export function PreferencesSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ScalarSectionsProps) {
  const pref = profile.preferences;
  const [remotePref, setRemotePref] = useState(pref.remote_preference);
  const [relocate, setRelocate] = useState(
    nullableBooleanToSelect(pref.willing_to_relocate),
  );
  const [locations, setLocations] = useState(pref.preferred_locations.join(", "));
  const [empTypes, setEmpTypes] = useState(pref.employment_types.join(", "));
  const [authorizations, setAuthorizations] = useState(
    pref.work_authorizations.join(", "),
  );

  useEffect(() => {
    setRemotePref(pref.remote_preference);
    setRelocate(nullableBooleanToSelect(pref.willing_to_relocate));
    setLocations(pref.preferred_locations.join(", "));
    setEmpTypes(pref.employment_types.join(", "));
    setAuthorizations(pref.work_authorizations.join(", "));
  }, [pref]);

  const status = getSectionProvenanceStatus(
    "preferences",
    hasPreferencesData(profile),
    traceability,
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const diff: Partial<EmploymentPreferences> = {};
    const nextLocations = splitCommaList(locations);
    const nextTypes = splitCommaList(empTypes);
    const nextAuths = splitCommaList(authorizations);
    const nextRelocate = selectToNullableBoolean(relocate);

    if (remotePref !== pref.remote_preference) diff.remote_preference = remotePref;
    if (nextRelocate !== pref.willing_to_relocate) {
      diff.willing_to_relocate = nextRelocate;
    }
    if (JSON.stringify(nextLocations) !== JSON.stringify(pref.preferred_locations)) {
      diff.preferred_locations = nextLocations;
    }
    if (JSON.stringify(nextTypes) !== JSON.stringify(pref.employment_types)) {
      diff.employment_types = nextTypes;
    }
    if (JSON.stringify(nextAuths) !== JSON.stringify(pref.work_authorizations)) {
      diff.work_authorizations = nextAuths;
    }

    if (Object.keys(diff).length === 0) return;

    await onSavePatch(
      "preferences",
      { preferences: diff },
      "Updated location and employment preferences",
    );
  };

  const isSaving = savingSection === "preferences";

  return (
    <form className="card" onSubmit={(e) => void handleSubmit(e)}>
      <div className="card__header">
        <div>
          <h3 className="card__title">9. Location &amp; Employment Preferences</h3>
          <p className="card__subtitle">
            Remote work posture, preferred locations, employment types, and work authorization.
          </p>
        </div>
        <ProvenanceBadge status={status} />
      </div>

      <div className="form-grid">
        <label className="field">
          <span className="field__label">Remote Preference</span>
          <select
            className="input"
            value={remotePref}
            onChange={(e) =>
              setRemotePref(
                e.target.value as EmploymentPreferences["remote_preference"],
              )
            }
          >
            <option value="unknown">Unknown / Unspecified</option>
            <option value="remote_only">Remote Only</option>
            <option value="hybrid">Hybrid</option>
            <option value="onsite">On-site</option>
            <option value="flexible">Flexible</option>
          </select>
        </label>
        <label className="field">
          <span className="field__label">Willing to Relocate</span>
          <select
            className="input"
            value={relocate}
            onChange={(e) => setRelocate(e.target.value)}
          >
            <option value="unknown">Unknown / Unspecified</option>
            <option value="yes">Yes</option>
            <option value="no">No</option>
          </select>
        </label>
        <label className="field field--full">
          <span className="field__label">Preferred Locations (comma-separated)</span>
          <input
            className="input"
            type="text"
            value={locations}
            onChange={(e) => setLocations(e.target.value)}
            placeholder="e.g. Bengaluru, Remote (India), London"
          />
        </label>
        <label className="field">
          <span className="field__label">Employment Types (comma-separated)</span>
          <input
            className="input"
            type="text"
            value={empTypes}
            onChange={(e) => setEmpTypes(e.target.value)}
            placeholder="e.g. full_time, contract, internship"
          />
        </label>
        <label className="field">
          <span className="field__label">Work Authorizations (comma-separated)</span>
          <input
            className="input"
            type="text"
            value={authorizations}
            onChange={(e) => setAuthorizations(e.target.value)}
            placeholder="e.g. India, EU Blue Card"
          />
        </label>
      </div>

      <div className="card__actions">
        <button type="submit" className="button" disabled={isSaving}>
          {isSaving ? "Saving..." : "Save Preferences"}
        </button>
      </div>
    </form>
  );
}

export function CompensationSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
  isHostedMode = false,
}: ScalarSectionsProps) {
  const comp = profile.compensation;
  const [currency, setCurrency] = useState(comp.currency ?? "");
  const [minAmount, setMinAmount] = useState(
    comp.min_amount !== null ? String(comp.min_amount) : "",
  );
  const [maxAmount, setMaxAmount] = useState(
    comp.max_amount !== null ? String(comp.max_amount) : "",
  );
  const [period, setPeriod] = useState(comp.period);
  const [equity, setEquity] = useState(comp.equity_preference ?? "");
  const [notes, setNotes] = useState(comp.notes ?? "");

  useEffect(() => {
    setCurrency(comp.currency ?? "");
    setMinAmount(comp.min_amount !== null ? String(comp.min_amount) : "");
    setMaxAmount(comp.max_amount !== null ? String(comp.max_amount) : "");
    setPeriod(comp.period);
    setEquity(comp.equity_preference ?? "");
    setNotes(comp.notes ?? "");
  }, [comp]);

  const status = getSectionProvenanceStatus(
    "compensation",
    hasCompensationData(profile),
    traceability,
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const diff: Partial<CompensationExpectations> = {};
    const nextCurrency = currency.trim() || null;
    const nextMin = parseOptionalNumber(minAmount);
    const nextMax = parseOptionalNumber(maxAmount);
    const nextEquity = equity.trim() || null;
    const nextNotes = notes.trim() || null;

    if (nextCurrency !== comp.currency) diff.currency = nextCurrency;
    if (nextMin !== comp.min_amount) diff.min_amount = nextMin;
    if (nextMax !== comp.max_amount) diff.max_amount = nextMax;
    if (period !== comp.period) diff.period = period;
    if (nextEquity !== comp.equity_preference) diff.equity_preference = nextEquity;
    if (nextNotes !== comp.notes) diff.notes = nextNotes;

    if (Object.keys(diff).length === 0) return;

    await onSavePatch(
      "compensation",
      { compensation: diff },
      "Updated compensation expectations",
    );
  };

  const isSaving = savingSection === "compensation";

  return (
    <form className="card" onSubmit={(e) => void handleSubmit(e)}>
      <div className="card__header">
        <div>
          <h3 className="card__title">10. Compensation Expectations</h3>
          <p className="card__subtitle">
            {isHostedMode
              ? "Stored in encrypted PostgreSQL storage protected by per-candidate envelope encryption; never logged."
              : "Stored strictly in your encrypted local SQLCipher database; never logged."}
          </p>
        </div>
        <ProvenanceBadge status={status} />
      </div>

      <div className="form-grid">
        <label className="field">
          <span className="field__label">Currency</span>
          <input
            className="input"
            type="text"
            value={currency}
            onChange={(e) => setCurrency(e.target.value)}
            placeholder="e.g. USD, INR, EUR"
          />
        </label>
        <label className="field">
          <span className="field__label">Period</span>
          <select
            className="input"
            value={period}
            onChange={(e) =>
              setPeriod(e.target.value as CompensationExpectations["period"])
            }
          >
            <option value="unknown">Unknown / Unspecified</option>
            <option value="annual">Annual</option>
            <option value="monthly">Monthly</option>
            <option value="hourly">Hourly</option>
          </select>
        </label>
        <label className="field">
          <span className="field__label">Minimum Target</span>
          <input
            className="input"
            type="number"
            min="0"
            step="100"
            value={minAmount}
            onChange={(e) => setMinAmount(e.target.value)}
            placeholder="Unknown"
          />
        </label>
        <label className="field">
          <span className="field__label">Maximum Target</span>
          <input
            className="input"
            type="number"
            min="0"
            step="100"
            value={maxAmount}
            onChange={(e) => setMaxAmount(e.target.value)}
            placeholder="Unknown"
          />
        </label>
        <label className="field">
          <span className="field__label">Equity Preference</span>
          <input
            className="input"
            type="text"
            value={equity}
            onChange={(e) => setEquity(e.target.value)}
            placeholder="Unknown / not specified"
          />
        </label>
        <label className="field">
          <span className="field__label">Notes</span>
          <input
            className="input"
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Optional context"
          />
        </label>
      </div>

      <div className="card__actions">
        <button type="submit" className="button" disabled={isSaving}>
          {isSaving ? "Saving..." : "Save Compensation"}
        </button>
      </div>
    </form>
  );
}

export function AvailabilitySectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ScalarSectionsProps) {
  const avail = profile.availability;
  const [availStatus, setAvailStatus] = useState(avail.availability_status);
  const [earliestStart, setEarliestStart] = useState(
    avail.earliest_start_date ?? "",
  );
  const [noticeDays, setNoticeDays] = useState(
    avail.notice_period_days !== null ? String(avail.notice_period_days) : "",
  );
  const [weeklyHours, setWeeklyHours] = useState(
    avail.weekly_hours_limit !== null ? String(avail.weekly_hours_limit) : "",
  );
  const [constraints, setConstraints] = useState(avail.constraints.join("\n"));

  useEffect(() => {
    setAvailStatus(avail.availability_status);
    setEarliestStart(avail.earliest_start_date ?? "");
    setNoticeDays(
      avail.notice_period_days !== null ? String(avail.notice_period_days) : "",
    );
    setWeeklyHours(
      avail.weekly_hours_limit !== null ? String(avail.weekly_hours_limit) : "",
    );
    setConstraints(avail.constraints.join("\n"));
  }, [avail]);

  const status = getSectionProvenanceStatus(
    "availability",
    hasAvailabilityData(profile),
    traceability,
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const diff: Partial<AvailabilityConstraints> = {};
    const nextStart = earliestStart.trim() || null;
    const nextNotice = noticeDays.trim() ? Number.parseInt(noticeDays.trim(), 10) : null;
    const nextHours = weeklyHours.trim()
      ? Number.parseInt(weeklyHours.trim(), 10)
      : null;
    const nextConstraints = splitLineList(constraints);

    if (availStatus !== avail.availability_status) {
      diff.availability_status = availStatus;
    }
    if (nextStart !== avail.earliest_start_date) {
      diff.earliest_start_date = nextStart;
    }
    if (
      (nextNotice === null || Number.isFinite(nextNotice)) &&
      nextNotice !== avail.notice_period_days
    ) {
      diff.notice_period_days = nextNotice;
    }
    if (
      (nextHours === null || Number.isFinite(nextHours)) &&
      nextHours !== avail.weekly_hours_limit
    ) {
      diff.weekly_hours_limit = nextHours;
    }
    if (JSON.stringify(nextConstraints) !== JSON.stringify(avail.constraints)) {
      diff.constraints = nextConstraints;
    }

    if (Object.keys(diff).length === 0) return;

    await onSavePatch(
      "availability",
      { availability: diff },
      "Updated availability and constraints",
    );
  };

  const isSaving = savingSection === "availability";

  return (
    <form className="card" onSubmit={(e) => void handleSubmit(e)}>
      <div className="card__header">
        <div>
          <h3 className="card__title">12. Availability &amp; Constraints</h3>
          <p className="card__subtitle">
            Notice period, start timing, hour limits, and practical constraints.
          </p>
        </div>
        <ProvenanceBadge status={status} />
      </div>

      <div className="form-grid">
        <label className="field">
          <span className="field__label">Availability Status</span>
          <select
            className="input"
            value={availStatus}
            onChange={(e) =>
              setAvailStatus(
                e.target.value as AvailabilityConstraints["availability_status"],
              )
            }
          >
            <option value="unknown">Unknown / Unspecified</option>
            <option value="immediate">Immediate</option>
            <option value="notice_period">Notice Period</option>
            <option value="specific_date">Specific Start Date</option>
            <option value="passive">Passively Exploring</option>
          </select>
        </label>
        <label className="field">
          <span className="field__label">Earliest Start Date</span>
          <input
            className="input"
            type="text"
            value={earliestStart}
            onChange={(e) => setEarliestStart(e.target.value)}
            placeholder="YYYY-MM-DD or unknown"
          />
        </label>
        <label className="field">
          <span className="field__label">Notice Period (days)</span>
          <input
            className="input"
            type="number"
            min="0"
            value={noticeDays}
            onChange={(e) => setNoticeDays(e.target.value)}
            placeholder="Unknown"
          />
        </label>
        <label className="field">
          <span className="field__label">Weekly Hours Limit</span>
          <input
            className="input"
            type="number"
            min="1"
            max="168"
            value={weeklyHours}
            onChange={(e) => setWeeklyHours(e.target.value)}
            placeholder="e.g. 40"
          />
        </label>
        <label className="field field--full">
          <span className="field__label">Constraints (one per line)</span>
          <textarea
            className="input textarea"
            rows={2}
            value={constraints}
            onChange={(e) => setConstraints(e.target.value)}
            placeholder="e.g. No overnight travel&#10;Requires async-friendly schedule"
          />
        </label>
      </div>

      <div className="card__actions">
        <button type="submit" className="button" disabled={isSaving}>
          {isSaving ? "Saving..." : "Save Availability"}
        </button>
      </div>
    </form>
  );
}
