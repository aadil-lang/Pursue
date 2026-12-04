"""Candidate Intelligence Engine domain models, provenance rules, and service."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError

logger = logging.getLogger("pursue_api.domain.candidate")

SourceType = Literal[
    "resume",
    "user_provided",
    "user_confirmed",
    "external_document",
    "ai_inferred",
]
VerificationStatus = Literal["unverified", "confirmed", "disputed", "rejected"]
ReviewDecision = Literal["confirmed", "disputed", "rejected"]


class ProfessionalIdentity(BaseModel):
    """Candidate professional identity and high-level positioning."""

    model_config = ConfigDict(extra="forbid")

    headline: str | None = None
    summary: str | None = None
    current_title: str | None = None
    years_of_experience: float | None = Field(default=None, ge=0.0)
    seniority_level: str | None = None
    has_formal_work_experience: bool | None = None


class EducationEntry(BaseModel):
    """Formal or informal education item."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    institution: str | None = None
    degree: str | None = None
    field_of_study: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    status: Literal["completed", "in_progress", "incomplete", "unknown"] = "unknown"
    highlights: list[str] = Field(default_factory=list)


class WorkExperienceEntry(BaseModel):
    """Formal or self-directed work experience entry."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    organization: str | None = None
    title: str | None = None
    employment_type: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    is_current: bool = False
    location: str | None = None
    summary: str | None = None
    achievements: list[str] = Field(default_factory=list)


class SkillEntry(BaseModel):
    """Technical or professional skill capability."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    name: str = Field(min_length=1)
    category: str | None = None
    proficiency: Literal[
        "beginner", "intermediate", "advanced", "expert", "unknown"
    ] = "unknown"
    years_used: float | None = Field(default=None, ge=0.0)


class DomainCapabilityEntry(BaseModel):
    """Domain knowledge or transferable capability."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    name: str = Field(min_length=1)
    kind: Literal["domain_knowledge", "transferable_capability"] = (
        "transferable_capability"
    )
    context: str | None = None
    notes: str | None = None


class ProjectEntry(BaseModel):
    """Project or achievement (academic, open-source, personal, or professional)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    title: str = Field(min_length=1)
    role: str | None = None
    organization_or_context: str | None = None
    summary: str | None = None
    outcomes: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    start_date: str | None = None
    end_date: str | None = None


class CertificationEntry(BaseModel):
    """Certification, license, or credential."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    name: str = Field(min_length=1)
    issuer: str | None = None
    issued_date: str | None = None
    expiry_date: str | None = None
    credential_ref: str | None = None


class TargetRoleEntry(BaseModel):
    """Target career role or direction."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    title: str = Field(min_length=1)
    priority: Literal["primary", "secondary", "exploratory"] = "primary"
    rationale: str | None = None


class EmploymentPreferences(BaseModel):
    """Location, remote, and employment-type preferences."""

    model_config = ConfigDict(extra="forbid")

    preferred_locations: list[str] = Field(default_factory=list)
    remote_preference: Literal[
        "remote_only", "hybrid", "onsite", "flexible", "unknown"
    ] = "unknown"
    willing_to_relocate: bool | None = None
    employment_types: list[str] = Field(default_factory=list)
    work_authorizations: list[str] = Field(default_factory=list)


class CompensationExpectations(BaseModel):
    """Compensation expectations and structure."""

    model_config = ConfigDict(extra="forbid")

    currency: str | None = None
    min_amount: float | None = Field(default=None, ge=0.0)
    max_amount: float | None = Field(default=None, ge=0.0)
    period: Literal["annual", "monthly", "hourly", "unknown"] = "unknown"
    equity_preference: str | None = None
    notes: str | None = None


