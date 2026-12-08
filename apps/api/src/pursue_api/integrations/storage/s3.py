"""Pure-Python S3-compatible object storage adapter using AWS SigV4 + httpx."""

from __future__ import annotations

import hashlib
import hmac
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit, urlunsplit

import httpx

from pursue_api.core.exceptions import (
    ConfigurationError,
    FileTooLargeError,
    ObjectNotFoundError,
    ObjectStorageUnavailableError,
)
from pursue_api.integrations.aws_credentials import (
    AWSCredentialProvider,
    AWSCredentialsError,
    AWSCredentialsSnapshot,
)
from pursue_api.integrations.storage.base import (
    ObjectStorageProviderName,
    PresignedDownloadInstruction,
    PresignedUploadInstruction,
    StorageHealth,
    StoredObjectMetadata,
)
from pursue_api.integrations.storage.local import validate_opaque_object_key

logger = logging.getLogger("pursue_api.integrations.storage.s3")

SSEMode = Literal["none", "AES256", "aws:kms"]


def _aws_quote(value: str, *, safe: str = "") -> str:
    return quote(value, safe=safe)


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    k_date = _hmac_sha256(f"AWS4{secret_key}".encode("utf-8"), date_stamp)
    k_region = _hmac_sha256(k_date, region)
    k_service = _hmac_sha256(k_region, service)
    return _hmac_sha256(k_service, "aws4_request")


