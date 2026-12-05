"""Web access to the single workspace served by this deployment."""

from collections.abc import AsyncGenerator
from contextlib import aclosing

from fastapi import HTTPException, Request
from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.config import get_settings
from backend.services.web_auth import PRIVATE_HEADERS, require_same_origin, verified_web_user_id


def require_workspace_member(user_id: str) -> None:
    members = get_settings().web_auth_workspace_members.split(",")
    if not user_id or not any(user_id == member.strip() for member in members):
        raise HTTPException(403, "This account does not have access to this workspace.", headers=PRIVATE_HEADERS)


class WorkspaceAccessMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not get_settings().web_auth_enabled:
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path.startswith("/api/auth/") or path in {
            "/", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json", "/api/health",
        }:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        try:
            user_id = await verified_web_user_id(request)
            require_workspace_member(user_id)
            if request.method not in {"GET", "HEAD", "OPTIONS"}:
                require_same_origin(request)
        except HTTPException as exc:
            response = JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code,
                headers={**(exc.headers or {}), "Cache-Control": "private, no-store"},
            )
            await response(scope, receive, send)
            return

        async def private_response(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
            await send(message)

        await self.app(scope, receive, private_response)


async def session_events[T](request: Request, events: AsyncGenerator[T, None]) -> AsyncGenerator[T, None]:
    """A stream can outlive the initial request check, including after logout in another tab."""
    protected = get_settings().web_auth_enabled
    async with aclosing(events):
        async for event in events:
            if protected:
                try:
                    require_workspace_member(await verified_web_user_id(request))
                except HTTPException:
                    return
            yield event
