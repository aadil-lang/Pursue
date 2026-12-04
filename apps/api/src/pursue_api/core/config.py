"""Environment-driven application configuration."""

from __future__ import annotations

from functools import lru_cache
import os
import re
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "tauri://localhost",
    "http://tauri.localhost",
]


_DEFAULT_HOST_PATTERN = re.compile(r"^[a-zA-Z0-9.-]+(?::[0-9]{1,5})?$")


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_prefix="PURSUE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: Literal["development", "test", "production"] = "development"
    runtime_mode: Literal["local", "vercel_staging"] = "local"
    service_name: str = Field(default="pursue-api", min_length=1)
    version: str = Field(default="0.1.0", min_length=1)

    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    db_path: str = Field(default="./data/pursue.db", min_length=1)
    db_key_provider: Literal["auto", "os_keyring", "in_memory_test"] = "auto"
    api_token_store: Literal["auto", "os_keyring", "in_memory"] = "auto"
    api_session_token: SecretStr | None = None
    max_upload_size_bytes: int = Field(
        default=10 * 1024 * 1024,
        ge=1024,
        le=100 * 1024 * 1024,
    )
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: list(DEFAULT_CORS_ORIGINS)
    )

    ai_provider: Literal["none", "gemini"] = "none"
    ai_credential_store: Literal["auto", "os_keyring", "in_memory_test"] = "auto"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="gemini-2.5-flash", min_length=1)
    gemini_model_lightweight: str = Field(default="gemini-2.5-flash-lite", min_length=1)
    gemini_model_primary: str = Field(default="gemini-2.5-flash", min_length=1)
    gemini_model_stronger: str = Field(default="gemini-2.5-pro", min_length=1)
    gemini_timeout_ms: int = Field(default=30000, ge=1000, le=120000)
    gemini_max_retries: int = Field(default=2, ge=0, le=5)

    discovery_scheduler_enabled: bool = False
    discovery_scheduler_tick_seconds: float = Field(default=30.0, ge=0.1, le=3600.0)
    discovery_max_concurrent_crawls: int = Field(default=3, ge=1, le=10)
    discovery_http_timeout_seconds: float = Field(default=15.0, ge=1.0, le=60.0)
    discovery_http_max_retries: int = Field(default=2, ge=0, le=5)
    discovery_max_response_bytes: int = Field(
        default=5 * 1024 * 1024,
        ge=1024,
        le=20 * 1024 * 1024,
    )
    discovery_min_request_interval_seconds: float = Field(
        default=1.0,
        ge=0.0,
        le=60.0,
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("ai_provider", mode="before")
    @classmethod
    def _normalize_ai_provider(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                import json

                return json.loads(stripped)
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        return value

    @field_validator("db_key_provider", "ai_credential_store", mode="before")
    @classmethod
    def _normalize_db_key_provider(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @model_validator(mode="after")
    def _validate_key_provider_for_env(self) -> "Settings":
        if self.db_key_provider == "in_memory_test" and self.env != "test":
            raise ValueError(
                "db_key_provider='in_memory_test' is only permitted when env='test'."
            )
        if self.ai_credential_store == "in_memory_test" and self.env != "test":
            raise ValueError(
                "ai_credential_store='in_memory_test' is only permitted when env='test'."
            )
        if "*" in self.cors_origins:
            raise ValueError("Wildcard '*' is not permitted in cors_origins.")
        return self

    def effective_cors_origins(self) -> list[str]:
        """Return configured CORS origins plus trusted Vercel deployment origins in staging."""
        origins = list(dict.fromkeys(o.strip() for o in self.cors_origins if o.strip()))
        if self.runtime_mode == "vercel_staging":
            for env_key in (
                "VERCEL_URL",
                "VERCEL_BRANCH_URL",
                "VERCEL_PROJECT_PRODUCTION_URL",
            ):
                raw_host = os.environ.get(env_key, "").strip()
                if raw_host and _DEFAULT_HOST_PATTERN.fullmatch(raw_host):
                    origin = f"https://{raw_host}"
                    if origin not in origins:
                        origins.append(origin)
        return origins


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings loaded from the current environment."""
    return Settings()
