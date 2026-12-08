"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import type {
  AttributeTraceability,
  CandidateProfileData,
  CandidateProfilePatch,
  CareerGoalEntry,
  CertificationEntry,
  DomainCapabilityEntry,
  EducationEntry,
  ProjectEntry,
  SkillEntry,
  TargetRoleEntry,
  WorkExperienceEntry,
} from "@pursue/contracts";
import { ProvenanceBadge } from "@/components/ProvenanceBadge";
import {
  createLocalItemId,
  getSectionProvenanceStatus,
  splitCommaList,
  splitLineList,
} from "@/lib/profile-helpers";

interface ListSectionsProps {
  profile: CandidateProfileData;
  traceability: AttributeTraceability[];
  savingSection: string | null;
  onSavePatch: (
    sectionKey: string,
    patch: CandidateProfilePatch,
    changeReason: string,
  ) => Promise<void>;
}

interface CrudCardProps<T extends { id: string }> {
  title: string;
  subtitle: string;
  emptyMessage: string;
  attributePrefix: string;
  items: T[];
  traceability: AttributeTraceability[];
  isSaving: boolean;
  createBlank: () => T;
  renderSummary: (item: T) => ReactNode;
  renderForm: (draft: T, onChange: (next: T) => void) => ReactNode;
  validateDraft?: (draft: T) => string | null;
  onCommitList: (nextItems: T[], reason: string) => Promise<void>;
}

