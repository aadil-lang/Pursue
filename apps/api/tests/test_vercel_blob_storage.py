"""Mocked unit tests for VercelBlobObjectStorage backed by vercel-blob SDK."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx2
import pytest

from pursue_api.core.exceptions import (
    ConfigurationError,
    FileTooLargeError,
    ObjectNotFoundError,
    ObjectStorageUnavailableError,
)
from pursue_api.integrations.storage.vercel_blob import VercelBlobObjectStorage

_TEST_STORE_ID = "storetest1234567890"
_TEST_TOKEN = f"vercel_blob_rw_{_TEST_STORE_ID}_supersecretvalue999"
_BASE_URL = "https://blob.test.internal"


class _FakeBlobServer:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        headers_lower = {k.lower(): v for k, v in request.headers.items()}
        self.requests.append((request.method, path, headers_lower))

        auth = headers_lower.get("authorization", "")
        if auth != f"Bearer {_TEST_TOKEN}":
            return httpx2.Response(
                403,
                json={"error": {"code": "forbidden", "message": "Invalid blob token"}},
            )

        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        store_host = f"https://{_TEST_STORE_ID}.private.blob.vercel-storage.com"

        # GET private download URL -> https://<store_id>.private.blob.vercel-storage.com/<pathname>
        if request.method == "GET" and str(request.url).startswith(f"{store_host}/"):
            pathname = unquote(path.lstrip("/"))
            obj = self.objects.get(pathname)
            if obj is None:
                return httpx2.Response(404, json={"error": {"code": "not_found", "message": "Not found"}})
            return httpx2.Response(
                200,
                content=obj["body"],
                headers={
                    "content-type": obj["content_type"],
                    "content-length": str(len(obj["body"])),
                    "etag": obj["etag"],
                },
            )

        if request.method == "GET" and path in ("", "/"):
            params = request.url.params
            if "url" in params:
                target_url = str(params["url"])
                pathname = unquote(target_url.split(".vercel-storage.com/")[-1].lstrip("/"))
                obj = self.objects.get(pathname)
                if obj is None:
                    return httpx2.Response(404, json={"error": {"code": "not_found", "message": "Not found"}})
                return httpx2.Response(
                    200,
                    json={
                        "url": f"{store_host}/{pathname}",
                        "downloadUrl": f"{store_host}/{pathname}?download=1",
                        "pathname": pathname,
                        "size": len(obj["body"]),
                        "etag": obj["etag"],
                        "uploadedAt": now_iso,
                        "contentType": obj["content_type"],
                        "contentDisposition": f'inline; filename="{Path(pathname).name}"',
                        "cacheControl": "public, max-age=31536000",
                    },
                )

            prefix = params.get("prefix", "")
            limit = int(params.get("limit", "1000"))
            matched = [
                {
                    "url": f"{store_host}/{k}",
                    "downloadUrl": f"{store_host}/{k}?download=1",
                    "pathname": k,
                    "size": len(v["body"]),
                    "uploadedAt": now_iso,
                    "etag": v["etag"],
                }
                for k, v in sorted(self.objects.items())
                if k.startswith(prefix)
            ][:limit]
            return httpx2.Response(
                200,
                json={"blobs": matched, "hasMore": False, "cursor": None},
            )

        if request.method == "PUT" and path in ("", "/"):
            pathname = str(request.url.params["pathname"])
            assert headers_lower.get("x-vercel-blob-access") == "private"
            assert headers_lower.get("x-add-random-suffix") == "0"
            body = request.content
            content_type = headers_lower.get("x-content-type", "application/octet-stream")
            etag = f'"etag-{len(body)}"'
            self.objects[pathname] = {
                "body": body,
                "content_type": content_type,
                "etag": etag,
            }
            return httpx2.Response(
                200,
                json={
                    "url": f"{store_host}/{pathname}",
                    "downloadUrl": f"{store_host}/{pathname}?download=1",
                    "pathname": pathname,
                    "contentType": content_type,
                    "contentDisposition": f'inline; filename="{Path(pathname).name}"',
                    "etag": etag,
                },
            )

        if request.method == "POST" and path == "/delete":
            payload = json.loads(request.content.decode("utf-8"))
            for raw_target in payload.get("urls", []):
                pathname = unquote(str(raw_target).split(".vercel-storage.com/")[-1].lstrip("/"))
                self.objects.pop(pathname, None)
            return httpx2.Response(200, json={})

        return httpx2.Response(404, json={"error": {"code": "not_found", "message": "Unhandled route"}})


def build_mock_vercel_blob_storage() -> tuple[VercelBlobObjectStorage, _FakeBlobServer]:
    """Return an isolated in-memory mocked VercelBlobObjectStorage and inspecting server."""
    server = _FakeBlobServer()
    storage = VercelBlobObjectStorage(
        token=_TEST_TOKEN,
        base_url=_BASE_URL,
        httpx_client_factory=lambda: httpx2.Client(transport=httpx2.MockTransport(server.handler)),
    )
    return storage, server


def test_vercel_blob_rejects_malformed_token_and_presigned_urls() -> None:
    with pytest.raises(ConfigurationError):
        VercelBlobObjectStorage(token="not-a-vercel-blob-token")

    server = _FakeBlobServer()
    storage = VercelBlobObjectStorage(
        token=_TEST_TOKEN,
        base_url=_BASE_URL,
        httpx_client_factory=lambda: httpx2.Client(transport=httpx2.MockTransport(server.handler)),
    )
    try:
        assert storage.provider_name == "vercel_blob"
        assert storage.supports_presigned_urls is False
        with pytest.raises(ObjectStorageUnavailableError):
            storage.generate_presigned_upload(
                object_key="v1/stg/t1/d1/n1",
                content_type="application/pdf",
                max_size_bytes=4_250_000,
                expires_in_seconds=120,
            )
        with pytest.raises(ObjectStorageUnavailableError):
            storage.generate_presigned_download(
                object_key="v1/dl/t1/d1/n1",
                filename="resume.pdf",
                content_type="application/pdf",
                expires_in_seconds=120,
            )
        # check_health validates credentials locally without issuing HTTP requests
        health = storage.check_health()
        assert health.status == "ok"
        assert health.provider == "vercel_blob"
        assert health.presigned_supported is False
        assert server.requests == []
    finally:
        storage.close()


def test_vercel_blob_private_put_head_list_download_and_delete_roundtrip(tmp_path: Path) -> None:
    server = _FakeBlobServer()
    storage = VercelBlobObjectStorage(
        token=_TEST_TOKEN,
        base_url=_BASE_URL,
        httpx_client_factory=lambda: httpx2.Client(transport=httpx2.MockTransport(server.handler)),
    )
    try:
        key = "v1/enc/tenant-1/doc-1/nonce123.enc"
        ciphertext = b'{"v":1,"alg":"AES-256-GCM","ct":"encrypted-payload"}'

        put_meta = storage.put_object(key, ciphertext, content_type="application/octet-stream")
        assert put_meta.object_key == key
        assert put_meta.size_bytes == len(ciphertext)

        head_meta = storage.head_object(key)
        assert head_meta is not None
        assert head_meta.object_key == key
        assert head_meta.size_bytes == len(ciphertext)
        assert storage.head_object("v1/enc/tenant-1/doc-missing.enc") is None

        listed = storage.list_objects("v1/enc/tenant-1/", max_keys=50)
        assert len(listed) == 1
        assert listed[0].object_key == key

        loaded = storage.get_object_bytes(key, max_bytes=4096)
        assert loaded == ciphertext

        dest = tmp_path / "downloaded.enc"
        written = storage.get_object_to_path(key, dest, max_bytes=4096)
        assert written == len(ciphertext)
        assert dest.read_bytes() == ciphertext

        with pytest.raises(FileTooLargeError):
            storage.get_object_bytes(key, max_bytes=10)

        with pytest.raises(ObjectNotFoundError):
            storage.get_object_bytes("v1/enc/tenant-1/missing.enc", max_bytes=1024)

        assert storage.delete_object(key) is True
        assert storage.head_object(key) is None
    finally:
        storage.close()
