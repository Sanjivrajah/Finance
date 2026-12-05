"""Treasury (Slice 4): the cash runway, the "With fixes" simulator, Send-both-reminders and recurring commitments."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal, NoReturn

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.routes.agent_deps import get_treasury, treasury_check
from backend.services import approvals as approvals_svc
from backend.services import chaser as chaser_svc
from backend.services import followups_view
from backend.services import treasury as svc
from backend.services.audit import commit_and_publish, discard_pending

router = APIRouter(tags=["treasury"])


def _ids(raw: str | None) -> list[int] | None:
    """``include_fixes=3,4`` → ``[3, 4]``; absent → ``None`` (the suggested fixes); empty → ``[]`` (none)."""
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not all(p.isdigit() for p in parts):
        raise HTTPException(status_code=422, detail="include_fixes must be comma-separated follow-up ids, e.g. 3,4")
    return [int(p) for p in parts]


def _raise(session: AsyncSession, exc: svc.TreasuryError | chaser_svc.ChaserError) -> NoReturn:
    discard_pending(session)
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/treasury/summary")
async def summary(
    days: int = Query(default=svc.DEFAULT_DAYS, ge=1, le=365),
    start_date: date | None = Query(default=None),
    end_date: date | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    try:
        return await svc.actuals_summary(session, start_date=start_date, end_date=end_date, days=days, now=clk.now())
    except svc.TreasuryError as exc:
        _raise(session, exc)


@router.get("/treasury/runway")
async def runway(
    days: int = Query(default=svc.DEFAULT_DAYS),
    include_fixes: str | None = Query(default=None, max_length=500),
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    sentinel: Any = Depends(get_treasury),
) -> dict[str, Any]:
    if days not in svc.HORIZONS:
        raise HTTPException(status_code=422, detail="days must be 14, 30 or 60")
    try:
        return await sentinel.runway(session, days=days, include_fixes=_ids(include_fixes), now=clk.now())
    except svc.TreasuryError as exc:
        _raise(session, exc)


class GapBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    follow_up_ids: list[StrictInt] | None = Field(default=None, min_length=1, max_length=10)
    days: Literal[14, 30, 60] = 30


@router.post("/treasury/send-gap-reminders")
async def send_gap_reminders(
    background: BackgroundTasks,
    body: GapBody | None = None,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    sentinel: Any = Depends(get_treasury),
) -> dict[str, Any]:
    """Chase the invoices that close the gap: Chaser drafts → Amber approval → your click approves → 8s Undo."""
    body = body or GapBody()
    try:
        result = await sentinel.send_gap_reminders(session, body.follow_up_ids, now=clk.now(), days=body.days)
    except (svc.TreasuryError, chaser_svc.ChaserError) as exc:
        await session.rollback()
        _raise(session, exc)
    now = clk.now()
    follow_ups = [await followups_view.detail(session, await chaser_svc.get_follow_up(session, fid), now=now) for fid in result.sent]
    background.add_task(treasury_check)
    return {
        "sent": result.sent,
        "skipped": result.skipped,
        "follow_ups": follow_ups,
        "counts": await followups_view.tab_counts(session),
        "approval_counts": await approvals_svc.counts(session),
    }


# --------------------------------------------------------------------------------------- commitments


class CommitmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    amount_sen: StrictInt = Field(gt=0, le=10_000_000_000)
    due_day: StrictInt = Field(ge=1, le=31)
    direction: Literal["in", "out"] = "out"
    category: str = Field(default="other", max_length=40)
    note: str | None = Field(default=None, max_length=120)


class CommitmentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    amount_sen: StrictInt | None = Field(default=None, gt=0, le=10_000_000_000)
    due_day: StrictInt | None = Field(default=None, ge=1, le=31)
    direction: Literal["in", "out"] | None = None
    category: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=120)


async def _list(session: AsyncSession, clk: Clock) -> dict[str, Any]:
    from backend.services.chaser import kl_date

    today = kl_date(clk.now())
    rows = await svc.list_commitments(session)
    return {
        "items": [svc.commitment_view(r, today) for r in rows],
        "monthly_out_sen": sum(r.amount_sen for r in rows if r.direction == "out"),
        "monthly_in_sen": sum(r.amount_sen for r in rows if r.direction == "in"),
        "categories": list(svc.CATEGORIES),
    }


@router.get("/commitments")
async def list_commitments(session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    return await _list(session, clk)


@router.post("/commitments", status_code=201)
async def create_commitment(
    body: CommitmentIn, background: BackgroundTasks, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)
) -> dict[str, Any]:
    try:
        row = await svc.create_commitment(session, body.model_dump())
        await commit_and_publish(session)
    except svc.TreasuryError as exc:
        await session.rollback()
        _raise(session, exc)
    background.add_task(treasury_check)
    return {"commitment": svc.commitment_view(row), **await _list(session, clk)}


@router.put("/commitments/{cid}")
async def update_commitment(
    cid: int, body: CommitmentPatch, background: BackgroundTasks, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)
) -> dict[str, Any]:
    try:
        row = await svc.update_commitment(session, cid, body.model_dump(exclude_unset=True))
        await commit_and_publish(session)
    except svc.TreasuryError as exc:
        await session.rollback()
        _raise(session, exc)
    background.add_task(treasury_check)
    return {"commitment": svc.commitment_view(row), **await _list(session, clk)}


@router.delete("/commitments/{cid}")
async def delete_commitment(
    cid: int, background: BackgroundTasks, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)
) -> dict[str, Any]:
    try:
        await svc.delete_commitment(session, cid)
        await commit_and_publish(session)
    except svc.TreasuryError as exc:
        await session.rollback()
        _raise(session, exc)
    background.add_task(treasury_check)
    return {"deleted": cid, **await _list(session, clk)}
