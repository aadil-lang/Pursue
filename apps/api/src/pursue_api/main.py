"""FastAPI application factory and local server entrypoint."""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from pursue_api.api.errors import _error_response, register_exception_handlers
from pursue_api.api.routes.ai import router as ai_router
from pursue_api.api.routes.account import router as account_router
from pursue_api.api.routes.applications import router as applications_router
from pursue_api.api.routes.auth import clear_session_cookie, router as auth_router
from pursue_api.api.routes.coordinator import router as coordinator_router
from pursue_api.api.routes.consent import router as consent_router
from pursue_api.api.routes.decisions import router as decisions_router
from pursue_api.api.routes.discovery import router as discovery_router
from pursue_api.api.routes.documents import router as documents_router
from pursue_api.api.routes.employers import router as employers_router
from pursue_api.api.routes.health import router as health_router
from pursue_api.api.routes.internal_diagnostics import router as internal_diagnostics_router
from pursue_api.api.routes.interviews import router as interviews_router
from pursue_api.api.routes.profiles import router as profiles_router
from pursue_api.api.routes.relevance import router as relevance_router
from pursue_api.api.routes.resumes import router as resumes_router
from pursue_api.api.routes.workflows import router as workflows_router
from pursue_api.core.config import Settings, get_settings
from pursue_api.core.exceptions import HostedAuthenticationError, TenantMembershipError
from pursue_api.core.logging import configure_logging, request_id_ctx
from pursue_api.core.principal import current_tenant_principal_ctx
from pursue_api.core.rate_limit import (
    DistributedRateLimiter,
    InMemoryRateLimitBackend,
    PostgresRateLimitBackend,
    RateLimitBackendUnavailableError,
    RateLimitDecision,
)
from pursue_api.core.security import (
    APISessionTokenStore,
    LocalSessionTokenManager,
    select_api_token_store,
    validate_browser_origin_and_csrf,
)
from pursue_api.domain.account_deletion import (
    AccountDeletionService,
    PostgresAccountDeletionRepository,
    SQLCipherAccountDeletionRepository,
)
from pursue_api.domain.ai_suggestions import AISuggestionService
from pursue_api.domain.application_service import ApplicationPreparationService
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.cleanup import DurableCleanupService
from pursue_api.domain.consent import AIConsentService
from pursue_api.domain.coordinator import CareerCoordinator
from pursue_api.domain.decision_service import OpportunityDecisionService
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService
from pursue_api.domain.documents import DocumentStorageService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.interview_service import InterviewPreparationService
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.domain.resumes import ResumeIngestionService
from pursue_api.domain.system import SystemStatusService
from pursue_api.domain.workflows import DurableWorkflowEngine
from pursue_api.integrations.ai.base import AIProvider
from pursue_api.integrations.ai.credentials import (
    AICredentialStore,
    select_ai_credential_store,
)
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
from pursue_api.integrations.auth import OIDCProviderConfig, OIDCTokenVerifier
from pursue_api.integrations.discovery.adapters.ats import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
)
from pursue_api.integrations.discovery.adapters.career_page import CareerPageAdapter
from pursue_api.integrations.discovery.http_client import DiscoveryHttpClient
from pursue_api.integrations.employer_research.official_website import (
    OfficialWebsiteResearchProvider,
)
from pursue_api.integrations.aws_credentials import (
    AWSCredentialProvider,
    current_vercel_oidc_token_ctx,
    is_aws_s3_endpoint,
)
from pursue_api.integrations.kms import (
    KMSProvider,
    build_hosted_aws_credential_provider,
    select_kms_provider,
)
from pursue_api.integrations.vercel_oidc_verifier import VercelOIDCJWKSVerifier
from pursue_api.integrations.storage import (
    ObjectStorageProvider,
    select_object_storage,
)
from pursue_api.persistence.application_repository import SQLCipherApplicationRepository
from pursue_api.persistence.auth_repository import PostgresAuthRepository
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.consent_repository import SQLCipherConsentRepository
from pursue_api.persistence.database import DatabaseBoundary, StorageKeyProvider
from pursue_api.persistence.decision_repository import SQLCipherDecisionRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.document_repository import SQLCipherDocumentRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.encryption import EnvelopeEncryptionService, TenantKeyManager
from pursue_api.persistence.interview_repository import SQLCipherInterviewRepository
from pursue_api.persistence.keys import select_key_provider
from pursue_api.persistence.postgres import PostgresStorageBoundary
from pursue_api.persistence.postgres_repos import (
    PostgresApplicationRepository,
    PostgresCandidateRepository,
    PostgresConsentRepository,
    PostgresDecisionRepository,
    PostgresDiscoveryRepository,
    PostgresDocumentRepository,
    PostgresEmployerRepository,
    PostgresInterviewRepository,
    PostgresRelevanceRepository,
    PostgresWorkflowRepository,
)
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository
from pursue_api.persistence.sqlite import SQLiteStorageBoundary
from pursue_api.persistence.staging import HostedStagingDatabaseBoundary
from pursue_api.persistence.workflow_repository import SQLCipherWorkflowRepository