class S3CompatibleObjectStorage:
    """Private S3/Cloudflare R2/MinIO/SeaweedFS client via AWS SigV4 and httpx."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        endpoint_url: str,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        session_token: str | None = None,
        credential_provider: AWSCredentialProvider | None = None,
        force_path_style: bool = True,
        server_side_encryption: SSEMode = "AES256",
        kms_key_id: str | None = None,
        timeout_seconds: float = 20.0,
        http_client: httpx.Client | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._bucket = bucket.strip()
        self._region = region.strip()
        self._endpoint_url = endpoint_url.strip().rstrip("/")
        ak = access_key_id.strip() if isinstance(access_key_id, str) and access_key_id.strip() else None
        sk = (
            secret_access_key.strip()
            if isinstance(secret_access_key, str) and secret_access_key.strip()
            else None
        )
        st = session_token.strip() if isinstance(session_token, str) and session_token.strip() else None
        if credential_provider is not None and (ak is not None or sk is not None or st is not None):
            raise ConfigurationError(
                "Cannot combine dynamic AWS credential_provider with static S3 credentials."
            )
        if credential_provider is None and (ak is None or sk is None):
            raise ConfigurationError(
                "S3-compatible storage requires either credential_provider or access_key_id and secret_access_key."
            )
        self._credential_provider = credential_provider
        self._static_credentials: AWSCredentialsSnapshot | None = (
            AWSCredentialsSnapshot(
                access_key_id=ak,
                secret_access_key=sk,
                session_token=st,
                expiration=None,
            )
            if credential_provider is None and ak is not None and sk is not None
            else None
        )
        self._force_path_style = force_path_style
        self._sse_mode = server_side_encryption
        self._kms_key_id = kms_key_id.strip() if kms_key_id and kms_key_id.strip() else None
        self._timeout_seconds = timeout_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
        )

    def _resolve_credentials(self, *, now: datetime) -> AWSCredentialsSnapshot:
        if self._credential_provider is not None:
            creds = self._credential_provider.get_credentials()
            if creds.is_expired(now=now):
                self._credential_provider.invalidate()
                raise AWSCredentialsError(
                    "Temporary AWS credentials for object storage have expired."
                )
            return creds
        assert self._static_credentials is not None
        return self._static_credentials

    @property
    def provider_name(self) -> ObjectStorageProviderName:
        return "s3_compatible"

    @property
    def supports_presigned_urls(self) -> bool:
        return True

    def _build_target(self, object_key: str | None = None) -> tuple[str, str, str]:
        """Return (scheme, host_header, canonical_uri_path)."""
        parsed = urlsplit(self._endpoint_url)
        base_path = parsed.path.rstrip("/")
        encoded_bucket = _aws_quote(self._bucket, safe="")
        encoded_key = (
            "/" + _aws_quote(validate_opaque_object_key(object_key), safe="/")
            if object_key is not None
            else ""
        )

        if self._force_path_style:
            host = parsed.netloc
            canonical_uri = f"{base_path}/{encoded_bucket}{encoded_key}"
        else:
            host = f"{self._bucket}.{parsed.netloc}"
            canonical_uri = f"{base_path}{encoded_key}" or "/"

        if not canonical_uri.startswith("/"):
            canonical_uri = f"/{canonical_uri}"
        return parsed.scheme, host, canonical_uri

    def _signed_headers_request(
        self,
        *,
        method: str,
        object_key: str | None = None,
        query_params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        payload: bytes = b"",
    ) -> tuple[str, dict[str, str]]:
        scheme, host, canonical_uri = self._build_target(object_key)
        now = self._clock()
        creds = self._resolve_credentials(now=now)
        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(payload).hexdigest()

        raw_headers: dict[str, str] = {
            "host": host,
            "x-amz-date": amz_date,
            "x-amz-content-sha256": payload_hash,
        }
        if creds.session_token:
            raw_headers["x-amz-security-token"] = creds.session_token
        for k, v in (headers or {}).items():
            raw_headers[k.lower().strip()] = v.strip()

        sorted_header_keys = sorted(raw_headers.keys())
        canonical_headers = "".join(f"{k}:{raw_headers[k]}\n" for k in sorted_header_keys)
        signed_headers = ";".join(sorted_header_keys)

        params = sorted((query_params or {}).items())
        canonical_query = "&".join(
            f"{_aws_quote(k, safe='-_.~')}={_aws_quote(v, safe='-_.~')}"
            for k, v in params
        )
        canonical_request = "\n".join(
            [
                method.upper(),
                canonical_uri,
                canonical_query,
                canonical_headers,
                signed_headers,
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{self._region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        k_sign = _signing_key(creds.secret_access_key, date_stamp, self._region)
        signature = hmac.new(k_sign, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

        raw_headers["authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={creds.access_key_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        url = urlunsplit((scheme, host, canonical_uri, canonical_query, ""))
        return url, raw_headers

    def _presign_url(
        self,
        *,
        method: Literal["PUT", "GET"],
        object_key: str,
        expires_in_seconds: int,
        signed_headers_map: dict[str, str] | None = None,
        extra_query: dict[str, str] | None = None,
    ) -> tuple[str, str]:
        scheme, host, canonical_uri = self._build_target(object_key)
        now = self._clock()
        creds = self._resolve_credentials(now=now)
        effective_expires = int(expires_in_seconds)
        if effective_expires <= 0:
            raise ConfigurationError("Presigned URL expiration must be positive.")
        if creds.expiration is not None:
            exp_utc = (
                creds.expiration.replace(tzinfo=timezone.utc)
                if creds.expiration.tzinfo is None
                else creds.expiration.astimezone(timezone.utc)
            )
            remaining_seconds = int((exp_utc - now).total_seconds())
            if remaining_seconds <= 0:
                if self._credential_provider is not None:
                    self._credential_provider.invalidate()
                raise AWSCredentialsError(
                    "Temporary AWS credentials expired before generating presigned URL."
                )
            effective_expires = min(effective_expires, remaining_seconds)

        amz_date = now.strftime("%Y%m%dT%H%M%SZ")
        date_stamp = now.strftime("%Y%m%d")
        expires_at = (now + timedelta(seconds=effective_expires)).isoformat()
        scope = f"{date_stamp}/{self._region}/s3/aws4_request"

        hdrs: dict[str, str] = {"host": host}
        for k, v in (signed_headers_map or {}).items():
            hdrs[k.lower().strip()] = v.strip()

        sorted_header_keys = sorted(hdrs.keys())
        canonical_headers = "".join(f"{k}:{hdrs[k]}\n" for k in sorted_header_keys)
        signed_headers = ";".join(sorted_header_keys)

        q: dict[str, str] = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{creds.access_key_id}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(effective_expires),
            "X-Amz-SignedHeaders": signed_headers,
        }
        if creds.session_token:
            q["X-Amz-Security-Token"] = creds.session_token
        if extra_query:
            q.update(extra_query)

        canonical_query = "&".join(
            f"{_aws_quote(k, safe='-_.~')}={_aws_quote(v, safe='-_.~')}"
            for k, v in sorted(q.items())
        )
        canonical_request = "\n".join(
            [
                method,
                canonical_uri,
                canonical_query,
                canonical_headers,
                signed_headers,
                "UNSIGNED-PAYLOAD",
            ]
        )
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )
        k_sign = _signing_key(creds.secret_access_key, date_stamp, self._region)
        signature = hmac.new(k_sign, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        full_query = f"{canonical_query}&X-Amz-Signature={signature}"
        url = urlunsplit((scheme, host, canonical_uri, full_query, ""))
        return url, expires_at

    def generate_presigned_upload(
        self,
        *,
        object_key: str,
        content_type: str,
        max_size_bytes: int,
        expires_in_seconds: int,
    ) -> PresignedUploadInstruction:
        _ = max_size_bytes
        url, expires_at = self._presign_url(
            method="PUT",
            object_key=object_key,
            expires_in_seconds=expires_in_seconds,
            signed_headers_map={"content-type": content_type},
        )
        return PresignedUploadInstruction(
            url=url,
            method="PUT",
            headers={"Content-Type": content_type},
            expires_at=expires_at,
        )

    def generate_presigned_download(
        self,
        *,
        object_key: str,
        filename: str,
        content_type: str,
        expires_in_seconds: int,
    ) -> PresignedDownloadInstruction:
        safe_disp_name = filename.replace('"', "").replace("\r", "").replace("\n", "")
        url, expires_at = self._presign_url(
            method="GET",
            object_key=object_key,
            expires_in_seconds=expires_in_seconds,
            extra_query={
                "response-content-disposition": f'attachment; filename="{safe_disp_name}"',
                "response-content-type": content_type,
            },
        )
        return PresignedDownloadInstruction(
            url=url,
            method="GET",
            expires_at=expires_at,
        )

    def put_object(
        self,
        object_key: str,
        data: bytes,
        *,
        content_type: str,
        content_disposition: str | None = None,
    ) -> StoredObjectMetadata:
        req_headers: dict[str, str] = {"Content-Type": content_type}
        if content_disposition:
            req_headers["Content-Disposition"] = content_disposition
        if self._sse_mode == "AES256":
            req_headers["x-amz-server-side-encryption"] = "AES256"
        elif self._sse_mode == "aws:kms":
            req_headers["x-amz-server-side-encryption"] = "aws:kms"
            if self._kms_key_id:
                req_headers["x-amz-server-side-encryption-aws-kms-key-id"] = self._kms_key_id

        url, signed = self._signed_headers_request(
            method="PUT",
            object_key=object_key,
            headers=req_headers,
            payload=data,
        )
        try:
            resp = self._client.put(url, headers=signed, content=data)
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage PUT request failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

        if resp.status_code not in (200, 201, 204):
            logger.error(
                "Object storage PUT rejected.",
                extra={"status_code": resp.status_code},
            )
            raise ObjectStorageUnavailableError(
                f"Private object storage failed to store object (HTTP {resp.status_code})."
            )
        return StoredObjectMetadata(
            object_key=validate_opaque_object_key(object_key),
            size_bytes=len(data),
            content_type=content_type,
            etag=resp.headers.get("etag"),
            server_side_encryption=resp.headers.get("x-amz-server-side-encryption"),
        )

    def head_object(self, object_key: str) -> StoredObjectMetadata | None:
        url, signed = self._signed_headers_request(method="HEAD", object_key=object_key)
        try:
            resp = self._client.head(url, headers=signed)
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage HEAD request failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise ObjectStorageUnavailableError(
                f"Private object storage HEAD failed (HTTP {resp.status_code})."
            )
        raw_len = resp.headers.get("content-length")
        size_bytes = int(raw_len) if raw_len and raw_len.isdigit() else 0
        return StoredObjectMetadata(
            object_key=validate_opaque_object_key(object_key),
            size_bytes=size_bytes,
            content_type=resp.headers.get("content-type"),
            etag=resp.headers.get("etag"),
            last_modified=resp.headers.get("last-modified"),
            server_side_encryption=resp.headers.get("x-amz-server-side-encryption"),
        )

    def get_object_to_path(
        self,
        object_key: str,
        dest_path: Path,
        *,
        max_bytes: int,
    ) -> int:
        url, signed = self._signed_headers_request(method="GET", object_key=object_key)
        total = 0
        try:
            with self._client.stream("GET", url, headers=signed) as resp:
                if resp.status_code == 404:
                    raise ObjectNotFoundError()
                if resp.status_code >= 400:
                    raise ObjectStorageUnavailableError(
                        f"Private object storage GET failed (HTTP {resp.status_code})."
                    )
                with dest_path.open("wb") as handle:
                    for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > max_bytes:
                            raise FileTooLargeError(max_bytes)
                        handle.write(chunk)
            return total
        except (ObjectNotFoundError, FileTooLargeError, ObjectStorageUnavailableError):
            raise
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage GET stream failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

    def get_object_bytes(
        self,
        object_key: str,
        *,
        max_bytes: int,
    ) -> bytes:
        url, signed = self._signed_headers_request(method="GET", object_key=object_key)
        buf = bytearray()
        try:
            with self._client.stream("GET", url, headers=signed) as resp:
                if resp.status_code == 404:
                    raise ObjectNotFoundError()
                if resp.status_code >= 400:
                    raise ObjectStorageUnavailableError(
                        f"Private object storage GET failed (HTTP {resp.status_code})."
                    )
                for chunk in resp.iter_bytes(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    if len(buf) + len(chunk) > max_bytes:
                        raise FileTooLargeError(max_bytes)
                    buf.extend(chunk)
            return bytes(buf)
        except (ObjectNotFoundError, FileTooLargeError, ObjectStorageUnavailableError):
            raise
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage GET bytes failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

    def delete_object(self, object_key: str) -> bool:
        url, signed = self._signed_headers_request(method="DELETE", object_key=object_key)
        try:
            resp = self._client.delete(url, headers=signed)
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage DELETE request failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

        if resp.status_code == 404:
            return False
        if resp.status_code not in (200, 202, 204):
            raise ObjectStorageUnavailableError(
                f"Private object storage DELETE failed (HTTP {resp.status_code})."
            )
        return True

    def list_objects(
        self,
        prefix: str,
        *,
        max_keys: int = 200,
    ) -> list[StoredObjectMetadata]:
        import xml.etree.ElementTree as ET

        safe_prefix = validate_opaque_object_key(prefix.rstrip("/") or prefix)
        if prefix.endswith("/") and not safe_prefix.endswith("/"):
            safe_prefix = f"{safe_prefix}/"
        bounded = max(1, min(int(max_keys), 1000))
        url, signed = self._signed_headers_request(
            method="GET",
            object_key=None,
            query_params={
                "list-type": "2",
                "prefix": safe_prefix,
                "max-keys": str(bounded),
            },
        )
        try:
            resp = self._client.get(url, headers=signed)
        except httpx.HTTPError as exc:
            logger.error(
                "Object storage LIST request failed.",
                extra={"error_type": type(exc).__name__},
            )
            raise ObjectStorageUnavailableError(
                "Private object storage is temporarily unreachable."
            ) from exc

        if resp.status_code == 404:
            return []
        if resp.status_code != 200:
            raise ObjectStorageUnavailableError(
                f"Private object storage LIST failed (HTTP {resp.status_code})."
            )

        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError as exc:
            raise ObjectStorageUnavailableError(
                "Private object storage returned invalid list XML."
            ) from exc

        items: list[StoredObjectMetadata] = []
        for elem in root:
            if elem.tag.rsplit("}", 1)[-1] != "Contents":
                continue
            key_text = ""
            size_val = 0
            last_mod: str | None = None
            etag_val: str | None = None
            for child in elem:
                name = child.tag.rsplit("}", 1)[-1]
                if name == "Key" and child.text:
                    key_text = child.text.strip()
                elif name == "Size" and child.text:
                    size_val = int(child.text.strip())
                elif name == "LastModified" and child.text:
                    last_mod = child.text.strip()
                elif name == "ETag" and child.text:
                    etag_val = child.text.strip('"')
            if key_text:
                items.append(
                    StoredObjectMetadata(
                        object_key=key_text,
                        size_bytes=size_val,
                        content_type=None,
                        etag=etag_val,
                        last_modified=last_mod,
                        server_side_encryption=None,
                    )
                )
        return items

    def check_health(self) -> StorageHealth:
        url, signed = self._signed_headers_request(method="HEAD", object_key=None)
        try:
            resp = self._client.head(url, headers=signed)
            if resp.status_code == 200:
                return StorageHealth(
                    status="ok",
                    provider=self.provider_name,
                    presigned_supported=True,
                )
            return StorageHealth(
                status="error",
                provider=self.provider_name,
                presigned_supported=True,
            )
        except httpx.HTTPError:
            return StorageHealth(
                status="error",
                provider=self.provider_name,
                presigned_supported=True,
            )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
