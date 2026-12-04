"""Tests for the configurable AI provider boundary and Gemini adapter."""

from __future__ import annotations

import pytest
from google.genai import errors as genai_errors
from keyring.backends import fail, null
from pydantic import BaseModel, SecretStr

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import (
    AICredentialError,
    AIProviderTimeoutError,
    AIProviderUnavailableError,
    ConfigurationError,
    CredentialStoreError,
    IntegrationNotConfiguredError,
)
from pursue_api.integrations.ai.base import DisabledAIProvider, create_ai_provider
from pursue_api.integrations.ai.credentials import (
    InMemoryTestAICredentialStore,
    OSKeyringAICredentialStore,
)
from pursue_api.integrations.ai.gemini import GeminiProviderAdapter


class _MockKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.data.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.data[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.data:
            from keyring.errors import PasswordDeleteError

            raise PasswordDeleteError("missing")
        del self.data[(service, username)]


class _DummySchema(BaseModel):
    value: str


def test_default_ai_provider_is_disabled() -> None:
    settings = Settings(_env_file=None)
    provider = create_ai_provider(settings)

    assert isinstance(provider, DisabledAIProvider)
    status = provider.status()
    assert status.provider == "none"
    assert status.configured is False
    assert status.active is False


def test_gemini_adapter_disabled_without_credential_and_active_when_configured() -> None:
    unconfigured = create_ai_provider(Settings(_env_file=None, ai_provider="gemini"))
    assert isinstance(unconfigured, GeminiProviderAdapter)
    assert unconfigured.status().configured is False
    assert unconfigured.status().active is False
    with pytest.raises(IntegrationNotConfiguredError):
        unconfigured.ensure_active()

    configured = create_ai_provider(
        Settings(
            _env_file=None,
            ai_provider="gemini",
            gemini_api_key=SecretStr("dummy-local-key"),
        )
    )
    assert isinstance(configured, GeminiProviderAdapter)
    assert configured.status().configured is True
    assert configured.status().active is True
    assert configured.resolve_model_id("lightweight") == "gemini-2.5-flash-lite"
    assert configured.resolve_model_id("primary") == "gemini-2.5-flash"
    assert configured.resolve_model_id("stronger") == "gemini-2.5-pro"


def test_os_keyring_credential_lifecycle_and_unavailable_store() -> None:
    mock_kr = _MockKeyring()
    store = OSKeyringAICredentialStore(keyring_backend=mock_kr)

    assert store.has_credential() is False
    assert store.get_api_key() is None

    store.set_api_key(SecretStr("AIzaFakeTestKey"))
    assert store.has_credential() is True
    key = store.get_api_key()
    assert key is not None and key.get_secret_value() == "AIzaFakeTestKey"

    assert store.delete_api_key() is True
    assert store.has_credential() is False
    assert store.delete_api_key() is False

    for bad_backend in (fail.Keyring(), null.Keyring()):
        bad_store = OSKeyringAICredentialStore(keyring_backend=bad_backend)
        with pytest.raises(CredentialStoreError):
            bad_store.get_api_key()

    with pytest.raises(ConfigurationError):
        InMemoryTestAICredentialStore(env="production")


def test_gemini_adapter_retries_transient_errors_and_stops_at_limit() -> None:
    calls = 0

    class _FlakyModels:
        def generate_content(self, **kwargs):
            nonlocal calls
            calls += 1
            if calls < 3:
                raise genai_errors.ServerError(503, {"error": {"message": "busy"}})
            return type("Resp", (), {"text": '{"value":"ok"}'})()

    adapter = GeminiProviderAdapter(
        api_key=SecretStr("fake-key"),
        max_retries=2,
        client_factory=lambda key, timeout: type("C", (), {"models": _FlakyModels()})(),
        sleep_fn=lambda _: None,
    )
    res = adapter.generate_structured_json(
        system_instruction="sys",
        user_content="doc",
        response_schema=_DummySchema,
        model_tier="lightweight",
    )
    assert res.attempts == 3
    assert res.model_id == "gemini-2.5-flash-lite"

    # Exhausting retry limit raises AIProviderUnavailableError
    fail_calls = 0

    class _AlwaysServerErrorModels:
        def generate_content(self, **kwargs):
            nonlocal fail_calls
            fail_calls += 1
            raise genai_errors.ServerError(503, {"error": {"message": "down"}})

    failing_adapter = GeminiProviderAdapter(
        api_key=SecretStr("fake-key"),
        max_retries=2,
        client_factory=lambda key, timeout: type(
            "C", (), {"models": _AlwaysServerErrorModels()}
        )(),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AIProviderUnavailableError):
        failing_adapter.generate_structured_json(
            system_instruction="sys",
            user_content="doc",
            response_schema=_DummySchema,
        )
    assert fail_calls == 3


def test_gemini_adapter_handles_timeouts_and_auth_errors_without_retrying_auth() -> None:
    timeout_calls = 0

    class _TimeoutModels:
        def generate_content(self, **kwargs):
            nonlocal timeout_calls
            timeout_calls += 1
            raise TimeoutError("timed out")

    timeout_adapter = GeminiProviderAdapter(
        api_key=SecretStr("fake-key"),
        max_retries=1,
        client_factory=lambda key, timeout: type("C", (), {"models": _TimeoutModels()})(),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AIProviderTimeoutError):
        timeout_adapter.generate_structured_json(
            system_instruction="sys",
            user_content="doc",
            response_schema=_DummySchema,
        )
    assert timeout_calls == 2

    auth_calls = 0

    class _AuthFailModels:
        def generate_content(self, **kwargs):
            nonlocal auth_calls
            auth_calls += 1
            raise genai_errors.ClientError(401, {"error": {"message": "invalid key"}})

    auth_adapter = GeminiProviderAdapter(
        api_key=SecretStr("bad-key"),
        max_retries=2,
        client_factory=lambda key, timeout: type("C", (), {"models": _AuthFailModels()})(),
        sleep_fn=lambda _: None,
    )
    with pytest.raises(AICredentialError):
        auth_adapter.generate_structured_json(
            system_instruction="sys",
            user_content="doc",
            response_schema=_DummySchema,
        )
    assert auth_calls == 1
