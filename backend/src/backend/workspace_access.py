"""Authorize each business request before dispatching to routes or streaming events."""
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

from backend.config import get_settings
from backend.db import get_database_engine
from backend.local_admin import is_loopback_request
from backend.services.auth import COOKIE, session_workspace
from backend.tenancy import workspace_scope


class WorkspaceAccess:
    """Keep workspace context active through streaming responses and background callbacks."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        request = Request(scope)
        cfg = get_settings()
        path = request.url.path.rstrip("/")
        if path == "/api/health" or (request.method == "OPTIONS" and "access-control-request-method" in request.headers):
            return await self.app(scope, receive, send)

        async def private_send(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "cache-control" not in headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, private_send)

        if cfg.finance_auth_local_preview:
            if not is_loopback_request(request):
                return await reject(404, "Local preview is unavailable.")
            if path.startswith(("/api/auth/", "/api/oauth/")):
                return await reject(503, "Account service is disabled in local preview.")
            async with get_database_engine().connect() as conn:
                registered = await conn.scalar(text("SELECT EXISTS (SELECT FROM finance_auth.accounts)"))
            if registered:
                return await reject(403, "Use a dedicated local demo database.")
            return await self.app(scope, receive, private_send)
        # The OAuth back channel authenticates the client and never accepts an app session as a credential.
        if path in {"/api/oauth/authorize", "/api/oauth/token"}:
            return await self.app(scope, receive, private_send)
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("origin")
            if request.headers.get("sec-fetch-site") == "cross-site" or (origin and
                urlsplit(origin).netloc != request.url.netloc and origin not in cfg.cors_origin_list):
                return await reject(403, "Cross-site request denied.")
        if path in {"/api/auth/session", "/api/auth/sign-in", "/api/auth/sign-up", "/api/auth/sign-out"}:
            return await self.app(scope, receive, private_send)
        workspace = await session_workspace(request.cookies.get(COOKIE))
        if workspace is None:
            return await reject(401, "Sign in to continue.")
        # These controls operate host-wide providers, simulators or the local demo.
        if path.startswith(("/api/demo", "/api/settings", "/api/telegram", "/api/mail/simulate")) or path in {
            "/api/mail/outbox", "/api/mail/poll-now", "/api/mail/status",
        }:
            return await reject(404, "Local controls are unavailable.")
        with workspace_scope(workspace):
            await self.app(scope, receive, private_send)