logger = logging.getLogger("pursue_api.http")


def create_app(
    settings: Settings | None = None,
    *,
    database: DatabaseBoundary | None = None,
    key_provider: StorageKeyProvider | None = None,
    ai_provider: AIProvider | None = None,
    ai_credential_store: AICredentialStore | None = None,
    api_token_store: APISessionTokenStore | None = None,
    kms_provider: KMSProvider | None = None,
    aws_credential_provider: AWSCredentialProvider | None = None,
    object_storage: ObjectStorageProvider | None = None,
    resume_service: ResumeIngestionService | None = None,
    candidate_service: CandidateProfileService | None = None,
    discovery_service: DiscoveryService | None = None,
    employer_service: EmployerIntelligenceService | None = None,
    interview_service: InterviewPreparationService | None = None,
    oidc_token_verifier: OIDCTokenVerifier | None = None,
) -> FastAPI:
    """Create and wire the PURSUE FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    if database is not None:
        db_boundary = database
    elif resolved_settings.runtime_mode == "vercel_staging":
        db_boundary = HostedStagingDatabaseBoundary()
    elif resolved_settings.runtime_mode == "hosted_postgres":
        db_boundary = PostgresStorageBoundary.from_settings(resolved_settings)
    else:
        resolved_key_provider = key_provider or select_key_provider(resolved_settings)
        db_boundary = SQLiteStorageBoundary(
            resolved_settings.db_path,
            key_provider=resolved_key_provider,
        )

    shared_aws_credential_provider: AWSCredentialProvider | None = aws_credential_provider
    if shared_aws_credential_provider is None and (
        resolved_settings.uses_hosted_aws_kms()
        or resolved_settings.uses_hosted_aws_s3()
        or (
            resolved_settings.aws_role_arn is not None
            and bool(resolved_settings.aws_role_arn.strip())
            and (
                resolved_settings.kms_provider == "aws_kms"
                or (
                    resolved_settings.object_storage_provider == "s3_compatible"
                    and is_aws_s3_endpoint(resolved_settings.object_storage_endpoint)
                )
            )
        )
    ):
        shared_aws_credential_provider = build_hosted_aws_credential_provider(
            resolved_settings
        )

    resolved_kms_provider = kms_provider or select_kms_provider(
        resolved_settings,
        aws_credential_provider=shared_aws_credential_provider,
    )
    resolved_key_manager: TenantKeyManager | None = None
    resolved_envelope_service: EnvelopeEncryptionService | None = None
    resolved_auth_repository: PostgresAuthRepository | None = None
    resolved_oidc_config: OIDCProviderConfig | None = None
    resolved_oidc_verifier: OIDCTokenVerifier | None = oidc_token_verifier
    if isinstance(db_boundary, PostgresStorageBoundary):
        if resolved_kms_provider is not None:
            resolved_key_manager = TenantKeyManager(
                storage=db_boundary,
                kms_provider=resolved_kms_provider,
                cache_ttl_seconds=resolved_settings.dek_cache_ttl_seconds,
                cache_max_entries=resolved_settings.dek_cache_max_entries,
            )
            resolved_envelope_service = EnvelopeEncryptionService(resolved_key_manager)
        if resolved_settings.runtime_mode == "hosted_postgres":
            resolved_auth_repository = PostgresAuthRepository.from_settings(
                storage=db_boundary,
                settings=resolved_settings,
            )
            resolved_oidc_config = OIDCProviderConfig.from_settings(resolved_settings)
            if resolved_oidc_verifier is None:
                resolved_oidc_verifier = OIDCTokenVerifier(resolved_oidc_config)

    resolved_ai_store = ai_credential_store or select_ai_credential_store(
        resolved_settings
    )
    resolved_api_token_store = api_token_store or select_api_token_store(
        resolved_settings
    )
    token_manager = LocalSessionTokenManager(resolved_api_token_store)
    token_manager.initialize()
    gemini_provider = (
        ai_provider
        if isinstance(ai_provider, GeminiProviderAdapter)
        else GeminiProviderAdapter(
            api_key=resolved_settings.gemini_api_key,
            credential_store=resolved_ai_store,
            model=resolved_settings.gemini_model,
            model_lightweight=resolved_settings.gemini_model_lightweight,
            model_primary=resolved_settings.gemini_model_primary,
            model_stronger=resolved_settings.gemini_model_stronger,
            timeout_ms=resolved_settings.gemini_timeout_ms,
            max_retries=resolved_settings.gemini_max_retries,
            default_enabled=resolved_settings.ai_provider == "gemini",
        )
    )
    ai_boundary: AIProvider = ai_provider or gemini_provider

    status_service = SystemStatusService(
        service_name=resolved_settings.service_name,
        version=resolved_settings.version,
        environment=resolved_settings.env,
        database=db_boundary,
        ai_provider=ai_boundary,
    )
    ingestion_service = resume_service or ResumeIngestionService(
        max_upload_size_bytes=resolved_settings.max_upload_size_bytes
    )
    is_postgres_mode = isinstance(db_boundary, PostgresStorageBoundary)
    candidate_repo = (
        PostgresCandidateRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherCandidateRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_candidate_service = candidate_service or CandidateProfileService(
        candidate_repo  # type: ignore[arg-type]
    )
    consent_repo = (
        PostgresConsentRepository(db_boundary)  # type: ignore[arg-type]
        if is_postgres_mode
        else (
            SQLCipherConsentRepository(db_boundary)  # type: ignore[arg-type]
            if hasattr(db_boundary, "transaction")
            else None
        )
    )
    resolved_consent_service = AIConsentService(
        repository=consent_repo,
        enforce_durable_grant=(
            is_postgres_mode or resolved_settings.runtime_mode == "vercel_staging"
        ),
    )
    ai_suggestion_service = AISuggestionService(
        ai_provider=gemini_provider,
        profile_service=resolved_candidate_service,
        consent_service=resolved_consent_service,
    )
    discovery_repo = (
        PostgresDiscoveryRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherDiscoveryRepository(db_boundary)  # type: ignore[arg-type]
    )
    discovery_http = DiscoveryHttpClient(
        timeout_seconds=resolved_settings.discovery_http_timeout_seconds,
        max_retries=resolved_settings.discovery_http_max_retries,
        max_response_bytes=resolved_settings.discovery_max_response_bytes,
        min_request_interval_seconds=resolved_settings.discovery_min_request_interval_seconds,
    )
    if discovery_service is not None:
        resolved_discovery_service = discovery_service
    else:
        resolved_discovery_service = DiscoveryService(
            repository=discovery_repo,  # type: ignore[arg-type]
            adapters={
                "greenhouse": GreenhouseAdapter(discovery_http),
                "lever": LeverAdapter(discovery_http),
                "ashby": AshbyAdapter(discovery_http),
                "career_page": CareerPageAdapter(discovery_http),
            },
            dns_resolver=discovery_http.dns_resolver,
            max_concurrent_crawls=resolved_settings.discovery_max_concurrent_crawls,
        )
    discovery_scheduler = DiscoveryScheduler(
        discovery_service=resolved_discovery_service,
        repository=discovery_repo,  # type: ignore[arg-type]
        tick_seconds=resolved_settings.discovery_scheduler_tick_seconds,
    )
    relevance_repo = (
        PostgresRelevanceRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherRelevanceRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_relevance_service = RelevanceService(
        repository=relevance_repo,  # type: ignore[arg-type]
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
    )
    employer_repo = (
        PostgresEmployerRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherEmployerRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_employer_service = employer_service or EmployerIntelligenceService(
        repository=employer_repo,  # type: ignore[arg-type]
        discovery_service=resolved_discovery_service,
        providers=[OfficialWebsiteResearchProvider(discovery_http)],
        http_client=discovery_http,
    )
    decision_repo = (
        PostgresDecisionRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherDecisionRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_decision_service = OpportunityDecisionService(
        repository=decision_repo,  # type: ignore[arg-type]
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
        relevance_service=resolved_relevance_service,
        employer_service=resolved_employer_service,
    )
    resolved_coordinator = CareerCoordinator(
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
        employer_service=resolved_employer_service,
        relevance_service=resolved_relevance_service,
        decision_service=resolved_decision_service,
        max_concurrent_research=resolved_settings.discovery_max_concurrent_crawls,
    )
    workflow_repo = (
        PostgresWorkflowRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherWorkflowRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_workflow_engine = DurableWorkflowEngine(
        repository=workflow_repo,  # type: ignore[arg-type]
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
        employer_service=resolved_employer_service,
        relevance_service=resolved_relevance_service,
        decision_service=resolved_decision_service,
        coordinator=resolved_coordinator,
        consent_service=resolved_consent_service,
        is_postgres_mode=is_postgres_mode,
        lease_seconds=resolved_settings.workflow_lease_seconds,
        max_attempts=resolved_settings.workflow_max_attempts,
        backoff_base_seconds=resolved_settings.workflow_backoff_base_seconds,
        backoff_max_seconds=resolved_settings.workflow_backoff_max_seconds,
        cron_batch_size=resolved_settings.workflow_cron_batch_size,
        step_budget_seconds=resolved_settings.workflow_step_budget_seconds,
    )
    resolved_coordinator.set_workflow_engine(
        resolved_workflow_engine, durable_mode=is_postgres_mode
    )

    async def _on_crawl_completed(crawl_run) -> None:
        await resolved_coordinator.on_discovery_completed(
            owner_id=crawl_run.owner_id,
            crawl_run=crawl_run,
            source_id=crawl_run.source_id,
        )

    resolved_discovery_service.set_on_crawl_completed(_on_crawl_completed)
    app_repo = (
        PostgresApplicationRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherApplicationRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_object_storage = (
        object_storage
        if object_storage is not None
        else select_object_storage(
            resolved_settings,
            aws_credential_provider=shared_aws_credential_provider,
        )
    )
    document_repo = (
        PostgresDocumentRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherDocumentRepository(db_boundary)  # type: ignore[arg-type]
    )

    def _validate_profile_owner(profile_id: str, owner_id: str) -> None:
        resolved_candidate_service.get_profile(profile_id=profile_id, owner_id=owner_id)

    def _validate_export_download_allowed(doc) -> None:
        if not doc.prep_id:
            return
        from pursue_api.core.exceptions import DomainValidationError, ResourceNotFoundError

        ws = app_repo.get_workspace(prep_id=doc.prep_id, owner_id=doc.owner_id)
        if ws is None:
            raise ResourceNotFoundError("Application preparation workspace not found.")
        if (
            ws.status not in {"approved", "exported", "submitted_externally"}
            or not ws.candidate_approved_at
        ):
            raise DomainValidationError(
                "Explicit candidate approval is required before downloading exported materials.",
                code="approval_required",
            )

    resolved_bucket_name = (
        resolved_settings.object_storage_bucket or "local"
        if resolved_settings.object_storage_provider == "s3_compatible"
        else "local"
    )
    resolved_document_service = DocumentStorageService(
        repository=document_repo,  # type: ignore[arg-type]
        storage_provider=resolved_object_storage,
        resume_service=ingestion_service,
        envelope_service=resolved_envelope_service,
        bucket_name=resolved_bucket_name,
        max_upload_size_bytes=resolved_settings.max_upload_size_bytes,
        presign_ttl_seconds=resolved_settings.object_storage_presign_ttl_seconds,
        download_ttl_seconds=resolved_settings.object_storage_download_ttl_seconds,
        validate_profile_owner=_validate_profile_owner,
        validate_export_download_allowed=_validate_export_download_allowed,
    )
    resolved_application_service = ApplicationPreparationService(
        repository=app_repo,  # type: ignore[arg-type]
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
        employer_service=resolved_employer_service,
        decision_service=resolved_decision_service,
        ai_suggestion_service=ai_suggestion_service,
        document_service=resolved_document_service,
    )
    interview_repo = (
        PostgresInterviewRepository(db_boundary, resolved_envelope_service)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherInterviewRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_interview_service = interview_service or InterviewPreparationService(
        repository=interview_repo,  # type: ignore[arg-type]
        candidate_service=resolved_candidate_service,
        employer_service=resolved_employer_service,
        decision_service=resolved_decision_service,
        relevance_service=resolved_relevance_service,
        application_service=resolved_application_service,
        ai_suggestion_service=ai_suggestion_service,
        http_client=discovery_http,
    )
    deletion_repo = (
        PostgresAccountDeletionRepository(db_boundary)  # type: ignore[arg-type]
        if is_postgres_mode
        else SQLCipherAccountDeletionRepository(db_boundary)  # type: ignore[arg-type]
    )
    resolved_account_deletion_service = AccountDeletionService(
        repository=deletion_repo,  # type: ignore[arg-type]
        document_repository=document_repo,  # type: ignore[arg-type]
        object_storage=resolved_object_storage,
        key_manager=resolved_key_manager,
        postgres_storage=db_boundary if is_postgres_mode else None,  # type: ignore[arg-type]
        reauth_max_age_seconds=resolved_settings.account_deletion_reauth_max_age_seconds,
        session_absolute_timeout_seconds=resolved_settings.session_absolute_timeout_seconds,
        is_postgres_mode=is_postgres_mode,
    )
    resolved_cleanup_service = DurableCleanupService(
        is_postgres_mode=is_postgres_mode,
        postgres_storage=db_boundary if is_postgres_mode else None,  # type: ignore[arg-type]
        sqlite_storage=db_boundary if not is_postgres_mode else None,  # type: ignore[arg-type]
        document_repository=document_repo,  # type: ignore[arg-type]
        object_storage=resolved_object_storage,
        account_deletion_service=resolved_account_deletion_service,
        session_grace_seconds=resolved_settings.retention_session_grace_seconds,
        preview_token_grace_seconds=resolved_settings.retention_preview_token_grace_seconds,
        pending_upload_grace_seconds=resolved_settings.retention_pending_upload_grace_seconds,
        staging_orphan_age_seconds=resolved_settings.retention_staging_orphan_age_seconds,
        batch_size=resolved_settings.retention_cleanup_batch_size,
    )
    resolved_workflow_engine.set_maintenance_services(
        account_deletion_service=resolved_account_deletion_service,
        cleanup_service=resolved_cleanup_service,
    )
    rate_limit_backend = (
        PostgresRateLimitBackend(db_boundary)  # type: ignore[arg-type]
        if is_postgres_mode
        else InMemoryRateLimitBackend()
    )
    rate_limiter = DistributedRateLimiter(
        backend=rate_limit_backend,
        settings=resolved_settings,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db_boundary.initialize()
        if (
            resolved_settings.runtime_mode == "local"
            and hasattr(db_boundary, "transaction")
        ):
            recovered = resolved_discovery_service.recover_stale_runs()
            if recovered:
                logger.warning(
                    "Recovered interrupted discovery crawl runs on startup.",
                    extra={"recovered_count": recovered},
                )
        if (
            resolved_settings.discovery_scheduler_enabled
            and resolved_settings.runtime_mode == "local"
        ):
            discovery_scheduler.start()
        logger.info(
            "PURSUE backend started.",
            extra={
                "service": resolved_settings.service_name,
                "version": resolved_settings.version,
                "environment": resolved_settings.env,
                "ai_provider": ai_boundary.provider_name,
            },
        )
        try:
            yield
        finally:
            await discovery_scheduler.stop()
            if resolved_key_manager is not None:
                resolved_key_manager.cache.clear()
            if resolved_oidc_verifier is not None and oidc_token_verifier is None:
                resolved_oidc_verifier.close()
            if getattr(app.state, "vercel_oidc_jwks_verifier", None) is not None:
                app.state.vercel_oidc_jwks_verifier.close()
            if (
                resolved_object_storage is not None
                and object_storage is None
                and hasattr(resolved_object_storage, "close")
            ):
                resolved_object_storage.close()
            db_boundary.close()
            logger.info("PURSUE backend stopped.")

    app = FastAPI(
        title="PURSUE Candidate Intelligence Engine API",
        version=resolved_settings.version,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.database = db_boundary
    app.state.aws_credential_provider = shared_aws_credential_provider
    app.state.kms_provider = resolved_kms_provider
    app.state.tenant_key_manager = resolved_key_manager
    app.state.envelope_encryption_service = resolved_envelope_service
    app.state.ai_provider = ai_boundary
    app.state.gemini_provider = gemini_provider
    app.state.ai_credential_store = resolved_ai_store
    app.state.consent_service = resolved_consent_service
    app.state.ai_suggestion_service = ai_suggestion_service
    app.state.system_status_service = status_service
    app.state.resume_ingestion_service = ingestion_service
    app.state.object_storage = resolved_object_storage
    app.state.document_service = resolved_document_service
    app.state.candidate_profile_service = resolved_candidate_service
    app.state.discovery_service = resolved_discovery_service
    app.state.discovery_scheduler = discovery_scheduler
    app.state.relevance_service = resolved_relevance_service
    app.state.employer_service = resolved_employer_service
    app.state.decision_service = resolved_decision_service
    app.state.career_coordinator = resolved_coordinator
    app.state.workflow_repository = workflow_repo
    app.state.workflow_engine = resolved_workflow_engine
    app.state.durable_workflows_enabled = is_postgres_mode
    app.state.account_deletion_service = resolved_account_deletion_service
    app.state.cleanup_service = resolved_cleanup_service
    app.state.rate_limiter = rate_limiter
    app.state.application_service = resolved_application_service
    app.state.interview_service = resolved_interview_service
    app.state.api_token_store = resolved_api_token_store
    app.state.session_token_manager = token_manager
    app.state.auth_repository = resolved_auth_repository
    app.state.oidc_provider_config = resolved_oidc_config
    app.state.oidc_token_verifier = resolved_oidc_verifier
    app.state.vercel_oidc_jwks_verifier = VercelOIDCJWKSVerifier()

    effective_origins = resolved_settings.effective_cors_origins()
    hosted_auth_active = resolved_settings.runtime_mode == "hosted_postgres"

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        incoming_request_id = request.headers.get("X-Request-ID", "").strip()
        request_id = incoming_request_id[:64] if incoming_request_id else str(uuid.uuid4())
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        principal_token = current_tenant_principal_ctx.set(None)
        raw_vercel_oidc_token = request.headers.get(
            resolved_settings.vercel_oidc_token_header
        )
        oidc_token_ctx_handle = current_vercel_oidc_token_ctx.set(
            raw_vercel_oidc_token.strip()
            if isinstance(raw_vercel_oidc_token, str) and raw_vercel_oidc_token.strip()
            else None
        )
        start = time.perf_counter()
        try:
            allow_oidc_nav = (
                hosted_auth_active
                and request.method == "GET"
                and request.url.path in ("/api/v1/auth/login", "/api/v1/auth/callback")
            )
            origin_block = validate_browser_origin_and_csrf(
                method=request.method,
                headers=request.headers,
                allowed_origins=effective_origins,
                allow_cross_site_get_navigation=allow_oidc_nav,
            )
            if origin_block is not None:
                status_code, err_code, err_msg = origin_block
                logger.warning(
                    "Blocked HTTP request due to untrusted browser origin or Fetch Metadata.",
                    extra={
                        "method": request.method,
                        "path": request.url.path,
                        "error_code": err_code,
                    },
                )
                blocked_resp = _error_response(
                    status_code=status_code,
                    code=err_code,
                    message=err_msg,
                    request_id=request_id,
                )
                blocked_resp.headers["X-Request-ID"] = request_id
                return blocked_resp

            is_public_health = request.method == "GET" and request.url.path in (
                "/health",
                "/api/v1/health",
            )
            is_public_oidc_redirect = allow_oidc_nav
            is_cron_tick_route = (
                request.url.path in ("/api/v1/workflows/cron/tick", "/api/v1/workflows/cleanup/run")
                and request.method in ("GET", "POST")
            )
            is_internal_diagnostics_route = (
                request.url.path == "/api/v1/internal/diagnostics/vercel-oidc"
                and request.method == "GET"
            )
            authenticated_tenant_id: str | None = None
            rate_decision: RateLimitDecision | None = None

            if (
                request.method != "OPTIONS"
                and not is_public_health
                and not is_public_oidc_redirect
                and not is_cron_tick_route
                and not is_internal_diagnostics_route
            ):
                if hosted_auth_active:
                    if resolved_auth_repository is None:
                        unauth_resp = _error_response(
                            status_code=503,
                            code="oidc_not_configured",
                            message="Hosted session authentication is not configured.",
                            request_id=request_id,
                        )
                        unauth_resp.headers["X-Request-ID"] = request_id
                        return unauth_resp

                    cookie_name = resolved_settings.effective_session_cookie_name()
                    raw_cookie = request.cookies.get(cookie_name)
                    try:
                        session_ctx = resolved_auth_repository.authenticate_session_token(
                            raw_cookie
                        )
                    except (HostedAuthenticationError, TenantMembershipError) as exc:
                        logger.warning(
                            "Rejected hosted session request.",
                            extra={
                                "method": request.method,
                                "path": request.url.path,
                                "error_code": exc.code,
                            },
                        )
                        unauth_resp = _error_response(
                            status_code=exc.status_code,
                            code=exc.code,
                            message=exc.message,
                            request_id=request_id,
                        )
                        if exc.status_code == 401 and raw_cookie:
                            clear_session_cookie(unauth_resp, resolved_settings)
                        unauth_resp.headers["Cache-Control"] = "no-store"
                        unauth_resp.headers["X-Request-ID"] = request_id
                        return unauth_resp

                    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                        csrf_header = request.headers.get("X-CSRF-Token")
                        if not resolved_auth_repository.verify_csrf_token(
                            session_ctx, csrf_header
                        ):
                            logger.warning(
                                "Blocked hosted state-changing request due to invalid CSRF token.",
                                extra={
                                    "method": request.method,
                                    "path": request.url.path,
                                    "error_code": "csrf_validation_failed",
                                },
                            )
                            csrf_resp = _error_response(
                                status_code=403,
                                code="csrf_validation_failed",
                                message="Valid X-CSRF-Token header is required for state-changing requests.",
                                request_id=request_id,
                            )
                            csrf_resp.headers["Cache-Control"] = "no-store"
                            csrf_resp.headers["X-Request-ID"] = request_id
                            return csrf_resp

                    request.state.hosted_session = session_ctx
                    request.state.tenant_principal = session_ctx.principal
                    current_tenant_principal_ctx.set(session_ctx.principal)
                    authenticated_tenant_id = str(session_ctx.tenant_id)
                else:
                    authorized, auth_code = token_manager.verify_bearer_header(
                        request.headers.get("authorization")
                    )
                    if not authorized:
                        logger.warning(
                            "Rejected unauthenticated HTTP request.",
                            extra={
                                "method": request.method,
                                "path": request.url.path,
                                "error_code": auth_code,
                            },
                        )
                        unauth_msg = (
                            "Local API session token has been invalidated."
                            if auth_code == "session_invalidated"
                            else "Valid local API bearer session token is required."
                        )
                        unauth_resp = _error_response(
                            status_code=401,
                            code=auth_code,
                            message=unauth_msg,
                            request_id=request_id,
                        )
                        unauth_resp.headers["WWW-Authenticate"] = "Bearer"
                        unauth_resp.headers["X-Request-ID"] = request_id
                        return unauth_resp
                    authenticated_tenant_id = "local-default"

            if not is_public_health and not is_cron_tick_route:
                try:
                    rate_decision = rate_limiter.check_request(
                        request=request,
                        authenticated_tenant_id=authenticated_tenant_id,
                    )
                except RateLimitBackendUnavailableError:
                    if hosted_auth_active and rate_limiter.fail_closed_in_hosted:
                        rl_down = _error_response(
                            status_code=503,
                            code="rate_limit_backend_unavailable",
                            message="Rate-limit service is temporarily unavailable.",
                            request_id=request_id,
                        )
                        rl_down.headers["X-Request-ID"] = request_id
                        return rl_down
                if rate_decision is not None and not rate_decision.allowed:
                    rl_resp = _error_response(
                        status_code=429,
                        code="rate_limit_exceeded",
                        message="Too many requests for this endpoint class. Please retry after the cooldown window.",
                        request_id=request_id,
                    )
                    rl_resp.headers["Retry-After"] = str(rate_decision.retry_after_seconds)
                    rl_resp.headers["X-RateLimit-Limit"] = str(rate_decision.limit)
                    rl_resp.headers["X-RateLimit-Remaining"] = "0"
                    rl_resp.headers["X-RateLimit-Reset"] = str(rate_decision.reset_epoch_seconds)
                    rl_resp.headers["X-Request-ID"] = request_id
                    return rl_resp

            response = await call_next(request)
            if rate_decision is not None:
                response.headers["X-RateLimit-Limit"] = str(rate_decision.limit)
                response.headers["X-RateLimit-Remaining"] = str(rate_decision.remaining)
                response.headers["X-RateLimit-Reset"] = str(rate_decision.reset_epoch_seconds)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.error(
                "HTTP request failed with unhandled exception.",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                },
            )
            raise
        finally:
            current_vercel_oidc_token_ctx.reset(oidc_token_ctx_handle)
            current_tenant_principal_ctx.reset(principal_token)
            request_id_ctx.reset(token)

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "HTTP request completed.",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response

    # Registered outermost so CORS preflight executes before session auth.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=effective_origins,
        allow_credentials=hosted_auth_active,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-CSRF-Token",
            "X-Request-ID",
            "X-Owner-ID",
        ],
    )

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(internal_diagnostics_router)
    app.include_router(auth_router)
    app.include_router(account_router)
    app.include_router(documents_router)
    app.include_router(resumes_router)
    app.include_router(profiles_router)
    app.include_router(consent_router)
    app.include_router(ai_router)
    app.include_router(discovery_router)
    app.include_router(relevance_router)
    app.include_router(employers_router)
    app.include_router(decisions_router)
    app.include_router(coordinator_router)
    app.include_router(workflows_router)
    app.include_router(applications_router)
    app.include_router(interviews_router)
    return app


def run() -> None:
    """Run the local FastAPI backend with uvicorn."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "pursue_api.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        log_config=None,
    )


if __name__ == "__main__":
    run()
