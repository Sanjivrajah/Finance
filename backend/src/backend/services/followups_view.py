"""Read-side of Follow-ups: tab lists (aging bar, grouped rows) and the drawer detail (timeline + draft)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import Approval, Document, FollowUp, Transaction
from backend.services import chaser as c

TAB_LABELS = {"ar_overdue": "Customers owe you", "missing_receipt": "Missing receipts", "supplier_dispute": "Supplier disputes"}
BREADCRUMBS = {"ar_overdue": "Money owed to you", "missing_receipt": "Payments without a receipt", "supplier_dispute": "Money to get back"}
AGING = {
    "ar_overdue": (("week", "Up to a week", 0, 7, "sky"), ("fortnight", "1–2 weeks", 8, 30, "amber"), ("month", "Over a month", 31, 10_000, "red")),
    "missing_receipt": (("week", "This week", 0, 7, "sky"), ("fortnight", "1–4 weeks", 8, 30, "amber"), ("month", "Over a month", 31, 10_000, "red")),
    "supplier_dispute": (("week", "This week", 0, 7, "sky"), ("fortnight", "1–4 weeks", 8, 30, "amber"), ("month", "Over a month", 31, 10_000, "red")),
}  # fmt: skip
GROUPS = (
    ("over_month", "Over a month late", "act on this first", "red"),
    ("needs_ok", "Needs your OK", None, "amber"),
    ("handling", "let jer is handling it", None, "green"),
)


def conversation_sender(entry: dict[str, Any]) -> str | None:
    """Display the current name for assistant-authored messages saved by earlier versions."""
    name = entry.get("who")
    if entry.get("direction") in {"out", "note"} and name in {"Susun AI", "Finance"}:
        return "let jer"
    return name


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


def _rel_future(at: datetime | None, now: datetime) -> str:
    if at is None:
        return ""
    secs = (at - now).total_seconds()
    if secs <= 0:
        return "Drafting the next nudge"
    if secs < 3600:
        return f"Next nudge in {max(int(secs // 60), 1)} min"
    if secs < 86_400:
        hours = int(round(secs / 3600))
        return f"Next nudge in {hours} hour{'s' if hours != 1 else ''}"
    return f"Checking again on {c.day_label(at)}"


def _ago(at: datetime | None, now: datetime) -> str:
    if at is None:
        return ""
    secs = (now - at).total_seconds()
    if secs < 120:
        return "just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86_400:
        return f"{int(secs // 3600)}h ago"
    return c.day_label(at)


def _last(fu: FollowUp, direction: str) -> dict[str, Any] | None:
    for entry in reversed(fu.conversation_json or []):
        if entry.get("direction") == direction and entry.get("kind") != "invoice":
            return entry
    return None


def _disputed_items(fu: FollowUp) -> int:
    return sum(1 for e in fu.conversation_json or [] if e.get("direction") == "in" and e.get("kind") == "dispute")


def age_days(fu: FollowUp, txn: Transaction | None, now: datetime) -> int:
    if fu.tab == "ar_overdue":
        return c.days_late(fu, now)
    on = txn.date if txn is not None and txn.date else fu.due_date
    return max((c.kl_date(now) - on).days, 0) if on else 0


def status_text(
    fu: FollowUp, *, approval: Approval | None, scheduled: Approval | None, failed: Approval | None, now: datetime
) -> tuple[str, str, str]:
    """(title, detail, tone) for the Status column — plain English, like the mockups."""
    who = fu.recipient_name or "your staff"
    if fu.status == "paid":
        return "Paid", f"on {c.day_label(fu.closed_at)}" if fu.closed_at else "", "green"
    if fu.status == "resolved":
        last = _last(fu, "note")
        return (last or {}).get("meta") or "Resolved", f"on {c.day_label(fu.closed_at)}" if fu.closed_at else "", "green"
    if scheduled is not None and fu.send_after is not None:
        secs = max(int((fu.send_after - now).total_seconds() + 0.999), 0)
        return "Approved · sending", f"Goes out in {secs}s unless you undo", "green"
    if failed is not None:
        return "Couldn't send", str((failed.payload_json or {}).get("send_error") or "Approve it again to retry"), "red"
    if approval is not None or (fu.tab == "supplier_dispute" and fu.status in ("needs_ok", "over_month")):
        if approval is not None and (approval.payload_json or {}).get("is_reply"):
            return "Reply ready", "They replied · waiting for you to approve", "red" if fu.status == "over_month" else "amber"
        attempt = fu.attempts + 1
        if fu.tab == "ar_overdue":
            title = "Overdue statement ready" if attempt >= 3 else "Reminder ready"
            disputed = _disputed_items(fu)
            if fu.status == "over_month" and disputed:
                detail = f"They disputed {disputed} item{'s' if disputed != 1 else ''} · call suggested"
            else:
                detail = "Waiting for you to approve"
            return title, detail, "red" if fu.status == "over_month" else "amber"
        if fu.tab == "missing_receipt":
            return ("Nudge ready" if attempt > 1 else "Message ready"), f"To {who} on Telegram · waiting for you", "amber"
        if approval is None:
            return "Credit note draft ready", f"Ask {fu.counterparty_name} for {c.rm(fu.amount_sen)} back", "amber"
        return "Credit note request ready", "Waiting for you to approve", "amber"
    # handling
    last_out = _last(fu, "out")
    last_note = _last(fu, "note")
    if last_note and last_note.get("who") == "You" and (not last_out or last_note["at"] > last_out["at"]):
        return "Paused by you", _rel_future(fu.next_nudge_at, now), "green"
    if last_out is None:
        return "Watching", _rel_future(fu.next_nudge_at, now), "green"
    label = last_out.get("label") or c.sent_label(fu, max(fu.attempts, 1))
    sent_at = datetime.fromisoformat(last_out["at"])
    fresh = (now - sent_at).total_seconds() < 120
    if last_out.get("status") == "recorded":
        label = label.replace(" sent", " logged").replace("requested", "request logged")
    title = f"{label} · just now" if fresh else label
    detail = _rel_future(fu.next_nudge_at, now)
    if fresh and fu.next_nudge_at is not None:
        detail = f"let jer checks again on {c.day_label(fu.next_nudge_at)}"
    if last_out.get("status") == "recorded" and detail:
        detail = f"Email outbox · {detail}"
    return title, detail, "green"


async def _contexts(session: AsyncSession, fus: list[FollowUp]) -> dict[int, dict[str, Any]]:
    """Batch-load transactions and relevant approvals for a set of follow-ups in O(1) queries."""
    if not fus:
        return {}
    fu_ids = [fu.id for fu in fus]
    txn_ids = list({fu.transaction_id for fu in fus if fu.transaction_id is not None})

    txns_by_id: dict[int, Transaction] = {}
    if txn_ids:
        txns = (await session.execute(select(Transaction).where(Transaction.id.in_(txn_ids)))).scalars()
        txns_by_id = {t.id: t for t in txns}

    pending_by_fu: dict[int, Approval] = {}
    scheduled_by_fu: dict[int, Approval] = {}
    failed_by_fu: dict[int, Approval] = {}
    approvals_stmt = (
        select(Approval)
        .where(
            Approval.follow_up_id.in_(fu_ids),
            or_(
                and_(
                    Approval.action_type.in_(c.MESSAGE_ACTIONS),
                    Approval.status.in_(("pending", "blocked")),
                ),
                and_(
                    Approval.status == "approved",
                    Approval.payload_json["send_state"].astext.in_(("scheduled", "failed")),
                ),
            ),
        )
        .order_by(Approval.id.desc())
    )
    for approval in (await session.execute(approvals_stmt)).scalars():
        fid = approval.follow_up_id
        if fid is None:
            continue
        if approval.status in ("pending", "blocked") and approval.action_type in c.MESSAGE_ACTIONS:
            pending_by_fu.setdefault(fid, approval)
        elif approval.status == "approved":
            send_state = (approval.payload_json or {}).get("send_state")
            if send_state == "scheduled":
                scheduled_by_fu.setdefault(fid, approval)
            elif send_state == "failed":
                failed_by_fu.setdefault(fid, approval)

    return {
        fu.id: {
            "txn": txns_by_id.get(fu.transaction_id) if fu.transaction_id else None,
            "approval": pending_by_fu.get(fu.id),
            "scheduled": scheduled_by_fu.get(fu.id) if fu.send_after else None,
            "failed": failed_by_fu.get(fu.id),
        }
        for fu in fus
    }


async def _context(session: AsyncSession, fu: FollowUp) -> dict[str, Any]:
    return (await _contexts(session, [fu]))[fu.id]


async def rows_by_ids(
    session: AsyncSession,
    ids: list[int],
    *,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[int, dict[str, Any]]:
    """Batch-load follow-up row views by ID in O(1) queries."""
    unique_ids = list(dict.fromkeys(ids))
    if not unique_ids:
        return {}
    from backend.core import clock

    now = now or clock.now()
    stmt = select(FollowUp).where(FollowUp.id.in_(unique_ids))
    if workspace_id is not None:
        stmt = stmt.where(FollowUp.workspace_id == workspace_id)
    fus = list((await session.execute(stmt)).scalars())
    if not fus:
        return {}
    ctxs = await _contexts(session, fus)
    return {fu.id: row_view(fu, ctxs[fu.id], now) for fu in fus}


def row_view(fu: FollowUp, ctx: dict[str, Any], now: datetime) -> dict[str, Any]:
    txn: Transaction | None = ctx["txn"]
    title, detail, tone = status_text(fu, approval=ctx["approval"], scheduled=ctx["scheduled"], failed=ctx["failed"], now=now)
    age = age_days(fu, txn, now)
    undo_ms = 0
    if ctx["scheduled"] is not None and fu.send_after is not None:
        undo_ms = max(int((fu.send_after - now).total_seconds() * 1000), 0)
    ref = fu.invoice_ref or (txn.record_code if txn else None)
    return {
        "id": fu.id,
        "tab": fu.tab,
        "counterparty_name": fu.counterparty_name,
        "invoice_ref": fu.invoice_ref,
        "ref_label": ref,
        "amount_sen": fu.amount_sen,
        "age_days": age,
        "age_label": f"{age} day{'s' if age != 1 else ''}",
        "age_tone": "red" if age > 30 else "amber" if age > 7 else "neutral",
        "status": fu.status,
        "status_title": title,
        "status_detail": detail,
        "status_tone": tone,
        "channel": fu.channel,
        "attempts": fu.attempts,
        "approval_id": ctx["approval"].id if ctx["approval"] else None,
        "scheduled_approval_id": ctx["scheduled"].id if ctx["scheduled"] else None,
        "send_after": _iso(fu.send_after),
        "undo_ms_left": undo_ms,
        "record_code": txn.record_code if txn else None,
        "transaction_id": txn.id if txn else None,
        "next_nudge_at": _iso(fu.next_nudge_at),
        "closed_at": _iso(fu.closed_at),
        "updated_at": _iso(fu.updated_at),
    }


async def _rows(session: AsyncSession, workspace_id: int, tab: str | None = None) -> list[FollowUp]:
    stmt = select(FollowUp).where(FollowUp.workspace_id == workspace_id)
    if tab:
        stmt = stmt.where(FollowUp.tab == tab)
    return list((await session.execute(stmt.order_by(FollowUp.due_date.nulls_last(), FollowUp.id))).scalars())


async def tab_counts(session: AsyncSession, workspace_id: int | None = None) -> dict[str, int]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    out = {t: 0 for t in c.TABS}
    stmt = (
        select(FollowUp.tab, func.count(FollowUp.id))
        .where(FollowUp.workspace_id == workspace_id, FollowUp.status.in_(c.OPEN_STATUSES))
        .group_by(FollowUp.tab)
    )
    for tab, count in (await session.execute(stmt)).all():
        if tab in out:
            out[tab] = int(count)
    return out


def _month_start(now: datetime) -> datetime:
    local = now.astimezone(c.KL)
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def list_tab(
    session: AsyncSession, tab: str, *, now: datetime | None = None, workspace_id: int | None = None
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    from backend.core import clock

    now = now or clock.now()
    fus = await _rows(session, workspace_id, tab)
    open_rows: list[dict[str, Any]] = []
    closed_rows: list[dict[str, Any]] = []
    month_start = _month_start(now)
    relevant_fus = [
        fu for fu in fus if fu.status in c.OPEN_STATUSES or (fu.closed_at and fu.closed_at >= month_start)
    ]
    ctxs = await _contexts(session, relevant_fus)
    for fu in relevant_fus:
        row = row_view(fu, ctxs[fu.id], now)
        if fu.status in c.OPEN_STATUSES:
            open_rows.append(row)
        else:
            closed_rows.append(row)

    groups = []
    for key, label, hint, tone in GROUPS:
        if key == "over_month" and tab != "ar_overdue":
            continue
        items = [r for r in open_rows if r["status"] == key]
        items.sort(key=lambda r: (-r["age_days"], r["id"]))
        if key == "over_month" and not items:
            continue
        groups.append({"key": key, "label": label, "hint": hint, "tone": tone, "count": len(items), "items": items})

    total = sum(r["amount_sen"] for r in open_rows)
    aging = []
    for key, label, lo, hi, tone in AGING[tab]:
        bucket = [r for r in open_rows if lo <= r["age_days"] <= hi]
        aging.append({"key": key, "label": label, "amount_sen": sum(r["amount_sen"] for r in bucket), "count": len(bucket), "tone": tone})
    needs = [r for r in open_rows if r["status"] in ("needs_ok", "over_month")]
    over = [r for r in open_rows if r["status"] == "over_month"]
    n = len(open_rows)
    closed_total = sum(r["amount_sen"] for r in closed_rows)
    if tab == "ar_overdue":
        headline = f"{c.rm_short(total)} owed to you"
        people = f"{n} customer{'s' if n != 1 else ''}"
        sub = f"let jer is following up with {people}."
        closed_label, closed_title = "Collected this month", "Paid this month"
        closed_sub = f"{len(closed_rows)} customer{'s' if len(closed_rows) != 1 else ''}"
    elif tab == "missing_receipt":
        headline = f"{c.rm_short(total)} without a receipt"
        sub = f"let jer is asking your staff on Telegram for {n} receipt{'s' if n != 1 else ''}."
        closed_label, closed_title = "Reconciled this month", "Receipts matched this month"
        closed_sub = f"{len(closed_rows)} receipt{'s' if len(closed_rows) != 1 else ''}"
    else:
        headline = f"{c.rm_short(total)} to get back"
        sub = f"{n} supplier{'s' if n != 1 else ''} charged more than quoted."
        closed_label, closed_title = "Resolved this month", "Resolved this month"
        closed_sub = f"{len(closed_rows)} dispute{'s' if len(closed_rows) != 1 else ''}"
    if not n:
        sub = "Nothing open here. let jer will start a follow-up as soon as one is needed."
    elif over:
        sub += f" {len(over)} {'is' if len(over) == 1 else 'are'} over a month late and need{'s' if len(over) == 1 else ''} you first."
    elif needs:
        sub += f" {len(needs)} need{'s' if len(needs) == 1 else ''} your OK."
    else:
        sub += " Nothing needs you right now."
    return {
        "tab": tab,
        "label": TAB_LABELS[tab],
        "breadcrumb": BREADCRUMBS[tab],
        "counts": await tab_counts(session, workspace_id),
        "summary": {
            "headline": headline,
            "subline": sub,
            "open_amount_sen": total,
            "open_count": n,
            "needs_you": len(needs),
            "closed_label": closed_label,
            "closed_amount_sen": closed_total,
            "closed_count": len(closed_rows),
            "aging": aging,
        },
        "groups": groups,
        "closed": {"label": closed_title, "sub": closed_sub, "count": len(closed_rows), "amount_sen": closed_total, "items": closed_rows},
        "approvable_ids": [r["id"] for r in needs],
        "server_now": now.isoformat(),
    }


def _draft_note(approval: Approval) -> str:
    """Short timeline line for a waiting draft, e.g. "Drafted a firmer second reminder. Waiting for your OK…"."""
    payload = approval.payload_json or {}
    step = payload.get("step_title") or (
        "Drafted a credit note request" if approval.action_type == "request_credit_note" else "Drafted a message"
    )
    return f"{step}. Waiting for your OK before sending."


def _footnote(fu: FollowUp, now: datetime, *, pending: bool) -> str | None:
    if fu.status in c.CLOSED_STATUSES:
        return None
    nxt = fu.next_nudge_at
    if pending or nxt is None or nxt <= now:
        # a draft is waiting: the next check comes one cadence step after it goes out
        steps = c.NUDGE_DAYS.get(fu.tab, (3,))
        nxt = now + timedelta(days=steps[min(fu.attempts, len(steps) - 1)])
    when = c.day_label(nxt)
    if fu.tab == "ar_overdue":
        upcoming = "an overdue statement" if fu.attempts + (1 if pending else 0) >= 2 else "a firmer reminder"
        return f"If still unpaid on {when}, let jer will draft {upcoming} for you to check."
    if fu.tab == "missing_receipt":
        return f"If no receipt arrives by {when}, let jer will nudge {fu.recipient_name or 'your staff'} again (after you OK it)."
    return "When the credit note arrives, mark it as received to close this dispute."


def _inbound_proof_highlight(fu: FollowUp) -> dict[str, Any] | None:
    """Highlight an inbound email payment proof, credit note reply, or captured attachment on an open follow-up."""
    if fu.status not in c.OPEN_STATUSES:
        return None
    for entry in reversed(fu.conversation_json or []):
        if entry.get("direction") != "in" or entry.get("channel") != "email":
            continue
        kind = entry.get("kind")
        record_code = entry.get("record_code")
        if kind not in ("payment_proof", "credit_note") and not record_code:
            continue
        if kind == "credit_note" or fu.tab == "supplier_dispute":
            title = "Supplier sent credit note reply"
            action_hint = "Click Credit note received once verified"
        else:
            title = "Customer sent payment proof"
            action_hint = "Review & click Mark as paid"
        return {
            "kind": kind or ("credit_note" if fu.tab == "supplier_dispute" else "payment_proof"),
            "title": title,
            "action_hint": action_hint,
            "record_code": record_code,
            "who": entry.get("who"),
            "at": entry.get("at"),
        }
    return None


def _email_channel_note(fu: FollowUp, draft: dict[str, Any] | None) -> str:
    from backend.channels import mail

    client = mail.get_mail()
    if client.name == "fake":
        return "Email is in fake mode — approved emails are recorded in the outbox and the Audit trail."
    if client.name == "disabled":
        return f"Email isn't ready yet: {getattr(client, 'reason', 'check backend/.env')}"
    provider = "SMTP" if client.name == "smtp" else "Resend"
    target = (draft or {}).get("to") or fu.recipient_contact or ""
    delivered, redirected = mail.resolve_recipient(target)
    if redirected:
        return f"Sent via {provider} ({mail.default_from_addr()}). Demo redirect active: {target} → {delivered} (edit To for a real inbox)."
    return f"Sent via {provider} from {mail.default_from_addr()}."


async def detail(session: AsyncSession, fu: FollowUp, *, now: datetime | None = None) -> dict[str, Any]:
    from backend.channels import mail
    from backend.channels.telegram import is_fake
    from backend.core import clock

    now = now or clock.now()
    ctx = await _context(session, fu)
    row = row_view(fu, ctx, now)
    txn: Transaction | None = ctx["txn"]
    approval: Approval | None = ctx["approval"] or ctx["scheduled"] or ctx["failed"]
    draft = None
    if approval is not None:
        draft = dict((approval.payload_json or {}).get("draft") or {})
    elif fu.draft_json:
        draft = dict(fu.draft_json)
    doc = await session.get(Document, txn.document_id) if txn and txn.document_id else None
    attachments: list[dict[str, Any]] = []
    if fu.tab == "ar_overdue":
        if doc is not None:
            attachments.append({"label": f"{fu.invoice_ref or 'Invoice'}.pdf", "kind": "document", "url": f"/api/documents/{doc.id}/file"})
        attachments.append({"label": "DuitNow QR", "kind": "qr", "url": None})
    editable = fu.status in c.OPEN_STATUSES and fu.send_after is None and ctx["failed"] is None and (
        ctx["approval"] is not None or (fu.tab == "supplier_dispute" and bool(fu.draft_json))
    )
    habit = fu.customer_habit or (c.habit_view(None, None) if fu.tab == "ar_overdue" else None)
    kpi = {
        "ar_overdue": ("Owed", f"{fu.invoice_ref or ''} · due {c.day_label(fu.due_date)}".strip(" ·")),
        "missing_receipt": ("Paid out", f"{txn.record_code if txn else ''} · {c.day_label(fu.due_date)} · no receipt".strip(" ·")),
        "supplier_dispute": ("To get back", f"{fu.invoice_ref or ''} · charged above the quote".strip(" ·")),
    }[fu.tab]
    is_open = fu.status in c.OPEN_STATUSES
    return {
        **row,
        "due_date": fu.due_date.isoformat() if fu.due_date else None,
        "kpi": {"label": kpi[0], "sub": kpi[1]},
        "habit": habit,
        "recipient": {"name": fu.recipient_name, "contact": fu.recipient_contact, "channel": fu.channel},
        "language": fu.language,
        "conversation": [dict(entry, who=conversation_sender(entry)) for entry in fu.conversation_json or []],
        "draft": (
            {
                "channel": fu.channel,
                "to": draft.get("to") or (f"{fu.recipient_name} on Telegram" if fu.channel == "telegram" else fu.recipient_contact),
                "subject": draft.get("subject") if fu.channel == "email" else None,
                "body": draft.get("body", ""),
                "attachments": attachments,
                "drafted_by": (approval.payload_json or {}).get("drafted_by") if approval else "template",
                "editable": editable,
            }
            if draft
            else None
        ),
        "approval": (
            {"id": approval.id, "status": approval.status, "tier": approval.tier, "title": approval.title,
             "rationale": approval.rationale, "send_state": (approval.payload_json or {}).get("send_state"),
             "note": _draft_note(approval), "memory_used": (approval.payload_json or {}).get("memory_used") or []}  # fmt: skip
            if approval
            else None
        ),
        "document": {"id": doc.id, "filename": doc.filename, "url": f"/api/documents/{doc.id}/file"} if doc and doc.file_path else None,
        "footnote": _footnote(fu, now, pending=ctx["approval"] is not None or ctx["scheduled"] is not None),
        "actions": {
            "approve_send": is_open and editable,
            "undo_send": row["undo_ms_left"] > 0,
            "nudge": is_open
            and ctx["approval"] is None
            and fu.send_after is None
            and (fu.tab != "supplier_dispute" or fu.attempts > 0),
            "mark_paid": is_open and fu.tab != "missing_receipt",
            "mark_paid_label": "Mark as paid" if fu.tab == "ar_overdue" else "Credit note received",
            "simulate_reply": is_open and fu.tab == "missing_receipt" and is_fake(),
        },
        "mail_simulator": is_open and fu.channel == "email" and mail.is_fake_inbound(),
        "inbound_highlight": _inbound_proof_highlight(fu),
        "channel_note": _email_channel_note(fu, draft)
        if fu.channel == "email"
        else "Sent from your let jer Telegram bot.",
    }
