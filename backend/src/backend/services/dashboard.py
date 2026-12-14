"""Mission Control summary (Slice 3): handled-for-you rate, owed to you, Needs you and Agent activity.

Every number is computed from the ledger, approvals, follow-ups and the audit trail — nothing is invented.
The cash "Heads up" hero card comes from the Treasury Sentinel's 30-day runway (Slice 4).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core import clock
from backend.core.cache import dashboard_cache
from backend.models import Approval, AuditEvent, BankLine, FollowUp, Transaction
from backend.services import chaser as c
from backend.services import policy_store, treasury

WINDOW_DAYS = 30
BAR_DAYS = 14


def greeting(now: datetime) -> str:
    hour = now.astimezone(c.KL).hour
    if hour < 12:
        return "Selamat pagi"
    if hour < 15:
        return "Selamat tengah hari"
    if hour < 19:
        return "Selamat petang"
    return "Selamat malam"


def _who(a: Approval, txn: Transaction | None) -> str:
    return (txn.counterparty_name if txn else None) or a.title.split(" · ")[0]


def needs_item(a: Approval, txn: Transaction | None, fu: FollowUp | None, now: datetime) -> dict[str, Any]:
    payload = a.payload_json or {}
    who = _who(a, txn)
    amount = int(payload.get("amount_sen") or 0) if a.action_type == "request_credit_note" else (txn.amount_sen if txn else 0)
    money = c.rm(amount) if amount else ""
    target: dict[str, Any] = {"screen": "approvals", "id": a.id}
    rule = payload.get("rule_key")
    if a.action_type == "confirm_duplicate":
        kind, action = "duplicate", "Confirm duplicate"
        title = f"{who} sent the same invoice twice" if "same invoice" in a.title else f"{who} · paid twice?"
        sub = f"{money} · I've held the second one so you don't pay it twice"
    elif a.action_type == "pick_amount":
        alts = payload.get("alternatives_sen") or []
        kind, action = "amount", "Pick amount"
        title = f"Is this {who} receipt {' or '.join(c.rm(x) for x in alts)}?" if len(alts) > 1 else f"Which amount is right for {who}?"
        sub = (payload.get("document_warning") or "The total is unclear") + ". Pick the right one."
    elif a.action_type == "send_reminder" and fu is not None:
        target = {"screen": "follow-ups", "id": fu.id}
        if fu.tab == "ar_overdue":
            kind, action = "reminder", "Review reminder"
            title = f"{who} is {c.days_late(fu, now)} days late on {fu.invoice_ref or 'an invoice'}"
            what = "an overdue statement" if "statement" in a.title else "a reminder"
            sub = f"{money} · I drafted {what} for you to check"
        elif fu.tab == "missing_receipt":
            kind, action = "receipt", "Review nudge"
            title = f"Ask {fu.recipient_name or 'your staff'} for the {who} receipt"
            sub = f"{money} · paid {c.day_label(fu.due_date)} with no receipt"
        else:
            kind, action = "credit", "Review email"
            title = f"Follow up {who} on the credit note"
            sub = f"{money} · I drafted the email"
    elif a.action_type == "request_credit_note":
        kind, action = "credit", "Review email"
        target = {"screen": "follow-ups", "id": a.follow_up_id} if a.follow_up_id else target
        title = f"Ask {who} for a {c.rm_short(amount)} credit note"
        sub = "They charged more than quoted · I drafted the email"
    elif rule in ("three_way_mismatch", "price_creep") and txn is not None:
        kind, action = "mismatch", "Open proof check"
        target = {"screen": "ledger", "id": txn.id}
        title = f"{who} charged more than quoted"
        sub = f"{money} · {a.subtitle or 'the totals disagree'}"
    elif rule == "big_amounts":
        kind, action = "big", "Review"
        title = f"{who} · {money} is over your cap"
        sub = a.subtitle or ""
    else:
        kind, action = "approve", "Review"
        title = a.title
        sub = " · ".join(x for x in (money, a.subtitle) if x)
    return {
        "approval_id": a.id,
        "kind": kind,
        "tier": a.tier,
        "title": title,
        "subtitle": sub,
        "action_label": action,
        "target": target,
        "record_code": txn.record_code if txn else None,
        "agent": a.agent_name,
    }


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


async def activity(session: AsyncSession, *, limit: int = 40, workspace_id: int | None = None) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.workspace_id == workspace_id, NOT_A_TRANSCRIPT_LINE)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(limit)
    )
    return [activity_view(ev) for ev in (await session.execute(stmt)).scalars()]


async def _overview_totals_row(session: AsyncSession, *, now: datetime, workspace_id: int) -> dict[str, Any]:
    today = c.kl_date(now)
    incoming = Transaction.direction == "in"
    outgoing = Transaction.direction == "out"
    ar_open = (FollowUp.tab == "ar_overdue") & FollowUp.status.in_(c.OPEN_STATUSES)
    needs_fu = FollowUp.status.in_(("needs_ok", "over_month"))
    posted = select(
        func.coalesce(func.sum(Transaction.amount_sen).filter(incoming), 0).label("money_in_sen"),
        func.count().filter(incoming).label("money_in_count"),
        func.coalesce(func.sum(Transaction.amount_sen).filter(outgoing), 0).label("money_out_sen"),
        func.count().filter(outgoing).label("money_out_count"),
    ).where(
        Transaction.workspace_id == workspace_id, Transaction.type != "quotation",
        Transaction.approval_status.in_(("auto_posted", "approved")), Transaction.date >= today.replace(day=1),
    ).subquery()
    overdue = select(
        func.coalesce(func.sum(FollowUp.amount_sen).filter(ar_open), 0).label("owed_sen"),
        func.count().filter(ar_open).label("owed_count"),
        func.count().filter(needs_fu).label("follow_ups_needing_you"),
    ).where(
        FollowUp.workspace_id == workspace_id,
    ).subquery()
    row = (await session.execute(select(posted, overdue).select_from(posted.join(overdue, true())))).mappings().one()
    return {"month_label": today.strftime("%b"), **{key: int(value) for key, value in row.items()}}


async def overview_totals(session: AsyncSession, *, now: datetime, workspace_id: int | None = None) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    cache_key = f"totals:{c.kl_date(now).isoformat()}"
    cached = dashboard_cache.get(workspace_id, cache_key)
    if cached is not None:
        return cached
    row = await _overview_totals_row(session, now=now, workspace_id=workspace_id)
    row.pop("follow_ups_needing_you", None)
    dashboard_cache.set(workspace_id, cache_key, row)
    return row


async def summary(session: AsyncSession, *, now: datetime | None = None, workspace_id: int | None = None) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    local = now.astimezone(c.KL)
    cache_key = f"summary:{local:%Y-%m-%d:%H}"
    cached = dashboard_cache.get(workspace_id, cache_key)
    if cached is not None:
        return cached
    ws = await policy_store.get_workspace(session, workspace_id)
    since = now - timedelta(days=WINDOW_DAYS)

    # ---- single combined approvals query covering: 30-day handled rate, open "needs you", and "caught & protected"
    approval_rows = (
        await session.execute(
            select(Approval, Transaction, FollowUp, (Approval.created_at >= since).label("is_recent"))
            .outerjoin(Transaction, Approval.transaction_id == Transaction.id)
            .outerjoin(FollowUp, Approval.follow_up_id == FollowUp.id)
            .where(
                Approval.workspace_id == workspace_id,
                or_(Approval.created_at >= since, Approval.status.in_(("pending", "blocked"))),
            )
            .order_by(Approval.status.desc(), Approval.created_at.desc(), Approval.id.desc())  # "pending" < "blocked"
        )
    ).all()

    auto = [a for a, _, _, is_recent in approval_rows if is_recent and a.status == "auto_posted"]
    yours = [a for a, _, _, is_recent in approval_rows if is_recent and a.status != "auto_posted"]
    bank_records = list(
        (
            await session.execute(
                select(Transaction.created_at).where(
                    Transaction.workspace_id == workspace_id,
                    Transaction.channel == "bank",
                    Transaction.document_id.is_(None),
                    Transaction.created_at >= since,
                )
            )
        ).scalars()
    )
    matched_lines = list(
        (
            await session.execute(
                select(BankLine.date).where(
                    BankLine.workspace_id == workspace_id,
                    BankLine.match_method.is_not(None),
                    BankLine.match_method != "created",
                    BankLine.date >= c.kl_date(since),
                )
            )
        ).scalars()
    )
    # a matched bank line counts on the day the money moved (end of that day, KL time)
    matched_times = [datetime.combine(d, datetime.max.time(), tzinfo=c.KL) for d in matched_lines]
    handled_times = [a.created_at for a in auto] + bank_records + matched_times
    handled = len(handled_times)
    total = handled + len(yours)
    pct = round(handled / total * 100) if total else 0
    hours = handled * policy_store.MINUTES_SAVED_PER_AUTO_ITEM / 60
    by_day = Counter(c.kl_date(t) for t in handled_times if t is not None)
    today = c.kl_date(now)
    bars = [{"date": (today - timedelta(days=i)).isoformat(), "handled": by_day.get(today - timedelta(days=i), 0)} for i in range(BAR_DAYS - 1, -1, -1)]
    overnight = sum(1 for t in handled_times if t is not None and t >= now - timedelta(hours=24))

    totals_full = await _overview_totals_row(session, now=now, workspace_id=workspace_id)
    follow_ups_needing_you = totals_full.pop("follow_ups_needing_you")
    totals = totals_full
    owed, owed_count = totals["owed_sen"], totals["owed_count"]

    # ---- needs you
    open_rows = [(a, t, f) for a, t, f, _ in approval_rows if a.status in ("pending", "blocked")]
    blocked_first = sorted(open_rows, key=lambda r: (0 if r[0].status == "blocked" else 1))
    needs = [needs_item(a, t, f, now) for a, t, f in blocked_first]

    # ---- caught & protected (agentic impact)
    caught_rows = [
        (a, t)
        for a, t, _, is_recent in approval_rows
        if (is_recent or a.status == "blocked")
        and (
            a.tier == "red"
            or a.status == "blocked"
            or a.action_type in ("confirm_duplicate", "pick_amount", "request_credit_note")
        )
    ]
    caught_count = len(caught_rows)
    caught_protected_sen = sum(
        int((a.payload_json or {}).get("amount_sen") or 0) or (t.amount_sen if t else 0)
        for a, t in caught_rows
    )

    hu = await treasury.heads_up(session, now=now, workspace_id=workspace_id)

    day_ago = now - timedelta(hours=24)
    activity_rows = (
        await session.execute(
            select(
                AuditEvent,
                func.count().filter(AuditEvent.created_at >= day_ago).over().label("recent_count"),
            )
            .where(AuditEvent.workspace_id == workspace_id, NOT_A_TRANSCRIPT_LINE)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(12)
        )
    ).all()
    activity_items = [activity_view(ev) for ev, _ in activity_rows]
    activity_count = int(activity_rows[0][1]) if activity_rows else 0
    n_need = len(needs)
    headline = (
        f"Your finance team handled {overnight} thing{'s' if overnight != 1 else ''} since yesterday. "
        + (f"Only {n_need} need{'s' if n_need == 1 else ''} you." if n_need else "Nothing needs you.")
    )
    result = {
        "date_label": f"{local:%A}, {local.day} {local:%B}",
        "greeting": f"{greeting(now)}, {ws.owner_name if ws else 'Chuan Zhe'}.",
        "headline": headline,
        "finances": {
            **totals,
            "cash_on_hand_sen": hu["cash_today_sen"] if hu.get("available") else None,
            "cash_subline": "Bank balance" if hu.get("available") else "Import bank statement",
        },
        "agent_impact": {
            "auto_handled": {
                "pct": pct,
                "count": handled,
                "hours_saved": round(hours, 1),
                "window_days": WINDOW_DAYS,
                "subline": f"{handled} items posted without you" if handled else "No auto-posted items yet",
            },
            "caught": {
                "count": caught_count,
                "protected_sen": caught_protected_sen,
                "subline": (
                    f"{caught_count} duplicate{'s' if caught_count != 1 else ''} & mismatch{'es' if caught_count != 1 else ''} held back"
                    if caught_count
                    else "No issues flagged"
                ),
            },
            "chased": {
                "amount_sen": owed,
                "count": owed_count,
                "subline": (
                    f"{owed_count} invoice{'s' if owed_count != 1 else ''} in active follow-up"
                    if owed_count
                    else "No active follow-ups right now"
                ),
            },
        },
        "handled": {
            "pct": pct,
            "handled": handled,
            "total": total,
            "window_days": WINDOW_DAYS,
            "hours_saved": round(hours, 1),
            "subline": f"{handled} receipts, slips and bank lines filed, about {hours:.1f} hours saved",
            "bars": bars,
        },
        "owed": {
            "amount_sen": owed,
            "count": owed_count,
            "subline": f"{owed_count} invoice{'s' if owed_count != 1 else ''} · let jer is following up" if owed_count else "Nobody owes you right now",
        },
        "needs_you": needs[:5],
        "needs_you_total": n_need,
        "follow_ups_needing_you": follow_ups_needing_you,
        "activity": activity_items,
        "activity_count": activity_count,
        # Slice 4: the Treasury Sentinel's 30-day runway (deterministic numbers; see services/treasury.py)
        "heads_up": {**hu, "owed_sen": owed},
    }
    dashboard_cache.set(workspace_id, cache_key, result)
    return result
