"""Supabase credential verification, first-login provisioning and revocable app sessions."""
import hashlib
import secrets
from uuid import UUID

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from backend.config import get_settings
from backend.core.policy import PolicyConfig
from backend.db import get_database_engine
from backend.services.policy_store import default_policy_rows
from backend.tenancy import scoped_workspace

COOKIE = "let_jer_session"
SESSION_SECONDS = 7 * 24 * 3600


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: SecretStr


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def account_workspace(connection: AsyncConnection | AsyncSession, user_id: UUID) -> int | None:
    return await connection.scalar(
        text("SELECT workspace_id FROM finance_auth.accounts WHERE user_id = :uid"), {"uid": user_id},
    )


async def session_workspace(token: str | None) -> int | None:
    if not token or len(token) != 43:
        return None
    async with get_database_engine().connect() as conn:
        conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
        return await conn.scalar(text("""
            SELECT a.workspace_id FROM finance_auth.sessions s JOIN finance_auth.accounts a USING (user_id)
            WHERE s.digest=:digest AND s.expires_at > now()
        """), {"digest": digest(token)})


async def stream_session_active(request: Request) -> bool:
    workspace = scoped_workspace()
    return workspace is None or await session_workspace(request.cookies.get(COOKIE)) == workspace


async def verify_credentials(credentials: Credentials, *, signup: bool) -> UUID | None:
    cfg = get_settings()
    password = credentials.password.get_secret_value()
    if len(password) > 4096 or (signup and len(password) < 8):
        raise HTTPException(422, "Check your password.")
    endpoint = "signup" if signup else "token?grant_type=password"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(f"{cfg.supabase_url}/auth/v1/{endpoint}",
                headers={"apikey": cfg.supabase_publishable_key},
                json={"email": credentials.email.strip(), "password": password})
    except httpx.RequestError:
        raise HTTPException(503, "Account service unavailable.") from None
    if response.status_code == 429:
        raise HTTPException(429, "Please try again later.")
    if response.status_code in {400, 401, 403, 422}:
        if signup and response.json().get("error_code") in {"email_exists", "user_already_exists"}:
            return None
        raise HTTPException(422 if signup else 401, "Check your account details.")
    if not response.is_success:
        raise HTTPException(503, "Account service unavailable.")
    result = response.json()
    if signup and not result.get("access_token"):
        return None
    user = result.get("user") or {}
    if not result.get("access_token") or not user.get("email_confirmed_at"):
        raise HTTPException(401, "Confirm your email before signing in.")
    return UUID(user["id"])


async def start_session(user_id: UUID, previous: str | None) -> str:
    token = secrets.token_urlsafe(32)
    async with AsyncSession(get_database_engine()) as session, session.begin():
        args = {"uid": user_id}
        # Serialize concurrent first sign-ins for this identity.
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:uid AS text), 0))"),
                              {"uid": str(user_id)})
        workspace = await account_workspace(session, user_id)
        if workspace is None:
            workspace = await session.scalar(text("SELECT nextval('workspace_settings_id_seq')"))
            if workspace == 1:  # Reserved for the existing local/demo workspace.
                workspace = await session.scalar(text("SELECT nextval('workspace_settings_id_seq')"))
            await session.execute(text("""INSERT INTO workspace_settings (id, company_name, owner_name, safety_buffer_sen)
                VALUES (:ws, 'My business', 'Owner', :buffer)"""), {"ws": workspace, "buffer": PolicyConfig().safety_buffer_sen})
            session.add_all(default_policy_rows(workspace))
            await session.execute(text("INSERT INTO finance_auth.accounts VALUES (:uid, :ws)"), {**args, "ws": workspace})
        await session.execute(text("DELETE FROM finance_auth.sessions WHERE expires_at <= now() OR digest=:old"),
                              {"old": digest(previous or "")})
        await session.execute(text("""INSERT INTO finance_auth.sessions VALUES
            (:digest, :uid, now() + interval '7 days')"""), {**args, "digest": digest(token)})
    return token


async def revoke_session(token: str | None) -> None:
    async with get_database_engine().begin() as conn:
        await conn.execute(text("DELETE FROM finance_auth.sessions WHERE digest=:digest"),
                           {"digest": digest(token or "")})
