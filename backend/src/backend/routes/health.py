"""Health and default workspace endpoints."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from backend.config import get_settings
from backend.core.policy import PolicyConfig
from backend.db import check_db_connection, get_session_factory
from backend.services import approvals as approvals_svc
from backend.services import chaser as chaser_svc
from backend.services import policy_store

router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: str
    app: str
    model_provider: str
    telegram_provider: str
    mail_provider: str = "fake"
    mail_inbound_provider: str = "fake"
    orchestrator_engine: str = "python"
    database_connected: bool


class WorkspaceSummaryResponse(BaseModel):
    workspace_name: str
    workspace_initials: str
    owner_name: str
    owner_initials: str
    currency: str
    safety_buffer_sen: int
    active_agents: list[str]
    current_slice: str
    open_approvals: int = 0
    follow_ups_needing_you: int = 0


def _initials(name: str, *, ampersand: bool = False) -> str:
    words = [w for w in name.replace("&", " & ").split() if w]
    if ampersand and len(words) >= 2 and words[1] == "&":
        return f"{words[0][0]}&".upper()
    return "".join(w[0] for w in words[:2] if w != "&").upper()


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    db_ok = await check_db_connection()
    return HealthResponse(
        status="ok",
        app=settings.app_name,
        model_provider=settings.model_provider,
        telegram_provider=settings.telegram_provider,
        mail_provider=settings.mail_provider,
        mail_inbound_provider=settings.mail_inbound_provider,
        orchestrator_engine=settings.engine,
        database_connected=db_ok,
    )


@router.get("/workspace", response_model=WorkspaceSummaryResponse)
async def workspace_summary() -> WorkspaceSummaryResponse:
    company, owner, buffer, open_count, fu_count = "Kopi & Co Sdn Bhd", "Chuan Zhe", PolicyConfig().safety_buffer_sen, 0, 0
    # Fall back to defaults when Postgres is down so the shell still renders.
    if await check_db_connection():
        try:
            async with get_session_factory()() as session:
                ws = await policy_store.get_workspace(session)
                if ws is not None:
                    company, owner, buffer = ws.company_name, ws.owner_name, ws.safety_buffer_sen
                    open_count = (await approvals_svc.counts(session))["open"]
                    fu_count = await chaser_svc.needs_you_count(session)
        except Exception:  # tables not migrated yet
            pass
    return WorkspaceSummaryResponse(
        workspace_name=company,
        workspace_initials=_initials(company, ampersand=True),
        owner_name=owner,
        owner_initials=_initials(owner),
        currency="MYR",
        safety_buffer_sen=buffer,
        active_agents=["Collector", "Auditor", "Chaser", "Treasury Sentinel", "Voice CFO"],
        current_slice="Slice 5 · Voice CFO",
        open_approvals=open_count,
        follow_ups_needing_you=fu_count,
    )
