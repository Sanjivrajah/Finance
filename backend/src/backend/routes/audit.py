"""Audit trail read endpoints (records + full step timelines). There are no write endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import get_session
from backend.services import audit_view

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("")
async def list_audit(
    days: int | None = Query(default=7, ge=0, le=3650, description="0 = all time"),
    agent: str | None = Query(default=None, max_length=60),
    tier: Literal["any", "red", "amber", "green"] | None = None,
    include_runs: bool = False,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    records = await audit_view.list_records(session, days=days or None, agent=agent, tier=tier, q=q)
    if include_runs and tier in (None, "any"):
        records.extend(await audit_view.list_runs(session, days=days, agent=agent, q=q))
        records.sort(key=lambda r: r["last_at"] or "", reverse=True)
    actors = sorted({a for r in records for a in r["actors"]})
    return {"records": records, "actors": actors}


@router.get("/{record_code}")
async def get_record(record_code: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    if record_code.startswith("RUN-"):
        records = await audit_view.list_runs(session, code=record_code)
    else:
        records = await audit_view.list_records(session, record_code=record_code, days=None)
    if not records:
        raise HTTPException(status_code=404, detail="Record not found")
    return records[0]


@router.get("/{record_code}/export.csv", response_class=Response)
async def export_record(record_code: str, session: AsyncSession = Depends(get_session)) -> Response:
    record = await get_record(record_code, session)
    return Response(
        audit_view.export_csv(record), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{record_code}-audit-trail.csv"'},
    )
