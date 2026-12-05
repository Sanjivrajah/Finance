"""Mission Control: summary KPIs, Needs you and the Agent activity feed."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.services import dashboard

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/totals")
async def totals(session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    return await dashboard.overview_totals(session, now=clk.now())


@router.get("/summary")
async def summary(session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    return await dashboard.summary(session, now=clk.now())


@router.get("/activity")
async def activity(limit: int = Query(default=60, ge=1, le=200), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"items": await dashboard.activity(session, limit=limit)}
