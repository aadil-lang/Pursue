"""Environment-driven application configuration."""

from __future__ import annotations

from functools import lru_cache
import os
import re
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from pursue_api.integrations.aws_credentials import (
    is_aws_s3_endpoint,
    validate_aws_role_arn,
)


DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "tauri://localhost",
    "http://tauri.localhost",
]


_DEFAULT_HOST_PATTERN = re.compile(r"^[a-zA-Z0-9.-]+(?::[0-9]{1,5})?$")
_PG_IDENTIFIER_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")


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
    postgres_pool_min_size: int = Field(default=1, ge=0, le=20)
    postgres_pool_max_size: int = Field(default=5, ge=1, le=50)
    postgres_connect_timeout_seconds: float = Field(default=10.0, ge=1.0, le=60.0)
    postgres_statement_timeout_ms: int = Field(default=15000, ge=1000, le=120000)
    postgres_sslmode: Literal[
        "disable", "allow", "prefer", "require", "verify-ca", "verify-full"
    ] = "require"
    postgres_prepare_statements: bool = False
    postgres_app_role_name: str = Field(default="pursue_app", min_length=1, max_length=63)

    kms_provider: Literal["none", "local_emulator", "aws_kms", "gcp_kms"] = "none"
    kms_key_id: str | None = None
    kms_region: str | None = None
    kms_emulator_master_secret: SecretStr | None = None
    dek_cache_ttl_seconds: int = Field(default=300, ge=0, le=3600)
    dek_cache_max_entries: int = Field(default=256, ge=0, le=10000)

    aws_role_arn: str | None = None
    aws_region: str | None = None
    aws_oidc_audience: str | None = None
    vercel_oidc_token_header: str = Field(default="x-vercel-oidc-token", min_length=1, max_length=128)
    vercel_oidc_token_env_var: str = Field(default="VERCEL_OIDC_TOKEN", min_length=1, max_length=128)
    aws_sts_duration_seconds: int = Field(default=900, ge=900, le=43200)
    aws_oidc_refresh_buffer_seconds: int = Field(default=300, ge=30, le=1800)
    enable_vercel_oidc_diagnostics: bool = False
    admin_diagnostics_token: SecretStr | None = None

    object_storage_provider: Literal["none", "local", "s3_compatible"] = "none"
    object_storage_bucket: str | None = None
    object_storage_region: str = Field(default="us-east-1", min_length=1, max_length=64)
    object_storage_endpoint: str | None = None
    object_storage_access_key_id: SecretStr | None = None
    object_storage_secret_access_key: SecretStr | None = None
    object_storage_force_path_style: bool = True
    object_storage_server_side_encryption: Literal["none", "AES256", "aws:kms"] = "AES256"
    object_storage_kms_key_id: str | None = None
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

    cron_secret: SecretStr | None = None
    workflow_lease_seconds: int = Field(default=120, ge=15, le=900)
    workflow_max_attempts: int = Field(default=3, ge=1, le=20)
    workflow_backoff_base_seconds: float = Field(default=15.0, ge=1.0, le=300.0)
    workflow_backoff_max_seconds: float = Field(default=900.0, ge=5.0, le=86400.0)
    workflow_cron_batch_size: int = Field(default=10, ge=1, le=100)
    workflow_step_budget_seconds: float = Field(default=45.0, ge=5.0, le=300.0)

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
            if self.env == "production" and self.postgres_sslmode in ("disable", "allow"):
                raise ValueError(
                    "postgres_sslmode cannot be 'disable' or 'allow' in production hosted_postgres mode."
                )
            if self.env == "production" and self.kms_provider not in ("aws_kms", "gcp_kms"):
                raise ValueError(
                    "Production hosted_postgres mode requires kms_provider='aws_kms' or 'gcp_kms'."
                )
            if self.env == "production" and self.object_storage_provider != "s3_compatible":
                raise ValueError(
                    "Production hosted_postgres mode requires object_storage_provider='s3_compatible'."
                )
            self._validate_hosted_auth_config()
        if self.object_storage_provider == "s3_compatible":
            self._validate_s3_storage_config()
        if self.kms_provider == "local_emulator" and self.env == "production":
            raise ValueError(
                "kms_provider='local_emulator' is forbidden in production environments."
            )
        if self.kms_provider in ("aws_kms", "gcp_kms") and (
            self.kms_key_id is None or not self.kms_key_id.strip()
        ):
            raise ValueError(
                f"PURSUE_KMS_KEY_ID is required when kms_provider='{self.kms_provider}'."
            )
        self._validate_aws_oidc_config()
        return self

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
        required_urls = {
            "oidc_issuer": self.oidc_issuer,
            "oidc_authorization_endpoint": self.oidc_authorization_endpoint,
            "oidc_token_endpoint": self.oidc_token_endpoint,
            "oidc_jwks_uri": self.oidc_jwks_uri,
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

    def _validate_s3_storage_config(self) -> None:
        if not (self.object_storage_bucket or "").strip():
            raise ValueError(
                "PURSUE_OBJECT_STORAGE_BUCKET is required when object_storage_provider='s3_compatible'."
            )
        endpoint = (self.object_storage_endpoint or "").strip()
        if not endpoint:
            raise ValueError(
                "PURSUE_OBJECT_STORAGE_ENDPOINT is required when object_storage_provider='s3_compatible'."
            )
        if self.env == "production":
            if not endpoint.startswith("https://"):
                raise ValueError(
                    "PURSUE_OBJECT_STORAGE_ENDPOINT must use https:// in production."
                )
            if self.object_storage_server_side_encryption == "none":
                raise ValueError(
                    "object_storage_server_side_encryption cannot be 'none' in production."
                )
        elif not (endpoint.startswith("https://") or endpoint.startswith("http://")):
            raise ValueError(
                "PURSUE_OBJECT_STORAGE_ENDPOINT must be a valid http(s) URL."
            )
        if self.uses_hosted_aws_s3():
            if (
                self.object_storage_access_key_id is not None
                and self.object_storage_access_key_id.get_secret_value().strip()
            ) or (
                self.object_storage_secret_access_key is not None
                and self.object_storage_secret_access_key.get_secret_value().strip()
            ):
                raise ValueError(
                    "Static AWS access keys are forbidden in hosted AWS S3 mode; "
                    "configure PURSUE_AWS_ROLE_ARN and Vercel OIDC instead."
                )
            return

        if (
            self.object_storage_access_key_id is None
            or not self.object_storage_access_key_id.get_secret_value().strip()
        ):
            raise ValueError(
                "PURSUE_OBJECT_STORAGE_ACCESS_KEY_ID is required when object_storage_provider='s3_compatible'."
            )
        if (
            self.object_storage_secret_access_key is None
            or not self.object_storage_secret_access_key.get_secret_value().strip()
        ):
            raise ValueError(
                "PURSUE_OBJECT_STORAGE_SECRET_ACCESS_KEY is required when object_storage_provider='s3_compatible'."
            )

    def uses_hosted_aws_kms(self) -> bool:
        """Return True when KMS uses AWS KMS in a hosted Vercel runtime mode."""
        return (
            self.runtime_mode in ("hosted_postgres", "vercel_staging")
            and self.kms_provider == "aws_kms"
        )

    def uses_hosted_aws_s3(self) -> bool:
        """Return True when hosted S3-compatible storage targets AWS S3."""
        return (
            self.runtime_mode in ("hosted_postgres", "vercel_staging")
            and self.object_storage_provider == "s3_compatible"
            and is_aws_s3_endpoint(self.object_storage_endpoint)
        )

    def effective_aws_region(self) -> str | None:
        """Resolve explicit AWS region from aws_region, kms_region, or S3 storage region."""
        for candidate in (
            self.aws_region,
            self.kms_region if self.kms_provider == "aws_kms" else None,
            (
                self.object_storage_region
                if (
                    self.object_storage_provider == "s3_compatible"
                    and is_aws_s3_endpoint(self.object_storage_endpoint)
                    and (
                        "object_storage_region" in self.model_fields_set
                        or self.runtime_mode != "local"
                    )
                )
                else None
            ),
        ):
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        return None

    def effective_object_storage_force_path_style(self) -> bool:
        """Use virtual-hosted-style addressing for AWS S3 while preserving path-style defaults for R2/MinIO."""
        if is_aws_s3_endpoint(self.object_storage_endpoint):
            return False
        return self.object_storage_force_path_style

    def _validate_aws_oidc_config(self) -> None:
        if self.aws_oidc_refresh_buffer_seconds >= self.aws_sts_duration_seconds:
            raise ValueError(
                "aws_oidc_refresh_buffer_seconds must be less than aws_sts_duration_seconds."
            )
        if self.aws_role_arn is not None and self.aws_role_arn.strip():
            validate_aws_role_arn(self.aws_role_arn)

        requires_oidc = self.uses_hosted_aws_kms() or self.uses_hosted_aws_s3()
        if requires_oidc:
            if self.aws_role_arn is None or not self.aws_role_arn.strip():
                raise ValueError(
                    "PURSUE_AWS_ROLE_ARN is required for hosted AWS KMS/S3 OIDC integration."
                )
            validate_aws_role_arn(self.aws_role_arn)
            if not self.effective_aws_region():
                raise ValueError(
                    "PURSUE_AWS_REGION (or PURSUE_KMS_REGION) is required for hosted AWS KMS/S3 OIDC integration."
                )
            if (
                self.uses_hosted_aws_s3()
                and "object_storage_force_path_style" in self.model_fields_set
                and self.object_storage_force_path_style
            ):
                raise ValueError(
                    "PURSUE_OBJECT_STORAGE_FORCE_PATH_STYLE cannot be true for hosted AWS S3; "
                    "virtual-hosted-style addressing is required."
                )
        elif self.aws_role_arn is not None and self.aws_role_arn.strip():
            if not self.effective_aws_region():
                raise ValueError(
                    "PURSUE_AWS_REGION is required when PURSUE_AWS_ROLE_ARN is configured."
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
