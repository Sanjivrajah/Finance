"""Supabase Auth exchanges and first-party let jer browser sessions."""

import base64
import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException, Request, Response
from sqlalchemy import delete, func, select

from backend.config import Settings, get_settings
from backend.db import get_session_factory
from backend.models import WebSession

PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer"}


def _valid_origin(origin: str) -> bool:
    try:
        parts = urlsplit(origin)
        parts.port  # URL parsing validates the port lazily.
    except ValueError:
        return False
    loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    return bool(
        parts.hostname and parts.username is None and parts.password is None
        and not parts.path and not parts.query and not parts.fragment
        and (parts.scheme == "https" or (loopback and parts.scheme == "http"))
    )


def auth_config() -> Settings:
    cfg = get_settings()
    if not cfg.web_auth_enabled:
        raise HTTPException(404, "Web authentication is disabled", headers=PRIVATE_HEADERS)
    if not (_valid_origin(cfg.web_auth_origin) and _valid_origin(cfg.supabase_url)
            and cfg.supabase_publishable_key):
        raise HTTPException(503, "Web authentication is unavailable", headers=PRIVATE_HEADERS)
    return cfg


def require_same_origin(request: Request) -> None:
    cfg = auth_config()
    origin = request.headers.get("origin")
    if origin is None:
        try:
            referer = urlsplit(request.headers.get("referer", ""))
            origin = f"{referer.scheme}://{referer.netloc}"
        except ValueError:
            origin = ""
    if origin != cfg.web_auth_origin:
        raise HTTPException(403, "The request must come from the web app", headers=PRIVATE_HEADERS)


def _secure() -> bool:
    return get_settings().web_auth_origin.startswith("https://")


def _cookie_name(kind: str) -> str:
    return ("__Host-" if _secure() else "") + "let-jer-" + kind


def _set_cookie(response: Response, kind: str, value: str, max_age: int) -> None:
    response.set_cookie(_cookie_name(kind), value, max_age=max_age, path="/",
                        secure=_secure(), httponly=True, samesite="lax")


def clear_cookie(response: Response, kind: str) -> None:
    response.delete_cookie(_cookie_name(kind), path="/", secure=_secure(), httponly=True, samesite="lax")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, follow_redirects=False)


async def exchange(path: str, payload: dict, params: dict, *, fallback_status: int) -> dict:
    cfg = auth_config()
    try:
        async with _client() as client:
            result = await client.post(f"{cfg.supabase_url}/auth/v1/{path}", params=params,
                                       headers={"apikey": cfg.supabase_publishable_key}, json=payload)
    except httpx.RequestError:
        raise HTTPException(503, "Account service unavailable", headers=PRIVATE_HEADERS) from None
    try:
        data = result.json()
    except ValueError:
        data = None
    if result.status_code == 429:
        raise HTTPException(429, "Too many attempts", headers=PRIVATE_HEADERS)
    if 400 <= result.status_code < 500 and isinstance(data, dict):
        code = data.get("error_code")
        if code in {"user_already_exists", "email_exists"}:
            raise HTTPException(409, "Account already exists", headers=PRIVATE_HEADERS)
        if code in {"validation_failed", "weak_password", "email_address_invalid"}:
            raise HTTPException(422, "Invalid account details", headers=PRIVATE_HEADERS)
        if result.status_code in {400, 422} or code in {"invalid_credentials", "email_not_confirmed"}:
            raise HTTPException(fallback_status, "Account request rejected", headers=PRIVATE_HEADERS)
    if not result.is_success or not isinstance(data, dict):
        raise HTTPException(503, "Account service unavailable", headers=PRIVATE_HEADERS)
    return data


class LoginFlow:
    """Bind the Supabase code challenge and callback state to this browser's verifier."""

    def __init__(self, verifier: str):
        self.verifier = verifier
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        self.challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        self.state = _hash("callback:" + verifier)

    @classmethod
    def start(cls) -> "LoginFlow":
        return cls(secrets.token_urlsafe(48))

    @classmethod
    def from_callback(cls, request: Request) -> "LoginFlow | None":
        verifier = request.cookies.get(_cookie_name("pkce"), "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{64}", verifier):
            return None
        flow = cls(verifier)
        state = request.query_params.get("state", "")
        if not re.fullmatch("[0-9a-f]{64}", state) or not secrets.compare_digest(flow.state, state):
            return None
        return flow

    def callback_url(self) -> str:
        return f"{auth_config().web_auth_origin}/api/auth/callback?state={self.state}"

    def remember(self, response: Response, seconds: int) -> None:
        _set_cookie(response, "pkce", self.verifier, seconds)


async def establish_session(data: dict, request: Request, response: Response) -> None:
    # The identity is from Supabase's direct TLS token response. Drop its provider tokens.
    try:
        user_id = UUID(data["user"]["id"])
        ttl = min(int(data["expires_in"]), 86400)
        if "expires_at" in data:
            ttl = min(ttl, int(data["expires_at"]) - int(datetime.now(UTC).timestamp()))
        if not isinstance(data["access_token"], str) or not data["access_token"] or ttl < 1:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(503, "Account service returned an invalid session", headers=PRIVATE_HEADERS) from None

    token = secrets.token_urlsafe(32)
    prior = request.cookies.get(_cookie_name("session"), "")
    async with get_session_factory()() as db:
        await db.execute(delete(WebSession).where(WebSession.expires_at <= func.now()))
        if prior:
            await db.execute(delete(WebSession).where(WebSession.token_hash == _hash(prior)))
        db.add(WebSession(token_hash=_hash(token), user_id=user_id,
                          expires_at=datetime.now(UTC) + timedelta(seconds=ttl)))
        await db.commit()
    _set_cookie(response, "session", token, ttl)
    clear_cookie(response, "pkce")


async def verified_web_user_id(request: Request) -> str:
    auth_config()
    token = request.cookies.get(_cookie_name("session"), "")
    if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        async with get_session_factory()() as db:
            session = await db.scalar(select(WebSession).where(
                WebSession.token_hash == _hash(token), WebSession.expires_at > func.now()))
            if session is not None:
                return str(session.user_id)
    raise HTTPException(401, "Sign in to continue", headers=PRIVATE_HEADERS)


async def end_session(request: Request, response: Response) -> None:
    token = request.cookies.get(_cookie_name("session"))
    if token:
        async with get_session_factory()() as db:
            await db.execute(delete(WebSession).where(WebSession.token_hash == _hash(token)))
            await db.commit()
    clear_cookie(response, "session")
    clear_cookie(response, "pkce")
