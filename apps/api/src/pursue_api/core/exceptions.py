"""Application exception hierarchy."""

from __future__ import annotations

from typing import Any


class PursueError(Exception):
    """Base application error translated into a consistent HTTP error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 500,
        details: list[dict[str, Any]] | dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


class ConfigurationError(PursueError):
    """Raised when application configuration is invalid."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="configuration_error",
            message=message,
            status_code=500,
            details=details,
        )


class PersistenceError(PursueError):
    """Raised when the local storage boundary fails."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "persistence_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=503,
            details=details,
        )


class CredentialStoreError(PersistenceError):
    """Raised when the OS credential store is unavailable or fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="credential_store_error")


class MissingEncryptionKeyError(PersistenceError):
    """Raised when an existing encrypted database has no key in the credential store."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="missing_encryption_key")


class DatabaseDecryptionError(PersistenceError):
    """Raised when a database cannot be decrypted with the provided key or is corrupted."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="database_decryption_error")


class IntegrationNotConfiguredError(PursueError):
    """Raised when an external integration is invoked before being enabled."""

    def __init__(self, provider: str) -> None:
        super().__init__(
            code="integration_not_configured",
            message=f"Integration '{provider}' is not active in this phase.",
            status_code=501,
            details={"provider": provider},
        )


class UnsupportedFileTypeError(PursueError):
    """Raised when an uploaded file extension or MIME type is not supported."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 400,
        code: str = "unsupported_file_type",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status_code,
            details=details,
        )


class FileTooLargeError(PursueError):
    """Raised when an uploaded file exceeds the configured maximum size."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__(
            code="file_too_large",
            message=f"Uploaded file exceeds the maximum allowed size of {max_bytes} bytes.",
            status_code=413,
            details={"max_bytes": max_bytes},
        )


class EmptyFileError(PursueError):
    """Raised when an uploaded file is empty (0 bytes)."""

    def __init__(self) -> None:
        super().__init__(
            code="empty_file",
            message="Uploaded file is empty.",
            status_code=400,
        )


class InvalidFileSignatureError(PursueError):
    """Raised when file content signature does not match its declared format."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="invalid_file_signature",
            message=message,
            status_code=422,
        )


class MalformedDocumentError(PursueError):
    """Raised when a document is corrupt, encrypted, or unreadable."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="malformed_document",
            message=message,
            status_code=422,
        )


class ResourceNotFoundError(PursueError):
    """Raised when a requested resource does not exist for the caller."""

    def __init__(self, resource: str) -> None:
        super().__init__(
            code="not_found",
            message=f"{resource} was not found.",
            status_code=404,
        )


class DomainValidationError(PursueError):
    """Raised when a domain invariant or provenance rule is violated."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "domain_validation_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=422,
            details=details,
        )


class ConsentRequiredError(PursueError):
    """Raised when an AI operation is attempted without valid explicit user consent."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="consent_required",
            message=message,
            status_code=403,
        )


class AICredentialError(PursueError):
    """Raised when AI provider credentials are missing or rejected."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(
            code="ai_credential_error",
            message=message,
            status_code=status_code,
        )


class AIProviderTimeoutError(PursueError):
    """Raised when the external AI provider exceeds the configured timeout."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="ai_provider_timeout",
            message=message,
            status_code=504,
        )


class AIProviderUnavailableError(PursueError):
    """Raised when the external AI provider fails or is unreachable."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="ai_provider_unavailable",
            message=message,
            status_code=502,
        )


class AIResponseValidationError(PursueError):
    """Raised when model output fails strict structured validation."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="ai_response_validation_error",
            message=message,
            status_code=422,
        )


class UnsafeSourceURLError(PursueError):
    """Raised when a source URL or redirect target fails SSRF or scheme validation."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="unsafe_source_url",
            message=message,
            status_code=400,
        )


class CrawlInProgressError(PursueError):
    """Raised when a crawl is already running for the same discovery source."""

    def __init__(self, source_id: str) -> None:
        super().__init__(
            code="crawl_in_progress",
            message="A crawl is already in progress for this source.",
            status_code=409,
            details={"source_id": source_id},
        )


class MissingTenantContextError(PersistenceError):
    """Raised when a tenant-scoped database operation lacks a trusted tenant context."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="missing_tenant_context")


class InvalidTenantPrincipalError(PursueError):
    """Raised when an internal tenant principal is missing, malformed, or untrusted."""

    def __init__(self, message: str) -> None:
        super().__init__(
            code="invalid_tenant_principal",
            message=message,
            status_code=401,
        )


class KMSUnavailableError(PersistenceError):
    """Raised when the managed Cloud KMS service is unreachable or unavailable."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="kms_unavailable")


class KMSDecryptionError(PersistenceError):
    """Raised when Cloud KMS fails to unwrap an encrypted DEK."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="kms_decryption_error")


class EncryptionKeyMissingError(PersistenceError):
    """Raised when a tenant has no active or requested DEK (never silently regenerated)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="encryption_key_missing")


class EncryptionKeyAlreadyExistsError(PersistenceError):
    """Raised when initial key provisioning is attempted for a tenant that already has keys."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="encryption_key_already_exists")


class EncryptionKeyRevokedError(PersistenceError):
    """Raised when attempting to use a revoked or crypto-shredded DEK."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="encryption_key_revoked")


class EncryptionKeyCorruptedError(PersistenceError):
    """Raised when a stored wrapped DEK is missing material or fails integrity checks."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="encryption_key_corrupted")


class PayloadDecryptionError(PersistenceError):
    """Raised when AES-256-GCM payload decryption, tag verification, or AAD binding fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="payload_decryption_error")


class SourceFetchError(PursueError):
    """Raised when fetching or parsing a discovery source fails."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "source_fetch_error",
        status_code: int = 502,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status_code,
        )


class HostedAuthenticationError(PursueError):
    """Raised when hosted session or OIDC authentication fails closed."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "authentication_required",
        status_code: int = 401,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status_code,
        )


class OIDCAuthenticationError(HostedAuthenticationError):
    """Raised when OIDC login/callback validation, state, PKCE, or token checks fail."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "oidc_authentication_failed",
        status_code: int = 401,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code)


class CSRFValidationError(PursueError):
    """Raised when a state-changing hosted request lacks a valid CSRF token."""

    def __init__(self, message: str = "Valid CSRF token is required.") -> None:
        super().__init__(
            code="csrf_validation_failed",
            message=message,
            status_code=403,
        )


class TenantMembershipError(PursueError):
    """Raised when the authenticated user lacks an active authorized tenant membership."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "tenant_membership_forbidden",
        status_code: int = 403,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            status_code=status_code,
        )


class ObjectStorageUnavailableError(PersistenceError):
    """Raised when private hosted object storage is unconfigured or unreachable."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "object_storage_unavailable",
    ) -> None:
        super().__init__(message, code=code)


class ObjectNotFoundError(PursueError):
    """Raised when an expected object is missing in private storage."""

    def __init__(self, message: str = "Stored object was not found in private storage.") -> None:
        super().__init__(
            code="object_not_found",
            message=message,
            status_code=404,
        )


class UploadIntentExpiredError(PursueError):
    """Raised when an upload intent has expired before completion."""

    def __init__(
        self, message: str = "Upload link has expired. Start a fresh upload and try again."
    ) -> None:
        super().__init__(
            code="upload_intent_expired",
            message=message,
            status_code=410,
        )
