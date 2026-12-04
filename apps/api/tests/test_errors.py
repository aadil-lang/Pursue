"""Tests for consistent HTTP error handling."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import IntegrationNotConfiguredError
from pursue_api.main import create_app


class _SamplePayload(BaseModel):
    count: int


def _create_app_with_test_routes(settings: Settings) -> TestClient:
    app = create_app(settings=settings)
    router = APIRouter()

    @router.post("/_test/validate")
    def validate_payload(body: _SamplePayload) -> dict[str, int]:
        return {"count": body.count}

    @router.get("/_test/domain-error")
    def raise_domain_error() -> None:
        raise IntegrationNotConfiguredError("gemini")

    @router.get("/_test/crash")
    def raise_unhandled_error() -> None:
        raise RuntimeError("sensitive internal detail must not leak")

    app.include_router(router)
    token = app.state.api_token_store.get_token()
    assert token is not None
    return TestClient(
        app,
        raise_server_exceptions=False,
        headers={"Authorization": f"Bearer {token.get_secret_value()}"},
    )


def test_not_found_returns_standard_error_envelope(client: TestClient) -> None:
    response = client.get("/does-not-exist", headers={"X-Request-ID": "req-404"})
    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == "req-404"
    assert body["error"]["details"] is None


def test_validation_error_omits_raw_input_values(test_settings: Settings) -> None:
    with _create_app_with_test_routes(test_settings) as test_client:
        response = test_client.post(
            "/_test/validate",
            json={"count": "secret-resume-snippet"},
            headers={"X-Request-ID": "req-422"},
        )

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["request_id"] == "req-422"
    assert isinstance(body["error"]["details"], list)
    assert "secret-resume-snippet" not in response.text


def test_domain_error_uses_consistent_envelope(test_settings: Settings) -> None:
    with _create_app_with_test_routes(test_settings) as test_client:
        response = test_client.get(
            "/_test/domain-error",
            headers={"X-Request-ID": "req-501"},
        )

    assert response.status_code == 501
    body = response.json()
    assert body["error"]["code"] == "integration_not_configured"
    assert body["error"]["request_id"] == "req-501"
    assert body["error"]["details"] == {"provider": "gemini"}


def test_unhandled_exception_masks_internal_details(test_settings: Settings) -> None:
    with _create_app_with_test_routes(test_settings) as test_client:
        response = test_client.get(
            "/_test/crash",
            headers={"X-Request-ID": "req-500"},
        )

    assert response.status_code == 500
    body = response.json()
    assert body["error"]["code"] == "internal_error"
    assert body["error"]["message"] == "An unexpected internal error occurred."
    assert body["error"]["request_id"] == "req-500"
    assert "sensitive internal detail" not in response.text
