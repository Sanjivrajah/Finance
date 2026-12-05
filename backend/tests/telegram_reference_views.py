"""Reference read views used by the unchanged Telegram acceptance tests.

Finance exposes these reads inside the test app while the Ledger, Follow-ups
and dashboard remain on Finance's preview transport.
"""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.models import DEFAULT_WORKSPACE_ID, AuditEvent, Transaction
from backend.services import chaser as chaser_svc
from backend.services import followups_view, ledger_view

router = APIRouter()


Tab = Literal["ar_overdue", "missing_receipt", "supplier_dispute"]


@router.get("/follow-ups")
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


@router.get("/follow-ups/{fu_id}")
async def get_follow_up(fu_id: int, session: AsyncSession = Depends(get_session), clk: Clock = Depends(get_clock)) -> dict[str, Any]:
    return await _detail(session, fu_id, clk)


def _month(month: str | None) -> str | None:
    try:
        ledger_view.parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return month


@router.get("/transactions")
async def list_transactions(
    filter: Literal["all", "proof_found"] = "all",
    month: str | None = Query(default=None, max_length=7),
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await ledger_view.list_ledger(session, month=_month(month), filter=filter, q=q)


async def _txn(session: AsyncSession, txn_id: int) -> Transaction:
    txn = await session.get(Transaction, txn_id)
    if txn is None or txn.workspace_id != DEFAULT_WORKSPACE_ID or txn.type == "quotation" or txn.approval_status == "merged":
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    return txn


@router.get("/transactions/{txn_id}")
async def get_transaction(txn_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await ledger_view.detail(session, await _txn(session, txn_id))


def activity_view(ev: AuditEvent) -> dict[str, Any]:
    return {
        "id": ev.id,
        "at": ev.created_at.isoformat() if ev.created_at else None,
        "actor_type": ev.actor_type,
        "actor_name": ev.actor_name,
        "step_title": ev.step_title,
        "summary": ev.summary,
        "tier": ev.tier,
        "record_code": ev.record_code,
    }


# Voice transcript lines are kept on the audit trail (and in GET /api/voice/session/{id}) but would drown the feed.
NOT_A_TRANSCRIPT_LINE = AuditEvent.details_json["kind"].astext.is_distinct_from("voice_line")


async def activity(session: AsyncSession, *, limit: int = 40, workspace_id: int = DEFAULT_WORKSPACE_ID) -> list[dict[str, Any]]:
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.workspace_id == workspace_id, NOT_A_TRANSCRIPT_LINE)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(limit)
    )
    return [activity_view(ev) for ev in (await session.execute(stmt)).scalars()]


@router.get("/dashboard/activity")
async def dashboard_activity(limit: int = Query(default=60, ge=1, le=200), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"items": await activity(session, limit=limit)}