function ListCrudCard<T extends { id: string }>({
  title,
  subtitle,
  emptyMessage,
  attributePrefix,
  items,
  traceability,
  isSaving,
  createBlank,
  renderSummary,
  renderForm,
  validateDraft,
  onCommitList,
}: CrudCardProps<T>) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [isAdding, setIsAdding] = useState(false);
  const [draft, setDraft] = useState<T | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  const status = getSectionProvenanceStatus(
    attributePrefix,
    items.length > 0,
    traceability,
  );

  const startAdd = () => {
    setLocalError(null);
    setIsAdding(true);
    setEditingId(null);
    setDraft(createBlank());
  };

  const startEdit = (item: T) => {
    setLocalError(null);
    setIsAdding(false);
    setEditingId(item.id);
    setDraft({ ...item });
  };

  const cancelEdit = () => {
    setLocalError(null);
    setIsAdding(false);
    setEditingId(null);
    setDraft(null);
  };

  const handleSaveItem = async (e: FormEvent) => {
    e.preventDefault();
    if (!draft) return;
    if (validateDraft) {
      const validationMsg = validateDraft(draft);
      if (validationMsg) {
        setLocalError(validationMsg);
        return;
      }
    }
    setLocalError(null);

    const nextItems = isAdding
      ? [...items, draft]
      : items.map((existing) => (existing.id === draft.id ? draft : existing));

    await onCommitList(
      nextItems,
      isAdding ? `Added item to ${title}` : `Updated item in ${title}`,
    );
    cancelEdit();
  };

  const handleRemove = async (id: string) => {
    setLocalError(null);
    const nextItems = items.filter((item) => item.id !== id);
    if (editingId === id) {
      cancelEdit();
    }
    await onCommitList(nextItems, `Removed item from ${title}`);
  };

  return (
    <section className="card">
      <div className="card__header">
        <div>
          <h3 className="card__title">{title}</h3>
          <p className="card__subtitle">{subtitle}</p>
        </div>
        <ProvenanceBadge status={status} />
      </div>

      {items.length === 0 && !isAdding && (
        <p className="muted empty-state">{emptyMessage}</p>
      )}

      {items.length > 0 && (
        <ul className="entry-list">
          {items.map((item) => (
            <li key={item.id} className="entry-item">
              <div className="entry-item__body">{renderSummary(item)}</div>
              <div className="entry-item__actions">
                <button
                  type="button"
                  className="button button--secondary button--sm"
                  onClick={() => startEdit(item)}
                  disabled={isSaving}
                >
                  Edit
                </button>
                <button
                  type="button"
                  className="button button--danger button--sm"
                  onClick={() => void handleRemove(item.id)}
                  disabled={isSaving}
                >
                  Remove
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {draft && (
        <form className="subform" onSubmit={(e) => void handleSaveItem(e)}>
          {renderForm(draft, setDraft)}
          {localError && (
            <p className="field-error" role="alert">
              {localError}
            </p>
          )}
          <div className="subform__actions">
            <button type="submit" className="button" disabled={isSaving}>
              {isSaving ? "Saving..." : isAdding ? "Save New Entry" : "Save Changes"}
            </button>
            <button
              type="button"
              className="button button--secondary"
              onClick={cancelEdit}
              disabled={isSaving}
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {!draft && (
        <div className="card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={startAdd}
            disabled={isSaving}
          >
            + Add Entry
          </button>
        </div>
      )}
    </section>
  );
}

export function EducationSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<EducationEntry>
      title="2. Education"
      subtitle="Degrees, bootcamps, coursework, or self-directed study (optional)."
      emptyMessage="No education entries recorded yet — optional."
      attributePrefix="education"
      items={profile.education}
      traceability={traceability}
      isSaving={savingSection === "education"}
      createBlank={() => ({
        id: createLocalItemId(),
        institution: null,
        degree: null,
        field_of_study: null,
        start_date: null,
        end_date: null,
        status: "unknown",
        highlights: [],
      })}
      renderSummary={(item) => (
        <>
          <strong>{item.degree || item.field_of_study || "Education Entry"}</strong>
          {item.institution ? ` — ${item.institution}` : ""}
          <div className="entry-item__meta">
            Status: {item.status}
            {item.start_date || item.end_date
              ? ` | ${item.start_date ?? "?"} to ${item.end_date ?? "present"}`
              : ""}
          </div>
          {item.highlights.length > 0 && (
            <div className="entry-item__meta">{item.highlights.join(" • ")}</div>
          )}
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Institution</span>
            <input
              className="input"
              value={draft.institution ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, institution: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Degree / Program</span>
            <input
              className="input"
              value={draft.degree ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, degree: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Field of Study</span>
            <input
              className="input"
              value={draft.field_of_study ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, field_of_study: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Status</span>
            <select
              className="input"
              value={draft.status}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  status: e.target.value as EducationEntry["status"],
                })
              }
            >
              <option value="unknown">Unknown</option>
              <option value="completed">Completed</option>
              <option value="in_progress">In Progress</option>
              <option value="incomplete">Incomplete</option>
            </select>
          </label>
          <label className="field">
            <span className="field__label">Start Date</span>
            <input
              className="input"
              value={draft.start_date ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, start_date: e.target.value || null })
              }
              placeholder="YYYY-MM"
            />
          </label>
          <label className="field">
            <span className="field__label">End Date</span>
            <input
              className="input"
              value={draft.end_date ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, end_date: e.target.value || null })
              }
              placeholder="YYYY-MM"
            />
          </label>
          <label className="field field--full">
            <span className="field__label">Highlights (one per line)</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.highlights.join("\n")}
              onChange={(e) =>
                setDraft({ ...draft, highlights: splitLineList(e.target.value) })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("education", { education: nextItems }, reason)
      }
    />
  );
}

export function WorkExperienceSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<WorkExperienceEntry>
      title="3. Work Experience"
      subtitle="Employment, internships, freelance, or volunteer work (optional)."
      emptyMessage="No formal work experience recorded — candidates without prior jobs are fully supported."
      attributePrefix="work_experience"
      items={profile.work_experience}
      traceability={traceability}
      isSaving={savingSection === "work_experience"}
      createBlank={() => ({
        id: createLocalItemId(),
        organization: null,
        title: null,
        employment_type: null,
        start_date: null,
        end_date: null,
        is_current: false,
        location: null,
        summary: null,
        achievements: [],
      })}
      renderSummary={(item) => (
        <>
          <strong>{item.title || "Role"}</strong>
          {item.organization ? ` at ${item.organization}` : ""}
          <div className="entry-item__meta">
            {item.start_date ?? "?"} to {item.is_current ? "Present" : (item.end_date ?? "?")}
            {item.location ? ` | ${item.location}` : ""}
          </div>
          {item.summary && <div className="entry-item__meta">{item.summary}</div>}
          {item.achievements.length > 0 && (
            <div className="entry-item__meta">{item.achievements.join(" • ")}</div>
          )}
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Title</span>
            <input
              className="input"
              value={draft.title ?? ""}
              onChange={(e) => setDraft({ ...draft, title: e.target.value || null })}
            />
          </label>
          <label className="field">
            <span className="field__label">Organization</span>
            <input
              className="input"
              value={draft.organization ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, organization: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Employment Type</span>
            <input
              className="input"
              value={draft.employment_type ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, employment_type: e.target.value || null })
              }
              placeholder="full_time, internship, freelance"
            />
          </label>
          <label className="field">
            <span className="field__label">Location</span>
            <input
              className="input"
              value={draft.location ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, location: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Start Date</span>
            <input
              className="input"
              value={draft.start_date ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, start_date: e.target.value || null })
              }
              placeholder="YYYY-MM"
            />
          </label>
          <label className="field">
            <span className="field__label">End Date</span>
            <input
              className="input"
              value={draft.end_date ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, end_date: e.target.value || null })
              }
              disabled={draft.is_current}
              placeholder="YYYY-MM"
            />
          </label>
          <label className="field field--checkbox field--full">
            <input
              type="checkbox"
              checked={draft.is_current}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  is_current: e.target.checked,
                  end_date: e.target.checked ? null : draft.end_date,
                })
              }
            />
            <span>Current role</span>
          </label>
          <label className="field field--full">
            <span className="field__label">Summary</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.summary ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, summary: e.target.value || null })
              }
            />
          </label>
          <label className="field field--full">
            <span className="field__label">Achievements (one per line)</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.achievements.join("\n")}
              onChange={(e) =>
                setDraft({ ...draft, achievements: splitLineList(e.target.value) })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("work_experience", { work_experience: nextItems }, reason)
      }
    />
  );
}

