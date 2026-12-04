"""Tests for the /health endpoint and CORS headers."""

from __future__ import annotations

from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.main import create_app
from pursue_api.persistence.database import DatabaseHealth


class _FailingDatabaseBoundary:
    def initialize(self) -> None:
        return None

    def check_health(self) -> DatabaseHealth:
        return DatabaseHealth(status="error", backend="sqlite", encrypted=False)

    def close(self) -> None:
        return None


def test_health_endpoint_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert "X-Request-ID" in response.headers

    payload = response.json()
    assert payload == {
        "status": "ok",
        "service": "pursue-api",
        "version": "0.1.0",
        "environment": "test",
        "database": {
            "status": "ok",
            "backend": "sqlite",
            "encrypted": True,
        },
        "ai": {
            "provider": "none",
            "configured": False,
            "active": False,
        },
    }


def test_health_propagates_request_id(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "req-local-123"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-local-123"


def test_health_returns_503_when_database_degraded(test_settings: Settings) -> None:
    app = create_app(settings=test_settings, database=_FailingDatabaseBoundary())
    with TestClient(app) as test_client:
        response = test_client.get("/health")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["database"]["status"] == "error"
    assert payload["database"]["encrypted"] is False


def test_cors_allows_configured_local_origin(client: TestClient) -> None:
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
