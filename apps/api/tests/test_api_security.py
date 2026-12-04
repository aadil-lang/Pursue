"""Security tests for Task 13: Local API Session Auth, Origin/CSRF Protection & Secret Hygiene."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from pursue_api.core.config import Settings
from pursue_api.core.exceptions import CredentialStoreError
from pursue_api.core.security import InMemoryAPITokenStore, OSKeyringAPITokenStore
from pursue_api.main import create_app


class _MockKeyringBackend:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.data.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.data[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        self.data.pop((service, account), None)


def test_wildcard_cors_origin_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="test", cors_origins=["*"])


def test_every_protected_route_group_rejects_missing_bad_token_and_owner_only_headers(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "sec_routes.db"
    app = create_app(
        settings=Settings(_env_file=None, env="test", db_path=str(db_file)),
    )
    valid_token = app.state.api_token_store.get_token().get_secret_value()
    assert len(valid_token) >= 32

    protected_calls = [
        ("GET", "/api/v1/auth/session", None),
        ("POST", "/api/v1/auth/session/rotate", None),
        ("GET", "/api/v1/profiles", None),
        ("POST", "/api/v1/profiles", {"profile": {"has_resume": False}}),
        ("GET", "/api/v1/ai/gemini/status", None),
        ("PUT", "/api/v1/ai/gemini/credential", {"api_key": "AIzaFakeUnauthorized123"}),
        ("DELETE", "/api/v1/ai/gemini/credential", None),
        ("POST", "/api/v1/ai/gemini/verify", None),
        ("GET", "/api/v1/discovery/sources", None),
        ("POST", "/api/v1/discovery/sources", {"adapter_type": "greenhouse", "employer_name": "X", "board_identifier": "x"}),
        ("GET", "/api/v1/employers", None),
        ("POST", "/api/v1/employers/resolve", None),
        ("GET", "/api/v1/profiles/missing/strategy", None),
        ("GET", "/api/v1/profiles/missing/decisions", None),
        ("GET", "/api/v1/profiles/missing/applications", None),
        ("GET", "/api/v1/profiles/missing/interviews", None),
        ("POST", "/api/v1/resumes/extract", None),
    ]

    with TestClient(app) as client:
        # Public /health remains accessible without auth
        health_res = client.get("/health")
        assert health_res.status_code == 200

        for method, path, body in protected_calls:
            # 1. Missing token (even with X-Owner-ID) -> 401
            no_auth = client.request(
                method,
                path,
                json=body,
                headers={"X-Owner-ID": "local-default"},
            )
            assert no_auth.status_code == 401, f"{method} {path} unexpectedly returned {no_auth.status_code}"
            assert no_auth.json()["error"]["code"] == "unauthorized"

            # 2. Invalid bearer token -> 401
            bad_auth = client.request(
                method,
                path,
                json=body,
                headers={"Authorization": "Bearer wrong-token-value"},
            )
            assert bad_auth.status_code == 401
            assert "wrong-token-value" not in bad_auth.text

            # 3. Malformed scheme -> 401
            basic_auth = client.request(
                method,
                path,
                json=body,
                headers={"Authorization": f"Basic {valid_token}"},
            )
            assert basic_auth.status_code == 401

        # Authenticated session status succeeds without leaking secret
        ok_status = client.get(
            "/api/v1/auth/session",
            headers={"Authorization": f"Bearer {valid_token}"},
        )
        assert ok_status.status_code == 200
        assert ok_status.json()["authenticated"] is True
        assert valid_token not in ok_status.text


def test_browser_origin_and_fetch_metadata_enforcement(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(_env_file=None, env="test", db_path=str(tmp_path / "sec_cors.db")),
    )
    token = app.state.api_token_store.get_token().get_secret_value()

    with TestClient(app) as client:
        # Allowed local origin preflight permits Authorization header
        preflight = client.options(
            "/api/v1/profiles",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, Authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"

        # Untrusted origins (even with valid bearer token!) are blocked with 403
        for bad_origin in ("https://evil.example", "http://127.0.0.1:9999", "null"):
            blocked_post = client.post(
                "/api/v1/profiles",
                json={"profile": {"has_resume": False}},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Origin": bad_origin,
                },
            )
            assert blocked_post.status_code == 403
            assert blocked_post.json()["error"]["code"] == "untrusted_origin"

            blocked_get = client.get(
                "/api/v1/profiles",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Origin": bad_origin,
                },
            )
            assert blocked_get.status_code == 403

        # Sec-Fetch-Site: cross-site without trusted Origin is blocked
        cross_site = client.post(
            "/api/v1/profiles",
            json={"profile": {"has_resume": False}},
            headers={
                "Authorization": f"Bearer {token}",
                "Sec-Fetch-Site": "cross-site",
            },
        )
        assert cross_site.status_code == 403
        assert cross_site.json()["error"]["code"] == "cross_site_request_blocked"

        # State-changing navigation request is blocked
        nav_post = client.post(
            "/api/v1/profiles",
            json={"profile": {"has_resume": False}},
            headers={
                "Authorization": f"Bearer {token}",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Mode": "navigate",
            },
        )
        assert nav_post.status_code == 403
        assert nav_post.json()["error"]["code"] == "cross_site_navigation_blocked"

        # Valid local browser origin WITH valid token succeeds + CORS header echoed
        for good_origin in (
            "http://localhost:3000",
            "http://127.0.0.1:3000",
            "tauri://localhost",
            "http://tauri.localhost",
        ):
            ok_req = client.get(
                "/api/v1/profiles",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Origin": good_origin,
                    "Sec-Fetch-Site": "cross-site",
                },
            )
            assert ok_req.status_code == 200
            assert ok_req.headers.get("access-control-allow-origin") == good_origin

        # Non-browser client omitting Origin & Sec-Fetch-Site succeeds WITH token
        cli_ok = client.post(
            "/api/v1/profiles",
            json={"profile": {"has_resume": False}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert cli_ok.status_code == 201


def test_token_rotation_invalidation_keyring_and_log_redaction(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    keyring_backend = _MockKeyringBackend()
    token_store = OSKeyringAPITokenStore(keyring_backend=keyring_backend)
    app = create_app(
        settings=Settings(_env_file=None, env="test", db_path=str(tmp_path / "sec_rot.db")),
        api_token_store=token_store,
    )
    initial_token = token_store.get_token()
    assert initial_token is not None
    tok1 = initial_token.get_secret_value()
    assert ("pursue.local.api", "api-session-token") in keyring_backend.data

    # Ensure zero plaintext token file written inside tmp_path
    for p in tmp_path.rglob("*"):
        if p.is_file() and p.suffix not in (".db", ".db-wal", ".db-shm"):
            assert tok1 not in p.read_text(encoding="utf-8", errors="ignore")

    with caplog.at_level(logging.INFO, logger="pursue_api"):
        with TestClient(app) as client:
            # 1. Authenticate and rotate token
            rot = client.post(
                "/api/v1/auth/session/rotate",
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert rot.status_code == 200
            assert rot.json()["rotated"] is True
            tok2 = token_store.get_token().get_secret_value()
            assert tok2 != tok1
            assert tok2 not in rot.text  # Secret never returned in API response!

            # 2. Old token fails immediately
            stale = client.get(
                "/api/v1/profiles",
                headers={"Authorization": f"Bearer {tok1}"},
            )
            assert stale.status_code == 401

            # 3. New token works & credential route stays protected
            ok_p = client.get(
                "/api/v1/profiles",
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert ok_p.status_code == 200

            # 4. Invalidate revokes session completely
            inv = client.post(
                "/api/v1/auth/session/invalidate",
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert inv.status_code == 200
            assert inv.json()["invalidated"] is True
            assert token_store.get_token() is None

            blocked_after = client.get(
                "/api/v1/profiles",
                headers={"Authorization": f"Bearer {tok2}"},
            )
            assert blocked_after.status_code == 401
            assert blocked_after.json()["error"]["code"] == "session_invalidated"

    # Verify tokens never appear anywhere in logs
    for rec in caplog.records:
        msg = f"{rec.getMessage()} {vars(rec)}"
        assert tok1 not in msg
        assert tok2 not in msg


def test_rejects_empty_api_token_storage() -> None:
    store = InMemoryAPITokenStore()
    with pytest.raises(CredentialStoreError):
        store.set_token(SecretStr("   "))
