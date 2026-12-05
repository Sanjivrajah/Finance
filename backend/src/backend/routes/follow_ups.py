"""Follow-ups (Chaser loops): list, detail, approve & send (8s Undo), undo, nudge, mark paid."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.routes.agent_deps import get_chaser, learner_run, treasury_check
from backend.services import approvals as approvals_svc
from backend.services import chaser as chaser_svc
from backend.services import followups_view
from backend.services.audit import commit_and_publish, discard_pending

router = APIRouter(prefix="/follow-ups", tags=["follow-ups"])

Tab = Literal["ar_overdue", "missing_receipt", "supplier_dispute"]


@router.get("")
async def list_follow_ups(
    tab: Tab = "ar_overdue", session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)
) -> dict[str, Any]:
    return await followups_view.list_tab(session, tab, now=clk.now())


async def _detail(session: AsyncSession, fu_id: int, clk: Clock) -> dict[str, Any]:
    try:
        fu = await chaser_svc.get_follow_up(session, fu_id)
    except chaser_svc.ChaserError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return await followups_view.detail(session, fu, now=clk.now())


@router.get("/{fu_id}")
async def get_follow_up(fu_id: int, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    return await _detail(session, fu_id, clk)


class DraftEdit(BaseModel):
    to: str | None = Field(default=None, max_length=200)
    subject: str | None = Field(default=None, max_length=300)
    body: str | None = Field(default=None, max_length=4000)


class ApproveSendBody(BaseModel):
    draft: DraftEdit | None = None


async def _respond(session: AsyncSession, fu_id: int, clk: Clock) -> dict[str, Any]:
    return {
        "follow_up": await _detail(session, fu_id, clk),
        "counts": await followups_view.tab_counts(session),
        "approval_counts": await approvals_svc.counts(session),
    }


async def _run(session: AsyncSession, coro: Any) -> Any:
    try:
        result = await coro
        await commit_and_publish(session)
        return result
    except chaser_svc.ChaserError as exc:
        discard_pending(session)
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/{fu_id}/approve-send")
async def approve_send(
    fu_id: int,
    background: BackgroundTasks,
    body: ApproveSendBody | None = None,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    draft = body.draft.model_dump(exclude_none=True) if body and body.draft else None
    await _run(session, chaser_svc.approve_send(session, fu_id, draft=draft or None, now=clk.now()))
    background.add_task(learner_run)  # Slice 6a: an edited draft teaches the Chaser how to write to them
    return await _respond(session, fu_id, clk)


@router.post("/{fu_id}/undo-send")
async def undo_send(fu_id: int, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    await _run(session, chaser_svc.undo_send(session, fu_id, now=clk.now()))
    return await _respond(session, fu_id, clk)


@router.post("/{fu_id}/nudge")
async def nudge(
    fu_id: int,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    chaser: Any = Depends(get_chaser),
) -> dict[str, Any]:
    approval = await _run(session, chaser.nudge(session, fu_id, now=clk.now(), commit=False))
    if approval is not None:
        await chaser.notify_owner([approval.id])
    return await _respond(session, fu_id, clk)


@router.post("/{fu_id}/mark-paid")
async def mark_paid(
    fu_id: int, background: BackgroundTasks, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)
) -> dict[str, Any]:
    await _run(session, chaser_svc.mark_paid(session, fu_id, now=clk.now()))
    background.add_task(treasury_check)  # money in changes the cash runway: re-check the Heads up
    return await _respond(session, fu_id, clk)