export function SkillsSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<SkillEntry>
      title="4. Skills & Technical Capabilities"
      subtitle="Languages, frameworks, tools, and technical competencies."
      emptyMessage="No skills listed yet."
      attributePrefix="skills"
      items={profile.skills}
      traceability={traceability}
      isSaving={savingSection === "skills"}
      createBlank={() => ({
        id: createLocalItemId(),
        name: "",
        category: null,
        proficiency: "unknown",
        years_used: null,
      })}
      validateDraft={(draft) =>
        draft.name.trim() ? null : "Skill name is required."
      }
      renderSummary={(item) => (
        <>
          <strong>{item.name}</strong>
          <div className="entry-item__meta">
            Proficiency: {item.proficiency}
            {item.category ? ` | Category: ${item.category}` : ""}
            {item.years_used !== null ? ` | ${item.years_used} yrs` : ""}
          </div>
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Skill Name *</span>
            <input
              className="input"
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              placeholder="e.g. Python, SQLCipher, React"
            />
          </label>
          <label className="field">
            <span className="field__label">Category</span>
            <input
              className="input"
              value={draft.category ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, category: e.target.value || null })
              }
              placeholder="language, framework, tooling"
            />
          </label>
          <label className="field">
            <span className="field__label">Proficiency</span>
            <select
              className="input"
              value={draft.proficiency}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  proficiency: e.target.value as SkillEntry["proficiency"],
                })
              }
            >
              <option value="unknown">Unknown</option>
              <option value="beginner">Beginner</option>
              <option value="intermediate">Intermediate</option>
              <option value="advanced">Advanced</option>
              <option value="expert">Expert</option>
            </select>
          </label>
          <label className="field">
            <span className="field__label">Years Used</span>
            <input
              className="input"
              type="number"
              min="0"
              step="0.5"
              value={draft.years_used !== null ? String(draft.years_used) : ""}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  years_used: e.target.value.trim()
                    ? Number(e.target.value)
                    : null,
                })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("skills", { skills: nextItems }, reason)
      }
    />
  );
}

