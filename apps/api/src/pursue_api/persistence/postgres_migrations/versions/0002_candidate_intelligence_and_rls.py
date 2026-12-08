"""Zone B: Tenant-owned candidate intelligence schema with composite FKs and FORCE RLS.

Revision ID: 0002_candidate_intelligence_and_rls
Revises: 0001_shared_intelligence_and_roles
Create Date: 2026-12-05
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0002_tenant_intel_rls"
down_revision: Union[str, Sequence[str], None] = "0001_shared_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

ZONE_B_TENANT_TABLES: tuple[str, ...] = (
    "tenant_source_subscriptions",
    "candidate_profiles",
    "profile_versions",
    "evidence_records",
    "attribute_evidence_links",
    "opportunity_strategies",
    "opportunity_strategy_versions",
    "job_evaluations",
    "opportunity_feedback",
    "opportunity_decisions",
    "opportunity_decision_history",
    "decision_feedback",
    "application_preparations",
    "application_resume_versions",
    "application_cover_letter_versions",
    "application_question_responses",
    "application_exports",
    "interview_preparations",
    "interview_insights",
    "interview_questions",
    "interview_mock_sessions",
    "interview_mock_turns",
)


def _validated_app_role() -> str:
    raw = context.config.attributes.get("app_role", "pursue_app")
    role = str(raw).strip() if raw is not None else "pursue_app"
    if not _IDENT_RE.fullmatch(role):
        raise ValueError("Invalid PostgreSQL role identifier for app_role.")
    return role


def upgrade() -> None:
    app_role = _validated_app_role()

    op.execute(
        """
        CREATE TABLE IF NOT EXISTS tenants (
            id UUID PRIMARY KEY,
            status TEXT NOT NULL CHECK (status IN ('active', 'suspended', 'deleting')),
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tenant_source_subscriptions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            public_source_id UUID NOT NULL REFERENCES public_discovery_sources(id) ON DELETE CASCADE,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            custom_poll_interval_seconds INTEGER CHECK (
                custom_poll_interval_seconds IS NULL OR custom_poll_interval_seconds >= 60
            ),
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            UNIQUE (tenant_id, public_source_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_tenant_source_subs_tenant
            ON tenant_source_subscriptions (tenant_id, enabled);

        CREATE TABLE IF NOT EXISTS candidate_profiles (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
            current_version INTEGER NOT NULL CHECK (current_version >= 1),
            profile_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK (profile_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_candidate_profiles_tenant
            ON candidate_profiles (tenant_id);

        CREATE TABLE IF NOT EXISTS profile_versions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            version_number INTEGER NOT NULL CHECK (version_number >= 1),
            profile_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            changed_attributes_json JSONB NOT NULL,
            change_reason TEXT,
            created_by_source TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (profile_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (profile_id, version_number),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_profile_versions_profile_ver
            ON profile_versions (tenant_id, profile_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS evidence_records (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            attribute_path TEXT NOT NULL,
            claim TEXT,
            value_json JSONB,
            source_type TEXT NOT NULL CHECK (
                source_type IN (
                    'resume',
                    'user_provided',
                    'user_confirmed',
                    'external_document',
                    'ai_inferred'
                )
            ),
            source_reference TEXT,
            supporting_excerpt TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
            verification_status TEXT NOT NULL CHECK (
                verification_status IN (
                    'unverified',
                    'confirmed',
                    'disputed',
                    'rejected'
                )
            ),
            supersedes_evidence_id UUID,
            resolution_note TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK ((claim IS NOT NULL AND value_json IS NOT NULL) OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, id)
        );

        ALTER TABLE evidence_records
            ADD CONSTRAINT fk_evidence_supersedes_same_tenant
            FOREIGN KEY (tenant_id, supersedes_evidence_id)
            REFERENCES evidence_records(tenant_id, id)
            ON DELETE SET NULL (supersedes_evidence_id);

        CREATE INDEX IF NOT EXISTS idx_evidence_records_profile_attr
            ON evidence_records (tenant_id, profile_id, attribute_path);

        CREATE TABLE IF NOT EXISTS attribute_evidence_links (
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            attribute_path TEXT NOT NULL,
            evidence_id UUID NOT NULL,
            linked_at_version INTEGER NOT NULL CHECK (linked_at_version >= 1),
            created_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (tenant_id, profile_id, attribute_path, evidence_id),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, evidence_id)
                REFERENCES evidence_records(tenant_id, id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS opportunity_strategies (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            version INTEGER NOT NULL,
            search_breadth TEXT NOT NULL CHECK (
                search_breadth IN ('focused', 'balanced', 'expanded')
            ),
            experience_flexibility TEXT NOT NULL CHECK (
                experience_flexibility IN ('exact', 'adjacent_lower', 'entry_or_transition')
            ),
            compensation_flexibility TEXT NOT NULL CHECK (
                compensation_flexibility IN ('non_negotiable_min', 'flexible_range', 'wider_exploration')
            ),
            compensation_min_override DOUBLE PRECISION,
            compensation_target_override DOUBLE PRECISION,
            compensation_currency_override TEXT,
            location_strategy TEXT NOT NULL CHECK (
                location_strategy IN ('remote_only', 'remote_or_hybrid', 'open_to_onsite', 'geographic_restricted')
            ),
            allowed_locations_json JSONB NOT NULL,
            career_direction TEXT NOT NULL CHECK (
                career_direction IN ('target_roles_priority', 'include_adjacent_technical', 'explore_transferable')
            ),
            hard_constraints_json JSONB NOT NULL,
            temporary_mode TEXT NOT NULL CHECK (
                temporary_mode IN ('none', 'return_to_employment', 'stepping_stone', 'temporary_broaden')
            ),
            temporary_mode_expires_at TIMESTAMPTZ,
            temporary_mode_reason TEXT,
            previous_settings_snapshot_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, profile_id),
            UNIQUE (tenant_id, id)
        );

        CREATE TABLE IF NOT EXISTS opportunity_strategy_versions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            strategy_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            version INTEGER NOT NULL,
            strategy_snapshot_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            change_summary TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (strategy_snapshot_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, strategy_id)
                REFERENCES opportunity_strategies(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (strategy_id, version)
        );

        CREATE INDEX IF NOT EXISTS idx_strategy_versions_profile
            ON opportunity_strategy_versions (tenant_id, profile_id, version DESC);

        CREATE TABLE IF NOT EXISTS job_evaluations (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            strategy_id UUID NOT NULL,
            profile_version INTEGER NOT NULL,
            strategy_version INTEGER NOT NULL,
            job_content_fingerprint TEXT NOT NULL,
            candidate_context_fingerprint TEXT NOT NULL,
            category TEXT NOT NULL CHECK (
                category IN ('strong_match', 'adjacent_opportunity', 'flexible_opportunity', 'stretch_opportunity', 'not_suitable')
            ),
            composite_score DOUBLE PRECISION NOT NULL,
            base_score DOUBLE PRECISION NOT NULL,
            feedback_adjustment DOUBLE PRECISION NOT NULL,
            result_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            evaluated_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK (result_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, strategy_id)
                REFERENCES opportunity_strategies(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, profile_id, job_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_job_evaluations_inbox
            ON job_evaluations (tenant_id, profile_id, category, composite_score DESC);

        CREATE TABLE IF NOT EXISTS opportunity_feedback (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            feedback_type TEXT NOT NULL CHECK (
                feedback_type IN (
                    'relevant',
                    'not_relevant',
                    'already_applied',
                    'not_interested',
                    'incorrectly_matched',
                    'save_for_later'
                )
            ),
            note TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            job_title_snapshot TEXT NOT NULL,
            employer_name_snapshot TEXT NOT NULL,
            is_active BOOLEAN NOT NULL,
            reversed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_opportunity_feedback_profile
            ON opportunity_feedback (tenant_id, profile_id, is_active, created_at DESC);

        CREATE TABLE IF NOT EXISTS opportunity_decisions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            profile_version INTEGER NOT NULL,
            strategy_version INTEGER NOT NULL,
            job_content_fingerprint TEXT NOT NULL,
            relevance_evaluation_id UUID NOT NULL,
            relevance_updated_at TIMESTAMPTZ NOT NULL,
            vacancy_verification_id UUID REFERENCES public_vacancy_verifications(id) ON DELETE SET NULL,
            employer_snapshot_id UUID REFERENCES public_employer_snapshots(id) ON DELETE SET NULL,
            pursuit_classification TEXT NOT NULL CHECK (
                pursuit_classification IN (
                    'high_priority',
                    'worth_exploring',
                    'strategic_opportunity',
                    'low_priority',
                    'do_not_pursue',
                    'insufficient_information'
                )
            ),
            recommended_action TEXT NOT NULL CHECK (
                recommended_action IN (
                    'investigate_employer',
                    'verify_vacancy',
                    'prepare_application',
                    'apply',
                    'save_for_later',
                    'monitor',
                    'skip'
                )
            ),
            priority_score DOUBLE PRECISION NOT NULL,
            result_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            evaluated_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK (result_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, relevance_evaluation_id)
                REFERENCES job_evaluations(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, profile_id, job_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_opportunity_decisions_queue
            ON opportunity_decisions (tenant_id, profile_id, priority_score DESC);

        CREATE TABLE IF NOT EXISTS opportunity_decision_history (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            decision_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            pursuit_classification TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            priority_score DOUBLE PRECISION NOT NULL,
            change_reason TEXT NOT NULL,
            input_versions_json JSONB NOT NULL,
            result_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (result_json IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, decision_id)
                REFERENCES opportunity_decisions(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_decision_history_job
            ON opportunity_decision_history (tenant_id, profile_id, job_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS decision_feedback (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            decision_id UUID,
            feedback_type TEXT NOT NULL CHECK (
                feedback_type IN (
                    'useful_recommendation',
                    'incorrect_prioritization',
                    'interested',
                    'not_interested',
                    'career_alignment_off',
                    'acceptable_tradeoff',
                    'unacceptable_tradeoff',
                    'wrong_next_action',
                    'accept_recommendation',
                    'dismiss_recommendation',
                    'save_for_later',
                    'already_applied'
                )
            ),
            corrected_classification TEXT,
            corrected_action TEXT,
            note TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            is_active BOOLEAN NOT NULL,
            reversed_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, decision_id)
                REFERENCES opportunity_decisions(tenant_id, id) ON DELETE SET NULL (decision_id)
        );

        CREATE INDEX IF NOT EXISTS idx_decision_feedback_profile
            ON decision_feedback (tenant_id, profile_id, is_active, created_at DESC);

        CREATE TABLE IF NOT EXISTS application_preparations (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            decision_id UUID,
            status TEXT NOT NULL CHECK (
                status IN (
                    'draft',
                    'preparing',
                    'ready_for_review',
                    'approved',
                    'exported',
                    'submitted_externally',
                    'archived'
                )
            ),
            original_resume_reference TEXT,
            original_resume_text TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            candidate_approved_at TIMESTAMPTZ,
            submitted_confirmed_at TIMESTAMPTZ,
            submission_note TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, decision_id)
                REFERENCES opportunity_decisions(tenant_id, id) ON DELETE SET NULL (decision_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_app_prep_profile_job
            ON application_preparations (tenant_id, profile_id, job_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS application_resume_versions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            version_number INTEGER NOT NULL,
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            summary_text TEXT,
            rendered_text TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            proposed_changes_json JSONB NOT NULL,
            claims_json JSONB NOT NULL,
            warnings_json JSONB NOT NULL,
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (rendered_text IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (prep_id, version_number),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_app_resume_versions_prep
            ON application_resume_versions (tenant_id, prep_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS application_cover_letter_versions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            version_number INTEGER NOT NULL,
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            letter_text TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            claims_json JSONB NOT NULL,
            warnings_json JSONB NOT NULL,
            candidate_edited BOOLEAN NOT NULL,
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            created_at TIMESTAMPTZ NOT NULL,
            CHECK (letter_text IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (prep_id, version_number),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_app_cover_versions_prep
            ON application_cover_letter_versions (tenant_id, prep_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS application_question_responses (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            question_type TEXT NOT NULL CHECK (
                question_type IN (
                    'professional_introduction',
                    'relevant_experience',
                    'project_description',
                    'technical_skills',
                    'problem_solving',
                    'career_motivation',
                    'role_specific',
                    'compensation_and_availability'
                )
            ),
            question_prompt TEXT NOT NULL,
            answer_text TEXT,
            concise_alternative TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            claims_json JSONB NOT NULL,
            missing_information_json JSONB NOT NULL,
            warnings_json JSONB NOT NULL,
            candidate_edited BOOLEAN NOT NULL,
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK (answer_text IS NOT NULL OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_app_questions_prep
            ON application_question_responses (tenant_id, prep_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS application_exports (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            resume_version_id UUID,
            cover_letter_version_id UUID,
            export_format TEXT NOT NULL CHECK (
                export_format IN ('pdf', 'docx', 'markdown')
            ),
            filename TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            byte_size INTEGER NOT NULL,
            object_key TEXT,
            exported_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, resume_version_id)
                REFERENCES application_resume_versions(tenant_id, id) ON DELETE SET NULL (resume_version_id),
            FOREIGN KEY (tenant_id, cover_letter_version_id)
                REFERENCES application_cover_letter_versions(tenant_id, id) ON DELETE SET NULL (cover_letter_version_id)
        );

        CREATE INDEX IF NOT EXISTS idx_app_exports_prep
            ON application_exports (tenant_id, prep_id, exported_at DESC);

        CREATE TABLE IF NOT EXISTS interview_preparations (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            profile_id UUID NOT NULL,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            decision_id UUID,
            app_prep_id UUID,
            status TEXT NOT NULL CHECK (
                status IN ('active', 'in_progress', 'completed', 'archived')
            ),
            plan_json JSONB,
            topics_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            CHECK ((plan_json IS NOT NULL AND topics_json IS NOT NULL) OR encrypted_payload IS NOT NULL),
            FOREIGN KEY (tenant_id, profile_id)
                REFERENCES candidate_profiles(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, decision_id)
                REFERENCES opportunity_decisions(tenant_id, id) ON DELETE SET NULL (decision_id),
            FOREIGN KEY (tenant_id, app_prep_id)
                REFERENCES application_preparations(tenant_id, id) ON DELETE SET NULL (app_prep_id),
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_interview_prep_profile_job
            ON interview_preparations (tenant_id, profile_id, job_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS interview_insights (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            source_url TEXT,
            published_or_retrieved_at TIMESTAMPTZ NOT NULL,
            source_type TEXT NOT NULL CHECK (
                source_type IN ('official_employer', 'third_party_public', 'anonymous_report', 'employer_intelligence_snapshot')
            ),
            origin_kind TEXT NOT NULL CHECK (
                origin_kind IN ('verified_employer_provided', 'publicly_reported_experience')
            ),
            confidence DOUBLE PRECISION NOT NULL,
            is_anecdotal BOOLEAN NOT NULL,
            anecdote_notice TEXT,
            excerpt TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            created_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES interview_preparations(tenant_id, id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_interview_insights_prep
            ON interview_insights (tenant_id, prep_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS interview_questions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            question_category TEXT NOT NULL CHECK (
                question_category IN ('technical', 'behavioral', 'project_deep_dive', 'scenario', 'employer_insight')
            ),
            origin_kind TEXT NOT NULL CHECK (
                origin_kind IN (
                    'verified_employer_provided',
                    'publicly_reported_experience',
                    'inferred_from_requirements',
                    'ai_generated_practice'
                )
            ),
            question_text TEXT NOT NULL,
            topic_id TEXT,
            rationale TEXT NOT NULL,
            evidence_ids_json JSONB NOT NULL,
            source_attribute_paths_json JSONB NOT NULL,
            missing_information_json JSONB NOT NULL,
            follow_up_angles_json JSONB NOT NULL,
            preparation_notes TEXT,
            clarification_note TEXT,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            is_attempted BOOLEAN NOT NULL,
            confirmation_disclaimer TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES interview_preparations(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_interview_questions_prep
            ON interview_questions (tenant_id, prep_id, question_category, created_at ASC);

        CREATE TABLE IF NOT EXISTS interview_mock_sessions (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            focus_area TEXT NOT NULL CHECK (
                focus_area IN ('mixed', 'technical', 'behavioral', 'project_deep_dive', 'scenario', 'weak_areas')
            ),
            topic_id TEXT,
            status TEXT NOT NULL CHECK (
                status IN ('in_progress', 'paused', 'completed')
            ),
            current_question_index INTEGER NOT NULL,
            started_at TIMESTAMPTZ NOT NULL,
            paused_at TIMESTAMPTZ,
            completed_at TIMESTAMPTZ,
            updated_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES interview_preparations(tenant_id, id) ON DELETE CASCADE,
            UNIQUE (tenant_id, id)
        );

        CREATE INDEX IF NOT EXISTS idx_interview_mock_sessions_prep
            ON interview_mock_sessions (tenant_id, prep_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS interview_mock_turns (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            session_id UUID NOT NULL,
            prep_id UUID NOT NULL,
            turn_number INTEGER NOT NULL,
            question_id UUID,
            question_category TEXT NOT NULL,
            origin_kind TEXT NOT NULL,
            question_text TEXT NOT NULL,
            is_follow_up BOOLEAN NOT NULL,
            parent_turn_id UUID,
            adaptation_reason TEXT,
            answer_text TEXT,
            evaluation_json JSONB,
            encrypted_payload BYTEA,
            encryption_key_version INTEGER,
            answered_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL,
            FOREIGN KEY (tenant_id, session_id)
                REFERENCES interview_mock_sessions(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, prep_id)
                REFERENCES interview_preparations(tenant_id, id) ON DELETE CASCADE,
            FOREIGN KEY (tenant_id, question_id)
                REFERENCES interview_questions(tenant_id, id) ON DELETE SET NULL (question_id),
            UNIQUE (session_id, turn_number)
        );

        CREATE INDEX IF NOT EXISTS idx_interview_mock_turns_session
            ON interview_mock_turns (tenant_id, session_id, turn_number ASC);
        """
    )

    op.execute(
        f"""
        ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
        ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation_tenants ON tenants
            FOR ALL
            USING (id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        REVOKE ALL ON TABLE tenants FROM PUBLIC;
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE tenants TO {app_role};
        """
    )

    for table in ZONE_B_TENANT_TABLES:
        op.execute(
            f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation_{table} ON {table}
                FOR ALL
                USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
            REVOKE ALL ON TABLE {table} FROM PUBLIC;
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO {app_role};
            """
        )


def downgrade() -> None:
    for table in reversed(ZONE_B_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table};")
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")

    op.execute("DROP POLICY IF EXISTS tenant_isolation_tenants ON tenants;")
    op.execute("DROP TABLE IF EXISTS tenants CASCADE;")
