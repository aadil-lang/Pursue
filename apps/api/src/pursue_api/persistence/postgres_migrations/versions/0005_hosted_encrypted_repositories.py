"""P2-04: Enforce encrypted candidate payloads (no plaintext fallback) and Zone A catalog procs.

Revision ID: 0005_encrypted_repos
Revises: 0004_hosted_auth_and_sessions
Create Date: 2026-12-05
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0005_encrypted_repos"
down_revision: Union[str, Sequence[str], None] = "0004_hosted_auth_and_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")


def _validated_app_role() -> str:
    raw = context.config.attributes.get("app_role", "pursue_app")
    role = str(raw).strip() if raw is not None else "pursue_app"
    if not _IDENT_RE.fullmatch(role):
        raise ValueError("Invalid PostgreSQL role identifier for app_role.")
    return role


def upgrade() -> None:
    app_role = _validated_app_role()

    op.execute(
        f"""
        -- ---------------------------------------------------------------------
        -- 1. Enforce zero plaintext fallback across all Zone B candidate tables
        -- ---------------------------------------------------------------------
        ALTER TABLE candidate_profiles
            ADD CONSTRAINT chk_p204_candidate_profiles_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND profile_json IS NULL
            );

        ALTER TABLE profile_versions
            ALTER COLUMN change_reason DROP NOT NULL;
        ALTER TABLE profile_versions
            ADD CONSTRAINT chk_p204_profile_versions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND profile_json IS NULL
                AND change_reason IS NULL
            );

        ALTER TABLE evidence_records
            ADD CONSTRAINT chk_p204_evidence_records_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND claim IS NULL
                AND value_json IS NULL
                AND source_reference IS NULL
                AND supporting_excerpt IS NULL
                AND resolution_note IS NULL
            );

        ALTER TABLE opportunity_strategies
            ALTER COLUMN allowed_locations_json DROP NOT NULL,
            ALTER COLUMN hard_constraints_json DROP NOT NULL;
        ALTER TABLE opportunity_strategies
            ADD CONSTRAINT chk_p204_opportunity_strategies_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND compensation_min_override IS NULL
                AND compensation_target_override IS NULL
                AND compensation_currency_override IS NULL
                AND allowed_locations_json IS NULL
                AND hard_constraints_json IS NULL
                AND temporary_mode_reason IS NULL
                AND previous_settings_snapshot_json IS NULL
            );

        ALTER TABLE opportunity_strategy_versions
            ALTER COLUMN change_summary DROP NOT NULL;
        ALTER TABLE opportunity_strategy_versions
            ADD CONSTRAINT chk_p204_strategy_versions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND strategy_snapshot_json IS NULL
                AND change_summary IS NULL
            );

        ALTER TABLE job_evaluations
            ADD CONSTRAINT chk_p204_job_evaluations_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND result_json IS NULL
            );

        ALTER TABLE opportunity_feedback
            ADD CONSTRAINT chk_p204_opportunity_feedback_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND note IS NULL
            );

        ALTER TABLE opportunity_decisions
            ADD CONSTRAINT chk_p204_opportunity_decisions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND result_json IS NULL
            );

        ALTER TABLE opportunity_decision_history
            ADD CONSTRAINT chk_p204_decision_history_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND result_json IS NULL
            );

        ALTER TABLE decision_feedback
            ADD CONSTRAINT chk_p204_decision_feedback_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND note IS NULL
            );

        ALTER TABLE application_preparations
            ADD CONSTRAINT chk_p204_application_preps_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND original_resume_reference IS NULL
                AND original_resume_text IS NULL
                AND submission_note IS NULL
            );

        ALTER TABLE application_resume_versions
            ALTER COLUMN proposed_changes_json DROP NOT NULL,
            ALTER COLUMN claims_json DROP NOT NULL,
            ALTER COLUMN warnings_json DROP NOT NULL;
        ALTER TABLE application_resume_versions
            ADD CONSTRAINT chk_p204_app_resume_versions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND summary_text IS NULL
                AND rendered_text IS NULL
                AND proposed_changes_json IS NULL
                AND claims_json IS NULL
                AND warnings_json IS NULL
            );

        ALTER TABLE application_cover_letter_versions
            ALTER COLUMN claims_json DROP NOT NULL,
            ALTER COLUMN warnings_json DROP NOT NULL;
        ALTER TABLE application_cover_letter_versions
            ADD CONSTRAINT chk_p204_app_cover_versions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND letter_text IS NULL
                AND claims_json IS NULL
                AND warnings_json IS NULL
            );

        ALTER TABLE application_question_responses
            ALTER COLUMN question_prompt DROP NOT NULL,
            ALTER COLUMN claims_json DROP NOT NULL,
            ALTER COLUMN missing_information_json DROP NOT NULL,
            ALTER COLUMN warnings_json DROP NOT NULL;
        ALTER TABLE application_question_responses
            ADD CONSTRAINT chk_p204_app_questions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND question_prompt IS NULL
                AND answer_text IS NULL
                AND concise_alternative IS NULL
                AND claims_json IS NULL
                AND missing_information_json IS NULL
                AND warnings_json IS NULL
            );

        ALTER TABLE application_exports
            ADD COLUMN IF NOT EXISTS encrypted_payload BYTEA,
            ADD COLUMN IF NOT EXISTS encryption_key_version INTEGER;
        ALTER TABLE application_exports
            ALTER COLUMN filename DROP NOT NULL;
        ALTER TABLE application_exports
            ADD CONSTRAINT chk_p204_app_exports_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND filename IS NULL
            );

        ALTER TABLE interview_preparations
            ADD CONSTRAINT chk_p204_interview_preps_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND plan_json IS NULL
                AND topics_json IS NULL
            );

        ALTER TABLE interview_insights
            ALTER COLUMN title DROP NOT NULL,
            ALTER COLUMN summary DROP NOT NULL,
            ALTER COLUMN anecdote_notice DROP NOT NULL;
        ALTER TABLE interview_insights
            ADD CONSTRAINT chk_p204_interview_insights_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND title IS NULL
                AND summary IS NULL
                AND source_url IS NULL
                AND anecdote_notice IS NULL
                AND excerpt IS NULL
            );

        ALTER TABLE interview_questions
            ALTER COLUMN question_text DROP NOT NULL,
            ALTER COLUMN rationale DROP NOT NULL,
            ALTER COLUMN evidence_ids_json DROP NOT NULL,
            ALTER COLUMN source_attribute_paths_json DROP NOT NULL,
            ALTER COLUMN missing_information_json DROP NOT NULL,
            ALTER COLUMN follow_up_angles_json DROP NOT NULL,
            ALTER COLUMN confirmation_disclaimer DROP NOT NULL;
        ALTER TABLE interview_questions
            ADD CONSTRAINT chk_p204_interview_questions_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND question_text IS NULL
                AND rationale IS NULL
                AND evidence_ids_json IS NULL
                AND source_attribute_paths_json IS NULL
                AND missing_information_json IS NULL
                AND follow_up_angles_json IS NULL
                AND preparation_notes IS NULL
                AND clarification_note IS NULL
                AND confirmation_disclaimer IS NULL
            );

        ALTER TABLE interview_mock_turns
            ALTER COLUMN question_text DROP NOT NULL;
        ALTER TABLE interview_mock_turns
            ADD CONSTRAINT chk_p204_interview_mock_turns_enc_only
            CHECK (
                encrypted_payload IS NOT NULL
                AND encryption_key_version IS NOT NULL
                AND question_text IS NULL
                AND adaptation_reason IS NULL
                AND answer_text IS NULL
                AND evaluation_json IS NULL
            );

        -- ---------------------------------------------------------------------
        -- 2. Narrow SECURITY DEFINER Zone A shared-catalog writer functions
        --    (preserves pursue_app SELECT-only privilege on Zone A tables)
        -- ---------------------------------------------------------------------
        CREATE OR REPLACE FUNCTION pub_register_or_get_discovery_source(
            p_id UUID,
            p_adapter_type TEXT,
            p_employer_name TEXT,
            p_board_identifier TEXT,
            p_career_page_url TEXT,
            p_poll_interval_seconds INTEGER,
            p_enabled BOOLEAN,
            p_now TIMESTAMPTZ
        ) RETURNS UUID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_existing_id UUID;
        BEGIN
            IF p_board_identifier IS NOT NULL THEN
                SELECT id INTO v_existing_id
                FROM public_discovery_sources
                WHERE adapter_type = p_adapter_type
                  AND board_identifier = p_board_identifier;
            ELSIF p_career_page_url IS NOT NULL THEN
                SELECT id INTO v_existing_id
                FROM public_discovery_sources
                WHERE adapter_type = p_adapter_type
                  AND career_page_url = p_career_page_url;
            END IF;

            IF v_existing_id IS NOT NULL THEN
                RETURN v_existing_id;
            END IF;

            INSERT INTO public_discovery_sources (
                id, adapter_type, employer_name, board_identifier, career_page_url,
                poll_interval_seconds, enabled, health_status, consecutive_failures,
                created_at, updated_at
            ) VALUES (
                p_id, p_adapter_type, p_employer_name, p_board_identifier, p_career_page_url,
                p_poll_interval_seconds, p_enabled, 'unverified', 0, p_now, p_now
            );
            RETURN p_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_create_crawl_run(
            p_id UUID,
            p_source_id UUID,
            p_trigger_type TEXT,
            p_status TEXT,
            p_started_at TIMESTAMPTZ,
            p_warnings_json JSONB
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_crawl_runs (
                id, source_id, trigger_type, status, started_at, warnings_json
            ) VALUES (
                p_id, p_source_id, p_trigger_type, p_status, p_started_at, COALESCE(p_warnings_json, '[]'::jsonb)
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_cancel_stale_crawl_runs(
            p_finished_at TIMESTAMPTZ
        ) RETURNS INTEGER
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_count INTEGER := 0;
        BEGIN
            UPDATE public_crawl_runs
               SET status = 'cancelled',
                   finished_at = p_finished_at,
                   error_code = 'interrupted_shutdown',
                   error_message = COALESCE(
                       error_message,
                       'Crawl was interrupted by an unclean shutdown and cancelled on startup.'
                   )
             WHERE status = 'running';
            GET DIAGNOSTICS v_count = ROW_COUNT;
            RETURN v_count;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_upsert_job(
            p_id UUID,
            p_source_id UUID,
            p_source_kind TEXT,
            p_external_listing_id TEXT,
            p_canonical_dedup_key TEXT,
            p_employer_name TEXT,
            p_title TEXT,
            p_description TEXT,
            p_responsibilities_json JSONB,
            p_qualifications_json JSONB,
            p_location TEXT,
            p_work_arrangement TEXT,
            p_employment_type TEXT,
            p_experience_requirements TEXT,
            p_compensation_json JSONB,
            p_application_url TEXT,
            p_source_published_at TIMESTAMPTZ,
            p_now TIMESTAMPTZ,
            p_last_changed_at TIMESTAMPTZ,
            p_status TEXT,
            p_content_fingerprint TEXT,
            p_raw_metadata_json JSONB
        ) RETURNS UUID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_job_id UUID;
        BEGIN
            INSERT INTO public_jobs (
                id, source_id, source_kind, external_listing_id, canonical_dedup_key,
                employer_name, title, description, responsibilities_json, qualifications_json,
                location, work_arrangement, employment_type, experience_requirements,
                compensation_json, application_url, source_published_at, first_seen_at,
                last_verified_at, last_changed_at, status, content_fingerprint, raw_metadata_json
            ) VALUES (
                p_id, p_source_id, p_source_kind, p_external_listing_id, p_canonical_dedup_key,
                p_employer_name, p_title, p_description, p_responsibilities_json, p_qualifications_json,
                p_location, p_work_arrangement, p_employment_type, p_experience_requirements,
                p_compensation_json, p_application_url, p_source_published_at, p_now,
                p_now, p_last_changed_at, p_status, p_content_fingerprint, p_raw_metadata_json
            )
            ON CONFLICT (source_id, external_listing_id) DO UPDATE SET
                canonical_dedup_key = EXCLUDED.canonical_dedup_key,
                employer_name = EXCLUDED.employer_name,
                title = EXCLUDED.title,
                description = EXCLUDED.description,
                responsibilities_json = EXCLUDED.responsibilities_json,
                qualifications_json = EXCLUDED.qualifications_json,
                location = EXCLUDED.location,
                work_arrangement = EXCLUDED.work_arrangement,
                employment_type = EXCLUDED.employment_type,
                experience_requirements = EXCLUDED.experience_requirements,
                compensation_json = EXCLUDED.compensation_json,
                application_url = EXCLUDED.application_url,
                source_published_at = COALESCE(EXCLUDED.source_published_at, public_jobs.source_published_at),
                last_verified_at = EXCLUDED.last_verified_at,
                last_changed_at = EXCLUDED.last_changed_at,
                status = EXCLUDED.status,
                content_fingerprint = EXCLUDED.content_fingerprint,
                raw_metadata_json = EXCLUDED.raw_metadata_json
            RETURNING id INTO v_job_id;
            RETURN v_job_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_mark_job_expired(
            p_job_id UUID,
            p_now TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            UPDATE public_jobs
               SET status = 'expired',
                   last_changed_at = p_now
             WHERE id = p_job_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_insert_job_observation(
            p_id UUID,
            p_job_id UUID,
            p_crawl_run_id UUID,
            p_event_type TEXT,
            p_content_fingerprint TEXT,
            p_snapshot_json JSONB,
            p_observed_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_job_observations (
                id, job_id, crawl_run_id, event_type, content_fingerprint, snapshot_json, observed_at
            ) VALUES (
                p_id, p_job_id, p_crawl_run_id, p_event_type, p_content_fingerprint, p_snapshot_json, p_observed_at
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_complete_source_and_run_success(
            p_source_id UUID,
            p_run_id UUID,
            p_page_structure_fingerprint TEXT,
            p_jobs_seen INTEGER,
            p_jobs_new INTEGER,
            p_jobs_updated INTEGER,
            p_jobs_reposted INTEGER,
            p_jobs_expired INTEGER,
            p_duplicates_detected INTEGER,
            p_warnings_json JSONB,
            p_now TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            UPDATE public_discovery_sources
               SET health_status = 'healthy',
                   consecutive_failures = 0,
                   last_run_at = p_now,
                   last_success_at = p_now,
                   last_error_code = NULL,
                   last_error_message = NULL,
                   page_structure_fingerprint = COALESCE(p_page_structure_fingerprint, page_structure_fingerprint),
                   updated_at = p_now
             WHERE id = p_source_id;

            UPDATE public_crawl_runs
               SET status = 'succeeded',
                   finished_at = p_now,
                   jobs_seen = p_jobs_seen,
                   jobs_new = p_jobs_new,
                   jobs_updated = p_jobs_updated,
                   jobs_reposted = p_jobs_reposted,
                   jobs_expired = p_jobs_expired,
                   duplicates_detected = p_duplicates_detected,
                   warnings_json = COALESCE(p_warnings_json, '[]'::jsonb)
             WHERE id = p_run_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_complete_source_and_run_failure(
            p_source_id UUID,
            p_run_id UUID,
            p_next_health TEXT,
            p_next_failures INTEGER,
            p_run_status TEXT,
            p_error_code TEXT,
            p_error_message TEXT,
            p_warnings_json JSONB,
            p_now TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            UPDATE public_discovery_sources
               SET health_status = p_next_health,
                   consecutive_failures = p_next_failures,
                   last_run_at = p_now,
                   last_error_code = p_error_code,
                   last_error_message = p_error_message,
                   updated_at = p_now
             WHERE id = p_source_id;

            UPDATE public_crawl_runs
               SET status = p_run_status,
                   finished_at = p_now,
                   warnings_json = COALESCE(p_warnings_json, '[]'::jsonb),
                   error_code = p_error_code,
                   error_message = p_error_message
             WHERE id = p_run_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_upsert_employer(
            p_id UUID,
            p_canonical_name TEXT,
            p_normalized_name TEXT,
            p_employer_kind TEXT,
            p_official_website TEXT,
            p_official_domain TEXT,
            p_careers_page_url TEXT,
            p_identity_status TEXT,
            p_identity_confidence DOUBLE PRECISION,
            p_industry TEXT,
            p_summary TEXT,
            p_products_services_json JSONB,
            p_engineering_focus_json JSONB,
            p_locations_json JSONB,
            p_public_hiring_notes TEXT,
            p_last_researched_at TIMESTAMPTZ,
            p_stale_after_hours INTEGER,
            p_created_at TIMESTAMPTZ,
            p_updated_at TIMESTAMPTZ
        ) RETURNS UUID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_employers (
                id, canonical_name, normalized_name, employer_kind,
                official_website, official_domain, careers_page_url,
                identity_status, identity_confidence, industry, summary,
                products_services_json, engineering_focus_json, locations_json,
                public_hiring_notes, last_researched_at, stale_after_hours,
                created_at, updated_at
            ) VALUES (
                p_id, p_canonical_name, p_normalized_name, p_employer_kind,
                p_official_website, p_official_domain, p_careers_page_url,
                p_identity_status, p_identity_confidence, p_industry, p_summary,
                p_products_services_json, p_engineering_focus_json, p_locations_json,
                p_public_hiring_notes, p_last_researched_at, p_stale_after_hours,
                p_created_at, p_updated_at
            )
            ON CONFLICT (id) DO UPDATE SET
                canonical_name = EXCLUDED.canonical_name,
                normalized_name = EXCLUDED.normalized_name,
                employer_kind = EXCLUDED.employer_kind,
                official_website = EXCLUDED.official_website,
                official_domain = EXCLUDED.official_domain,
                careers_page_url = EXCLUDED.careers_page_url,
                identity_status = EXCLUDED.identity_status,
                identity_confidence = EXCLUDED.identity_confidence,
                industry = EXCLUDED.industry,
                summary = EXCLUDED.summary,
                products_services_json = EXCLUDED.products_services_json,
                engineering_focus_json = EXCLUDED.engineering_focus_json,
                locations_json = EXCLUDED.locations_json,
                public_hiring_notes = EXCLUDED.public_hiring_notes,
                last_researched_at = EXCLUDED.last_researched_at,
                stale_after_hours = EXCLUDED.stale_after_hours,
                updated_at = EXCLUDED.updated_at;
            RETURN p_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_upsert_employer_alias(
            p_id UUID,
            p_employer_id UUID,
            p_alias_name TEXT,
            p_normalized_alias TEXT,
            p_alias_kind TEXT,
            p_source_id UUID,
            p_board_identifier TEXT,
            p_domain TEXT,
            p_confidence DOUBLE PRECISION,
            p_resolution_status TEXT,
            p_rationale TEXT,
            p_created_at TIMESTAMPTZ,
            p_updated_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_employer_aliases (
                id, employer_id, alias_name, normalized_alias, alias_kind,
                source_id, board_identifier, domain, confidence, resolution_status,
                rationale, created_at, updated_at
            ) VALUES (
                p_id, p_employer_id, p_alias_name, p_normalized_alias, p_alias_kind,
                p_source_id, p_board_identifier, p_domain, p_confidence, p_resolution_status,
                p_rationale, p_created_at, p_updated_at
            )
            ON CONFLICT (employer_id, normalized_alias, alias_kind) DO UPDATE SET
                alias_name = EXCLUDED.alias_name,
                source_id = COALESCE(EXCLUDED.source_id, public_employer_aliases.source_id),
                board_identifier = COALESCE(EXCLUDED.board_identifier, public_employer_aliases.board_identifier),
                domain = COALESCE(EXCLUDED.domain, public_employer_aliases.domain),
                confidence = EXCLUDED.confidence,
                resolution_status = CASE
                    WHEN public_employer_aliases.resolution_status IN ('confirmed', 'rejected')
                    THEN public_employer_aliases.resolution_status
                    ELSE EXCLUDED.resolution_status
                END,
                rationale = EXCLUDED.rationale,
                updated_at = EXCLUDED.updated_at;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_update_employer_alias_status(
            p_employer_id UUID,
            p_alias_id UUID,
            p_status TEXT,
            p_rationale TEXT,
            p_updated_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            UPDATE public_employer_aliases
               SET resolution_status = p_status,
                   rationale = p_rationale,
                   updated_at = p_updated_at
             WHERE employer_id = p_employer_id
               AND id = p_alias_id;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_add_employer_evidence(
            p_id UUID,
            p_employer_id UUID,
            p_field_name TEXT,
            p_claim TEXT,
            p_value_text TEXT,
            p_source_url TEXT,
            p_source_type TEXT,
            p_retrieved_at TIMESTAMPTZ,
            p_excerpt TEXT,
            p_confidence DOUBLE PRECISION,
            p_verification_status TEXT,
            p_created_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_employer_evidence (
                id, employer_id, field_name, claim, value_text, source_url,
                source_type, retrieved_at, excerpt, confidence, verification_status, created_at
            ) VALUES (
                p_id, p_employer_id, p_field_name, p_claim, p_value_text, p_source_url,
                p_source_type, p_retrieved_at, p_excerpt, p_confidence, p_verification_status, p_created_at
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_save_employer_snapshot(
            p_id UUID,
            p_employer_id UUID,
            p_overview TEXT,
            p_official_website TEXT,
            p_industry TEXT,
            p_products_and_services_json JSONB,
            p_engineering_and_tech_json JSONB,
            p_documented_locations_json JSONB,
            p_careers_page_url TEXT,
            p_public_hiring_info TEXT,
            p_conflicting_fields_json JSONB,
            p_source_urls_json JSONB,
            p_retrieved_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_employer_snapshots (
                id, employer_id, overview, official_website, industry,
                products_and_services_json, engineering_and_tech_json,
                documented_locations_json, careers_page_url, public_hiring_info,
                conflicting_fields_json, source_urls_json, retrieved_at
            ) VALUES (
                p_id, p_employer_id, p_overview, p_official_website, p_industry,
                p_products_and_services_json, p_engineering_and_tech_json,
                p_documented_locations_json, p_careers_page_url, p_public_hiring_info,
                p_conflicting_fields_json, p_source_urls_json, p_retrieved_at
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_save_vacancy_verification(
            p_id UUID,
            p_job_id UUID,
            p_employer_id UUID,
            p_status TEXT,
            p_confidence DOUBLE PRECISION,
            p_originates_from_official_source BOOLEAN,
            p_application_url_valid BOOLEAN,
            p_application_url_belongs_to_employer BOOLEAN,
            p_recently_verified BOOLEAN,
            p_multi_source_confirmed BOOLEAN,
            p_source_conflict_detected BOOLEAN,
            p_employer_identity_established BOOLEAN,
            p_original_published_at TIMESTAMPTZ,
            p_first_seen_at TIMESTAMPTZ,
            p_last_verified_at TIMESTAMPTZ,
            p_checks_performed_json JSONB,
            p_conflicting_or_missing_notes_json JSONB,
            p_rationale TEXT,
            p_verified_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_vacancy_verifications (
                id, job_id, employer_id, status, confidence,
                originates_from_official_source, application_url_valid,
                application_url_belongs_to_employer, recently_verified,
                multi_source_confirmed, source_conflict_detected,
                employer_identity_established, original_published_at,
                first_seen_at, last_verified_at, checks_performed_json,
                conflicting_or_missing_notes_json, rationale, verified_at
            ) VALUES (
                p_id, p_job_id, p_employer_id, p_status, p_confidence,
                p_originates_from_official_source, p_application_url_valid,
                p_application_url_belongs_to_employer, p_recently_verified,
                p_multi_source_confirmed, p_source_conflict_detected,
                p_employer_identity_established, p_original_published_at,
                p_first_seen_at, p_last_verified_at, p_checks_performed_json,
                p_conflicting_or_missing_notes_json, p_rationale, p_verified_at
            );
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_upsert_duplicate_relation(
            p_id UUID,
            p_job_id UUID,
            p_related_job_id UUID,
            p_employer_id UUID,
            p_relationship_type TEXT,
            p_confidence DOUBLE PRECISION,
            p_auto_merged BOOLEAN,
            p_rationale TEXT,
            p_detected_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_job_duplicate_relations (
                id, job_id, related_job_id, employer_id, relationship_type,
                confidence, auto_merged, rationale, detected_at
            ) VALUES (
                p_id, p_job_id, p_related_job_id, p_employer_id, p_relationship_type,
                p_confidence, p_auto_merged, p_rationale, p_detected_at
            )
            ON CONFLICT (job_id, related_job_id, relationship_type) DO UPDATE SET
                confidence = EXCLUDED.confidence,
                rationale = EXCLUDED.rationale,
                detected_at = EXCLUDED.detected_at;
        END;
        $$;

        CREATE OR REPLACE FUNCTION pub_record_employer_research_run(
            p_id UUID,
            p_employer_id UUID,
            p_status TEXT,
            p_providers_queried_json JSONB,
            p_evidence_added INTEGER,
            p_warnings_json JSONB,
            p_error_code TEXT,
            p_error_message TEXT,
            p_started_at TIMESTAMPTZ,
            p_finished_at TIMESTAMPTZ
        ) RETURNS VOID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            INSERT INTO public_employer_research_runs (
                id, employer_id, status, providers_queried_json, evidence_added,
                warnings_json, error_code, error_message, started_at, finished_at
            ) VALUES (
                p_id, p_employer_id, p_status, p_providers_queried_json, p_evidence_added,
                p_warnings_json, p_error_code, p_error_message, p_started_at, p_finished_at
            );
        END;
        $$;

        REVOKE ALL ON FUNCTION
            pub_register_or_get_discovery_source(UUID, TEXT, TEXT, TEXT, TEXT, INTEGER, BOOLEAN, TIMESTAMPTZ),
            pub_create_crawl_run(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ, JSONB),
            pub_cancel_stale_crawl_runs(TIMESTAMPTZ),
            pub_upsert_job(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, JSONB, TEXT, TEXT, TEXT, TEXT, JSONB, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, TEXT, TEXT, JSONB),
            pub_mark_job_expired(UUID, TIMESTAMPTZ),
            pub_insert_job_observation(UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ),
            pub_complete_source_and_run_success(UUID, UUID, TEXT, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, JSONB, TIMESTAMPTZ),
            pub_complete_source_and_run_failure(UUID, UUID, TEXT, INTEGER, TEXT, TEXT, TEXT, JSONB, TIMESTAMPTZ),
            pub_upsert_employer(UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TIMESTAMPTZ, INTEGER, TIMESTAMPTZ, TIMESTAMPTZ),
            pub_upsert_employer_alias(UUID, UUID, TEXT, TEXT, TEXT, UUID, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ),
            pub_update_employer_alias_status(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ),
            pub_add_employer_evidence(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT, DOUBLE PRECISION, TEXT, TIMESTAMPTZ),
            pub_save_employer_snapshot(UUID, UUID, TEXT, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TEXT, JSONB, JSONB, TIMESTAMPTZ),
            pub_save_vacancy_verification(UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, JSONB, JSONB, TEXT, TIMESTAMPTZ),
            pub_upsert_duplicate_relation(UUID, UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, TEXT, TIMESTAMPTZ),
            pub_record_employer_research_run(UUID, UUID, TEXT, JSONB, INTEGER, JSONB, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
        FROM PUBLIC;

        GRANT EXECUTE ON FUNCTION
            pub_register_or_get_discovery_source(UUID, TEXT, TEXT, TEXT, TEXT, INTEGER, BOOLEAN, TIMESTAMPTZ),
            pub_create_crawl_run(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ, JSONB),
            pub_cancel_stale_crawl_runs(TIMESTAMPTZ),
            pub_upsert_job(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, JSONB, TEXT, TEXT, TEXT, TEXT, JSONB, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, TEXT, TEXT, JSONB),
            pub_mark_job_expired(UUID, TIMESTAMPTZ),
            pub_insert_job_observation(UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ),
            pub_complete_source_and_run_success(UUID, UUID, TEXT, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, JSONB, TIMESTAMPTZ),
            pub_complete_source_and_run_failure(UUID, UUID, TEXT, INTEGER, TEXT, TEXT, TEXT, JSONB, TIMESTAMPTZ),
            pub_upsert_employer(UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TIMESTAMPTZ, INTEGER, TIMESTAMPTZ, TIMESTAMPTZ),
            pub_upsert_employer_alias(UUID, UUID, TEXT, TEXT, TEXT, UUID, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ),
            pub_update_employer_alias_status(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ),
            pub_add_employer_evidence(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT, DOUBLE PRECISION, TEXT, TIMESTAMPTZ),
            pub_save_employer_snapshot(UUID, UUID, TEXT, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TEXT, JSONB, JSONB, TIMESTAMPTZ),
            pub_save_vacancy_verification(UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, JSONB, JSONB, TEXT, TIMESTAMPTZ),
            pub_upsert_duplicate_relation(UUID, UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, TEXT, TIMESTAMPTZ),
            pub_record_employer_research_run(UUID, UUID, TEXT, JSONB, INTEGER, JSONB, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ)
        TO {app_role};
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP FUNCTION IF EXISTS pub_record_employer_research_run(UUID, UUID, TEXT, JSONB, INTEGER, JSONB, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_upsert_duplicate_relation(UUID, UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, TEXT, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_save_vacancy_verification(UUID, UUID, UUID, TEXT, DOUBLE PRECISION, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, BOOLEAN, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, JSONB, JSONB, TEXT, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_save_employer_snapshot(UUID, UUID, TEXT, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TEXT, JSONB, JSONB, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_add_employer_evidence(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TIMESTAMPTZ, TEXT, DOUBLE PRECISION, TEXT, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_update_employer_alias_status(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_upsert_employer_alias(UUID, UUID, TEXT, TEXT, TEXT, UUID, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_upsert_employer(UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, DOUBLE PRECISION, TEXT, TEXT, JSONB, JSONB, JSONB, TEXT, TIMESTAMPTZ, INTEGER, TIMESTAMPTZ, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_complete_source_and_run_failure(UUID, UUID, TEXT, INTEGER, TEXT, TEXT, TEXT, JSONB, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_complete_source_and_run_success(UUID, UUID, TEXT, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, JSONB, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_insert_job_observation(UUID, UUID, UUID, TEXT, TEXT, JSONB, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_mark_job_expired(UUID, TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_upsert_job(UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, JSONB, JSONB, TEXT, TEXT, TEXT, TEXT, JSONB, TEXT, TIMESTAMPTZ, TIMESTAMPTZ, TIMESTAMPTZ, TEXT, TEXT, JSONB);
        DROP FUNCTION IF EXISTS pub_cancel_stale_crawl_runs(TIMESTAMPTZ);
        DROP FUNCTION IF EXISTS pub_create_crawl_run(UUID, UUID, TEXT, TEXT, TIMESTAMPTZ, JSONB);
        DROP FUNCTION IF EXISTS pub_register_or_get_discovery_source(UUID, TEXT, TEXT, TEXT, TEXT, INTEGER, BOOLEAN, TIMESTAMPTZ);

        ALTER TABLE interview_mock_turns DROP CONSTRAINT IF EXISTS chk_p204_interview_mock_turns_enc_only;
        ALTER TABLE interview_mock_turns ALTER COLUMN question_text SET NOT NULL;

        ALTER TABLE interview_questions DROP CONSTRAINT IF EXISTS chk_p204_interview_questions_enc_only;
        ALTER TABLE interview_questions
            ALTER COLUMN question_text SET NOT NULL,
            ALTER COLUMN rationale SET NOT NULL,
            ALTER COLUMN evidence_ids_json SET NOT NULL,
            ALTER COLUMN source_attribute_paths_json SET NOT NULL,
            ALTER COLUMN missing_information_json SET NOT NULL,
            ALTER COLUMN follow_up_angles_json SET NOT NULL,
            ALTER COLUMN confirmation_disclaimer SET NOT NULL;

        ALTER TABLE interview_insights DROP CONSTRAINT IF EXISTS chk_p204_interview_insights_enc_only;
        ALTER TABLE interview_insights
            ALTER COLUMN title SET NOT NULL,
            ALTER COLUMN summary SET NOT NULL,
            ALTER COLUMN anecdote_notice SET NOT NULL;

        ALTER TABLE interview_preparations DROP CONSTRAINT IF EXISTS chk_p204_interview_preps_enc_only;

        ALTER TABLE application_exports DROP CONSTRAINT IF EXISTS chk_p204_app_exports_enc_only;
        ALTER TABLE application_exports ALTER COLUMN filename SET NOT NULL;
        ALTER TABLE application_exports DROP COLUMN IF EXISTS encryption_key_version, DROP COLUMN IF EXISTS encrypted_payload;

        ALTER TABLE application_question_responses DROP CONSTRAINT IF EXISTS chk_p204_app_questions_enc_only;
        ALTER TABLE application_question_responses
            ALTER COLUMN question_prompt SET NOT NULL,
            ALTER COLUMN claims_json SET NOT NULL,
            ALTER COLUMN missing_information_json SET NOT NULL,
            ALTER COLUMN warnings_json SET NOT NULL;

        ALTER TABLE application_cover_letter_versions DROP CONSTRAINT IF EXISTS chk_p204_app_cover_versions_enc_only;
        ALTER TABLE application_cover_letter_versions
            ALTER COLUMN claims_json SET NOT NULL,
            ALTER COLUMN warnings_json SET NOT NULL;

        ALTER TABLE application_resume_versions DROP CONSTRAINT IF EXISTS chk_p204_app_resume_versions_enc_only;
        ALTER TABLE application_resume_versions
            ALTER COLUMN proposed_changes_json SET NOT NULL,
            ALTER COLUMN claims_json SET NOT NULL,
            ALTER COLUMN warnings_json SET NOT NULL;

        ALTER TABLE application_preparations DROP CONSTRAINT IF EXISTS chk_p204_application_preps_enc_only;
        ALTER TABLE decision_feedback DROP CONSTRAINT IF EXISTS chk_p204_decision_feedback_enc_only;
        ALTER TABLE opportunity_decision_history DROP CONSTRAINT IF EXISTS chk_p204_decision_history_enc_only;
        ALTER TABLE opportunity_decisions DROP CONSTRAINT IF EXISTS chk_p204_opportunity_decisions_enc_only;
        ALTER TABLE opportunity_feedback DROP CONSTRAINT IF EXISTS chk_p204_opportunity_feedback_enc_only;
        ALTER TABLE job_evaluations DROP CONSTRAINT IF EXISTS chk_p204_job_evaluations_enc_only;
        ALTER TABLE opportunity_strategy_versions DROP CONSTRAINT IF EXISTS chk_p204_strategy_versions_enc_only;
        ALTER TABLE opportunity_strategy_versions ALTER COLUMN change_summary SET NOT NULL;

        ALTER TABLE opportunity_strategies DROP CONSTRAINT IF EXISTS chk_p204_opportunity_strategies_enc_only;
        ALTER TABLE opportunity_strategies
            ALTER COLUMN allowed_locations_json SET NOT NULL,
            ALTER COLUMN hard_constraints_json SET NOT NULL;

        ALTER TABLE evidence_records DROP CONSTRAINT IF EXISTS chk_p204_evidence_records_enc_only;
        ALTER TABLE profile_versions DROP CONSTRAINT IF EXISTS chk_p204_profile_versions_enc_only;
        ALTER TABLE profile_versions ALTER COLUMN change_reason SET NOT NULL;
        ALTER TABLE candidate_profiles DROP CONSTRAINT IF EXISTS chk_p204_candidate_profiles_enc_only;
        """
    )
