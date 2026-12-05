"""Read-side of the Audit trail: records (one per transaction) with their full step timeline."""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import String, cast, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import Approval, AuditEvent, Transaction


def record_title(txn: Transaction) -> str:
    who = txn.counterparty_name or (txn.description or "Unknown").split(".")[0][:40]
    is_invoice = txn.type in ("bill", "invoice")
    what = (txn.reference_no if is_invoice else None) or (txn.category or "").lower() or None
    if what and what.lower() in who.lower():  # "Daily sales · sales" → "Daily sales"
        what = None
    return f"{who} · {what}" if what else who


def step_view(ev: AuditEvent) -> dict[str, Any]:
    details = ev.details_json
    if ev.investigation_id is not None:
        details = {**(details or {}), "run_id": f"RUN-{ev.id}", "investigation_id": ev.investigation_id}
    return {
        "id": ev.id,
        "at": ev.created_at.isoformat() if ev.created_at else None,
        "actor_type": ev.actor_type,
        "actor_name": ev.actor_name,
        "step_title": ev.step_title,
        "summary": ev.summary,
        "tier": ev.tier,
        "details": details,
    }


async def list_records(
    session: AsyncSession,
    *,
    days: int | None = 7,
    agent: str | None = None,
    tier: str | None = None,
    q: str | None = None,
    record_code: str | None = None,
    workspace_id: int | None = None,
) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Transaction, Approval)
        .outerjoin(Approval, Approval.transaction_id == Transaction.id)
        .where(Transaction.workspace_id == workspace_id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc(), Approval.id)
    )
    if record_code:
        stmt = stmt.where(Transaction.record_code == record_code)
    elif days:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        recent_step = select(AuditEvent.id).where(
            AuditEvent.workspace_id == workspace_id,
            AuditEvent.transaction_id == Transaction.id,
            AuditEvent.created_at >= cutoff,
        ).exists()
        stmt = stmt.where(or_(Transaction.created_at >= cutoff, recent_step))
    if tier and tier != "any":
        approval_match = select(Approval.id).where(
            Approval.transaction_id == Transaction.id, Approval.tier == tier,
        ).correlate(Transaction).exists()
        event_match = select(AuditEvent.id).where(
            AuditEvent.workspace_id == workspace_id, AuditEvent.transaction_id == Transaction.id, AuditEvent.tier == tier,
        ).exists()
        stmt = stmt.where(or_(approval_match, event_match))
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
        .where(AuditEvent.workspace_id == workspace_id, AuditEvent.transaction_id.in_(txn_ids))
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
        if agent and agent != "any" and agent not in actors:
            continue
        title = record_title(txn)
        if needle:
            haystack = " ".join(
                [txn.record_code, title, txn.counterparty_name or "", txn.reference_no or "", *actors]
                + [f"{s.step_title} {s.summary or ''}" for s in steps]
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


async def list_runs(
    session: AsyncSession, *, days: int | None = None, agent: str | None = None,
    q: str | None = None, code: str | None = None, workspace_id: int | None = None,
) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(AuditEvent).where(
        AuditEvent.workspace_id == workspace_id, AuditEvent.investigation_id.is_not(None),
    )
    if code is not None:
        # Compare as text so malformed or oversized client IDs cannot overflow the database key.
        stmt = stmt.where("RUN-" + cast(AuditEvent.id, String) == code)
    if days:
        stmt = stmt.where(AuditEvent.created_at >= datetime.now(timezone.utc) - timedelta(days=days))
    if agent and agent != "any":
        stmt = stmt.where(AuditEvent.actor_name == agent)
    needle = (q or "").strip()
    if needle:
        columns = ("RUN-" + cast(AuditEvent.id, String), AuditEvent.investigation_id, AuditEvent.actor_name,
                   AuditEvent.step_title, AuditEvent.summary, cast(AuditEvent.details_json, String))
        stmt = stmt.where(or_(*(column.icontains(needle, autoescape=True) for column in columns)))
    rows = []
    for event in await session.scalars(stmt.order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())):
        step = step_view(event)
        rows.append({
            "record_code": f"RUN-{event.id}", "transaction_id": None, "approval_id": None,
            "title": event.step_title, "amount_sen": None, "direction": None, "tier": None,
            "status": step["details"]["outcome"], "step_count": 1, "actors": [event.actor_name],
            "started_at": step["at"], "last_at": step["at"], "steps": [step],
        })
    return rows


def export_csv(record: dict[str, Any]) -> str:
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["record_code", "time", "actor_type", "actor", "step", "summary", "tier", "details"])
    for step in record["steps"]:
        values = [record["record_code"], step["at"], step["actor_type"], step["actor_name"],
                  step["step_title"], step["summary"], step["tier"], json.dumps(step["details"], ensure_ascii=False)]
        # Spreadsheet programs evaluate formulas even inside quoted cells.
        writer.writerow("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v for v in values)
    return output.getvalue()
