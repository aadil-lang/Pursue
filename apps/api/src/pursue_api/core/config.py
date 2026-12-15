"""Environment-driven application configuration."""

from __future__ import annotations

from functools import lru_cache
import os
import re
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "tauri://localhost",
    "http://tauri.localhost",
]


_DEFAULT_HOST_PATTERN = re.compile(r"^[a-zA-Z0-9.-]+(?::[0-9]{1,5})?$")
_PG_IDENTIFIER_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
GOOGLE_OIDC_ISSUER = "https://accounts.google.com"
GOOGLE_OIDC_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OIDC_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_OIDC_JWKS_URI = "https://www.googleapis.com/oauth2/v3/certs"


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
    runtime_mode: Literal["local", "vercel_staging", "hosted_postgres"] = "local"
    service_name: str = Field(default="pursue-api", min_length=1)
    version: str = Field(default="0.1.0", min_length=1)

    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    db_path: str = Field(default="./data/pursue.db", min_length=1)
    db_key_provider: Literal["auto", "os_keyring", "in_memory_test"] = "auto"
    postgres_dsn: SecretStr | None = None
    postgres_migration_dsn: SecretStr | None = None
    postgres_pool_min_size: int = Field(default=0, ge=0, le=20)
    postgres_pool_max_size: int = Field(default=3, ge=1, le=50)
    postgres_connect_timeout_seconds: float = Field(default=10.0, ge=1.0, le=60.0)
    postgres_statement_timeout_ms: int = Field(default=15000, ge=1000, le=120000)
    postgres_sslmode: Literal[
        "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = "require"
    postgres_prepare_statements: bool = False
    postgres_app_role_name: str = Field(default="pursue_app", min_length=1, max_length=63)

    kms_provider: Literal["none", "local_emulator", "env_keyring"] = "none"
    kms_key_id: str | None = None
    kms_emulator_master_secret: SecretStr | None = None
    master_encryption_keys: SecretStr | None = None
    master_encryption_active_key_version: str | None = None
    dek_cache_ttl_seconds: int = Field(default=300, ge=0, le=3600)
    dek_cache_max_entries: int = Field(default=256, ge=0, le=10000)

    object_storage_provider: Literal["none", "local", "vercel_blob"] = "none"
    blob_read_write_token: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "PURSUE_BLOB_READ_WRITE_TOKEN",
            "BLOB_READ_WRITE_TOKEN",
            "VERCEL_BLOB_READ_WRITE_TOKEN",
        ),
    )
    object_storage_presign_ttl_seconds: int = Field(default=180, ge=60, le=900)
    object_storage_download_ttl_seconds: int = Field(default=120, ge=30, le=600)
    object_storage_timeout_seconds: float = Field(default=20.0, ge=2.0, le=120.0)
    local_storage_dir: str = Field(default="./data/objects", min_length=1)

    api_token_store: Literal["auto", "os_keyring", "in_memory"] = "auto"
    api_session_token: SecretStr | None = None

    oidc_provider_name: str = Field(default="oidc", min_length=1, max_length=64)
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_authorization_endpoint: str | None = None
    oidc_token_endpoint: str | None = None
    oidc_jwks_uri: str | None = None
    oidc_redirect_uri: str | None = None
    oidc_scopes: str = Field(default="openid email profile", min_length=1)
    oidc_auto_provision_tenants: bool = True
    oidc_state_ttl_seconds: int = Field(default=600, ge=60, le=1800)
    oidc_clock_skew_seconds: int = Field(default=30, ge=0, le=300)

    session_cookie_secret: SecretStr | None = None
    session_cookie_name: str | None = None
    session_cookie_domain: str | None = None
    session_cookie_secure: bool | None = None
    session_cookie_samesite: Literal["lax", "strict"] = "lax"
    session_idle_timeout_seconds: int = Field(default=3600, ge=60, le=86400)
    session_absolute_timeout_seconds: int = Field(default=43200, ge=300, le=2592000)

    max_upload_size_bytes: int = Field(
        default=4_250_000,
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

    cron_secret: SecretStr | None = None
    workflow_lease_seconds: int = Field(default=120, ge=15, le=900)
    workflow_max_attempts: int = Field(default=3, ge=1, le=20)
    workflow_backoff_base_seconds: float = Field(default=15.0, ge=1.0, le=300.0)
    workflow_backoff_max_seconds: float = Field(default=900.0, ge=5.0, le=86400.0)
    workflow_cron_batch_size: int = Field(default=10, ge=1, le=100)
    workflow_step_budget_seconds: float = Field(default=45.0, ge=5.0, le=300.0)
    workflow_invocation_budget_seconds: float = Field(default=210.0, ge=5.0, le=290.0)

    # P2-08A Distributed Rate Limiting & Retention Controls
    rate_limit_enabled: bool = True
    rate_limit_hmac_secret: SecretStr | None = None
    rate_limit_fail_closed_in_hosted: bool = True
    trust_proxy_headers: bool = True
    rate_limit_auth_limit: int = Field(default=30, ge=1, le=10000)
    rate_limit_auth_window_seconds: int = Field(default=300, ge=10, le=86400)
    rate_limit_ai_limit: int = Field(default=20, ge=1, le=10000)
    rate_limit_ai_window_seconds: int = Field(default=600, ge=10, le=86400)
    rate_limit_documents_limit: int = Field(default=40, ge=1, le=10000)
    rate_limit_documents_window_seconds: int = Field(default=300, ge=10, le=86400)
    rate_limit_workflows_limit: int = Field(default=30, ge=1, le=10000)
    rate_limit_workflows_window_seconds: int = Field(default=300, ge=10, le=86400)

    account_deletion_reauth_max_age_seconds: int = Field(default=900, ge=60, le=86400)
    retention_session_grace_seconds: int = Field(default=86400, ge=60, le=2592000)
    retention_preview_token_grace_seconds: int = Field(default=3600, ge=60, le=604800)
    retention_pending_upload_grace_seconds: int = Field(default=3600, ge=60, le=604800)
    retention_staging_orphan_age_seconds: int = Field(default=7200, ge=60, le=604800)
    retention_cleanup_batch_size: int = Field(default=50, ge=1, le=500)

    def effective_cron_secret(self) -> str | None:
        """Resolve cron secret from PURSUE_CRON_SECRET or standard Vercel CRON_SECRET."""
        if self.cron_secret is not None:
            val = self.cron_secret.get_secret_value().strip()
            if val:
                return val
        env_fallback = os.environ.get("CRON_SECRET", "").strip()
        return env_fallback or None

    def effective_blob_read_write_token(self) -> str | None:
        """Resolve Vercel Blob read-write token from configured settings or platform env."""
        if self.blob_read_write_token is not None:
            val = self.blob_read_write_token.get_secret_value().strip()
            if val:
                return val
        for env_key in (
            "PURSUE_BLOB_READ_WRITE_TOKEN",
            "BLOB_READ_WRITE_TOKEN",
            "VERCEL_BLOB_READ_WRITE_TOKEN",
        ):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
        return None

    def effective_oidc_endpoints(self) -> tuple[str | None, str | None, str | None]:
        """Resolve authorization, token, and JWKS endpoints with canonical Google OIDC defaults."""
        issuer_clean = (self.oidc_issuer or "").strip().rstrip("/")
        auth_ep = (self.oidc_authorization_endpoint or "").strip() or None
        token_ep = (self.oidc_token_endpoint or "").strip() or None
        jwks_ep = (self.oidc_jwks_uri or "").strip() or None
        if issuer_clean == GOOGLE_OIDC_ISSUER:
            auth_ep = auth_ep or GOOGLE_OIDC_AUTH_ENDPOINT
            token_ep = token_ep or GOOGLE_OIDC_TOKEN_ENDPOINT
            jwks_ep = jwks_ep or GOOGLE_OIDC_JWKS_URI
        return auth_ep, token_ep, jwks_ep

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
        if self.postgres_pool_max_size < self.postgres_pool_min_size:
            raise ValueError(
                "postgres_pool_max_size must be greater than or equal to postgres_pool_min_size."
            )
        if not _PG_IDENTIFIER_PATTERN.fullmatch(self.postgres_app_role_name):
            raise ValueError(
                "postgres_app_role_name must be a lowercase PostgreSQL identifier."
            )
        if self.session_absolute_timeout_seconds < self.session_idle_timeout_seconds:
            raise ValueError(
                "session_absolute_timeout_seconds must be >= session_idle_timeout_seconds."
            )
        if self.runtime_mode == "hosted_postgres":
            if (
                self.postgres_dsn is None
                or not self.postgres_dsn.get_secret_value().strip()
            ):
                raise ValueError(
                    "PURSUE_POSTGRES_DSN is required when runtime_mode='hosted_postgres'."
                )
            if self.max_upload_size_bytes > 4_250_000:
                raise ValueError(
                    "PURSUE_MAX_UPLOAD_SIZE_BYTES cannot exceed 4250000 in hosted_postgres mode."
                )
            if self.env == "production" and self.postgres_sslmode in ("disable", "allow"):
                raise ValueError(
                    "postgres_sslmode cannot be 'disable' or 'allow' in production hosted_postgres mode."
                )
            if self.env == "production" and self.kms_provider != "env_keyring":
                raise ValueError(
                    "Production hosted_postgres mode requires kms_provider='env_keyring'."
                )
            if self.env == "production" and self.object_storage_provider != "vercel_blob":
                raise ValueError(
                    "Production hosted_postgres mode requires object_storage_provider='vercel_blob'."
                )
            self._validate_hosted_auth_config()
        if self.object_storage_provider == "vercel_blob":
            self._validate_vercel_blob_storage_config()
        if self.kms_provider == "local_emulator" and self.env == "production":
            raise ValueError(
                "kms_provider='local_emulator' is forbidden in production environments."
            )
        if self.kms_provider == "env_keyring":
            self._validate_env_keyring_config()
        return self

    def _validate_env_keyring_config(self) -> None:
        from pursue_api.integrations.kms.env_keyring import parse_master_encryption_keys

        if (
            self.master_encryption_keys is None
            or not self.master_encryption_keys.get_secret_value().strip()
        ):
            raise ValueError(
                "PURSUE_MASTER_ENCRYPTION_KEYS is required when kms_provider='env_keyring'."
            )
        parsed = parse_master_encryption_keys(self.master_encryption_keys.get_secret_value())
        active = (self.master_encryption_active_key_version or "").strip()
        if not active or active not in parsed:
            raise ValueError(
                "PURSUE_MASTER_ENCRYPTION_ACTIVE_KEY_VERSION must reference a configured key version."
            )

    def _validate_hosted_auth_config(self) -> None:
        if (
            self.session_cookie_secret is None
            or len(self.session_cookie_secret.get_secret_value().strip()) < 32
        ):
            raise ValueError(
                "PURSUE_SESSION_COOKIE_SECRET (at least 32 characters) is required in hosted_postgres mode."
            )
        if self.env == "production" and self.session_cookie_secure is False:
            raise ValueError(
                "session_cookie_secure cannot be false in production hosted_postgres mode."
            )
        auth_ep, token_ep, jwks_ep = self.effective_oidc_endpoints()
        required_urls = {
            "oidc_issuer": self.oidc_issuer,
            "oidc_authorization_endpoint": auth_ep,
            "oidc_token_endpoint": token_ep,
            "oidc_jwks_uri": jwks_ep,
            "oidc_redirect_uri": self.oidc_redirect_uri,
        }
        for field_name, value in required_urls.items():
            cleaned = (value or "").strip()
            if not cleaned:
                raise ValueError(
                    f"PURSUE_{field_name.upper()} is required in hosted_postgres mode."
                )
            if self.env == "production":
                if not cleaned.startswith("https://"):
                    raise ValueError(
                        f"PURSUE_{field_name.upper()} must use https:// in production."
                    )
            elif not (cleaned.startswith("https://") or cleaned.startswith("http://")):
                raise ValueError(
                    f"PURSUE_{field_name.upper()} must be a valid http(s) URL."
                )
        if not (self.oidc_client_id or "").strip():
            raise ValueError("PURSUE_OIDC_CLIENT_ID is required in hosted_postgres mode.")
        if (
            self.oidc_client_secret is None
            or not self.oidc_client_secret.get_secret_value().strip()
        ):
            raise ValueError(
                "PURSUE_OIDC_CLIENT_SECRET is required in hosted_postgres mode."
            )
        if "openid" not in {s.strip() for s in self.oidc_scopes.split() if s.strip()}:
            raise ValueError("PURSUE_OIDC_SCOPES must include 'openid'.")

    def _validate_vercel_blob_storage_config(self) -> None:
        token = self.effective_blob_read_write_token()
        store_id = os.environ.get("BLOB_STORE_ID", "").strip()
        if not token and not store_id:
            raise ValueError(
                "BLOB_READ_WRITE_TOKEN (or Vercel OIDC BLOB_STORE_ID) is required when object_storage_provider='vercel_blob'."
            )
        if token and not token.startswith("vercel_blob_rw_"):
            raise ValueError(
                "BLOB_READ_WRITE_TOKEN must use a valid 'vercel_blob_rw_' token format."
            )

    def effective_session_cookie_secure(self) -> bool:
        """Return whether auth session cookies must set the Secure attribute."""
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        if self.env == "production":
            return True
        redirect_uri = (self.oidc_redirect_uri or "").strip()
        return redirect_uri.startswith("https://")

    def effective_session_cookie_name(self) -> str:
        """Return the active session cookie name, defaulting to __Host- when Secure and host-only."""
        if self.session_cookie_name and self.session_cookie_name.strip():
            return self.session_cookie_name.strip()
        if self.effective_session_cookie_secure() and not self.session_cookie_domain:
            return "__Host-pursue_session"
        return "pursue_session"

    def effective_cors_origins(self) -> list[str]:
        """Return configured CORS origins plus trusted Vercel deployment origins in hosted modes."""
        origins = list(dict.fromkeys(o.strip() for o in self.cors_origins if o.strip()))
        if self.runtime_mode in ("vercel_staging", "hosted_postgres"):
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
