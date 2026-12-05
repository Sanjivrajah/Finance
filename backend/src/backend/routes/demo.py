"""Local demo helpers (reset & re-seed Kopi & Co, inject scenarios). Local-only; no auth in v1 — anyone who can
reach the API can wipe or change the demo data, so keep it on localhost."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.routes.agent_deps import get_orchestrator, treasury_check
from backend.seed import DemoResetBusy, reset_demo
from backend.services import demo_inject

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("/reset")
async def demo_reset(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    try:
        return await reset_demo(session)
    except DemoResetBusy as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "1"}) from exc


@router.get("/scenarios")
async def scenarios(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"items": await demo_inject.listing(session)}


class InjectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer: str | None = Field(default=None, max_length=80)  # customer_payment only (default Kedai Maju)


@router.post("/inject/{scenario}")
async def inject(
    scenario: str,
    background: BackgroundTasks,
    body: InjectBody | None = None,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    if scenario not in demo_inject.BY_KEY:
        raise HTTPException(status_code=404, detail=f"Unknown scenario '{scenario}'. Try: {', '.join(demo_inject.BY_KEY)}.")
    try:
        result = await demo_inject.inject(
            session, scenario, orchestrator=get_orchestrator(), customer=body.customer if body else None, now=clk.now()
        )
    except demo_inject.InjectError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if result["status"] == "injected":
        background.add_task(treasury_check)
    return {**result, "scenarios": await demo_inject.listing(session)}
