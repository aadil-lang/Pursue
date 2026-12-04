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
from pursue_api.api.routes.applications import router as applications_router
from pursue_api.api.routes.auth import router as auth_router
from pursue_api.api.routes.coordinator import router as coordinator_router
from pursue_api.api.routes.decisions import router as decisions_router
from pursue_api.api.routes.discovery import router as discovery_router
from pursue_api.api.routes.employers import router as employers_router
from pursue_api.api.routes.health import router as health_router
from pursue_api.api.routes.interviews import router as interviews_router
from pursue_api.api.routes.profiles import router as profiles_router
from pursue_api.api.routes.relevance import router as relevance_router
from pursue_api.api.routes.resumes import router as resumes_router
from pursue_api.core.config import Settings, get_settings
from pursue_api.core.logging import configure_logging, request_id_ctx
from pursue_api.core.security import (
    APISessionTokenStore,
    LocalSessionTokenManager,
    select_api_token_store,
    validate_browser_origin_and_csrf,
)
from pursue_api.domain.ai_suggestions import AISuggestionService
from pursue_api.domain.application_service import ApplicationPreparationService
from pursue_api.domain.candidate import CandidateProfileService
from pursue_api.domain.coordinator import CareerCoordinator
from pursue_api.domain.decision_service import OpportunityDecisionService
from pursue_api.domain.discovery_service import DiscoveryScheduler, DiscoveryService
from pursue_api.domain.employer_service import EmployerIntelligenceService
from pursue_api.domain.interview_service import InterviewPreparationService
from pursue_api.domain.relevance_service import RelevanceService
from pursue_api.domain.resumes import ResumeIngestionService
from pursue_api.domain.system import SystemStatusService
from pursue_api.integrations.ai.base import AIProvider
from pursue_api.integrations.ai.credentials import (
    AICredentialStore,
    select_ai_credential_store,
)
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter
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
from pursue_api.persistence.application_repository import SQLCipherApplicationRepository
from pursue_api.persistence.candidate_repository import SQLCipherCandidateRepository
from pursue_api.persistence.database import DatabaseBoundary, StorageKeyProvider
from pursue_api.persistence.decision_repository import SQLCipherDecisionRepository
from pursue_api.persistence.discovery_repository import SQLCipherDiscoveryRepository
from pursue_api.persistence.employer_repository import SQLCipherEmployerRepository
from pursue_api.persistence.interview_repository import SQLCipherInterviewRepository
from pursue_api.persistence.keys import select_key_provider
from pursue_api.persistence.relevance_repository import SQLCipherRelevanceRepository
from pursue_api.persistence.sqlite import SQLiteStorageBoundary
from pursue_api.persistence.staging import HostedStagingDatabaseBoundary

logger = logging.getLogger("pursue_api.http")


