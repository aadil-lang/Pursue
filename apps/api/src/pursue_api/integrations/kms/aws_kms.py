"""AWS KMS adapter using boto3 (`kms:Encrypt`, `kms:Decrypt` with EncryptionContext)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any

from pursue_api.core.exceptions import (
    ConfigurationError,
    KMSDecryptionError,
    KMSUnavailableError,
)
from pursue_api.integrations.aws_credentials import AWSCredentialProvider
from pursue_api.integrations.kms.base import KMSWrapResult

logger = logging.getLogger("pursue_api.integrations.kms.aws")


class AWSKMSProvider:
    """Managed AWS KMS provider wrapping/unwrapping per-candidate DEKs.

    Requires `boto3` (`pip install boto3`) and least-privilege IAM permissions
    scoped to `kms:Encrypt` and `kms:Decrypt` on the target KEK ARN.
    """

    def __init__(
        self,
        *,
        key_id: str,
        region_name: str | None = None,
        client: Any | None = None,
        credential_provider: AWSCredentialProvider | None = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        cleaned_key = key_id.strip()
        if not cleaned_key:
            raise ConfigurationError("AWS KMS key_id (ARN, key ID, or alias) is required.")
        self._key_id = cleaned_key
        self._region_name = (
            region_name.strip() if isinstance(region_name, str) and region_name.strip() else None
        )
        self._client = client
        self._credential_provider = credential_provider
        self._client_factory = client_factory
        self._client_lock = threading.Lock()
        self._dynamic_client: Any | None = None
        self._dynamic_creds_key: tuple[str, str | None] | None = None

    @property
    def provider_name(self) -> str:
        return "aws_kms"

    @property
    def default_key_id(self) -> str:
        return self._key_id

    def _build_boto_client(self, **kwargs: Any) -> Any:
        if self._client_factory is not None:
            return self._client_factory(**kwargs)
        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ConfigurationError(
                "boto3 package is required when PURSUE_KMS_PROVIDER='aws_kms'."
            ) from exc
        return boto3.client("kms", **kwargs)

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        if self._credential_provider is not None:
            creds = self._credential_provider.get_credentials()
            creds_identity = (creds.access_key_id, creds.session_token)
            with self._client_lock:
                if (
                    self._dynamic_client is not None
                    and self._dynamic_creds_key == creds_identity
                ):
                    return self._dynamic_client
                kwargs: dict[str, Any] = {
                    "aws_access_key_id": creds.access_key_id,
                    "aws_secret_access_key": creds.secret_access_key,
                }
                if creds.session_token:
                    kwargs["aws_session_token"] = creds.session_token
                if self._region_name:
                    kwargs["region_name"] = self._region_name
                client = self._build_boto_client(**kwargs)
                self._dynamic_client = client
                self._dynamic_creds_key = creds_identity
                return client

        kwargs = {}
        if self._region_name:
            kwargs["region_name"] = self._region_name
        with self._client_lock:
            if self._dynamic_client is None:
                self._dynamic_client = self._build_boto_client(**kwargs)
            return self._dynamic_client

    @staticmethod
    def _normalize_context(encryption_context: Mapping[str, str]) -> dict[str, str]:
        ctx = {str(k).strip(): str(v).strip() for k, v in encryption_context.items()}
        if not ctx or any(not k or not v for k, v in ctx.items()):
            raise ConfigurationError("AWS KMS EncryptionContext cannot have empty keys or values.")
        return ctx

    def wrap_dek(
        self,
        *,
        plaintext_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> KMSWrapResult:
        if len(plaintext_dek) != 32:
            raise ConfigurationError("DEK to wrap must be exactly 32 bytes.")
        target_key = (key_id or self._key_id).strip()
        ctx = self._normalize_context(encryption_context)
        client = self._get_client()
        try:
            response = client.encrypt(
                KeyId=target_key,
                Plaintext=plaintext_dek,
                EncryptionContext=ctx,
            )
        except Exception as exc:
            self._handle_aws_error("encrypt", exc)

        ciphertext = bytes(response["CiphertextBlob"])
        kms_version = str(response.get("KeyId") or target_key)
        algorithm = str(response.get("EncryptionAlgorithm") or "SYMMETRIC_DEFAULT")
        return KMSWrapResult(
            wrapped_dek=ciphertext,
            kms_provider=self.provider_name,
            kms_key_id=target_key,
            kms_key_version=kms_version,
            wrapping_algorithm=algorithm,
        )

    def unwrap_dek(
        self,
        *,
        wrapped_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> tuple[bytes, str]:
        target_key = (key_id or self._key_id).strip()
        ctx = self._normalize_context(encryption_context)
        client = self._get_client()
        try:
            response = client.decrypt(
                CiphertextBlob=wrapped_dek,
                EncryptionContext=ctx,
                KeyId=target_key,
            )
        except Exception as exc:
            self._handle_aws_error("decrypt", exc)

        plaintext = bytes(response["Plaintext"])
        if len(plaintext) != 32:
            raise KMSDecryptionError("Unwrapped DEK length returned by AWS KMS is invalid.")
        kms_version = str(response.get("KeyId") or target_key)
        return plaintext, kms_version

    def health_check(self) -> bool:
        if self._client is not None or self._client_factory is not None:
            return True
        try:
            import boto3  # type: ignore[import-not-found]

            _ = boto3
            return True
        except Exception:
            return False

    def _handle_aws_error(self, op_name: str, exc: Exception) -> None:
        err_code = ""
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            err_code = str(response.get("Error", {}).get("Code", ""))
        logger.error(
            "AWS KMS operation failed.",
            extra={
                "operation": op_name,
                "error_type": type(exc).__name__,
                "aws_error_code": err_code or "unknown",
            },
        )
        if err_code in ("ExpiredTokenException", "ExpiredToken", "InvalidClientTokenId"):
            if self._credential_provider is not None:
                self._credential_provider.invalidate()
            with self._client_lock:
                self._dynamic_client = None
                self._dynamic_creds_key = None
        if err_code in (
            "InvalidCiphertextException",
            "IncorrectKeyException",
            "DisabledException",
            "KMSInvalidStateException",
            "NotFoundException",
            "AccessDeniedException",
        ):
            raise KMSDecryptionError(
                f"AWS KMS rejected {op_name} ({err_code})."
            ) from exc
        raise KMSUnavailableError(
            f"AWS KMS is unavailable during {op_name}."
        ) from exc
