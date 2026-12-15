"""Forward-only schema migration runner for the encrypted SQLCipher database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(frozen=True, slots=True)
class Migration:
    """Single forward-only SQL schema migration."""

    version: int
    name: str
    sql: str


MIGRATIONS: tuple[Migration, ...] = (
    Migration(
        version=1,
        name="0001_initial_schema_migrations",
        sql="""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
        """,
    ),
    Migration(
        version=2,
        name="0002_candidate_intelligence_model",
        sql="""
        CREATE TABLE IF NOT EXISTS candidate_profiles (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            current_version INTEGER NOT NULL CHECK (current_version >= 1),
            profile_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_candidate_profiles_owner
            ON candidate_profiles (owner_id);

        CREATE TABLE IF NOT EXISTS profile_versions (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL CHECK (version_number >= 1),
            profile_json TEXT NOT NULL,
            changed_attributes_json TEXT NOT NULL,
            change_reason TEXT,
            created_by_source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (profile_id, version_number)
        );

        CREATE INDEX IF NOT EXISTS idx_profile_versions_profile_ver
            ON profile_versions (profile_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS evidence_records (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            attribute_path TEXT NOT NULL,
            claim TEXT NOT NULL,
            value_json TEXT NOT NULL,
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
            confidence REAL NOT NULL CHECK (confidence >= 0.0 AND confidence <= 1.0),
            verification_status TEXT NOT NULL CHECK (
                verification_status IN (
                    'unverified',
                    'confirmed',
                    'disputed',
                    'rejected'
                )
            ),
            supersedes_evidence_id TEXT REFERENCES evidence_records(id) ON DELETE SET NULL,
            resolution_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_evidence_records_profile_attr
            ON evidence_records (profile_id, attribute_path);

        CREATE INDEX IF NOT EXISTS idx_evidence_records_owner
            ON evidence_records (owner_id, profile_id);

        CREATE TABLE IF NOT EXISTS attribute_evidence_links (
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            attribute_path TEXT NOT NULL,
            evidence_id TEXT NOT NULL REFERENCES evidence_records(id) ON DELETE CASCADE,
            linked_at_version INTEGER NOT NULL CHECK (linked_at_version >= 1),
            created_at TEXT NOT NULL,
            PRIMARY KEY (profile_id, attribute_path, evidence_id)
        );
        """,
    ),
    Migration(
        version=3,
        name="0003_job_discovery_foundation",
        sql="""
        CREATE TABLE IF NOT EXISTS discovery_sources (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            adapter_type TEXT NOT NULL CHECK (
                adapter_type IN ('greenhouse', 'lever', 'ashby', 'career_page')
            ),
            employer_name TEXT NOT NULL,
            board_identifier TEXT,
            career_page_url TEXT,
            poll_interval_seconds INTEGER NOT NULL CHECK (poll_interval_seconds >= 60),
            enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
            health_status TEXT NOT NULL CHECK (
                health_status IN ('unverified', 'healthy', 'degraded', 'failing')
            ),
            consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
            last_run_at TEXT,
            last_success_at TEXT,
            last_error_code TEXT,
            last_error_message TEXT,
            page_structure_fingerprint TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_discovery_sources_owner
            ON discovery_sources (owner_id, enabled);

        CREATE TABLE IF NOT EXISTS crawl_runs (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL REFERENCES discovery_sources(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            trigger_type TEXT NOT NULL CHECK (trigger_type IN ('manual', 'scheduled')),
            status TEXT NOT NULL CHECK (
                status IN ('running', 'succeeded', 'failed', 'cancelled')
            ),
            started_at TEXT NOT NULL,
            finished_at TEXT,
            jobs_seen INTEGER NOT NULL DEFAULT 0,
            jobs_new INTEGER NOT NULL DEFAULT 0,
            jobs_updated INTEGER NOT NULL DEFAULT 0,
            jobs_reposted INTEGER NOT NULL DEFAULT 0,
            jobs_expired INTEGER NOT NULL DEFAULT 0,
            duplicates_detected INTEGER NOT NULL DEFAULT 0,
            warnings_json TEXT NOT NULL,
            error_code TEXT,
            error_message TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_crawl_runs_source_started
            ON crawl_runs (source_id, started_at DESC);

        CREATE TABLE IF NOT EXISTS discovered_jobs (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            source_id TEXT NOT NULL REFERENCES discovery_sources(id) ON DELETE CASCADE,
            source_kind TEXT NOT NULL CHECK (
                source_kind IN ('greenhouse', 'lever', 'ashby', 'career_page')
            ),
            external_listing_id TEXT NOT NULL,
            canonical_dedup_key TEXT NOT NULL,
            employer_name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            responsibilities_json TEXT NOT NULL,
            qualifications_json TEXT NOT NULL,
            location TEXT,
            work_arrangement TEXT NOT NULL CHECK (
                work_arrangement IN ('remote', 'hybrid', 'onsite', 'flexible', 'unknown')
            ),
            employment_type TEXT,
            experience_requirements TEXT,
            compensation_json TEXT,
            application_url TEXT NOT NULL,
            source_published_at TEXT,
            first_seen_at TEXT NOT NULL,
            last_verified_at TEXT NOT NULL,
            last_changed_at TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('active', 'updated', 'reposted', 'expired')
            ),
            content_fingerprint TEXT NOT NULL,
            raw_metadata_json TEXT NOT NULL,
            UNIQUE (owner_id, source_id, external_listing_id)
        );

        CREATE INDEX IF NOT EXISTS idx_discovered_jobs_owner_status
            ON discovered_jobs (owner_id, status, last_verified_at DESC);

        CREATE INDEX IF NOT EXISTS idx_discovered_jobs_dedup
            ON discovered_jobs (owner_id, canonical_dedup_key);

        CREATE TABLE IF NOT EXISTS job_observations (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            crawl_run_id TEXT NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            event_type TEXT NOT NULL CHECK (
                event_type IN ('new', 'unchanged', 'updated', 'reposted', 'expired')
            ),
            content_fingerprint TEXT NOT NULL,
            snapshot_json TEXT NOT NULL,
            observed_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_job_observations_job
            ON job_observations (job_id, observed_at ASC);
        """,
    ),
    Migration(
        version=4,
        name="0004_relevance_engine",
        sql="""
        CREATE TABLE IF NOT EXISTS opportunity_strategies (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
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
            compensation_min_override REAL,
            compensation_target_override REAL,
            compensation_currency_override TEXT,
            location_strategy TEXT NOT NULL CHECK (
                location_strategy IN ('remote_only', 'remote_or_hybrid', 'open_to_onsite', 'geographic_restricted')
            ),
            allowed_locations_json TEXT NOT NULL,
            career_direction TEXT NOT NULL CHECK (
                career_direction IN ('target_roles_priority', 'include_adjacent_technical', 'explore_transferable')
            ),
            hard_constraints_json TEXT NOT NULL,
            temporary_mode TEXT NOT NULL CHECK (
                temporary_mode IN ('none', 'return_to_employment', 'stepping_stone', 'temporary_broaden')
            ),
            temporary_mode_expires_at TEXT,
            temporary_mode_reason TEXT,
            previous_settings_snapshot_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (owner_id, profile_id)
        );

        CREATE INDEX IF NOT EXISTS idx_opportunity_strategies_owner_profile
            ON opportunity_strategies (owner_id, profile_id);

        CREATE TABLE IF NOT EXISTS opportunity_strategy_versions (
            id TEXT PRIMARY KEY,
            strategy_id TEXT NOT NULL REFERENCES opportunity_strategies(id) ON DELETE CASCADE,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            strategy_snapshot_json TEXT NOT NULL,
            change_summary TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (strategy_id, version)
        );

        CREATE INDEX IF NOT EXISTS idx_strategy_versions_profile
            ON opportunity_strategy_versions (profile_id, owner_id, version DESC);

        CREATE TABLE IF NOT EXISTS job_evaluations (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            strategy_id TEXT NOT NULL REFERENCES opportunity_strategies(id) ON DELETE CASCADE,
            profile_version INTEGER NOT NULL,
            strategy_version INTEGER NOT NULL,
            job_content_fingerprint TEXT NOT NULL,
            candidate_context_fingerprint TEXT NOT NULL,
            category TEXT NOT NULL CHECK (
                category IN ('strong_match', 'adjacent_opportunity', 'flexible_opportunity', 'stretch_opportunity', 'not_suitable')
            ),
            composite_score REAL NOT NULL,
            base_score REAL NOT NULL,
            feedback_adjustment REAL NOT NULL,
            result_json TEXT NOT NULL,
            evaluated_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (owner_id, profile_id, job_id)
        );

        CREATE INDEX IF NOT EXISTS idx_job_evaluations_inbox
            ON job_evaluations (owner_id, profile_id, category, composite_score DESC);

        CREATE TABLE IF NOT EXISTS opportunity_feedback (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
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
            job_title_snapshot TEXT NOT NULL,
            employer_name_snapshot TEXT NOT NULL,
            is_active INTEGER NOT NULL CHECK (is_active IN (0, 1)),
            reversed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_opportunity_feedback_profile
            ON opportunity_feedback (owner_id, profile_id, is_active, created_at DESC);
        """,
    ),
    Migration(
        version=5,
        name="0005_employer_intelligence",
        sql="""
        CREATE TABLE IF NOT EXISTS employers (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            canonical_name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            employer_kind TEXT NOT NULL CHECK (
                employer_kind IN ('direct_employer', 'recruitment_agency', 'staffing_intermediary', 'unknown')
            ),
            official_website TEXT,
            official_domain TEXT,
            careers_page_url TEXT,
            identity_status TEXT NOT NULL CHECK (
                identity_status IN ('resolved', 'ambiguous_review_required', 'unresolved')
            ),
            identity_confidence REAL NOT NULL,
            industry TEXT,
            summary TEXT,
            products_services_json TEXT NOT NULL,
            engineering_focus_json TEXT NOT NULL,
            locations_json TEXT NOT NULL,
            public_hiring_notes TEXT,
            last_researched_at TEXT,
            stale_after_hours INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_employers_owner_norm
            ON employers (owner_id, normalized_name);

        CREATE TABLE IF NOT EXISTS employer_aliases (
            id TEXT PRIMARY KEY,
            employer_id TEXT NOT NULL REFERENCES employers(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            alias_name TEXT NOT NULL,
            normalized_alias TEXT NOT NULL,
            alias_kind TEXT NOT NULL CHECK (
                alias_kind IN ('legal_variant', 'ats_board', 'career_site', 'subsidiary', 'intermediary_reference')
            ),
            source_id TEXT REFERENCES discovery_sources(id) ON DELETE SET NULL,
            board_identifier TEXT,
            domain TEXT,
            confidence REAL NOT NULL,
            resolution_status TEXT NOT NULL CHECK (
                resolution_status IN ('confirmed', 'ambiguous', 'rejected')
            ),
            rationale TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (owner_id, employer_id, normalized_alias, alias_kind)
        );

        CREATE INDEX IF NOT EXISTS idx_employer_aliases_employer
            ON employer_aliases (owner_id, employer_id, resolution_status);

        CREATE TABLE IF NOT EXISTS employer_evidence (
            id TEXT PRIMARY KEY,
            employer_id TEXT NOT NULL REFERENCES employers(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            field_name TEXT NOT NULL,
            claim TEXT NOT NULL,
            value_text TEXT,
            source_url TEXT NOT NULL,
            source_type TEXT NOT NULL CHECK (
                source_type IN ('official_website', 'official_careers_page', 'official_ats_board', 'third_party_public', 'system_inferred')
            ),
            retrieved_at TEXT NOT NULL,
            excerpt TEXT,
            confidence REAL NOT NULL,
            verification_status TEXT NOT NULL CHECK (
                verification_status IN ('verified_official', 'reported_third_party', 'system_inferred', 'conflicting', 'unknown')
            ),
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_employer_evidence_employer
            ON employer_evidence (owner_id, employer_id, retrieved_at DESC);

        CREATE TABLE IF NOT EXISTS employer_snapshots (
            id TEXT PRIMARY KEY,
            employer_id TEXT NOT NULL REFERENCES employers(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            overview TEXT,
            official_website TEXT,
            industry TEXT,
            products_and_services_json TEXT NOT NULL,
            engineering_and_tech_json TEXT NOT NULL,
            documented_locations_json TEXT NOT NULL,
            careers_page_url TEXT,
            public_hiring_info TEXT,
            conflicting_fields_json TEXT NOT NULL,
            source_urls_json TEXT NOT NULL,
            retrieved_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_employer_snapshots_latest
            ON employer_snapshots (owner_id, employer_id, retrieved_at DESC);

        CREATE TABLE IF NOT EXISTS vacancy_verifications (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            owner_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('verified', 'likely_valid', 'unverified', 'stale', 'expired', 'conflicting_information')
            ),
            confidence REAL NOT NULL,
            originates_from_official_source INTEGER NOT NULL CHECK (originates_from_official_source IN (0, 1)),
            application_url_valid INTEGER,
            application_url_belongs_to_employer INTEGER,
            recently_verified INTEGER NOT NULL CHECK (recently_verified IN (0, 1)),
            multi_source_confirmed INTEGER NOT NULL CHECK (multi_source_confirmed IN (0, 1)),
            source_conflict_detected INTEGER NOT NULL CHECK (source_conflict_detected IN (0, 1)),
            employer_identity_established INTEGER NOT NULL CHECK (employer_identity_established IN (0, 1)),
            original_published_at TEXT,
            first_seen_at TEXT NOT NULL,
            last_verified_at TEXT NOT NULL,
            checks_performed_json TEXT NOT NULL,
            conflicting_or_missing_notes_json TEXT NOT NULL,
            rationale TEXT NOT NULL,
            verified_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_vacancy_verifications_job
            ON vacancy_verifications (owner_id, job_id, verified_at DESC);

        CREATE TABLE IF NOT EXISTS job_duplicate_relations (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            related_job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            relationship_type TEXT NOT NULL CHECK (
                relationship_type IN (
                    'cross_platform_same_vacancy',
                    'reposted_new_identifier',
                    'updated_description_or_link',
                    'ambiguous_similar_distinct_role'
                )
            ),
            confidence REAL NOT NULL,
            auto_merged INTEGER NOT NULL CHECK (auto_merged IN (0, 1)),
            rationale TEXT NOT NULL,
            detected_at TEXT NOT NULL,
            UNIQUE (owner_id, job_id, related_job_id, relationship_type)
        );

        CREATE INDEX IF NOT EXISTS idx_job_dup_relations_job
            ON job_duplicate_relations (owner_id, job_id);

        CREATE TABLE IF NOT EXISTS employer_research_runs (
            id TEXT PRIMARY KEY,
            employer_id TEXT NOT NULL REFERENCES employers(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('succeeded', 'partial', 'failed', 'skipped_fresh')
            ),
            providers_queried_json TEXT NOT NULL,
            evidence_added INTEGER NOT NULL,
            warnings_json TEXT NOT NULL,
            error_code TEXT,
            error_message TEXT,
            started_at TEXT NOT NULL,
            finished_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_employer_research_runs_emp
            ON employer_research_runs (owner_id, employer_id, started_at DESC);
        """,
    ),
    Migration(
        version=6,
        name="0006_opportunity_decisions",
        sql="""
        CREATE TABLE IF NOT EXISTS opportunity_decisions (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            profile_version INTEGER NOT NULL,
            strategy_version INTEGER NOT NULL,
            job_content_fingerprint TEXT NOT NULL,
            relevance_evaluation_id TEXT NOT NULL,
            relevance_updated_at TEXT NOT NULL,
            vacancy_verification_id TEXT NOT NULL,
            employer_snapshot_id TEXT,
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
            priority_score REAL NOT NULL,
            result_json TEXT NOT NULL,
            evaluated_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (owner_id, profile_id, job_id)
        );

        CREATE INDEX IF NOT EXISTS idx_opportunity_decisions_queue
            ON opportunity_decisions (owner_id, profile_id, priority_score DESC);

        CREATE TABLE IF NOT EXISTS opportunity_decision_history (
            id TEXT PRIMARY KEY,
            decision_id TEXT NOT NULL REFERENCES opportunity_decisions(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            pursuit_classification TEXT NOT NULL,
            recommended_action TEXT NOT NULL,
            priority_score REAL NOT NULL,
            change_reason TEXT NOT NULL,
            input_versions_json TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_decision_history_job
            ON opportunity_decision_history (owner_id, profile_id, job_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS decision_feedback (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            decision_id TEXT REFERENCES opportunity_decisions(id) ON DELETE SET NULL,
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
            is_active INTEGER NOT NULL CHECK (is_active IN (0, 1)),
            reversed_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_decision_feedback_profile
            ON decision_feedback (owner_id, profile_id, is_active, created_at DESC);
        """,
    ),
    Migration(
        version=7,
        name="0007_application_preparation",
        sql="""
        CREATE TABLE IF NOT EXISTS application_preparations (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            decision_id TEXT REFERENCES opportunity_decisions(id) ON DELETE SET NULL,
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
            candidate_approved_at TEXT,
            submitted_confirmed_at TEXT,
            submission_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_app_prep_profile_job
            ON application_preparations (owner_id, profile_id, job_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS application_resume_versions (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES application_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            version_number INTEGER NOT NULL,
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            summary_text TEXT,
            rendered_text TEXT NOT NULL,
            proposed_changes_json TEXT NOT NULL,
            claims_json TEXT NOT NULL,
            warnings_json TEXT NOT NULL,
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            created_at TEXT NOT NULL,
            UNIQUE (prep_id, version_number)
        );

        CREATE INDEX IF NOT EXISTS idx_app_resume_versions_prep
            ON application_resume_versions (prep_id, owner_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS application_cover_letter_versions (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES application_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            version_number INTEGER NOT NULL,
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            letter_text TEXT NOT NULL,
            claims_json TEXT NOT NULL,
            warnings_json TEXT NOT NULL,
            candidate_edited INTEGER NOT NULL CHECK (candidate_edited IN (0, 1)),
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            created_at TEXT NOT NULL,
            UNIQUE (prep_id, version_number)
        );

        CREATE INDEX IF NOT EXISTS idx_app_cover_versions_prep
            ON application_cover_letter_versions (prep_id, owner_id, version_number DESC);

        CREATE TABLE IF NOT EXISTS application_question_responses (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES application_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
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
            answer_text TEXT NOT NULL,
            concise_alternative TEXT,
            claims_json TEXT NOT NULL,
            missing_information_json TEXT NOT NULL,
            warnings_json TEXT NOT NULL,
            candidate_edited INTEGER NOT NULL CHECK (candidate_edited IN (0, 1)),
            review_status TEXT NOT NULL CHECK (
                review_status IN ('pending', 'accepted', 'rejected', 'edited')
            ),
            generation_mode TEXT NOT NULL CHECK (
                generation_mode IN ('local_deterministic', 'gemini_consented', 'candidate_edited')
            ),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_app_questions_prep
            ON application_question_responses (prep_id, owner_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS application_exports (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES application_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            resume_version_id TEXT,
            cover_letter_version_id TEXT,
            export_format TEXT NOT NULL CHECK (
                export_format IN ('pdf', 'docx', 'markdown')
            ),
            filename TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            byte_size INTEGER NOT NULL,
            exported_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_app_exports_prep
            ON application_exports (prep_id, owner_id, exported_at DESC);
        """,
    ),
    Migration(
        version=8,
        name="0008_interview_preparation",
        sql="""
        CREATE TABLE IF NOT EXISTS interview_preparations (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT NOT NULL REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL REFERENCES discovered_jobs(id) ON DELETE CASCADE,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            decision_id TEXT REFERENCES opportunity_decisions(id) ON DELETE SET NULL,
            app_prep_id TEXT REFERENCES application_preparations(id) ON DELETE SET NULL,
            status TEXT NOT NULL CHECK (
                status IN ('active', 'in_progress', 'completed', 'archived')
            ),
            plan_json TEXT NOT NULL,
            topics_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_interview_prep_profile_job
            ON interview_preparations (owner_id, profile_id, job_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS interview_insights (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES interview_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            employer_id TEXT REFERENCES employers(id) ON DELETE SET NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            source_url TEXT,
            published_or_retrieved_at TEXT NOT NULL,
            source_type TEXT NOT NULL CHECK (
                source_type IN ('official_employer', 'third_party_public', 'anonymous_report', 'employer_intelligence_snapshot')
            ),
            origin_kind TEXT NOT NULL CHECK (
                origin_kind IN ('verified_employer_provided', 'publicly_reported_experience')
            ),
            confidence REAL NOT NULL,
            is_anecdotal INTEGER NOT NULL CHECK (is_anecdotal IN (0, 1)),
            anecdote_notice TEXT,
            excerpt TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_interview_insights_prep
            ON interview_insights (prep_id, owner_id, created_at DESC);

        CREATE TABLE IF NOT EXISTS interview_questions (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES interview_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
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
            evidence_ids_json TEXT NOT NULL,
            source_attribute_paths_json TEXT NOT NULL,
            missing_information_json TEXT NOT NULL,
            follow_up_angles_json TEXT NOT NULL,
            preparation_notes TEXT,
            clarification_note TEXT,
            is_attempted INTEGER NOT NULL CHECK (is_attempted IN (0, 1)),
            confirmation_disclaimer TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_interview_questions_prep
            ON interview_questions (prep_id, owner_id, question_category, created_at ASC);

        CREATE TABLE IF NOT EXISTS interview_mock_sessions (
            id TEXT PRIMARY KEY,
            prep_id TEXT NOT NULL REFERENCES interview_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            focus_area TEXT NOT NULL CHECK (
                focus_area IN ('mixed', 'technical', 'behavioral', 'project_deep_dive', 'scenario', 'weak_areas')
            ),
            topic_id TEXT,
            status TEXT NOT NULL CHECK (
                status IN ('in_progress', 'paused', 'completed')
            ),
            current_question_index INTEGER NOT NULL,
            started_at TEXT NOT NULL,
            paused_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_interview_mock_sessions_prep
            ON interview_mock_sessions (prep_id, owner_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS interview_mock_turns (
            id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL REFERENCES interview_mock_sessions(id) ON DELETE CASCADE,
            prep_id TEXT NOT NULL REFERENCES interview_preparations(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            turn_number INTEGER NOT NULL,
            question_id TEXT REFERENCES interview_questions(id) ON DELETE SET NULL,
            question_category TEXT NOT NULL,
            origin_kind TEXT NOT NULL,
            question_text TEXT NOT NULL,
            is_follow_up INTEGER NOT NULL CHECK (is_follow_up IN (0, 1)),
            parent_turn_id TEXT,
            adaptation_reason TEXT,
            answer_text TEXT,
            evaluation_json TEXT,
            answered_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (session_id, turn_number)
        );

        CREATE INDEX IF NOT EXISTS idx_interview_mock_turns_session
            ON interview_mock_turns (session_id, owner_id, turn_number ASC);
        """,
    ),
    Migration(
        version=9,
        name="0009_private_object_storage",
        sql="""
        CREATE TABLE IF NOT EXISTS document_assets (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            prep_id TEXT REFERENCES application_preparations(id) ON DELETE SET NULL,
            document_kind TEXT NOT NULL CHECK (
                document_kind IN (
                    'resume_source',
                    'application_export_pdf',
                    'application_export_docx',
                    'application_export_markdown'
                )
            ),
            storage_provider TEXT NOT NULL CHECK (
                storage_provider IN ('local_filesystem', 's3_compatible')
            ),
            storage_bucket TEXT NOT NULL,
            staging_object_key TEXT,
            encrypted_object_key TEXT,
            ephemeral_download_key TEXT,
            ephemeral_download_expires_at TEXT,
            upload_state TEXT NOT NULL CHECK (
                upload_state IN (
                    'pending_upload',
                    'uploaded',
                    'verified',
                    'processing',
                    'processed',
                    'failed',
                    'expired',
                    'deleted'
                )
            ),
            content_type TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            expected_size_bytes INTEGER,
            expected_sha256 TEXT,
            actual_size_bytes INTEGER,
            actual_sha256 TEXT,
            blob_encryption_key_version INTEGER,
            extracted_text TEXT,
            character_count INTEGER,
            page_count INTEGER,
            extraction_status TEXT,
            warnings_json TEXT NOT NULL,
            extraction_metadata_json TEXT,
            error_code TEXT,
            error_message TEXT,
            upload_intent_expires_at TEXT,
            verified_at TEXT,
            processed_at TEXT,
            deleted_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_document_assets_owner_state
            ON document_assets (owner_id, upload_state, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_document_assets_owner_profile
            ON document_assets (owner_id, profile_id, created_at DESC);

        ALTER TABLE application_exports ADD COLUMN document_id TEXT;
        """,
    ),
    Migration(
        version=10,
        name="0010_durable_consent",
        sql="""
        CREATE TABLE IF NOT EXISTS ai_consent_grants (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL CHECK (
                permitted_operation IN (
                    'extract_resume_suggestions',
                    'generate_application_drafts',
                    'generate_interview_practice'
                )
            ),
            provider TEXT NOT NULL CHECK (provider IN ('gemini')),
            model_tiers_json TEXT NOT NULL,
            allowed_model_ids_json TEXT NOT NULL,
            data_categories_json TEXT NOT NULL,
            include_document_content INTEGER NOT NULL CHECK (include_document_content IN (0, 1)),
            status TEXT NOT NULL CHECK (
                status IN ('active', 'revoked', 'expired', 'superseded')
            ),
            policy_version TEXT NOT NULL,
            disclosure_text TEXT NOT NULL,
            disclosure_sha256 TEXT NOT NULL,
            grant_note TEXT,
            revocation_reason TEXT,
            superseded_by_grant_id TEXT,
            granted_by_actor_id TEXT,
            revoked_by_actor_id TEXT,
            created_at TEXT NOT NULL,
            effective_at TEXT NOT NULL,
            expires_at TEXT,
            revoked_at TEXT,
            superseded_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_consent_active_grant
            ON ai_consent_grants (owner_id, provider, consent_purpose)
            WHERE status = 'active';

        CREATE INDEX IF NOT EXISTS idx_ai_consent_grants_owner_purpose
            ON ai_consent_grants (owner_id, consent_purpose, created_at DESC);

        CREATE TABLE IF NOT EXISTS ai_consent_events (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            grant_id TEXT,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL,
            event_type TEXT NOT NULL CHECK (
                event_type IN (
                    'granted',
                    'revoked',
                    'superseded',
                    'expired',
                    'transmission_authorized',
                    'transmission_blocked'
                )
            ),
            provider TEXT NOT NULL,
            model_tier TEXT,
            model_id TEXT,
            data_categories_json TEXT NOT NULL,
            include_document_content INTEGER NOT NULL CHECK (include_document_content IN (0, 1)),
            decision TEXT NOT NULL CHECK (
                decision IN ('allowed', 'denied', 'lifecycle_change')
            ),
            reason_code TEXT,
            actor_id TEXT,
            request_id TEXT,
            policy_version TEXT,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_ai_consent_events_owner_created
            ON ai_consent_events (owner_id, created_at DESC, id DESC);

        CREATE TABLE IF NOT EXISTS ai_preview_tokens (
            token_sha256 TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            consent_purpose TEXT NOT NULL CHECK (
                consent_purpose IN (
                    'resume_profile_extraction',
                    'application_tailoring',
                    'interview_preparation'
                )
            ),
            permitted_operation TEXT NOT NULL,
            provider TEXT NOT NULL,
            model_tier TEXT NOT NULL,
            model_id TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            data_categories_json TEXT NOT NULL,
            include_document_content INTEGER NOT NULL CHECK (include_document_content IN (0, 1)),
            source_reference TEXT,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            consumed_at TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_ai_preview_tokens_owner_exp
            ON ai_preview_tokens (owner_id, expires_at);
        """,
    ),
    Migration(
        version=11,
        name="0011_durable_workflows",
        sql="""
        CREATE TABLE IF NOT EXISTS workflow_runs (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT,
            workflow_kind TEXT NOT NULL CHECK (
                workflow_kind IN (
                    'discovery_crawl_pipeline',
                    'post_discovery_pipeline',
                    'action_queue_refresh',
                    'opportunity_refresh',
                    'scheduled_discovery_tick'
                )
            ),
            idempotency_key TEXT NOT NULL,
            trigger_type TEXT NOT NULL CHECK (
                trigger_type IN ('manual', 'scheduled', 'cron', 'system_recovery')
            ),
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending',
                    'running',
                    'retrying',
                    'completed',
                    'failed',
                    'dead_lettered',
                    'cancelled'
                )
            ),
            current_step TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1 AND max_attempts <= 20),
            next_retry_at TEXT,
            lease_owner TEXT,
            lease_token TEXT,
            lease_expires_at TEXT,
            heartbeat_at TEXT,
            last_error_category TEXT,
            last_error_message TEXT,
            input_refs_json TEXT NOT NULL DEFAULT '{}',
            result_summary_json TEXT NOT NULL DEFAULT '{}',
            cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_runs_active_or_done_idempotency
            ON workflow_runs (owner_id, idempotency_key)
            WHERE status IN ('pending', 'running', 'retrying', 'completed');

        CREATE INDEX IF NOT EXISTS idx_workflow_runs_owner_created
            ON workflow_runs (owner_id, created_at DESC, id DESC);

        CREATE TABLE IF NOT EXISTS workflow_steps (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            workflow_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
            step_name TEXT NOT NULL CHECK (
                step_name IN (
                    'discovery_crawl',
                    'job_observation',
                    'employer_resolution_research',
                    'vacancy_verification',
                    'relevance_evaluation',
                    'opportunity_decisions',
                    'action_queue_refresh'
                )
            ),
            step_order INTEGER NOT NULL CHECK (step_order >= 1),
            status TEXT NOT NULL CHECK (
                status IN ('pending', 'running', 'completed', 'skipped', 'failed', 'cancelled')
            ),
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            lease_token TEXT,
            lease_expires_at TEXT,
            last_error_category TEXT,
            last_error_message TEXT,
            output_summary_json TEXT NOT NULL DEFAULT '{}',
            started_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE (workflow_id, step_name)
        );

        CREATE INDEX IF NOT EXISTS idx_workflow_steps_workflow_order
            ON workflow_steps (owner_id, workflow_id, step_order ASC);
        """,
    ),
    Migration(
        version=12,
        name="0012_security_ops_hardening",
        sql="""
        PRAGMA foreign_keys = OFF;

        CREATE TABLE IF NOT EXISTS workflow_runs_v12 (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT,
            workflow_kind TEXT NOT NULL CHECK (
                workflow_kind IN (
                    'discovery_crawl_pipeline',
                    'post_discovery_pipeline',
                    'action_queue_refresh',
                    'opportunity_refresh',
                    'scheduled_discovery_tick',
                    'account_deletion',
                    'maintenance_cleanup'
                )
            ),
            idempotency_key TEXT NOT NULL,
            trigger_type TEXT NOT NULL CHECK (
                trigger_type IN ('manual', 'scheduled', 'cron', 'system_recovery')
            ),
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending',
                    'running',
                    'retrying',
                    'completed',
                    'failed',
                    'dead_lettered',
                    'cancelled'
                )
            ),
            current_step TEXT,
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1 AND max_attempts <= 20),
            next_retry_at TEXT,
            lease_owner TEXT,
            lease_token TEXT,
            lease_expires_at TEXT,
            heartbeat_at TEXT,
            last_error_category TEXT,
            last_error_message TEXT,
            input_refs_json TEXT NOT NULL DEFAULT '{}',
            result_summary_json TEXT NOT NULL DEFAULT '{}',
            cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK (cancel_requested IN (0, 1)),
            created_at TEXT NOT NULL,
            started_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL
        );

        INSERT INTO workflow_runs_v12 SELECT * FROM workflow_runs;
        DROP TABLE workflow_runs;
        ALTER TABLE workflow_runs_v12 RENAME TO workflow_runs;

        CREATE UNIQUE INDEX IF NOT EXISTS uq_workflow_runs_active_or_done_idempotency
            ON workflow_runs (owner_id, idempotency_key)
            WHERE status IN ('pending', 'running', 'retrying', 'completed');

        CREATE INDEX IF NOT EXISTS idx_workflow_runs_owner_created
            ON workflow_runs (owner_id, created_at DESC, id DESC);

        CREATE TABLE IF NOT EXISTS workflow_steps_v12 (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            workflow_id TEXT NOT NULL REFERENCES workflow_runs(id) ON DELETE CASCADE,
            step_name TEXT NOT NULL CHECK (
                step_name IN (
                    'discovery_crawl',
                    'job_observation',
                    'employer_resolution_research',
                    'vacancy_verification',
                    'relevance_evaluation',
                    'opportunity_decisions',
                    'action_queue_refresh',
                    'revoke_sessions',
                    'revoke_keys',
                    'delete_storage_objects',
                    'purge_tenant_records',
                    'cleanup_expired_sessions',
                    'cleanup_preview_tokens',
                    'cleanup_abandoned_uploads',
                    'cleanup_ephemeral_objects',
                    'cleanup_deletion_retries'
                )
            ),
            step_order INTEGER NOT NULL CHECK (step_order >= 1),
            status TEXT NOT NULL CHECK (
                status IN ('pending', 'running', 'completed', 'skipped', 'failed', 'cancelled')
            ),
            attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
            lease_token TEXT,
            lease_expires_at TEXT,
            last_error_category TEXT,
            last_error_message TEXT,
            output_summary_json TEXT NOT NULL DEFAULT '{}',
            started_at TEXT,
            completed_at TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE (workflow_id, step_name)
        );

        INSERT INTO workflow_steps_v12 SELECT * FROM workflow_steps;
        DROP TABLE workflow_steps;
        ALTER TABLE workflow_steps_v12 RENAME TO workflow_steps;

        CREATE INDEX IF NOT EXISTS idx_workflow_steps_workflow_order
            ON workflow_steps (owner_id, workflow_id, step_order ASC);

        CREATE TABLE IF NOT EXISTS account_deletion_jobs (
            id TEXT PRIMARY KEY,
            owner_id TEXT,
            owner_id_sha256 TEXT NOT NULL UNIQUE,
            workflow_id TEXT,
            status TEXT NOT NULL CHECK (
                status IN (
                    'pending',
                    'revoking_keys',
                    'deleting_objects',
                    'purging_records',
                    'completed',
                    'partial_failure',
                    'failed'
                )
            ),
            pending_object_keys_json TEXT NOT NULL DEFAULT '[]',
            keys_revoked_count INTEGER NOT NULL DEFAULT 0 CHECK (keys_revoked_count >= 0),
            objects_deleted_count INTEGER NOT NULL DEFAULT 0 CHECK (objects_deleted_count >= 0),
            records_purged INTEGER NOT NULL DEFAULT 0 CHECK (records_purged IN (0, 1)),
            last_error_category TEXT,
            last_error_message TEXT,
            requested_at TEXT NOT NULL,
            completed_at TEXT,
            updated_at TEXT NOT NULL
        );

        PRAGMA foreign_keys = ON;
        """,
    ),
    Migration(
        version=13,
        name="0013_aws_free_storage_provider",
        sql="""
        PRAGMA foreign_keys = OFF;

        CREATE TABLE document_assets_v13 (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            profile_id TEXT REFERENCES candidate_profiles(id) ON DELETE CASCADE,
            prep_id TEXT REFERENCES application_preparations(id) ON DELETE SET NULL,
            document_kind TEXT NOT NULL CHECK (
                document_kind IN (
                    'resume_source',
                    'application_export_pdf',
                    'application_export_docx',
                    'application_export_markdown'
                )
            ),
            storage_provider TEXT NOT NULL CHECK (
                storage_provider IN ('local_filesystem', 'vercel_blob')
            ),
            storage_bucket TEXT NOT NULL,
            staging_object_key TEXT,
            encrypted_object_key TEXT,
            ephemeral_download_key TEXT,
            ephemeral_download_expires_at TEXT,
            upload_state TEXT NOT NULL CHECK (
                upload_state IN (
                    'pending_upload',
                    'uploaded',
                    'verified',
                    'processing',
                    'processed',
                    'failed',
                    'expired',
                    'deleted'
                )
            ),
            content_type TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            expected_size_bytes INTEGER,
            expected_sha256 TEXT,
            actual_size_bytes INTEGER,
            actual_sha256 TEXT,
            blob_encryption_key_version INTEGER,
            extracted_text TEXT,
            character_count INTEGER,
            page_count INTEGER,
            extraction_status TEXT,
            warnings_json TEXT NOT NULL,
            extraction_metadata_json TEXT,
            error_code TEXT,
            error_message TEXT,
            upload_intent_expires_at TEXT,
            verified_at TEXT,
            processed_at TEXT,
            deleted_at TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        INSERT INTO document_assets_v13 SELECT * FROM document_assets;
        DROP TABLE document_assets;
        ALTER TABLE document_assets_v13 RENAME TO document_assets;

        CREATE INDEX IF NOT EXISTS idx_document_assets_owner_state
            ON document_assets (owner_id, upload_state, updated_at DESC);

        CREATE INDEX IF NOT EXISTS idx_document_assets_owner_profile
            ON document_assets (owner_id, profile_id, created_at DESC);

        PRAGMA foreign_keys = ON;
        """,
    ),
)


def apply_migrations(connection: Any) -> int:
    """Apply pending schema migrations inside an encrypted database transaction."""
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );
        """
    )

    rows = connection.execute("SELECT version FROM schema_migrations;").fetchall()
    applied_versions = {int(row[0]) for row in rows}

    applied_count = 0
    for migration in MIGRATIONS:
        if migration.version in applied_versions:
            continue
        with connection:
            connection.executescript(migration.sql)
            connection.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?);",
                (
                    migration.version,
                    migration.name,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        applied_count += 1

    return applied_count
