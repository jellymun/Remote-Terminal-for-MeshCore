"""Tests for optional app-wide form-login authentication."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse

from app.config import Settings
from app.security import add_optional_login_auth_middleware


def _build_app(*, username: str = "", password: str = "") -> FastAPI:
    settings = Settings(
        serial_port="",
        tcp_host="",
        ble_address="",
        basic_auth_username=username,
        basic_auth_password=password,
    )
    app = FastAPI()
    add_optional_login_auth_middleware(app, settings)

    @app.get("/protected")
    async def protected():
        return {"ok": True}

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"ok": True})
        await websocket.close()

    return app


def test_http_request_is_denied_without_session():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        response = client.get("/protected")

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}
    assert response.headers["cache-control"] == "no-store"


def test_form_login_rejects_invalid_credentials():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        response = client.post(
            "/api/auth/login",
            json={"username": "mesh", "password": "wrong"},
        )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid username or password"}


def test_form_login_sets_http_only_session_and_allows_protected_request():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "mesh", "password": "secret"},
        )

        assert login.status_code == 200
        assert login.json() == {"authenticated": True}
        assert "httponly" in login.headers["set-cookie"].lower()

        status = client.get("/api/auth/status")
        protected = client.get("/protected")

    assert status.status_code == 200
    assert status.json() == {"enabled": True, "authenticated": True}
    assert protected.status_code == 200
    assert protected.json() == {"ok": True}


def test_websocket_handshake_is_denied_without_session():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        with pytest.raises(WebSocketDenialResponse) as exc_info:
            with client.websocket_connect("/ws"):
                pass

    assert exc_info.value.status_code == 401
    assert exc_info.value.json() == {"detail": "Unauthorized"}


def test_websocket_handshake_is_allowed_with_session():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "mesh", "password": "secret"},
        )
        assert login.status_code == 200

        with client.websocket_connect("/ws") as websocket:
            assert websocket.receive_json() == {"ok": True}


def test_static_paths_remain_available_to_render_login_screen():
    app = _build_app(username="mesh", password="secret")

    with TestClient(app) as client:
        assert client.get("/").status_code != 401


def test_auth_status_reports_disabled_when_credentials_not_configured():
    app = _build_app()

    with TestClient(app) as client:
        response = client.get("/api/auth/status")

    assert response.status_code == 200
    assert response.json() == {"enabled": False, "authenticated": False}
