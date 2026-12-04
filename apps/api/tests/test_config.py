"""Tests for environment-driven application configuration."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pursue_api.core.config import Settings


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(monkeypatch._setitem) if hasattr(monkeypatch, "_setitem") else []:
        _ = key
    monkeypatch.delenv("PURSUE_ENV", raising=False)
    monkeypatch.delenv("PURSUE_PORT", raising=False)
    monkeypatch.delenv("PURSUE_AI_PROVIDER", raising=False)

    settings = Settings(_env_file=None)
    assert settings.env == "development"
    assert settings.host == "127.0.0.1"
    assert settings.port == 8000
    assert settings.log_level == "INFO"
    assert settings.ai_provider == "none"
    assert settings.gemini_api_key is None


def test_settings_load_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PURSUE_ENV", "production")
    monkeypatch.setenv("PURSUE_HOST", "127.0.0.1")
    monkeypatch.setenv("PURSUE_PORT", "9100")
    monkeypatch.setenv("PURSUE_LOG_LEVEL", "debug")
    monkeypatch.setenv("PURSUE_DB_PATH", "./tmp/custom.db")
    monkeypatch.setenv(
        "PURSUE_CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000"
    )
    monkeypatch.setenv("PURSUE_AI_PROVIDER", "GEMINI")
    monkeypatch.setenv("PURSUE_GEMINI_API_KEY", "super-secret-value")

    settings = Settings(_env_file=None)
    assert settings.env == "production"
    assert settings.port == 9100
    assert settings.log_level == "DEBUG"
    assert settings.db_path == "./tmp/custom.db"
    assert settings.cors_origins == ["http://localhost:3000", "http://127.0.0.1:3000"]
    assert settings.ai_provider == "gemini"
    assert settings.gemini_api_key is not None
    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings.gemini_api_key)


def test_settings_reject_invalid_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PURSUE_PORT", "70000")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_invalid_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PURSUE_LOG_LEVEL", "VERBOSE")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_in_memory_test_key_provider_in_production() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="production", db_key_provider="in_memory_test")

    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="development", db_key_provider="in_memory_test")
