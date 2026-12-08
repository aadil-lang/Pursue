"""Zone A: Shared public intelligence catalog and least-privilege runtime roles.

Revision ID: 0001_shared_intelligence_and_roles
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

import re
from typing import Sequence, Union

from alembic import context, op

revision: str = "0001_shared_catalog"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

ZONE_A_TABLES: tuple[str, ...] = (
    "public_discovery_sources",
    "public_crawl_runs",
    "public_jobs",
    "public_job_observations",
    "public_employers",
    "public_employer_aliases",
    "public_employer_evidence",
    "public_employer_snapshots",
    "public_vacancy_verifications",
    "public_job_duplicate_relations",
    "public_employer_research_runs",
)


def _validated_role(attr_key: str, default: str) -> str:
    raw = context.config.attributes.get(attr_key, default)
    role = str(raw).strip() if raw is not None else default
    if not _IDENT_RE.fullmatch(role):
        raise ValueError(f"Invalid PostgreSQL role identifier for {attr_key!r}.")
    return role


def upgrade() -> None:
    app_role = _validated_role("app_role", "pursue_app")
    crawler_role = _validated_role("crawler_role", "pursue_public_crawler")

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}') THEN
                CREATE ROLE {app_role}
                    WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
            END IF;
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{crawler_role}') THEN
                CREATE ROLE {crawler_role}
                    WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
            END IF;
        EXCEPTION
            WHEN insufficient_privilege THEN
                NULL;
        END $$;
        """
    )

    op.execute(
        f"""
        CREATE TABLE IF NOT EXISTS public_discovery_sources (
            id UUID PRIMARY KEY,
            adapter_type TEXT NOT NULL CHECK (
                adapter_type IN ('greenhouse', 'lever', 'ashby', 'career_page')
            ),
            employer_name TEXT NOT NULL,
            board_identifier TEXT,
            career_page_url TEXT,
            poll_interval_seconds INTEGER NOT NULL CHECK (poll_interval_seconds >= 60),
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            health_status TEXT NOT NULL CHECK (
                health_status IN ('unverified', 'healthy', 'degraded', 'failing')
            ),
            consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
            last_run_at TIMESTAMPTZ,
            last_success_at TIMESTAMPTZ,
            last_error_code TEXT,
            last_error_message TEXT,
            page_structure_fingerprint TEXT,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_public_discovery_sources_board
            ON public_discovery_sources (adapter_type, board_identifier)
            WHERE board_identifier IS NOT NULL;

        CREATE UNIQUE INDEX IF NOT EXISTS uq_public_discovery_sources_career_url
            ON public_discovery_sources (adapter_type, career_page_url)
            WHERE career_page_url IS NOT NULL;

        CREATE INDEX IF NOT EXISTS idx_public_discovery_sources_enabled
            ON public_discovery_sources (enabled, last_run_at);

        CREATE TABLE IF NOT EXISTS public_crawl_runs (
            id UUID PRIMARY KEY,
            source_id UUID NOT NULL REFERENCES public_discovery_sources(id) ON DELETE CASCADE,
            trigger_type TEXT NOT NULL CHECK (trigger_type IN ('manual', 'scheduled')),
            status TEXT NOT NULL CHECK (
                status IN ('running', 'succeeded', 'failed', 'cancelled')
            ),
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ,
            jobs_seen INTEGER NOT NULL DEFAULT 0,
            jobs_new INTEGER NOT NULL DEFAULT 0,
            jobs_updated INTEGER NOT NULL DEFAULT 0,
            jobs_reposted INTEGER NOT NULL DEFAULT 0,
            jobs_expired INTEGER NOT NULL DEFAULT 0,
            duplicates_detected INTEGER NOT NULL DEFAULT 0,
            warnings_json JSONB NOT NULL,
            error_code TEXT,
            error_message TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_public_crawl_runs_source_started
            ON public_crawl_runs (source_id, started_at DESC);

        CREATE TABLE IF NOT EXISTS public_jobs (
            id UUID PRIMARY KEY,
            source_id UUID NOT NULL REFERENCES public_discovery_sources(id) ON DELETE CASCADE,
            source_kind TEXT NOT NULL CHECK (
                source_kind IN ('greenhouse', 'lever', 'ashby', 'career_page')
            ),
            external_listing_id TEXT NOT NULL,
            canonical_dedup_key TEXT NOT NULL,
            employer_name TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            responsibilities_json JSONB NOT NULL,
            qualifications_json JSONB NOT NULL,
            location TEXT,
            work_arrangement TEXT NOT NULL CHECK (
                work_arrangement IN ('remote', 'hybrid', 'onsite', 'flexible', 'unknown')
            ),
            employment_type TEXT,
            experience_requirements TEXT,
            compensation_json JSONB,
            application_url TEXT NOT NULL,
            source_published_at TIMESTAMPTZ,
            first_seen_at TIMESTAMPTZ NOT NULL,
            last_verified_at TIMESTAMPTZ NOT NULL,
            last_changed_at TIMESTAMPTZ NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('active', 'updated', 'reposted', 'expired')
            ),
            content_fingerprint TEXT NOT NULL,
            raw_metadata_json JSONB NOT NULL,
            UNIQUE (source_id, external_listing_id)
        );

        CREATE INDEX IF NOT EXISTS idx_public_jobs_status
            ON public_jobs (status, last_verified_at DESC);

        CREATE INDEX IF NOT EXISTS idx_public_jobs_dedup
            ON public_jobs (canonical_dedup_key);

        CREATE TABLE IF NOT EXISTS public_job_observations (
            id UUID PRIMARY KEY,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            crawl_run_id UUID NOT NULL REFERENCES public_crawl_runs(id) ON DELETE CASCADE,
            event_type TEXT NOT NULL CHECK (
                event_type IN ('new', 'unchanged', 'updated', 'reposted', 'expired')
            ),
            content_fingerprint TEXT NOT NULL,
            snapshot_json JSONB NOT NULL,
            observed_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_public_job_observations_job
            ON public_job_observations (job_id, observed_at ASC);

        CREATE TABLE IF NOT EXISTS public_employers (
            id UUID PRIMARY KEY,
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
            identity_confidence DOUBLE PRECISION NOT NULL,
            industry TEXT,
            summary TEXT,
            products_services_json JSONB NOT NULL,
            engineering_focus_json JSONB NOT NULL,
            locations_json JSONB NOT NULL,
            public_hiring_notes TEXT,
            last_researched_at TIMESTAMPTZ,
            stale_after_hours INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_public_employers_norm
            ON public_employers (normalized_name);

        CREATE TABLE IF NOT EXISTS public_employer_aliases (
            id UUID PRIMARY KEY,
            employer_id UUID NOT NULL REFERENCES public_employers(id) ON DELETE CASCADE,
            alias_name TEXT NOT NULL,
            normalized_alias TEXT NOT NULL,
            alias_kind TEXT NOT NULL CHECK (
                alias_kind IN ('legal_variant', 'ats_board', 'career_site', 'subsidiary', 'intermediary_reference')
            ),
            source_id UUID REFERENCES public_discovery_sources(id) ON DELETE SET NULL,
            board_identifier TEXT,
            domain TEXT,
            confidence DOUBLE PRECISION NOT NULL,
            resolution_status TEXT NOT NULL CHECK (
                resolution_status IN ('confirmed', 'ambiguous', 'rejected')
            ),
            rationale TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            UNIQUE (employer_id, normalized_alias, alias_kind)
        );

        CREATE INDEX IF NOT EXISTS idx_public_employer_aliases_employer
            ON public_employer_aliases (employer_id, resolution_status);

        CREATE TABLE IF NOT EXISTS public_employer_evidence (
            id UUID PRIMARY KEY,
            employer_id UUID NOT NULL REFERENCES public_employers(id) ON DELETE CASCADE,
            field_name TEXT NOT NULL,
            claim TEXT NOT NULL,
            value_text TEXT,
            source_url TEXT NOT NULL,
            source_type TEXT NOT NULL CHECK (
                source_type IN ('official_website', 'official_careers_page', 'official_ats_board', 'third_party_public', 'system_inferred')
            ),
            retrieved_at TIMESTAMPTZ NOT NULL,
            excerpt TEXT,
            confidence DOUBLE PRECISION NOT NULL,
            verification_status TEXT NOT NULL CHECK (
                verification_status IN ('verified_official', 'reported_third_party', 'system_inferred', 'conflicting', 'unknown')
            ),
            created_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_public_employer_evidence_emp
            ON public_employer_evidence (employer_id, retrieved_at DESC);

        CREATE TABLE IF NOT EXISTS public_employer_snapshots (
            id UUID PRIMARY KEY,
            employer_id UUID NOT NULL REFERENCES public_employers(id) ON DELETE CASCADE,
            overview TEXT,
            official_website TEXT,
            industry TEXT,
            products_and_services_json JSONB NOT NULL,
            engineering_and_tech_json JSONB NOT NULL,
            documented_locations_json JSONB NOT NULL,
            careers_page_url TEXT,
            public_hiring_info TEXT,
            conflicting_fields_json JSONB NOT NULL,
            source_urls_json JSONB NOT NULL,
            retrieved_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_public_employer_snapshots_latest
            ON public_employer_snapshots (employer_id, retrieved_at DESC);

        CREATE TABLE IF NOT EXISTS public_vacancy_verifications (
            id UUID PRIMARY KEY,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            status TEXT NOT NULL CHECK (
                status IN ('verified', 'likely_valid', 'unverified', 'stale', 'expired', 'conflicting_information')
            ),
            confidence DOUBLE PRECISION NOT NULL,
            originates_from_official_source BOOLEAN NOT NULL,
            application_url_valid BOOLEAN,
            application_url_belongs_to_employer BOOLEAN,
            recently_verified BOOLEAN NOT NULL,
            multi_source_confirmed BOOLEAN NOT NULL,
            source_conflict_detected BOOLEAN NOT NULL,
            employer_identity_established BOOLEAN NOT NULL,
            original_published_at TIMESTAMPTZ,
            first_seen_at TIMESTAMPTZ NOT NULL,
            last_verified_at TIMESTAMPTZ NOT NULL,
            checks_performed_json JSONB NOT NULL,
            conflicting_or_missing_notes_json JSONB NOT NULL,
            rationale TEXT NOT NULL,
            verified_at TIMESTAMPTZ NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_public_vacancy_verifications_job
            ON public_vacancy_verifications (job_id, verified_at DESC);

        CREATE TABLE IF NOT EXISTS public_job_duplicate_relations (
            id UUID PRIMARY KEY,
            job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            related_job_id UUID NOT NULL REFERENCES public_jobs(id) ON DELETE CASCADE,
            employer_id UUID REFERENCES public_employers(id) ON DELETE SET NULL,
            relationship_type TEXT NOT NULL CHECK (
                relationship_type IN (
                    'cross_platform_same_vacancy',
                    'reposted_new_identifier',
                    'updated_description_or_link',
                    'ambiguous_similar_distinct_role'
                )
            ),
            confidence DOUBLE PRECISION NOT NULL,
            auto_merged BOOLEAN NOT NULL,
            rationale TEXT NOT NULL,
            detected_at TIMESTAMPTZ NOT NULL,
            UNIQUE (job_id, related_job_id, relationship_type)
        );

        CREATE INDEX IF NOT EXISTS idx_public_job_dup_relations_job
            ON public_job_duplicate_relations (job_id);

        CREATE TABLE IF NOT EXISTS public_employer_research_runs (
            id UUID PRIMARY KEY,
            employer_id UUID NOT NULL REFERENCES public_employers(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (
                status IN ('succeeded', 'partial', 'failed', 'skipped_fresh')
            ),
            providers_queried_json JSONB NOT NULL,
            evidence_added INTEGER NOT NULL,
            warnings_json JSONB NOT NULL,
            error_code TEXT,
            error_message TEXT,
            started_at TIMESTAMPTZ NOT NULL,
            finished_at TIMESTAMPTZ
        );

        CREATE INDEX IF NOT EXISTS idx_public_employer_research_runs_emp
            ON public_employer_research_runs (employer_id, started_at DESC);
        """
    )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {app_role};")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {crawler_role};")
    for table in ZONE_A_TABLES:
        op.execute(f"REVOKE ALL ON TABLE {table} FROM PUBLIC;")
        op.execute(f"GRANT SELECT ON TABLE {table} TO {app_role};")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {table} TO {crawler_role};")


def downgrade() -> None:
    for table in reversed(ZONE_A_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