class CareerGoalEntry(BaseModel):
    """Candidate career goal."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1)
    horizon: Literal["short_term", "medium_term", "long_term", "unspecified"] = (
        "unspecified"
    )
    description: str = Field(min_length=1)


class AvailabilityConstraints(BaseModel):
    """Availability timeline and practical constraints."""

    model_config = ConfigDict(extra="forbid")

    availability_status: Literal[
        "immediate", "notice_period", "specific_date", "passive", "unknown"
    ] = "unknown"
    earliest_start_date: str | None = None
    notice_period_days: int | None = Field(default=None, ge=0)
    weekly_hours_limit: int | None = Field(default=None, ge=1, le=168)
    constraints: list[str] = Field(default_factory=list)


class CandidateProfileData(BaseModel):
    """Complete structured candidate intelligence representation.

    All sections are optional/default-empty so candidates without resumes or
    formal work history are first-class citizens.
    """

    model_config = ConfigDict(extra="forbid")

    has_resume: bool = False
    identity: ProfessionalIdentity = Field(default_factory=ProfessionalIdentity)
    education: list[EducationEntry] = Field(default_factory=list)
    work_experience: list[WorkExperienceEntry] = Field(default_factory=list)
    skills: list[SkillEntry] = Field(default_factory=list)
    domain_capabilities: list[DomainCapabilityEntry] = Field(default_factory=list)
    projects: list[ProjectEntry] = Field(default_factory=list)
    certifications: list[CertificationEntry] = Field(default_factory=list)
    career_interests: list[str] = Field(default_factory=list)
    target_roles: list[TargetRoleEntry] = Field(default_factory=list)
    preferences: EmploymentPreferences = Field(default_factory=EmploymentPreferences)
    compensation: CompensationExpectations = Field(
        default_factory=CompensationExpectations
    )
    career_goals: list[CareerGoalEntry] = Field(default_factory=list)
    availability: AvailabilityConstraints = Field(
        default_factory=AvailabilityConstraints
    )


class CandidateProfilePatch(BaseModel):
    """Partial update payload preserving omitted fields and sections."""

    model_config = ConfigDict(extra="forbid")

    has_resume: bool | None = None
    identity: ProfessionalIdentity | None = None
    education: list[EducationEntry] | None = None
    work_experience: list[WorkExperienceEntry] | None = None
    skills: list[SkillEntry] | None = None
    domain_capabilities: list[DomainCapabilityEntry] | None = None
    projects: list[ProjectEntry] | None = None
    certifications: list[CertificationEntry] | None = None
    career_interests: list[str] | None = None
    target_roles: list[TargetRoleEntry] | None = None
    preferences: EmploymentPreferences | None = None
    compensation: CompensationExpectations | None = None
    career_goals: list[CareerGoalEntry] | None = None
    availability: AvailabilityConstraints | None = None


class EvidenceCreateInput(BaseModel):
    """Input for recording an evidence-backed candidate claim."""

    model_config = ConfigDict(extra="forbid")

    attribute_path: str = Field(min_length=1)
    claim: str = Field(min_length=1)
    value: Any
    source_type: SourceType
    source_reference: str | None = None
    supporting_excerpt: str | None = None
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    verification_status: VerificationStatus | None = None
    supersedes_evidence_id: str | None = None


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """Persisted evidence item with full provenance and verification state."""

    evidence_id: str
    profile_id: str
    owner_id: str
    attribute_path: str
    claim: str
    value: Any
    source_type: SourceType
    source_reference: str | None
    supporting_excerpt: str | None
    confidence: float
    verification_status: VerificationStatus
    supersedes_evidence_id: str | None
    resolution_note: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ProfileVersionRecord:
    """Immutable snapshot of a candidate profile at a specific version."""

    version_id: str
    profile_id: str
    version_number: int
    profile: CandidateProfileData
    changed_attributes: list[str]
    change_reason: str | None
    created_by_source: str
    created_at: str


@dataclass(frozen=True, slots=True)
class AttributeTraceability:
    """Traceability summary from a profile attribute path to evidence records."""

    attribute_path: str
    evidence_ids: list[str]
    has_conflicts: bool
    verified_count: int
    unverified_count: int


@dataclass(frozen=True, slots=True)
class CandidateProfileRecord:
    """Persisted candidate profile with current state and attribute traceability."""

    profile_id: str
    owner_id: str
    current_version: int
    profile: CandidateProfileData
    traceability: list[AttributeTraceability]
    created_at: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class EvidenceReviewSummary:
    """Filtered list of evidence records alongside conflict metadata."""

    profile_id: str
    records: list[EvidenceRecord]
    conflicting_attribute_paths: list[str]


class CandidateRepository(Protocol):
    """Persistence contract for encrypted candidate profile and evidence storage."""

    def create_profile(
        self,
        *,
        profile_record: CandidateProfileRecord,
        version_record: ProfileVersionRecord,
        evidence_records: list[EvidenceRecord],
    ) -> None: ...

    def get_profile(
        self, *, profile_id: str, owner_id: str
    ) -> CandidateProfileRecord | None: ...

    def list_profiles(
        self, *, owner_id: str
    ) -> list[CandidateProfileRecord]: ...

    def update_profile_version(
        self,
        *,
        profile_id: str,
        owner_id: str,
        expected_version: int,
        updated_profile: CandidateProfileData,
        new_version: ProfileVersionRecord,
        new_evidence: list[EvidenceRecord],
    ) -> CandidateProfileRecord: ...

    def add_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        current_version: int,
        evidence: EvidenceRecord,
    ) -> EvidenceRecord: ...

    def list_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        attribute_path: str | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: SourceType | None = None,
    ) -> list[EvidenceRecord]: ...

    def get_evidence_by_id(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
    ) -> EvidenceRecord | None: ...

    def update_evidence_review(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
        verification_status: ReviewDecision,
        resolution_note: str | None,
        updated_at: str,
    ) -> EvidenceRecord: ...

    def list_versions(
        self, *, profile_id: str, owner_id: str
    ) -> list[ProfileVersionRecord]: ...


def resolve_initial_verification_status(item: EvidenceCreateInput) -> VerificationStatus:
    """Enforce provenance rules: AI-inferred claims may never start confirmed."""
    if item.source_type == "ai_inferred":
        if item.verification_status == "confirmed":
            raise DomainValidationError(
                "AI-inferred claims cannot start as confirmed; explicit candidate confirmation is required.",
                code="ai_inference_cannot_auto_confirm",
            )
        return item.verification_status or "unverified"

    if item.verification_status is not None:
        return item.verification_status

    if item.source_type in {"user_provided", "user_confirmed"}:
        return "confirmed"
    return "unverified"


def apply_partial_profile_patch(
    current: CandidateProfileData,
    patch: CandidateProfilePatch,
) -> tuple[CandidateProfileData, list[str]]:
    """Merge a partial update into `current` without erasing unmentioned attributes."""
    updates: dict[str, Any] = {}
    changed_attributes: list[str] = []

    nested_object_fields = {"identity", "preferences", "compensation", "availability"}

    for field_name in patch.model_fields_set:
        patch_value = getattr(patch, field_name)
        if patch_value is None:
            continue

        if field_name in nested_object_fields:
            existing_section = getattr(current, field_name)
            provided_subfields = {
                sub: getattr(patch_value, sub)
                for sub in patch_value.model_fields_set
            }
            if provided_subfields:
                updates[field_name] = existing_section.model_copy(
                    update=provided_subfields
                )
                for sub in sorted(provided_subfields):
                    changed_attributes.append(f"{field_name}.{sub}")
        else:
            updates[field_name] = patch_value
            changed_attributes.append(field_name)

    if not updates:
        return current, []

    merged = current.model_copy(update=updates)
    return merged, changed_attributes


def compute_conflicting_attribute_paths(records: list[EvidenceRecord]) -> list[str]:
    """Identify attribute paths with multiple distinct non-rejected values."""
    values_by_path: dict[str, set[str]] = {}
    for record in records:
        if record.verification_status == "rejected":
            continue
        serialized = json.dumps(record.value, sort_keys=True, ensure_ascii=True)
        values_by_path.setdefault(record.attribute_path, set()).add(serialized)

    return sorted(
        path for path, distinct_values in values_by_path.items() if len(distinct_values) > 1
    )


def build_traceability_summary(records: list[EvidenceRecord]) -> list[AttributeTraceability]:
    """Build per-attribute traceability and conflict flags from evidence records."""
    by_path: dict[str, list[EvidenceRecord]] = {}
    for record in records:
        by_path.setdefault(record.attribute_path, []).append(record)

    conflicts = set(compute_conflicting_attribute_paths(records))
    summary: list[AttributeTraceability] = []
    for path in sorted(by_path):
        items = by_path[path]
        verified = sum(1 for r in items if r.verification_status == "confirmed")
        unverified = sum(1 for r in items if r.verification_status == "unverified")
        summary.append(
            AttributeTraceability(
                attribute_path=path,
                evidence_ids=[r.evidence_id for r in items],
                has_conflicts=path in conflicts,
                verified_count=verified,
                unverified_count=unverified,
            )
        )
    return summary


class CandidateProfileService:
    """Domain service coordinating candidate profiles, evidence provenance, and versioning."""

    def __init__(self, repository: CandidateRepository) -> None:
        self._repository = repository

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat()

    def _build_evidence_record(
        self,
        *,
        profile_id: str,
        owner_id: str,
        item: EvidenceCreateInput,
        now: str,
    ) -> EvidenceRecord:
        status = resolve_initial_verification_status(item)
        return EvidenceRecord(
            evidence_id=str(uuid.uuid4()),
            profile_id=profile_id,
            owner_id=owner_id,
            attribute_path=item.attribute_path.strip(),
            claim=item.claim.strip(),
            value=item.value,
            source_type=item.source_type,
            source_reference=item.source_reference,
            supporting_excerpt=item.supporting_excerpt,
            confidence=item.confidence,
            verification_status=status,
            supersedes_evidence_id=item.supersedes_evidence_id,
            resolution_note=None,
            created_at=now,
            updated_at=now,
        )

    def create_profile(
        self,
        *,
        owner_id: str,
        profile_data: CandidateProfileData | None = None,
        initial_evidence: list[EvidenceCreateInput] | None = None,
        change_reason: str | None = None,
        created_by_source: str = "user_provided",
    ) -> CandidateProfileRecord:
        now = self._now_iso()
        profile_id = str(uuid.uuid4())
        resolved_data = profile_data or CandidateProfileData()
        evidence_inputs = initial_evidence or []

        evidence_records = [
            self._build_evidence_record(
                profile_id=profile_id,
                owner_id=owner_id,
                item=item,
                now=now,
            )
            for item in evidence_inputs
        ]

        changed_attrs = sorted(
            {
                *(f for f in resolved_data.model_fields_set),
                *(e.attribute_path for e in evidence_records),
            }
        )
        version_record = ProfileVersionRecord(
            version_id=str(uuid.uuid4()),
            profile_id=profile_id,
            version_number=1,
            profile=resolved_data,
            changed_attributes=changed_attrs or ["initial_profile"],
            change_reason=change_reason or "Initial candidate profile created.",
            created_by_source=created_by_source,
            created_at=now,
        )
        profile_record = CandidateProfileRecord(
            profile_id=profile_id,
            owner_id=owner_id,
            current_version=1,
            profile=resolved_data,
            traceability=build_traceability_summary(evidence_records),
            created_at=now,
            updated_at=now,
        )

        self._repository.create_profile(
            profile_record=profile_record,
            version_record=version_record,
            evidence_records=evidence_records,
        )
        logger.info(
            "Candidate profile created.",
            extra={
                "profile_id": profile_id,
                "version": 1,
                "evidence_count": len(evidence_records),
            },
        )
        return profile_record

    def get_profile(
        self, *, profile_id: str, owner_id: str
    ) -> CandidateProfileRecord:
        record = self._repository.get_profile(
            profile_id=profile_id, owner_id=owner_id
        )
        if record is None:
            raise ResourceNotFoundError("Candidate profile")
        return record

    def list_profiles(self, *, owner_id: str) -> list[CandidateProfileRecord]:
        return self._repository.list_profiles(owner_id=owner_id)

    def update_profile(
        self,
        *,
        profile_id: str,
        owner_id: str,
        patch: CandidateProfilePatch,
        evidence_items: list[EvidenceCreateInput] | None = None,
        change_reason: str | None = None,
        source_type: str = "user_provided",
    ) -> CandidateProfileRecord:
        existing = self.get_profile(profile_id=profile_id, owner_id=owner_id)
        now = self._now_iso()

        updated_data, changed_attributes = apply_partial_profile_patch(
            existing.profile, patch
        )
        new_evidence = [
            self._build_evidence_record(
                profile_id=profile_id,
                owner_id=owner_id,
                item=item,
                now=now,
            )
            for item in (evidence_items or [])
        ]

        if not changed_attributes and not new_evidence:
            raise DomainValidationError(
                "Profile update must modify at least one attribute or attach evidence.",
                code="empty_profile_update",
            )

        all_changed = sorted(
            {
                *changed_attributes,
                *(ev.attribute_path for ev in new_evidence),
            }
        )
        next_version_number = existing.current_version + 1
        version_record = ProfileVersionRecord(
            version_id=str(uuid.uuid4()),
            profile_id=profile_id,
            version_number=next_version_number,
            profile=updated_data,
            changed_attributes=all_changed,
            change_reason=change_reason,
            created_by_source=source_type,
            created_at=now,
        )

        updated = self._repository.update_profile_version(
            profile_id=profile_id,
            owner_id=owner_id,
            expected_version=existing.current_version,
            updated_profile=updated_data,
            new_version=version_record,
            new_evidence=new_evidence,
        )
        logger.info(
            "Candidate profile updated.",
            extra={
                "profile_id": profile_id,
                "version": next_version_number,
                "changed_count": len(all_changed),
                "added_evidence_count": len(new_evidence),
            },
        )
        return updated

    def add_evidence(
        self,
        *,
        profile_id: str,
        owner_id: str,
        item: EvidenceCreateInput,
    ) -> EvidenceRecord:
        existing = self.get_profile(profile_id=profile_id, owner_id=owner_id)
        now = self._now_iso()
        evidence = self._build_evidence_record(
            profile_id=profile_id,
            owner_id=owner_id,
            item=item,
            now=now,
        )
        saved = self._repository.add_evidence(
            profile_id=profile_id,
            owner_id=owner_id,
            current_version=existing.current_version,
            evidence=evidence,
        )
        logger.info(
            "Evidence record added to candidate profile.",
            extra={
                "profile_id": profile_id,
                "evidence_id": saved.evidence_id,
                "source_type": saved.source_type,
                "verification_status": saved.verification_status,
            },
        )
        return saved

    def review_evidence_list(
        self,
        *,
        profile_id: str,
        owner_id: str,
        attribute_path: str | None = None,
        verification_status: VerificationStatus | None = None,
        source_type: SourceType | None = None,
        conflicts_only: bool = False,
    ) -> EvidenceReviewSummary:
        self.get_profile(profile_id=profile_id, owner_id=owner_id)
        all_records = self._repository.list_evidence(
            profile_id=profile_id,
            owner_id=owner_id,
        )
        conflicting_paths = compute_conflicting_attribute_paths(all_records)
        conflict_set = set(conflicting_paths)

        filtered = [
            rec
            for rec in all_records
            if (attribute_path is None or rec.attribute_path == attribute_path)
            and (
                verification_status is None
                or rec.verification_status == verification_status
            )
            and (source_type is None or rec.source_type == source_type)
            and (not conflicts_only or rec.attribute_path in conflict_set)
        ]

        return EvidenceReviewSummary(
            profile_id=profile_id,
            records=filtered,
            conflicting_attribute_paths=conflicting_paths,
        )

    def review_evidence_claim(
        self,
        *,
        profile_id: str,
        owner_id: str,
        evidence_id: str,
        decision: ReviewDecision,
        resolution_note: str | None = None,
    ) -> EvidenceRecord:
        self.get_profile(profile_id=profile_id, owner_id=owner_id)
        existing_evidence = self._repository.get_evidence_by_id(
            profile_id=profile_id,
            owner_id=owner_id,
            evidence_id=evidence_id,
        )
        if existing_evidence is None:
            raise ResourceNotFoundError("Evidence record")

        now = self._now_iso()
        updated = self._repository.update_evidence_review(
            profile_id=profile_id,
            owner_id=owner_id,
            evidence_id=evidence_id,
            verification_status=decision,
            resolution_note=resolution_note,
            updated_at=now,
        )
        logger.info(
            "Evidence record reviewed.",
            extra={
                "profile_id": profile_id,
                "evidence_id": evidence_id,
                "verification_status": decision,
            },
        )
        return updated

    def get_version_history(
        self, *, profile_id: str, owner_id: str
    ) -> list[ProfileVersionRecord]:
        self.get_profile(profile_id=profile_id, owner_id=owner_id)
        return self._repository.list_versions(
            profile_id=profile_id, owner_id=owner_id
        )
