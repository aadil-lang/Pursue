"""Google Cloud KMS REST v1 adapter using google-auth and httpx."""

from __future__ import annotations

import base64
import logging
from collections.abc import Callable, Mapping
from typing import Any

import httpx

from pursue_api.core.exceptions import (
    ConfigurationError,
    KMSDecryptionError,
    KMSUnavailableError,
)
from pursue_api.integrations.kms.base import KMSWrapResult, serialize_encryption_context

logger = logging.getLogger("pursue_api.integrations.kms.gcp")

_DEFAULT_GCP_KMS_BASE_URL = "https://cloudkms.googleapis.com/v1"


class GCPCloudKMSProvider:
    """Managed Google Cloud KMS provider calling `:encrypt` and `:decrypt` with AAD."""

    def __init__(
        self,
        *,
        key_name: str,
        base_url: str = _DEFAULT_GCP_KMS_BASE_URL,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        token_supplier: Callable[[], str] | None = None,
    ) -> None:
        cleaned_key = key_name.strip().lstrip("/")
        if not cleaned_key or "/cryptoKeys/" not in cleaned_key:
            raise ConfigurationError(
                "GCP KMS key_id must be a resource path like 'projects/.../locations/.../keyRings/.../cryptoKeys/...'."
            )
        self._key_name = cleaned_key
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._token_supplier = token_supplier
        self._credentials: Any | None = None

    @property
    def provider_name(self) -> str:
        return "gcp_kms"

    @property
    def default_key_id(self) -> str:
        return self._key_name

    def _get_access_token(self) -> str:
        if self._token_supplier is not None:
            return self._token_supplier()
        try:
            import google.auth
            from google.auth.transport.requests import Request as GoogleAuthRequest
        except ImportError as exc:
            raise ConfigurationError(
                "google-auth package is required when PURSUE_KMS_PROVIDER='gcp_kms'."
            ) from exc

        try:
            if self._credentials is None:
                creds, _ = google.auth.default(
                    scopes=["https://www.googleapis.com/auth/cloud-platform"]
                )
                self._credentials = creds
            if not self._credentials.valid:
                self._credentials.refresh(GoogleAuthRequest())
            token = getattr(self._credentials, "token", None)
            if not token:
                raise KMSUnavailableError("GCP credentials produced an empty access token.")
            return str(token)
        except KMSUnavailableError:
            raise
        except Exception as exc:
            logger.error(
                "Failed to acquire GCP Cloud KMS credentials.",
                extra={"error_type": type(exc).__name__},
            )
            raise KMSUnavailableError("Unable to authenticate to Google Cloud KMS.") from exc

    def _post_kms(self, action: str, payload: dict[str, Any], target_key: str) -> dict[str, Any]:
        url = f"{self._base_url}/{target_key}:{action}"
        token = self._get_access_token()
        try:
            with httpx.Client(
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            logger.error(
                "Google Cloud KMS network transport failure.",
                extra={"action": action, "error_type": type(exc).__name__},
            )
            raise KMSUnavailableError("Google Cloud KMS endpoint is unreachable.") from exc

        if response.status_code in (429, 500, 502, 503, 504):
            raise KMSUnavailableError(
                f"Google Cloud KMS temporarily unavailable (HTTP {response.status_code})."
            )
        if response.status_code >= 400:
            raise KMSDecryptionError(
                f"Google Cloud KMS rejected {action} request (HTTP {response.status_code})."
            )
        data = response.json()
        if not isinstance(data, dict):
            raise KMSDecryptionError("Unexpected non-object response from Google Cloud KMS.")
        return data

    def wrap_dek(
        self,
        *,
        plaintext_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> KMSWrapResult:
        if len(plaintext_dek) != 32:
            raise ConfigurationError("DEK to wrap must be exactly 32 bytes.")
        target_key = (key_id or self._key_name).strip().lstrip("/")
        aad = serialize_encryption_context(encryption_context)
        data = self._post_kms(
            "encrypt",
            {
                "plaintext": base64.b64encode(plaintext_dek).decode("ascii"),
                "additionalAuthenticatedData": base64.b64encode(aad).decode("ascii"),
            },
            target_key,
        )
        try:
            wrapped = base64.b64decode(str(data["ciphertext"]), validate=True)
            kms_version = str(data.get("name") or target_key)
        except Exception as exc:
            raise KMSDecryptionError("Invalid ciphertext payload returned by Google Cloud KMS.") from exc

        return KMSWrapResult(
            wrapped_dek=wrapped,
            kms_provider=self.provider_name,
            kms_key_id=target_key,
            kms_key_version=kms_version,
            wrapping_algorithm="GOOGLE_SYMMETRIC_ENCRYPTION",
        )

    def unwrap_dek(
        self,
        *,
        wrapped_dek: bytes,
        encryption_context: Mapping[str, str],
        key_id: str | None = None,
    ) -> tuple[bytes, str]:
        target_key = (key_id or self._key_name).strip().lstrip("/")
        aad = serialize_encryption_context(encryption_context)
        data = self._post_kms(
            "decrypt",
            {
                "ciphertext": base64.b64encode(wrapped_dek).decode("ascii"),
                "additionalAuthenticatedData": base64.b64encode(aad).decode("ascii"),
            },
            target_key,
        )
        try:
            plaintext = base64.b64decode(str(data["plaintext"]), validate=True)
        except Exception as exc:
            raise KMSDecryptionError("Invalid plaintext DEK returned by Google Cloud KMS.") from exc

        if len(plaintext) != 32:
            raise KMSDecryptionError("Unwrapped DEK length returned by Google Cloud KMS is invalid.")
        kms_version = str(data.get("usedPrimary") or target_key)
        return plaintext, kms_version

    def health_check(self) -> bool:
        try:
            _ = self._get_access_token()
            return True
        except Exception:
            return False