export function DomainCapabilitiesSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<DomainCapabilityEntry>
      title="5. Domain Knowledge & Transferable Capabilities"
      subtitle="Industry familiarity, problem domains, and cross-functional strengths."
      emptyMessage="No domain knowledge or transferable capabilities added yet."
      attributePrefix="domain_capabilities"
      items={profile.domain_capabilities}
      traceability={traceability}
      isSaving={savingSection === "domain_capabilities"}
      createBlank={() => ({
        id: createLocalItemId(),
        name: "",
        kind: "transferable_capability",
        context: null,
        notes: null,
      })}
      validateDraft={(draft) =>
        draft.name.trim() ? null : "Capability name is required."
      }
      renderSummary={(item) => (
        <>
          <strong>{item.name}</strong> ({item.kind.replace("_", " ")})
          {item.context && <div className="entry-item__meta">{item.context}</div>}
          {item.notes && <div className="entry-item__meta">{item.notes}</div>}
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Capability / Domain Name *</span>
            <input
              className="input"
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              placeholder="e.g. FinTech Compliance, Incident Triage"
            />
          </label>
          <label className="field">
            <span className="field__label">Type</span>
            <select
              className="input"
              value={draft.kind}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  kind: e.target.value as DomainCapabilityEntry["kind"],
                })
              }
            >
              <option value="transferable_capability">
                Transferable Capability
              </option>
              <option value="domain_knowledge">Domain Knowledge</option>
            </select>
          </label>
          <label className="field field--full">
            <span className="field__label">Context</span>
            <input
              className="input"
              value={draft.context ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, context: e.target.value || null })
              }
            />
          </label>
          <label className="field field--full">
            <span className="field__label">Notes</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.notes ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, notes: e.target.value || null })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch(
          "domain_capabilities",
          { domain_capabilities: nextItems },
          reason,
        )
      }
    />
  );
}

export function ProjectsSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<ProjectEntry>
      title="6. Projects & Achievements"
      subtitle="Personal, academic, open-source, or workplace projects."
      emptyMessage="No projects recorded yet."
      attributePrefix="projects"
      items={profile.projects}
      traceability={traceability}
      isSaving={savingSection === "projects"}
      createBlank={() => ({
        id: createLocalItemId(),
        title: "",
        role: null,
        organization_or_context: null,
        summary: null,
        outcomes: [],
        technologies: [],
        start_date: null,
        end_date: null,
      })}
      validateDraft={(draft) =>
        draft.title.trim() ? null : "Project title is required."
      }
      renderSummary={(item) => (
        <>
          <strong>{item.title}</strong>
          {item.role ? ` (${item.role})` : ""}
          {item.summary && <div className="entry-item__meta">{item.summary}</div>}
          {item.technologies.length > 0 && (
            <div className="entry-item__meta">
              Tech: {item.technologies.join(", ")}
            </div>
          )}
          {item.outcomes.length > 0 && (
            <div className="entry-item__meta">
              Outcomes: {item.outcomes.join(" • ")}
            </div>
          )}
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Project Title *</span>
            <input
              className="input"
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </label>
          <label className="field">
            <span className="field__label">Role</span>
            <input
              className="input"
              value={draft.role ?? ""}
              onChange={(e) => setDraft({ ...draft, role: e.target.value || null })}
            />
          </label>
          <label className="field">
            <span className="field__label">Context / Organization</span>
            <input
              className="input"
              value={draft.organization_or_context ?? ""}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  organization_or_context: e.target.value || null,
                })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Technologies (comma-separated)</span>
            <input
              className="input"
              value={draft.technologies.join(", ")}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  technologies: splitCommaList(e.target.value),
                })
              }
            />
          </label>
          <label className="field field--full">
            <span className="field__label">Summary</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.summary ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, summary: e.target.value || null })
              }
            />
          </label>
          <label className="field field--full">
            <span className="field__label">Outcomes (one per line)</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.outcomes.join("\n")}
              onChange={(e) =>
                setDraft({ ...draft, outcomes: splitLineList(e.target.value) })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("projects", { projects: nextItems }, reason)
      }
    />
  );
}

