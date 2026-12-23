"""Optional app-wide form-login authentication."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import Headers

logger = logging.getLogger(__name__)

_SESSION_COOKIE = "remoteterm_session"
_SESSION_MAX_AGE = 8 * 60 * 60
_UNAUTHORIZED_BODY = json.dumps({"detail": "Unauthorized"}).encode("utf-8")


class LoginRequest(BaseModel):
    username: str
    password: str


class FormLoginMiddleware:
    """Protect HTTP and WebSocket entrypoints with a signed session cookie."""

    def __init__(self, app, *, username: str, password: str) -> None:
        self.app = app
        self.username = username
        self.password = password
        self._secret = hashlib.sha256(
            f"{username}\0{password}".encode()
        ).digest()

    def _create_session(self) -> str:
        expires = int(time.time()) + _SESSION_MAX_AGE
        payload = base64.urlsafe_b64encode(f"{self.username}:{expires}".encode()).decode().rstrip("=")
        signature = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{payload}.{signature}"

    def _is_authorized(self, scope: dict[str, Any]) -> bool:
        headers = Headers(scope=scope)
        cookie_header = headers.get("cookie")
        if not cookie_header:
            return False

        session = None
        for item in cookie_header.split(";"):
            name, sep, value = item.strip().partition("=")
            if sep and name == _SESSION_COOKIE:
                session = value
                break
        if not session:
            return False

        payload, sep, signature = session.partition(".")
        if not sep:
            return False
        expected = hmac.new(self._secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        if not secrets.compare_digest(signature, expected):
            return False
        try:
            padded = payload + "=" * (-len(payload) % 4)
            decoded = base64.urlsafe_b64decode(padded).decode("utf-8")
            username, _, expires_text = decoded.rpartition(":")
            expires = int(expires_text)
        except (ValueError, UnicodeDecodeError):
            return False
        return (
            secrets.compare_digest(username, self.username)
            and expires > int(time.time())
        )

    async def _send_http_unauthorized(self, send) -> None:
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cache-control", b"no-store"),
                    (b"content-length", str(len(_UNAUTHORIZED_BODY)).encode("ascii")),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": _UNAUTHORIZED_BODY,
            }
        )

    async def _send_websocket_unauthorized(self, send) -> None:
        await send(
            {
                "type": "websocket.http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"cache-control", b"no-store"),
                    (b"content-length", str(len(_UNAUTHORIZED_BODY)).encode("ascii")),
                ],
            }
        )
        await send(
            {
                "type": "websocket.http.response.body",
                "body": _UNAUTHORIZED_BODY,
            }
        )

    async def __call__(self, scope, receive, send) -> None:
        scope_type = scope["type"]
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        if scope_type == "http":
            path = scope.get("path", "")
            is_static_path = (
                not path.startswith("/api/")
                and (
                    path in {"/", "/site.webmanifest"}
                    or path.startswith("/assets/")
                    or "." in path.rsplit("/", 1)[-1]
                )
            )
            if path in {
                "/api/auth/status",
                "/api/auth/login",
                "/api/auth/logout",
            } or is_static_path:
                await self.app(scope, receive, send)
                return

        if self._is_authorized(scope):
            await self.app(scope, receive, send)
            return

        if scope_type == "http":
            await self._send_http_unauthorized(send)
            return

        await self._send_websocket_unauthorized(send)


def add_optional_login_auth_middleware(app: FastAPI, settings) -> None:
    """Enable app-wide form login when configured via environment variables."""
    @app.get("/api/auth/status")
    async def auth_status(request: Request) -> JSONResponse:
        authenticated = False
        if settings.basic_auth_enabled:
            secret = hashlib.sha256(
                f"{settings.basic_auth_username}\0{settings.basic_auth_password}".encode()
            ).digest()
            cookie_header = request.headers.get("cookie")
            if cookie_header:
                session = None
                for item in cookie_header.split(";"):
                    name, sep, value = item.strip().partition("=")
                    if sep and name == _SESSION_COOKIE:
                        session = value
                        break
                if session:
                    payload, sep, signature = session.partition(".")
                    if sep:
                        expected = hmac.new(
                            secret, payload.encode("ascii"), hashlib.sha256
                        ).hexdigest()
                        if secrets.compare_digest(signature, expected):
                            try:
                                padded = payload + "=" * (-len(payload) % 4)
                                decoded = base64.urlsafe_b64decode(padded).decode("utf-8")
                                username, _, expires_text = decoded.rpartition(":")
                                authenticated = (
                                    secrets.compare_digest(username, settings.basic_auth_username)
                                    and int(expires_text) > int(time.time())
                                )
                            except (ValueError, UnicodeDecodeError):
                                pass

        return JSONResponse(
            {
                "enabled": bool(settings.basic_auth_enabled),
                "authenticated": authenticated,
            },
            headers={"Cache-Control": "no-store"},
        )

    if not settings.basic_auth_enabled:
        return

    app.add_middleware(
        FormLoginMiddleware,
        username=settings.basic_auth_username,
        password=settings.basic_auth_password,
    )

    @app.post("/api/auth/login")
    async def login(body: LoginRequest, request: Request) -> JSONResponse:
        if not (
            secrets.compare_digest(body.username, settings.basic_auth_username)
            and secrets.compare_digest(body.password, settings.basic_auth_password)
        ):
            return JSONResponse(
                status_code=401,
                content={"detail": "Invalid username or password"},
                headers={"Cache-Control": "no-store"},
            )

        # Build the signed token directly; middleware is also initialized with the same config.
        secret = hashlib.sha256(
            f"{settings.basic_auth_username}\0{settings.basic_auth_password}".encode()
        ).digest()
        expires = int(time.time()) + _SESSION_MAX_AGE
        payload = base64.urlsafe_b64encode(
            f"{settings.basic_auth_username}:{expires}".encode()
        ).decode().rstrip("=")
        signature = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
        response = JSONResponse(
            {"authenticated": True},
            headers={"Cache-Control": "no-store"},
        )
        response.set_cookie(
            _SESSION_COOKIE,
            f"{payload}.{signature}",
            max_age=_SESSION_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https",
            path="/",
        )
        return response

    @app.post("/api/auth/logout")
    async def logout() -> JSONResponse:
        response = JSONResponse(
            {"authenticated": False},
            headers={"Cache-Control": "no-store"},
        )
        response.delete_cookie(_SESSION_COOKIE, path="/")
        return response



# Backward-compatible import name for callers that have not migrated yet.
add_optional_basic_auth_middleware = add_optional_login_auth_middleware
