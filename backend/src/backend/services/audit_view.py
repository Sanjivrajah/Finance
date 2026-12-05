"""Read-side of the Audit trail: records (one per transaction) with their full step timeline."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import DEFAULT_WORKSPACE_ID, Approval, AuditEvent, Transaction


def record_title(txn: Transaction) -> str:
    who = txn.counterparty_name or (txn.description or "Unknown").split(".")[0][:40]
    is_invoice = txn.type in ("bill", "invoice")
    what = (txn.reference_no if is_invoice else None) or (txn.category or "").lower() or None
    if what and what.lower() in who.lower():  # "Daily sales · sales" → "Daily sales"
        what = None
    return f"{who} · {what}" if what else who


def step_view(ev: AuditEvent) -> dict[str, Any]:
    return {
        "id": ev.id,
        "at": ev.created_at.isoformat() if ev.created_at else None,
        "actor_type": ev.actor_type,
        "actor_name": ev.actor_name,
        "step_title": ev.step_title,
        "summary": ev.summary,
        "tier": ev.tier,
        "details": ev.details_json,
    }


async def list_records(
    session: AsyncSession,
    *,
    days: int | None = 7,
    agent: str | None = None,
    tier: str | None = None,
    q: str | None = None,
    record_code: str | None = None,
    workspace_id: int = DEFAULT_WORKSPACE_ID,
) -> list[dict[str, Any]]:
    stmt = (
        select(Transaction, Approval)
        .outerjoin(Approval, Approval.transaction_id == Transaction.id)
        .where(Transaction.workspace_id == workspace_id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc(), Approval.id)
    )
    if record_code:
        stmt = stmt.where(Transaction.record_code == record_code)
    elif days:
        stmt = stmt.where(Transaction.created_at >= datetime.now(timezone.utc) - timedelta(days=days))
    seen_txn: set[int] = set()
    rows = []
    for txn, approval in (await session.execute(stmt)).all():
        if txn.id in seen_txn:  # a record can carry several approvals (e.g. a credit-note request)
            continue
        seen_txn.add(txn.id)
        rows.append((txn, approval))
    if not rows:
        return []

    txn_ids = [t.id for t, _ in rows]
    ev_stmt = (
        select(AuditEvent)
        .where(AuditEvent.transaction_id.in_(txn_ids))
        .order_by(AuditEvent.created_at, AuditEvent.id)
    )
    steps_by_txn: dict[int, list[AuditEvent]] = defaultdict(list)
    for ev in (await session.execute(ev_stmt)).scalars():
        steps_by_txn[ev.transaction_id].append(ev)  # type: ignore[index]

    needle = (q or "").strip().lower()
    out: list[dict[str, Any]] = []
    for txn, approval in rows:
        steps = steps_by_txn.get(txn.id, [])
        actors = list(dict.fromkeys(s.actor_name for s in steps))
        rec_tier = approval.tier if approval else None
        if tier and tier != "any" and rec_tier != tier:
            continue
        if agent and agent != "any" and agent not in actors:
            continue
        title = record_title(txn)
        if needle:
            haystack = " ".join(
                [txn.record_code, title, txn.counterparty_name or "", txn.reference_no or "", *actors]
                + [s.summary or "" for s in steps]
            ).lower()
            if needle not in haystack:
                continue
        out.append(
            {
                "record_code": txn.record_code,
                "transaction_id": txn.id,
                "approval_id": approval.id if approval else None,
                "title": title,
                "amount_sen": txn.amount_sen,
                "direction": txn.direction,
                "tier": rec_tier,
                "status": approval.status if approval else txn.approval_status,
                "step_count": len(steps),
                "actors": actors,
                "started_at": steps[0].created_at.isoformat() if steps else None,
                "last_at": steps[-1].created_at.isoformat() if steps else None,
                "steps": [step_view(s) for s in steps],
            }
        )
    return out