export function CertificationsSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<CertificationEntry>
      title="7. Certifications"
      subtitle="Licenses, certifications, and verified credentials (optional)."
      emptyMessage="No certifications added yet."
      attributePrefix="certifications"
      items={profile.certifications}
      traceability={traceability}
      isSaving={savingSection === "certifications"}
      createBlank={() => ({
        id: createLocalItemId(),
        name: "",
        issuer: null,
        issued_date: null,
        expiry_date: null,
        credential_ref: null,
      })}
      validateDraft={(draft) =>
        draft.name.trim() ? null : "Certification name is required."
      }
      renderSummary={(item) => (
        <>
          <strong>{item.name}</strong>
          {item.issuer ? ` — ${item.issuer}` : ""}
          <div className="entry-item__meta">
            {item.issued_date ? `Issued: ${item.issued_date}` : "Issued date unknown"}
            {item.expiry_date ? ` | Expires: ${item.expiry_date}` : ""}
          </div>
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Certification Name *</span>
            <input
              className="input"
              value={draft.name}
              onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            />
          </label>
          <label className="field">
            <span className="field__label">Issuer</span>
            <input
              className="input"
              value={draft.issuer ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, issuer: e.target.value || null })
              }
            />
          </label>
          <label className="field">
            <span className="field__label">Issued Date</span>
            <input
              className="input"
              value={draft.issued_date ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, issued_date: e.target.value || null })
              }
              placeholder="YYYY-MM"
            />
          </label>
          <label className="field">
            <span className="field__label">Credential Reference</span>
            <input
              className="input"
              value={draft.credential_ref ?? ""}
              onChange={(e) =>
                setDraft({ ...draft, credential_ref: e.target.value || null })
              }
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("certifications", { certifications: nextItems }, reason)
      }
    />
  );
}

