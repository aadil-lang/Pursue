"""AI provider protocol, tiered model types, and factory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from pursue_api.core.config import Settings
from pursue_api.integrations.ai.credentials import AICredentialStore

ModelTier = Literal["lightweight", "primary", "stronger"]


@dataclass(frozen=True, slots=True)
class AIProviderStatus:
    """Configuration and readiness snapshot for the AI provider boundary."""

    provider: Literal["none", "gemini"]
    configured: bool
    active: bool


@dataclass(frozen=True, slots=True)
class ConnectionVerificationResult:
    """Non-sensitive result of testing AI provider connectivity."""

    provider: Literal["gemini"]
    verified: bool
    model_id: str
    duration_ms: float
    message: str


@dataclass(frozen=True, slots=True)
class StructuredGenerationResult:
    """Raw structured response produced by an AI provider."""

    raw_text: str
    model_id: str
    model_tier: ModelTier
    duration_ms: float
    attempts: int


class AIProvider(Protocol):
    """Abstract interface for AI providers."""

    @property
    def provider_name(self) -> Literal["none", "gemini"]:
        """Return the identifier of the configured provider."""
        ...

    def status(self) -> AIProviderStatus:
        """Return configuration readiness without executing any network call."""
        ...


class StructuredAIProvider(AIProvider, Protocol):
    """Extended AI provider interface supporting structured JSON generation."""

    def resolve_model_id(self, tier: ModelTier) -> str: ...

    def verify_connection(self) -> ConnectionVerificationResult: ...

    def generate_structured_json(
        self,
        *,
        system_instruction: str,
        user_content: str,
        response_schema: type[BaseModel],
        model_tier: ModelTier = "primary",
    ) -> StructuredGenerationResult: ...


class DisabledAIProvider:
    """No-op AI provider used when AI integration is disabled (`none`)."""

    @property
    def provider_name(self) -> Literal["none", "gemini"]:
        return "none"

    def status(self) -> AIProviderStatus:
        return AIProviderStatus(provider="none", configured=False, active=False)


def create_ai_provider(
    settings: Settings,
    *,
    credential_store: AICredentialStore | None = None,
) -> AIProvider:
    """Instantiate the configured AI provider adapter without making network calls."""
    if settings.ai_provider == "gemini" or (
        credential_store is not None and credential_store.has_credential()
    ):
        from pursue_api.integrations.ai.gemini import GeminiProviderAdapter

        return GeminiProviderAdapter(
            api_key=settings.gemini_api_key,
            credential_store=credential_store,
            model=settings.gemini_model,
            model_lightweight=settings.gemini_model_lightweight,
            model_primary=settings.gemini_model_primary,
            model_stronger=settings.gemini_model_stronger,
            timeout_ms=settings.gemini_timeout_ms,
            max_retries=settings.gemini_max_retries,
            default_enabled=settings.ai_provider == "gemini",
        )
    return DisabledAIProvider()