def create_app(
    settings: Settings | None = None,
    *,
    database: DatabaseBoundary | None = None,
    key_provider: StorageKeyProvider | None = None,
    ai_provider: AIProvider | None = None,
    ai_credential_store: AICredentialStore | None = None,
    api_token_store: APISessionTokenStore | None = None,
    resume_service: ResumeIngestionService | None = None,
    candidate_service: CandidateProfileService | None = None,
    discovery_service: DiscoveryService | None = None,
    employer_service: EmployerIntelligenceService | None = None,
    interview_service: InterviewPreparationService | None = None,
) -> FastAPI:
    """Create and wire the PURSUE FastAPI application."""
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)

    if database is not None:
        db_boundary = database
    elif resolved_settings.runtime_mode == "vercel_staging":
        db_boundary = HostedStagingDatabaseBoundary()
    else:
        resolved_key_provider = key_provider or select_key_provider(resolved_settings)
        db_boundary = SQLiteStorageBoundary(
            resolved_settings.db_path,
            key_provider=resolved_key_provider,
        )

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
    resolved_candidate_service = candidate_service or CandidateProfileService(
        SQLCipherCandidateRepository(db_boundary)  # type: ignore[arg-type]
    )
    ai_suggestion_service = AISuggestionService(
        ai_provider=gemini_provider,
        profile_service=resolved_candidate_service,
    )
    discovery_repo = SQLCipherDiscoveryRepository(db_boundary)  # type: ignore[arg-type]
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
            repository=discovery_repo,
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
        repository=discovery_repo,
        tick_seconds=resolved_settings.discovery_scheduler_tick_seconds,
    )
    relevance_repo = SQLCipherRelevanceRepository(db_boundary)  # type: ignore[arg-type]
    resolved_relevance_service = RelevanceService(
        repository=relevance_repo,
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
    )
    employer_repo = SQLCipherEmployerRepository(db_boundary)  # type: ignore[arg-type]
    resolved_employer_service = employer_service or EmployerIntelligenceService(
        repository=employer_repo,
        discovery_service=resolved_discovery_service,
        providers=[OfficialWebsiteResearchProvider(discovery_http)],
        http_client=discovery_http,
    )
    decision_repo = SQLCipherDecisionRepository(db_boundary)  # type: ignore[arg-type]
    resolved_decision_service = OpportunityDecisionService(
        repository=decision_repo,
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

    async def _on_crawl_completed(crawl_run) -> None:
        await resolved_coordinator.on_discovery_completed(
            owner_id=crawl_run.owner_id,
            crawl_run=crawl_run,
            source_id=crawl_run.source_id,
        )

    resolved_discovery_service.set_on_crawl_completed(_on_crawl_completed)
    app_repo = SQLCipherApplicationRepository(db_boundary)  # type: ignore[arg-type]
    resolved_application_service = ApplicationPreparationService(
        repository=app_repo,
        candidate_service=resolved_candidate_service,
        discovery_service=resolved_discovery_service,
        employer_service=resolved_employer_service,
        decision_service=resolved_decision_service,
        ai_suggestion_service=ai_suggestion_service,
    )
    interview_repo = SQLCipherInterviewRepository(db_boundary)  # type: ignore[arg-type]
    resolved_interview_service = interview_service or InterviewPreparationService(
        repository=interview_repo,
        candidate_service=resolved_candidate_service,
        employer_service=resolved_employer_service,
        decision_service=resolved_decision_service,
        relevance_service=resolved_relevance_service,
        application_service=resolved_application_service,
        ai_suggestion_service=ai_suggestion_service,
        http_client=discovery_http,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db_boundary.initialize()
        if (
            resolved_settings.runtime_mode != "vercel_staging"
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
            and resolved_settings.runtime_mode != "vercel_staging"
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
            db_boundary.close()
            logger.info("PURSUE backend stopped.")

    app = FastAPI(
        title="PURSUE Candidate Intelligence Engine API",
        version=resolved_settings.version,
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings
    app.state.database = db_boundary
    app.state.ai_provider = ai_boundary
    app.state.gemini_provider = gemini_provider
    app.state.ai_credential_store = resolved_ai_store
    app.state.ai_suggestion_service = ai_suggestion_service
    app.state.system_status_service = status_service
    app.state.resume_ingestion_service = ingestion_service
    app.state.candidate_profile_service = resolved_candidate_service
    app.state.discovery_service = resolved_discovery_service
    app.state.discovery_scheduler = discovery_scheduler
    app.state.relevance_service = resolved_relevance_service
    app.state.employer_service = resolved_employer_service
    app.state.decision_service = resolved_decision_service
    app.state.career_coordinator = resolved_coordinator
    app.state.application_service = resolved_application_service
    app.state.interview_service = resolved_interview_service
    app.state.api_token_store = resolved_api_token_store
    app.state.session_token_manager = token_manager

    effective_origins = resolved_settings.effective_cors_origins()

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next) -> Response:
        incoming_request_id = request.headers.get("X-Request-ID", "").strip()
        request_id = incoming_request_id[:64] if incoming_request_id else str(uuid.uuid4())
        request.state.request_id = request_id
        token = request_id_ctx.set(request_id)
        start = time.perf_counter()
        try:
            origin_block = validate_browser_origin_and_csrf(
                method=request.method,
                headers=request.headers,
                allowed_origins=effective_origins,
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
            if request.method != "OPTIONS" and not is_public_health:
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

            response = await call_next(request)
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

    # Registered outermost so CORS preflight executes before local session auth.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=effective_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID", "X-Owner-ID"],
    )

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(resumes_router)
    app.include_router(profiles_router)
    app.include_router(ai_router)
    app.include_router(discovery_router)
    app.include_router(relevance_router)
    app.include_router(employers_router)
    app.include_router(decisions_router)
    app.include_router(coordinator_router)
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
