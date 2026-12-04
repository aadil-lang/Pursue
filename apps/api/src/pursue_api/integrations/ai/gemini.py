"""Privacy-controlled Google Gemini provider adapter using the official google-genai SDK."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Literal

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, SecretStr

from pursue_api.core.exceptions import (
    AICredentialError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
    IntegrationNotConfiguredError,
)
from pursue_api.integrations.ai.base import (
    AIProviderStatus,
    ConnectionVerificationResult,
    ModelTier,
    StructuredGenerationResult,
)
from pursue_api.integrations.ai.credentials import AICredentialStore

logger = logging.getLogger("pursue_api.integrations.ai.gemini")


def _default_client_factory(api_key: SecretStr, timeout_ms: int) -> Any:
    return genai.Client(
        api_key=api_key.get_secret_value(),
        http_options=types.HttpOptions(timeout=timeout_ms),
    )


def _is_timeout_exception(exc: BaseException) -> bool:
    return isinstance(exc, (TimeoutError, httpx.TimeoutException))


def _is_transient_client_error(exc: genai_errors.ClientError) -> bool:
    code = getattr(exc, "code", None)
    return code == 429


class GeminiProviderAdapter:
    """Configurable Gemini provider adapter using google-genai with tiered models,
    strict timeouts, bounded retries, and zero sensitive logging.
    """

    def __init__(
        self,
        *,
        api_key: SecretStr | None = None,
        credential_store: AICredentialStore | None = None,
        model: str = "gemini-2.5-flash",
        model_lightweight: str = "gemini-2.5-flash-lite",
        model_primary: str = "gemini-2.5-flash",
        model_stronger: str = "gemini-2.5-pro",
        timeout_ms: int = 30000,
        max_retries: int = 2,
        default_enabled: bool = True,
        client_factory: Callable[[SecretStr, int], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        self._credential_store = credential_store
        self._model = model
        self._models_by_tier: dict[ModelTier, str] = {
            "lightweight": model_lightweight,
            "primary": model_primary or model,
            "stronger": model_stronger,
        }
        self._timeout_ms = timeout_ms
        self._max_retries = max_retries
        self._default_enabled = default_enabled
        self._client_factory = client_factory or _default_client_factory
        self._sleep_fn = sleep_fn

    def _get_effective_api_key(self) -> SecretStr | None:
        if self._credential_store is not None:
            stored = self._credential_store.get_api_key()
            if stored is not None and stored.get_secret_value().strip():
                return stored
        if self._api_key is not None and self._api_key.get_secret_value().strip():
            return self._api_key
        return None

    def is_configured(self) -> bool:
        return self._get_effective_api_key() is not None

    @property
    def provider_name(self) -> Literal["none", "gemini"]:
        if self._default_enabled or self.is_configured():
            return "gemini"
        return "none"

    @property
    def model(self) -> str:
        return self._models_by_tier["primary"]

    def resolve_model_id(self, tier: ModelTier) -> str:
        return self._models_by_tier[tier]

    def status(self) -> AIProviderStatus:
        configured = self.is_configured()
        return AIProviderStatus(
            provider=self.provider_name,
            configured=configured,
            active=configured,
        )

    def ensure_active(self) -> SecretStr:
        key = self._get_effective_api_key()
        if key is None:
            raise IntegrationNotConfiguredError("gemini")
        return key

    def verify_connection(self) -> ConnectionVerificationResult:
        """Verify the stored Gemini credential with a lightweight metadata call (no PII)."""
        key = self._get_effective_api_key()
        if key is None:
            raise AICredentialError(
                "No Gemini API credential is configured.", status_code=503
            )

        model_id = self.resolve_model_id("lightweight")
        start = time.perf_counter()
        client = self._client_factory(key, self._timeout_ms)
        try:
            client.models.get(model=model_id)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.info(
                "Verified Gemini provider connection.",
                extra={
                    "provider": "gemini",
                    "model_id": model_id,
                    "duration_ms": duration_ms,
                    "outcome": "verified",
                },
            )
            return ConnectionVerificationResult(
                provider="gemini",
                verified=True,
                model_id=model_id,
                duration_ms=duration_ms,
                message="Gemini API credential verified.",
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            mapped = self._map_provider_exception(exc)
            logger.warning(
                "Gemini connection verification failed.",
                extra={
                    "provider": "gemini",
                    "model_id": model_id,
                    "duration_ms": duration_ms,
                    "outcome": mapped.code,
                    "error_type": type(exc).__name__,
                },
            )
            raise mapped from exc

    def generate_structured_json(
        self,
        *,
        system_instruction: str,
        user_content: str,
        response_schema: type[BaseModel],
        model_tier: ModelTier = "primary",
    ) -> StructuredGenerationResult:
        """Execute a bounded, retried structured generation request against Gemini."""
        key = self._get_effective_api_key()
        if key is None:
            raise AICredentialError(
                "Gemini API credential is not configured.", status_code=503
            )

        model_id = self.resolve_model_id(model_tier)
        client = self._client_factory(key, self._timeout_ms)
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=response_schema,
        )

        start = time.perf_counter()
        max_attempts = 1 + self._max_retries
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                response = client.models.generate_content(
                    model=model_id,
                    contents=user_content,
                    config=config,
                )
                raw_text = getattr(response, "text", None)
                if not isinstance(raw_text, str) or not raw_text.strip():
                    raise AIProviderUnavailableError(
                        "Gemini returned an empty response payload."
                    )

                duration_ms = round((time.perf_counter() - start) * 1000, 2)
                logger.info(
                    "Gemini structured generation completed.",
                    extra={
                        "provider": "gemini",
                        "model_tier": model_tier,
                        "model_id": model_id,
                        "duration_ms": duration_ms,
                        "attempts": attempt,
                        "outcome": "success",
                    },
                )
                return StructuredGenerationResult(
                    raw_text=raw_text,
                    model_id=model_id,
                    model_tier=model_tier,
                    duration_ms=duration_ms,
                    attempts=attempt,
                )
            except AIProviderUnavailableError:
                raise
            except Exception as exc:
                last_error = exc
                should_retry = attempt < max_attempts and self._is_retryable(exc)
                if should_retry:
                    self._sleep_fn(0.25 * (2 ** (attempt - 1)))
                    continue
                break

        assert last_error is not None
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        mapped = self._map_provider_exception(last_error)
        logger.warning(
            "Gemini structured generation failed.",
            extra={
                "provider": "gemini",
                "model_tier": model_tier,
                "model_id": model_id,
                "duration_ms": duration_ms,
                "attempts": max_attempts if self._is_retryable(last_error) else 1,
                "outcome": mapped.code,
                "error_type": type(last_error).__name__,
            },
        )
        raise mapped from last_error

    @staticmethod
    def _is_retryable(exc: BaseException) -> bool:
        if _is_timeout_exception(exc):
            return True
        if isinstance(exc, (ConnectionError, httpx.TransportError)):
            return True
        if isinstance(exc, genai_errors.ServerError):
            return True
        if isinstance(exc, genai_errors.ClientError):
            return _is_transient_client_error(exc)
        return False

    @staticmethod
    def _map_provider_exception(
        exc: BaseException,
    ) -> AICredentialError | AIProviderTimeoutError | AIProviderUnavailableError:
        if _is_timeout_exception(exc):
            return AIProviderTimeoutError(
                "Gemini request timed out before returning a response."
            )
        if isinstance(exc, genai_errors.ClientError):
            code = getattr(exc, "code", None)
            if code in {400, 401, 403}:
                return AICredentialError(
                    "Gemini rejected the configured API credential or request.",
                    status_code=401 if code in {401, 403} else 400,
                )
            if code == 429:
                return AIProviderUnavailableError(
                    "Gemini rate limit exceeded; retry later."
                )
            return AIProviderUnavailableError(
                "Gemini rejected the request due to a client error."
            )
        if isinstance(exc, (genai_errors.ServerError, genai_errors.APIError)):
            return AIProviderUnavailableError(
                "Gemini service returned an upstream error."
            )
        return AIProviderUnavailableError(
            "Unable to communicate with the Gemini API."
        )
