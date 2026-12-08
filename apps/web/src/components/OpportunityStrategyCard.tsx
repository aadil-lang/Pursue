"use client";

import { useCallback, useEffect, useState } from "react";
import type {
  CareerDirection,
  CompensationFlexibility,
  ExperienceFlexibility,
  HardConstraintFlags,
  LocationStrategy,
  OpportunityStrategyInput,
  OpportunityStrategyResponse,
  SearchBreadth,
  StrategyVersionResponse,
  TemporarySearchMode,
} from "@pursue/contracts";
import {
  ApiClientError,
  getOpportunityStrategy,
  getStrategyHistory,
  revertTemporaryStrategy,
  updateOpportunityStrategy,
} from "@/lib/api-client";

interface OpportunityStrategyCardProps {
  profileId: string;
  refreshToken: number;
  onStrategyUpdated?: () => void;
  isHostedMode?: boolean;
}

const DEFAULT_HARD_CONSTRAINTS: HardConstraintFlags = {
  enforce_work_arrangement: true,
  enforce_location: true,
  enforce_compensation_floor: false,
  enforce_employment_type: true,
  enforce_mandatory_licenses_or_clearances: true,
};

export function OpportunityStrategyCard({
  profileId,
  refreshToken,
  onStrategyUpdated,
  isHostedMode = false,
}: OpportunityStrategyCardProps) {
  const [strategy, setStrategy] = useState<OpportunityStrategyResponse | null>(null);
  const [history, setHistory] = useState<StrategyVersionResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const [searchBreadth, setSearchBreadth] = useState<SearchBreadth>("balanced");
  const [experienceFlex, setExperienceFlex] = useState<ExperienceFlexibility>("exact");
  const [compFlex, setCompFlex] = useState<CompensationFlexibility>("flexible_range");
  const [compMinOverride, setCompMinOverride] = useState<string>("");
  const [compTargetOverride, setCompTargetOverride] = useState<string>("");
  const [compCurrency, setCompCurrency] = useState<string>("USD");
  const [locationStrategy, setLocationStrategy] =
    useState<LocationStrategy>("remote_or_hybrid");
  const [allowedLocationsText, setAllowedLocationsText] = useState<string>("");
  const [careerDirection, setCareerDirection] =
    useState<CareerDirection>("target_roles_priority");
  const [hardConstraints, setHardConstraints] = useState<HardConstraintFlags>(
    DEFAULT_HARD_CONSTRAINTS,
  );
  const [temporaryMode, setTemporaryMode] = useState<TemporarySearchMode>("none");
  const [tempExpiresAt, setTempExpiresAt] = useState<string>("");
  const [tempReason, setTempReason] = useState<string>("");
  const [changeSummary, setChangeSummary] = useState<string>("");

  const syncForm = useCallback((s: OpportunityStrategyResponse) => {
    setStrategy(s);
    setSearchBreadth(s.search_breadth);
    setExperienceFlex(s.experience_flexibility);
    setCompFlex(s.compensation_flexibility);
    setCompMinOverride(s.compensation_min_override !== null ? String(s.compensation_min_override) : "");
    setCompTargetOverride(
      s.compensation_target_override !== null ? String(s.compensation_target_override) : "",
    );
    setCompCurrency(s.compensation_currency_override ?? "USD");
    setLocationStrategy(s.location_strategy);
    setAllowedLocationsText(s.allowed_locations.join(", "));
    setCareerDirection(s.career_direction);
    setHardConstraints(s.hard_constraints);
    setTemporaryMode(s.temporary_mode);
    setTempExpiresAt(s.temporary_mode_expires_at ?? "");
    setTempReason(s.temporary_mode_reason ?? "");
  }, []);

  const loadStrategy = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      setError(null);
      try {
        const [strat, hist] = await Promise.all([
          getOpportunityStrategy(profileId, signal),
          getStrategyHistory(profileId, signal),
        ]);
        syncForm(strat);
        setHistory(hist.versions);
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiClientError
            ? `${err.message} (${err.code})`
            : "Failed to load Opportunity Strategy.",
        );
      } finally {
        setLoading(false);
      }
    },
    [profileId, syncForm],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadStrategy(controller.signal);
    return () => controller.abort();
  }, [loadStrategy, refreshToken]);

  async function handleSave() {
    setSaving(true);
    setError(null);
    setStatusMessage(null);

    const parsedMin = compMinOverride.trim() ? Number(compMinOverride.trim()) : null;
    const parsedTarget = compTargetOverride.trim() ? Number(compTargetOverride.trim()) : null;
    if ((parsedMin !== null && Number.isNaN(parsedMin)) || (parsedTarget !== null && Number.isNaN(parsedTarget))) {
      setError("Compensation overrides must be valid numbers.");
      setSaving(false);
      return;
    }

    const payload: OpportunityStrategyInput = {
      search_breadth: searchBreadth,
      experience_flexibility: experienceFlex,
      compensation_flexibility: compFlex,
      compensation_min_override: parsedMin,
      compensation_target_override: parsedTarget,
      compensation_currency_override: compCurrency.trim() || null,
      location_strategy: locationStrategy,
      allowed_locations: allowedLocationsText
        .split(",")
        .map((v) => v.trim())
        .filter(Boolean),
      career_direction: careerDirection,
      hard_constraints: hardConstraints,
      temporary_mode: temporaryMode,
      temporary_mode_expires_at:
        temporaryMode !== "none" && tempExpiresAt.trim() ? tempExpiresAt.trim() : null,
      temporary_mode_reason:
        temporaryMode !== "none" && tempReason.trim() ? tempReason.trim() : null,
    };

    try {
      const updated = await updateOpportunityStrategy(profileId, {
        strategy: payload,
        change_summary: changeSummary.trim() || null,
      });
      syncForm(updated);
      setChangeSummary("");
      setStatusMessage(
        `Saved Opportunity Strategy v${updated.version}. Existing job evaluations are now marked stale for re-evaluation.`,
      );
      const hist = await getStrategyHistory(profileId);
      setHistory(hist.versions);
      onStrategyUpdated?.();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to save Opportunity Strategy.",
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleRevertTemporary() {
    setSaving(true);
    setError(null);
    setStatusMessage(null);
    try {
      const reverted = await revertTemporaryStrategy(profileId);
      syncForm(reverted);
      setStatusMessage(
        `Reverted temporary mode and restored previous core strategy (now v${reverted.version}).`,
      );
      const hist = await getStrategyHistory(profileId);
      setHistory(hist.versions);
      onStrategyUpdated?.();
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? `${err.message} (${err.code})`
          : "Failed to revert temporary search mode.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="stack">
      <section className="card" aria-labelledby="strategy-heading">
        <div className="card__header">
          <div>
            <h2 id="strategy-heading" className="card__title">
              Opportunity Strategy &amp; Hard Constraints
            </h2>
            <p className="card__subtitle">
              Control search breadth, flexibility trade-offs, temporary modes, and non-negotiable
              constraints. Changes are versioned{" "}
              {isHostedMode ? "in your workspace" : "locally"} and never alter your underlying
              profile evidence.
            </p>
          </div>
          {strategy && (
            <span className="badge badge--info">Strategy v{strategy.version}</span>
          )}
        </div>

        <div className="stack">
        {loading && <p className="muted">Loading Opportunity Strategy...</p>}

        {error && (
          <div className="alert" role="alert">
            <p className="alert__body">{error}</p>
          </div>
        )}

        {statusMessage && (
          <div className="save-banner" role="status">
            <p>{statusMessage}</p>
          </div>
        )}

        {!loading && strategy && (
          <>
            <div className="excerpt" role="note">
              <strong>Boundaries &amp; Reversibility:</strong> Soft feedback on individual
              opportunities never alters your Hard Constraints below. Turning on a Temporary Search
              Mode snapshots your current permanent settings cleanly so you can revert manually at
              any time or let an ISO-8601 expiration timestamp automatically restore them.
            </div>

            {strategy.temporary_mode !== "none" && (
              <div className="warning-box">
                <p className="warning-box__title">
                  Temporary Search Mode Active: {strategy.temporary_mode.replaceAll("_", " ")}
                </p>
                <p className="muted">
                  Previous permanent strategy settings are preserved safely.
                  {strategy.temporary_mode_expires_at
                    ? ` Auto-restores at ${strategy.temporary_mode_expires_at}.`
                    : " No automatic expiration set."}
                </p>
                <div className="card__actions">
                  <button
                    type="button"
                    className="button button--secondary"
                    onClick={() => void handleRevertTemporary()}
                    disabled={saving}
                  >
                    Revert Temporary Mode Now
                  </button>
                </div>
              </div>
            )}

            <div className="form-grid">
              <label className="field">
                <span className="field__label">Search Breadth</span>
                <select
                  className="input"
                  value={searchBreadth}
                  onChange={(e) => setSearchBreadth(e.target.value as SearchBreadth)}
                >
                  <option value="focused">Focused (high precision)</option>
                  <option value="balanced">Balanced</option>
                  <option value="expanded">Expanded (broader exploration)</option>
                </select>
              </label>

              <label className="field">
                <span className="field__label">Experience &amp; Seniority Flexibility</span>
                <select
                  className="input"
                  value={experienceFlex}
                  onChange={(e) => setExperienceFlex(e.target.value as ExperienceFlexibility)}
                >
                  <option value="exact">Exact target seniority</option>
                  <option value="adjacent_lower">Open to adjacent / step-down roles</option>
                  <option value="entry_or_transition">Open to entry-level or career transition</option>
                </select>
              </label>

              <label className="field">
                <span className="field__label">Compensation Flexibility</span>
                <select
                  className="input"
                  value={compFlex}
                  onChange={(e) => setCompFlex(e.target.value as CompensationFlexibility)}
                >
                  <option value="non_negotiable_min">Strict minimum base floor</option>
                  <option value="flexible_range">Flexible range</option>
                  <option value="wider_exploration">Wider exploration</option>
                </select>
              </label>

              <label className="field">
                <span className="field__label">Location &amp; Work Arrangement Strategy</span>
                <select
                  className="input"
                  value={locationStrategy}
                  onChange={(e) => setLocationStrategy(e.target.value as LocationStrategy)}
                >
                  <option value="remote_only">Remote only</option>
                  <option value="remote_or_hybrid">Remote or Hybrid</option>
                  <option value="open_to_onsite">Open to Onsite</option>
                  <option value="geographic_restricted">Geographic restricted</option>
                </select>
              </label>

              <label className="field">
                <span className="field__label">Career Direction</span>
                <select
                  className="input"
                  value={careerDirection}
                  onChange={(e) => setCareerDirection(e.target.value as CareerDirection)}
                >
                  <option value="target_roles_priority">Target roles priority</option>
                  <option value="include_adjacent_technical">Include adjacent technical roles</option>
                  <option value="explore_transferable">Explore transferable capabilities</option>
                </select>
              </label>

              <label className="field">
                <span className="field__label">Allowed Locations (comma-separated)</span>
                <input
                  className="input"
                  type="text"
                  value={allowedLocationsText}
                  onChange={(e) => setAllowedLocationsText(e.target.value)}
                  placeholder="e.g., Remote US, New York, London"
                />
              </label>

              <label className="field">
                <span className="field__label">Strategy Min Base Override</span>
                <input
                  className="input"
                  type="number"
                  min={0}
                  value={compMinOverride}
                  onChange={(e) => setCompMinOverride(e.target.value)}
                  placeholder="Optional override"
                />
              </label>

              <label className="field">
                <span className="field__label">Strategy Target Base Override</span>
                <input
                  className="input"
                  type="number"
                  min={0}
                  value={compTargetOverride}
                  onChange={(e) => setCompTargetOverride(e.target.value)}
                  placeholder="Optional override"
                />
              </label>
            </div>

            <div className="subform">
              <p className="field__label">
                Hard Constraints (Never Silently Relaxed by Temporary Modes or Feedback)
              </p>
              <div className="checkbox-grid">
                <label className="checkbox-item">
                  <input
                    type="checkbox"
                    checked={hardConstraints.enforce_work_arrangement}
                    onChange={(e) =>
                      setHardConstraints((prev) => ({
                        ...prev,
                        enforce_work_arrangement: e.target.checked,
                      }))
                    }
                  />
                  <span>Enforce remote/hybrid/onsite rule strictly</span>
                </label>
                <label className="checkbox-item">
                  <input
                    type="checkbox"
                    checked={hardConstraints.enforce_location}
                    onChange={(e) =>
                      setHardConstraints((prev) => ({
                        ...prev,
                        enforce_location: e.target.checked,
                      }))
                    }
                  />
                  <span>Enforce allowed geographic locations strictly</span>
                </label>
                <label className="checkbox-item">
                  <input
                    type="checkbox"
                    checked={hardConstraints.enforce_compensation_floor}
                    onChange={(e) =>
                      setHardConstraints((prev) => ({
                        ...prev,
                        enforce_compensation_floor: e.target.checked,
                      }))
                    }
                  />
                  <span>Enforce compensation minimum as hard cutoff</span>
                </label>
                <label className="checkbox-item">
                  <input
                    type="checkbox"
                    checked={hardConstraints.enforce_employment_type}
                    onChange={(e) =>
                      setHardConstraints((prev) => ({
                        ...prev,
                        enforce_employment_type: e.target.checked,
                      }))
                    }
                  />
                  <span>Enforce preferred employment type strictly</span>
                </label>
                <label className="checkbox-item">
                  <input
                    type="checkbox"
                    checked={hardConstraints.enforce_mandatory_licenses_or_clearances}
                    onChange={(e) =>
                      setHardConstraints((prev) => ({
                        ...prev,
                        enforce_mandatory_licenses_or_clearances: e.target.checked,
                      }))
                    }
                  />
                  <span>Require explicit mandatory licenses/clearances</span>
                </label>
              </div>
            </div>

            <div className="subform">
              <p className="field__label">Temporary Search Mode (Optional &amp; Reversible)</p>
              <div className="form-grid">
                <label className="field">
                  <span className="field__label">Mode</span>
                  <select
                    className="input"
                    value={temporaryMode}
                    onChange={(e) => setTemporaryMode(e.target.value as TemporarySearchMode)}
                  >
                    <option value="none">None (Normal Permanent Strategy)</option>
                    <option value="return_to_employment">Return to Employment</option>
                    <option value="stepping_stone">Stepping Stone Role</option>
                    <option value="temporary_broaden">Temporary Broaden</option>
                  </select>
                </label>
                <label className="field">
                  <span className="field__label">Expiration (ISO-8601, optional)</span>
                  <input
                    className="input"
                    type="text"
                    value={tempExpiresAt}
                    onChange={(e) => setTempExpiresAt(e.target.value)}
                    placeholder="e.g., 2027-02-01T00:00:00Z"
                    disabled={temporaryMode === "none"}
                  />
                </label>
                <label className="field field--full">
                  <span className="field__label">Reason / Note</span>
                  <input
                    className="input"
                    type="text"
                    value={tempReason}
                    onChange={(e) => setTempReason(e.target.value)}
                    placeholder="Why you are temporarily shifting flexibility"
                    disabled={temporaryMode === "none"}
                  />
                </label>
              </div>
            </div>

            <div className="form-grid">
              <label className="field field--full">
                <span className="field__label">Change Summary (optional)</span>
                <input
                  className="input"
                  type="text"
                  value={changeSummary}
                  onChange={(e) => setChangeSummary(e.target.value)}
                  placeholder="Describe why you updated this strategy"
                />
              </label>
            </div>

            <div className="card__actions">
              <button
                type="button"
                className="button"
                onClick={() => void handleSave()}
                disabled={saving}
              >
                {saving ? "Saving Strategy..." : "Save Opportunity Strategy"}
              </button>
            </div>
          </>
        )}
        </div>
      </section>

      {history.length > 0 && (
        <section className="card" aria-labelledby="strategy-history-heading">
          <h3 id="strategy-history-heading" className="card__title">
            Strategy Version History
          </h3>
          <div className="stack">
            {history.slice(0, 6).map((v) => (
              <div key={v.version_id} className="evidence-card">
                <div className="evidence-card__top">
                  <strong>Version {v.version}</strong>
                  <span className="muted">{new Date(v.created_at).toLocaleString()}</span>
                </div>
                <p>{v.change_summary}</p>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
