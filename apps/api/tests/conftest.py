"""Shared pytest fixtures for backend tests."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pursue_api.core.config import Settings
from pursue_api.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    """Return isolated test settings backed by a temporary SQLite file."""
    return Settings(
        env="test",
        db_path=str(tmp_path / "test_pursue.db"),
        log_level="INFO",
        ai_provider="none",
    )


@pytest.fixture()
def client(test_settings: Settings) -> Iterator[TestClient]:
    """Provide a TestClient with app lifespan executed cleanly."""
    app = create_app(settings=test_settings)
    token = app.state.api_token_store.get_token()
    assert token is not None
    with TestClient(
        app, headers={"Authorization": f"Bearer {token.get_secret_value()}"}
    ) as test_client:
        yield test_client