export function TargetRolesSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  const [interestsRaw, setInterestsRaw] = useState(
    profile.career_interests.join(", "),
  );

  useEffect(() => {
    setInterestsRaw(profile.career_interests.join(", "));
  }, [profile.career_interests]);

  const handleSaveInterests = async (e: FormEvent) => {
    e.preventDefault();
    const nextInterests = splitCommaList(interestsRaw);
    if (
      JSON.stringify(nextInterests) === JSON.stringify(profile.career_interests)
    ) {
      return;
    }
    await onSavePatch(
      "career_interests",
      { career_interests: nextInterests },
      "Updated career interests",
    );
  };

  return (
    <div className="stack-tight">
      <ListCrudCard<TargetRoleEntry>
        title="8. Target Roles & Career Interests"
        subtitle="Roles you want to pursue and broad areas of interest."
        emptyMessage="No target roles specified yet."
        attributePrefix="target_roles"
        items={profile.target_roles}
        traceability={traceability}
        isSaving={savingSection === "target_roles"}
        createBlank={() => ({
          id: createLocalItemId(),
          title: "",
          priority: "primary",
          rationale: null,
        })}
        validateDraft={(draft) =>
          draft.title.trim() ? null : "Role title is required."
        }
        renderSummary={(item) => (
          <>
            <strong>{item.title}</strong> ({item.priority})
            {item.rationale && (
              <div className="entry-item__meta">{item.rationale}</div>
            )}
          </>
        )}
        renderForm={(draft, setDraft) => (
          <div className="form-grid">
            <label className="field">
              <span className="field__label">Target Role Title *</span>
              <input
                className="input"
                value={draft.title}
                onChange={(e) => setDraft({ ...draft, title: e.target.value })}
              />
            </label>
            <label className="field">
              <span className="field__label">Priority</span>
              <select
                className="input"
                value={draft.priority}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    priority: e.target.value as TargetRoleEntry["priority"],
                  })
                }
              >
                <option value="primary">Primary</option>
                <option value="secondary">Secondary</option>
                <option value="exploratory">Exploratory</option>
              </select>
            </label>
            <label className="field field--full">
              <span className="field__label">Rationale</span>
              <input
                className="input"
                value={draft.rationale ?? ""}
                onChange={(e) =>
                  setDraft({ ...draft, rationale: e.target.value || null })
                }
              />
            </label>
          </div>
        )}
        onCommitList={(nextItems, reason) =>
          onSavePatch("target_roles", { target_roles: nextItems }, reason)
        }
      />

      <form className="card" onSubmit={(e) => void handleSaveInterests(e)}>
        <div className="card__header">
          <div>
            <h3 className="card__title">Career Interests</h3>
            <p className="card__subtitle">
              Domains, themes, or problem spaces you want prioritized.
            </p>
          </div>
        </div>
        <div className="form-grid">
          <label className="field field--full">
            <span className="field__label">
              Career Interests (comma-separated)
            </span>
            <input
              className="input"
              value={interestsRaw}
              onChange={(e) => setInterestsRaw(e.target.value)}
              placeholder="e.g. Local-first tools, Developer platforms, Applied ML"
            />
          </label>
        </div>
        <div className="card__actions">
          <button
            type="submit"
            className="button button--secondary"
            disabled={savingSection === "career_interests"}
          >
            {savingSection === "career_interests"
              ? "Saving..."
              : "Save Career Interests"}
          </button>
        </div>
      </form>
    </div>
  );
}

export function CareerGoalsSectionCard({
  profile,
  traceability,
  savingSection,
  onSavePatch,
}: ListSectionsProps) {
  return (
    <ListCrudCard<CareerGoalEntry>
      title="11. Career Goals"
      subtitle="Short-, medium-, and long-term career objectives."
      emptyMessage="No career goals added yet."
      attributePrefix="career_goals"
      items={profile.career_goals}
      traceability={traceability}
      isSaving={savingSection === "career_goals"}
      createBlank={() => ({
        id: createLocalItemId(),
        horizon: "short_term",
        description: "",
      })}
      validateDraft={(draft) =>
        draft.description.trim() ? null : "Goal description is required."
      }
      renderSummary={(item) => (
        <>
          <strong>{item.horizon.replace("_", " ")}</strong>: {item.description}
        </>
      )}
      renderForm={(draft, setDraft) => (
        <div className="form-grid">
          <label className="field">
            <span className="field__label">Horizon</span>
            <select
              className="input"
              value={draft.horizon}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  horizon: e.target.value as CareerGoalEntry["horizon"],
                })
              }
            >
              <option value="short_term">Short Term</option>
              <option value="medium_term">Medium Term</option>
              <option value="long_term">Long Term</option>
              <option value="unspecified">Unspecified</option>
            </select>
          </label>
          <label className="field field--full">
            <span className="field__label">Goal Description *</span>
            <textarea
              className="input textarea"
              rows={2}
              value={draft.description}
              onChange={(e) => setDraft({ ...draft, description: e.target.value })}
            />
          </label>
        </div>
      )}
      onCommitList={(nextItems, reason) =>
        onSavePatch("career_goals", { career_goals: nextItems }, reason)
      }
    />
  );
}
