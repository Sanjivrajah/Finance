"""Chaser domain service (Slice 3): follow-up loops, message approvals, the 8s Undo window and sending.

The Chaser *agent* (``finance_agents.chaser``) decides what to say and when to nudge. This module owns the
deterministic part every caller shares (agent, approvals, routes, Telegram bot, seed and tests):

* **sync** — build / close follow-ups from data that already exists: overdue customer invoices, the
  Auditor's ``missing_receipt`` bank records, and supplier overcharges (credit-note requests).
* **message approvals** — every outbound message is an Amber approval holding the draft. Rule #4
  "Talking to outsiders" decides the tier, and a message is *never* automatic, even if that rule is off.
* **send lifecycle** — approve → ``send_after = now + 8s`` → (undo inside the window | dispatch). The
  dispatcher is a small asyncio loop in the API process (``backend.channels.dispatcher``), no job queue.
  Emails are never really sent in v1: they are recorded in the conversation (the outbox) and audited.

Every step (draft, policy, approve, send, undo, reply, mark-paid, close) is written to ``audit_events``
on the follow-up's ledger record and published as a live event after commit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.core import clock
from backend.core.policy import PolicyFacts, evaluate_policy
from backend.models import Approval, AuditEvent, BankLine, Document, EmailMessage, FollowUp, ProofLink, Transaction
from backend.services import policy_store
from backend.services.receivables import verified_balance
from backend.services.audit import queue_event, record_step

KL = ZoneInfo("Asia/Kuala_Lumpur")
ACTOR = "Chaser"
TABS = ("ar_overdue", "missing_receipt", "supplier_dispute")
OPEN_STATUSES = ("over_month", "needs_ok", "handling")
CLOSED_STATUSES = ("paid", "resolved")
MESSAGE_ACTIONS = ("send_reminder", "request_credit_note")
OVER_MONTH_DAYS = 30
# Days until the next nudge after the n-th message (the last value repeats).
NUDGE_DAYS = {"ar_overdue": (3, 2, 5, 7), "missing_receipt": (2,), "supplier_dispute": (3, 5, 7)}
NOT_NOW_DAYS = 2  # after you reject a draft, the Chaser waits this long before drafting again


class ChaserError(ValueError):
    """Invalid follow-up action (mapped to HTTP 400/404/409 by the routes)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def rm(sen: int) -> str:
    return f"RM {sen / 100:,.2f}"


def rm_short(sen: int) -> str:
    return f"RM {sen / 100:,.0f}" if sen % 100 == 0 else rm(sen)


def kl_date(at: datetime) -> date:
    return at.astimezone(KL).date()


def day_label(d: date | datetime | None) -> str:
    if d is None:
        return ""
    if isinstance(d, datetime):
        d = kl_date(d)
    return f"{d.day} {d:%b}"


def undo_seconds() -> int:
    return max(1, int(get_settings().chaser_undo_seconds))


def _aware(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def days_late(fu: FollowUp, now: datetime) -> int:
    if fu.due_date is None:
        return 0
    return max((kl_date(now) - fu.due_date).days, 0)


def slug(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "accounts").lower()) or "accounts"


def habit_view(avg_days_late: int | None, sample: int | None) -> dict[str, Any]:
    """Payment habit for the drawer KPI and the drafting context."""
    if not sample:
        return {"label": "No history yet", "sub": "first invoice", "avg_days_late": None, "sample": 0, "hint": None}
    avg = max(int(avg_days_late or 0), 0)
    if avg <= 1:
        return {"label": "On time", "sub": f"last {sample} invoices", "avg_days_late": avg, "sample": sample,
                "hint": "usually pays on time"}  # fmt: skip
    return {"label": f"{avg} days late", "sub": f"on average · last {sample} invoices", "avg_days_late": avg,
            "sample": sample, "hint": f"usually pays {avg} days late"}  # fmt: skip


def conversation_entry(
    *,
    at: datetime,
    who: str,
    direction: str,  # out | in | note
    channel: str,  # email | telegram | app
    text: str,
    meta: str | None = None,
    status: str | None = None,  # sent | recorded | failed | received
    **extra: Any,
) -> dict[str, Any]:
    return {
        "at": at.astimezone(timezone.utc).isoformat(),
        "who": who,
        "direction": direction,
        "channel": channel,
        "text": text,
        "meta": meta,
        "status": status,
        **{k: v for k, v in extra.items() if v is not None},
    }


def append(fu: FollowUp, entry: dict[str, Any]) -> None:
    fu.conversation_json = [*(fu.conversation_json or []), entry]  # reassign so the JSONB change is saved


def next_nudge(fu: FollowUp, sent_at: datetime) -> datetime:
    steps = NUDGE_DAYS.get(fu.tab, (3,))
    return sent_at + timedelta(days=steps[min(max(fu.attempts, 1) - 1, len(steps) - 1)])


def open_status(fu: FollowUp, now: datetime, *, pending_draft: bool) -> str:
    """Status of an open loop: waiting for you (needs OK / over a month late) or being handled."""
    if not pending_draft:
        return "handling"
    if fu.tab == "ar_overdue" and days_late(fu, now) > OVER_MONTH_DAYS:
        return "over_month"
    return "needs_ok"


async def _owner(session: AsyncSession, workspace_id: int) -> str:
    ws = await policy_store.get_workspace(session, workspace_id)
    return ws.owner_name if ws else "Chuan Zhe"


async def _company(session: AsyncSession, workspace_id: int) -> str:
    ws = await policy_store.get_workspace(session, workspace_id)
    return ws.company_name if ws else "Kopi & Co Sdn Bhd"


def _common(fu: FollowUp, txn: Transaction | None, publish: bool = True) -> dict[str, Any]:
    return {
        "record_code": txn.record_code if txn else None,
        "transaction_id": txn.id if txn else None,
        "workspace_id": fu.workspace_id,
        "publish": publish,
    }


def _event_data(fu: FollowUp, txn: Transaction | None, **extra: Any) -> dict[str, Any]:
    return {"follow_up_id": fu.id, "tab": fu.tab, "record_code": txn.record_code if txn else None, **extra}


# --------------------------------------------------------------------------------------
# lookups
# --------------------------------------------------------------------------------------


async def get_follow_up(
    session: AsyncSession, fu_id: int, workspace_id: int | None = None, *, lock: bool = False
) -> FollowUp:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(FollowUp).where(FollowUp.id == fu_id, FollowUp.workspace_id == workspace_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    fu = (await session.execute(stmt)).scalar_one_or_none()
    if fu is None:
        raise ChaserError("Follow-up not found", 404)
    return fu


async def txn_of(session: AsyncSession, fu: FollowUp) -> Transaction | None:
    return await session.get(Transaction, fu.transaction_id) if fu.transaction_id else None


async def _receivable_payment_reason(session: AsyncSession, fu: FollowUp, txn: Transaction) -> str | None:
    balance = await verified_balance(session, txn)
    return balance.reason if balance.amount_sen == 0 else None



async def pending_approval(session: AsyncSession, fu: FollowUp) -> Approval | None:
    stmt = (
        select(Approval)
        .where(
            Approval.follow_up_id == fu.id,
            Approval.action_type.in_(MESSAGE_ACTIONS),
            Approval.status.in_(("pending", "blocked")),
        )
        .order_by(Approval.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def changed_reminder_state(
    session: AsyncSession, fu_id: int, after_event: int, approval_id: int | None, workspace_id: int,
) -> str | None:
    """Hold the decision lock through confirmation. Report intervening decisions, including an Undo."""
    fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
    stmt = (
        select(Approval.status)
        .join(AuditEvent, AuditEvent.details_json["approval_id"].as_integer() == Approval.id)
        .where(
            Approval.follow_up_id == fu.id, Approval.action_type.in_(MESSAGE_ACTIONS),
            AuditEvent.workspace_id == workspace_id, AuditEvent.id > after_event, AuditEvent.actor_type == "human",
        )
        .order_by(AuditEvent.id.desc()).limit(1)
    )
    state = await session.scalar(stmt)
    if state is not None or approval_id is None:
        return state
    current = await pending_approval(session, fu)
    if current is not None and current.id == approval_id and current.status == "pending":
        return None
    return await session.scalar(select(Approval.status).where(Approval.id == approval_id)) or "unavailable"


async def approval_in_state(session: AsyncSession, fu: FollowUp, *states: str) -> Approval | None:
    """The approved message currently ``scheduled`` / ``sending`` / ``failed`` for this follow-up."""
    stmt = (
        select(Approval)
        .where(
            Approval.follow_up_id == fu.id,
            Approval.status == "approved",
            Approval.payload_json["send_state"].astext.in_(states),
        )
        .order_by(Approval.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def find_for_transaction(session: AsyncSession, tab: str, txn_id: int, workspace_id: int) -> FollowUp | None:
    stmt = select(FollowUp).where(
        FollowUp.workspace_id == workspace_id, FollowUp.tab == tab, FollowUp.transaction_id == txn_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


# --------------------------------------------------------------------------------------
# sync: build follow-ups from what already exists
# --------------------------------------------------------------------------------------


@dataclass
class SyncResult:
    created: list[FollowUp] = field(default_factory=list)
    closed: list[tuple[FollowUp, str]] = field(default_factory=list)
    linked: list[int] = field(default_factory=list)


def _customer_info(doc: Document | None) -> dict[str, Any]:
    data = (doc.extracted_json or {}).get("customer") if doc and doc.extracted_json else None
    return dict(data or {})


def _receivables(workspace_id: int):
    return select(Transaction).where(
        Transaction.workspace_id == workspace_id,
        Transaction.type == "invoice",
        Transaction.direction == "in",
        Transaction.approval_status.notin_(("rejected", "merged")),
    )


async def count_customer_invoices(session: AsyncSession, workspace_id: int) -> int:
    """Count customer invoice ledger records across all payment states."""
    stmt = _receivables(workspace_id).with_only_columns(func.count(Transaction.id))
    return (await session.execute(stmt)).scalar_one()


def _has_matched_bank_line(workspace_id: int):
    return select(BankLine.id).where(
        BankLine.workspace_id == workspace_id,
        BankLine.matched_transaction_id == Transaction.id,
    ).exists()


async def receivable_by_record_code(
    session: AsyncSession, workspace_id: int, record_code: str,
) -> tuple[Transaction, bool] | None:
    """Look up a customer invoice and its bank-match state in one database snapshot."""
    stmt = _receivables(workspace_id).add_columns(_has_matched_bank_line(workspace_id)).where(
        Transaction.record_code == record_code
    )
    row = (await session.execute(stmt)).one_or_none()
    if row is None:
        return None
    invoice, bank_matched = row
    return invoice, bool(bank_matched)


async def overdue_invoices(session: AsyncSession, now: datetime, workspace_id: int) -> list[Transaction]:
    """Customer invoices (money in) past their due date with no payment recorded yet."""
    stmt = (
        _receivables(workspace_id)
        .where(
            Transaction.due_date < kl_date(now),
            Transaction.paid_at.is_(None),
            ~_has_matched_bank_line(workspace_id),
        )
        .order_by(Transaction.due_date, Transaction.id)
    )
    return list((await session.execute(stmt)).scalars())


async def missing_receipt_records(session: AsyncSession, workspace_id: int) -> list[Transaction]:
    """The Auditor's receipt-less records for money that left the bank (Slice 2)."""
    stmt = (
        select(Transaction)
        .where(
            Transaction.workspace_id == workspace_id,
            Transaction.channel == "bank",
            Transaction.document_id.is_(None),
            Transaction.direction == "out",
            Transaction.proof_status == "missing_receipt",
            Transaction.approval_status.notin_(("rejected", "merged")),
        )
        .order_by(Transaction.date, Transaction.id)
    )
    return list((await session.execute(stmt)).scalars())


async def dispute_candidates(session: AsyncSession, workspace_id: int) -> list[tuple[Transaction, int, dict[str, Any]]]:
    """Supplier bills charged above their quotation: (transaction, credit amount, credit-note draft)."""
    from backend.services import ledger_view, proof_actions  # local: ledger_view imports a lot

    stmt = select(Transaction).where(
        Transaction.workspace_id == workspace_id,
        Transaction.proof_status == "mismatch",
        Transaction.direction == "out",
        Transaction.approval_status.notin_(("rejected", "merged")),
    )
    company = await _company(session, workspace_id)
    out: list[tuple[Transaction, int, dict[str, Any]]] = []
    for txn in (await session.execute(stmt.order_by(Transaction.id))).scalars():
        state = await ledger_view.load_proof(session, txn)
        if state.quote is None:  # only a price above the quotation is a dispute (double payments are held instead)
            continue
        amount = ledger_view.credit_amount_sen(state)
        if amount > 0:
            out.append((txn, amount, proof_actions.build_draft(state, amount, company)))
    return out


async def staff_recipient() -> tuple[str | None, str]:
    """(chat id, name) of the allow-listed staff chat that receives missing-receipt nudges."""
    if current_workspace() != 1:
        return None, "your staff"
    staff = get_settings().telegram_staff
    if staff:
        chat, name = next(iter(staff.items()))
        return chat, name
    return None, "your staff"


async def ensure_follow_up(
    session: AsyncSession,
    *,
    tab: str,
    txn: Transaction,
    amount_sen: int,
    now: datetime,
    at: datetime | None = None,
    publish: bool = True,
    draft: dict[str, Any] | None = None,
) -> tuple[FollowUp, bool]:
    """Find or create the one follow-up for (tab, ledger entry). Idempotent."""
    existing = await find_for_transaction(session, tab, txn.id, txn.workspace_id)
    if existing is not None:
        return existing, False

    # The unique index backs this key. Serialize the first creation so both callers can reuse the same row.
    key = f"follow-up:{txn.workspace_id}:{txn.id}:{tab}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(key))))
    existing = await find_for_transaction(session, tab, txn.id, txn.workspace_id)
    if existing is not None:
        return existing, False

    who = txn.counterparty_name or "Unknown"
    fu = FollowUp(
        workspace_id=txn.workspace_id,
        tab=tab,
        transaction_id=txn.id,
        counterparty_name=who,
        invoice_ref=txn.reference_no,
        amount_sen=amount_sen,
        due_date=txn.due_date if tab == "ar_overdue" else txn.date,
        status="needs_ok",
        channel="email",
        language="en",
        attempts=0,
        conversation_json=[],
        draft_json=draft,
    )
    if tab == "ar_overdue":
        doc = await session.get(Document, txn.document_id) if txn.document_id else None
        info = _customer_info(doc)
        habit = info.get("habit") or {}
        fu.customer_habit = habit_view(habit.get("avg_days_late"), habit.get("sample"))
        fu.recipient_name = info.get("contact_name") or f"{who} team"
        fu.recipient_contact = info.get("email") or f"accounts@{slug(who)}.my"
        fu.language = info.get("lang") or "en"
        start_note = f"{txn.reference_no or txn.record_code} for {rm(txn.amount_sen)} was due on {day_label(txn.due_date)}."
        step = ("Started following up", f"{start_note} let jer will chase it politely and ask you before every message.")
    elif tab == "missing_receipt":
        chat, name = await staff_recipient()
        fu.channel = "telegram"
        fu.recipient_name = name
        fu.recipient_contact = chat
        fu.language = "ms"
        fu.invoice_ref = None
        step = (
            "Started chasing the receipt",
            f"{rm(txn.amount_sen)} to {who} on {day_label(txn.date)} has no receipt. let jer will ask {name} on Telegram.",
        )
    else:
        fu.recipient_name = f"{who} team"
        fu.recipient_contact = (draft or {}).get("to") or f"accounts@{slug(who)}.my"
        step = ("Opened a supplier dispute", f"{who} charged {rm(amount_sen)} more than quoted. A credit-note request is ready.")
    stamp = at or now
    fu.created_at = stamp
    fu.updated_at = stamp
    session.add(fu)
    await session.flush()
    await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=step[0],
        summary=step[1],
        details={"follow_up_id": fu.id, "tab": tab},
        at=at,
        **_common(fu, txn, publish),
    )
    if publish:
        queue_event(session, "chaser.follow_up", agent=ACTOR, summary=f"{step[0]} · {who}", data=_event_data(fu, txn))
    return fu, True


async def _resolved_by(session: AsyncSession, txn: Transaction) -> Transaction | None:
    """After a merge, the record that now holds this bank line (the receipt that arrived)."""
    stmt = (
        select(Transaction)
        .join(BankLine, BankLine.matched_transaction_id == Transaction.id)
        .where(BankLine.workspace_id == txn.workspace_id, BankLine.amount_sen == txn.amount_sen, BankLine.date == txn.date)
        .where(Transaction.id != txn.id)
        .order_by(Transaction.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def sync(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    at: datetime | None = None,
    publish: bool = True,
    tabs: tuple[str, ...] = TABS,
    workspace_id: int | None = None,
) -> SyncResult:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    result = SyncResult()

    if "ar_overdue" in tabs:
        for txn in await overdue_invoices(session, now, workspace_id):
            fu, created = await ensure_follow_up(session, tab="ar_overdue", txn=txn, amount_sen=txn.amount_sen, now=now, at=at, publish=publish)
            if created:
                result.created.append(fu)
    if "missing_receipt" in tabs:
        for txn in await missing_receipt_records(session, workspace_id):
            fu, created = await ensure_follow_up(session, tab="missing_receipt", txn=txn, amount_sen=txn.amount_sen, now=now, at=at, publish=publish)
            if created:
                result.created.append(fu)
    disputes: dict[int, tuple[int, dict[str, Any]]] = {}
    if "supplier_dispute" in tabs:
        for txn, amount, draft in await dispute_candidates(session, workspace_id):
            disputes[txn.id] = (amount, draft)
            fu, created = await ensure_follow_up(
                session, tab="supplier_dispute", txn=txn, amount_sen=amount, now=now, at=at, publish=publish, draft=draft
            )
            if created:
                result.created.append(fu)
        result.linked += await link_credit_notes(session, now=now, workspace_id=workspace_id)

    # close loops whose reason went away
    stmt = select(FollowUp).where(
        FollowUp.workspace_id == workspace_id, FollowUp.status.in_(OPEN_STATUSES), FollowUp.tab.in_(tabs)
    )
    for fu in list((await session.execute(stmt.order_by(FollowUp.id))).scalars()):
        txn = await txn_of(session, fu)
        if txn is None or (fu.send_after is not None and fu.tab != "missing_receipt"):
            continue
        if fu.tab == "ar_overdue":
            reason = await _receivable_payment_reason(session, fu, txn)
            if reason is not None:
                await close(session, fu, "paid", reason=reason, title="Customer paid", actor_type="agent", actor_name=ACTOR, now=now, at=at, publish=publish)
                result.closed.append((fu, reason))
        elif fu.tab == "missing_receipt":
            if txn.approval_status == "merged" or txn.proof_status != "missing_receipt":
                into = await _resolved_by(session, txn)
                reason = (
                    f"The receipt arrived and was matched as {into.record_code}." if into else "The payment now has its proof."
                )
                await close(
                    session, fu, "resolved", reason=reason, title="Receipt arrived", actor_type="agent", actor_name=ACTOR,
                    now=now, at=at, publish=publish, details={"resolved_by": into.record_code if into else None},
                    also_record=into,
                )  # fmt: skip
                result.closed.append((fu, reason))
        elif txn.id not in disputes and txn.proof_status != "mismatch":
            reason = "You accepted the new price, so there's nothing to dispute."
            await close(session, fu, "resolved", reason=reason, title="Dispute closed", actor_type="agent", actor_name=ACTOR, now=now, at=at, publish=publish)
            result.closed.append((fu, reason))
    await session.flush()
    return result


async def link_credit_notes(session: AsyncSession, *, now: datetime, workspace_id: int | None = None) -> list[int]:
    """Attach credit-note approvals queued from the Proof check (Slice 2) to their supplier dispute."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Approval).where(
        Approval.workspace_id == workspace_id,
        Approval.action_type == "request_credit_note",
        Approval.follow_up_id.is_(None),
        Approval.status.in_(("pending", "blocked")),
    )
    linked: list[int] = []
    for approval in list((await session.execute(stmt)).scalars()):
        fu = await link_credit_note(session, approval, now=now)
        if fu is not None:
            linked.append(approval.id)
    return linked


async def link_credit_note(session: AsyncSession, approval: Approval, *, now: datetime | None = None) -> FollowUp | None:
    """Make sure a credit-note approval belongs to a supplier dispute follow-up (create it if needed)."""
    now = now or clock.now()
    if approval.follow_up_id is not None:
        return await session.get(FollowUp, approval.follow_up_id)
    txn = await session.get(Transaction, approval.transaction_id) if approval.transaction_id else None
    if txn is None:
        return None
    payload = dict(approval.payload_json or {})
    fu, _created = await ensure_follow_up(
        session,
        tab="supplier_dispute",
        txn=txn,
        amount_sen=int(payload.get("amount_sen") or txn.amount_sen),
        now=now,
        draft=payload.get("draft"),
    )
    approval.follow_up_id = fu.id
    approval.payload_json = {**payload, "follow_up_id": fu.id, "attempt": fu.attempts + 1}
    fu.draft_json = {**(payload.get("draft") or {}), "attachments": (fu.draft_json or {}).get("attachments", [])}
    if fu.status in OPEN_STATUSES and approval.status in ("pending", "blocked"):
        fu.status = "needs_ok"
    fu.updated_at = now
    await session.flush()
    return fu


# --------------------------------------------------------------------------------------
# drafting: every outbound message is an Amber approval
# --------------------------------------------------------------------------------------


async def create_message_approval(
    session: AsyncSession,
    fu: FollowUp,
    *,
    draft: dict[str, Any],
    title: str,
    subtitle: str,
    rationale: str,
    step_title: str,
    drafted_by: str = "template",
    now: datetime | None = None,
    at: datetime | None = None,
    publish: bool = True,
    payload_extra: dict[str, Any] | None = None,
) -> Approval:
    """Queue a drafted message for the owner. Rule #4 decides the tier; it is never automatic."""
    now = now or clock.now()
    if await pending_approval(session, fu) is not None:
        raise ChaserError("A draft is already waiting for your approval.", 409)
    if fu.reminder_hold_reason and not (payload_extra or {}).get("is_reply"):
        raise ChaserError(f"Reminder on hold: {fu.reminder_hold_reason}", 409)
    txn = await txn_of(session, fu)
    specs = await policy_store.load_rule_specs(session, fu.workspace_id)
    external = fu.tab != "missing_receipt"  # staff nudges are internal, but still wait for you in v1
    facts = PolicyFacts(amount_sen=fu.amount_sen, confidence=1.0, is_external_message=external, requires_owner_input=True)
    decision = evaluate_policy(facts, rules=specs)
    # A message sent on your behalf is never automatic — even if rule #4 was switched off.
    tier = "red" if decision.tier == "red" else "amber"
    attempt = fu.attempts + 1
    approval = Approval(
        workspace_id=fu.workspace_id,
        transaction_id=fu.transaction_id,
        follow_up_id=fu.id,
        agent_name=ACTOR,
        tier=tier,
        status="blocked" if tier == "red" else "pending",
        title=title[:200],
        subtitle=subtitle[:300],
        rationale=rationale,
        action_type="send_reminder",
        payload_json={
            "facts": facts.to_dict(),
            "rule_key": decision.rule_key,
            "fields": [],
            "amount_sen": fu.amount_sen,
            "draft": draft,
            "follow_up_id": fu.id,
            "attempt": attempt,
            "channel": fu.channel,
            "drafted_by": drafted_by,
            "step_title": step_title,
            **(payload_extra or {}),
        },
        confidence=1.0,
        matched_rule_id=decision.rule_id,
    )
    if at is not None:
        approval.created_at = at
    session.add(approval)
    fu.draft_json = draft
    fu.status = open_status(fu, now, pending_draft=True)
    fu.updated_at = at or now
    await session.flush()

    to = draft.get("to") or fu.recipient_name or fu.counterparty_name
    common = _common(fu, txn, publish)
    await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=step_title,
        summary=f"To {to}" + (f" · “{draft['subject']}”" if draft.get("subject") else f" on Telegram · “{draft.get('body', '')[:80]}”")
        + ". Editable before you approve.",
        details={"draft": draft, "attempt": attempt, "drafted_by": drafted_by, "follow_up_id": fu.id,
                 **({"knowledge_used": payload_extra["knowledge_used"]} if (payload_extra or {}).get("knowledge_used") else {})},  # fmt: skip
        at=at,
        **common,
    )
    if decision.rule_key == "talking_to_outsiders":
        policy_summary = f"Rule #{decision.order_index} {decision.rule_name}: {decision.reason}"
    elif decision.order_index and decision.tier != "green":
        policy_summary = f"Rule #{decision.order_index} {decision.rule_name}: {decision.reason}" + (
            " It's also a message to someone outside the business, which always waits for you." if external else ""
        )
    elif external:
        policy_summary = "Messages to outsiders: let jer wants to message a customer or supplier, so it waits for you."
    else:
        policy_summary = f"Messages on your behalf: let jer wants to message {fu.recipient_name or 'your staff'}, so it waits for you."
    await record_step(
        session,
        actor_type="policy",
        actor_name="Your rules",
        step_title="Held it back" if tier == "red" else "Waited for your approval",
        summary=policy_summary,
        details={"rule_key": decision.rule_key, "rule_id": decision.rule_id, "facts": facts.to_dict()},
        tier=tier,
        at=at + timedelta(seconds=1) if at else None,
        **common,
    )
    if publish:
        queue_event(
            session,
            "chaser.drafted",
            agent=ACTOR,
            summary=f"{approval.title} → needs your approval",
            tier=tier,
            data=_event_data(fu, txn, approval_id=approval.id),
        )
    return approval


# --------------------------------------------------------------------------------------
# send lifecycle: approve → 8s undo window → dispatch
# --------------------------------------------------------------------------------------


def workflow_engine() -> str:
    """``langgraph`` (Slice 6c): an owner decision resumes the follow-up graph paused at ``wait_for_owner``.
    ``python``: the decision calls :func:`schedule_send` / :func:`on_message_rejected` directly."""
    return get_settings().engine


async def apply_message_decision(
    session: AsyncSession, approval: Approval, *, decided_via: str = "ui", now: datetime | None = None
) -> None:
    """What an owner decision on a drafted message does to the follow-up (both engines end up here)."""
    if approval.status == "approved":
        await schedule_send(session, approval, decided_via=decided_via, now=now)
    elif approval.status == "rejected":
        await on_message_rejected(session, approval, now=now)


async def on_message_decided(session: AsyncSession, approval: Approval, *, decided_via: str = "ui") -> None:
    """Called by ``approvals.decide`` (app, Telegram, voice). With the graph engine the decision is the
    ``Command(resume=…)`` of the follow-up thread; its nodes call :func:`apply_message_decision`."""
    if workflow_engine() == "langgraph":
        from finance_agents.graphs import follow_up  # lazy: backend never imports agents at load

        await follow_up.resume_decision(session, approval, decided_via=decided_via)
        return
    await apply_message_decision(session, approval, decided_via=decided_via)


async def on_message_reopened(session: AsyncSession, fu: FollowUp, approval: Approval) -> None:
    """An undone send puts the draft back in Needs your OK: the follow-up thread waits for the owner again."""
    if workflow_engine() == "langgraph":
        from finance_agents.graphs import follow_up

        await follow_up.open_cycle(session, fu.id, approval_id=approval.id)


async def schedule_send(
    session: AsyncSession, approval: Approval, *, decided_via: str = "ui", now: datetime | None = None
) -> FollowUp | None:
    """Called by ``approvals.decide`` when a drafted message is approved: start the Undo window."""
    now = now or clock.now()
    if approval.action_type == "request_credit_note" and approval.follow_up_id is None:
        await link_credit_note(session, approval, now=now)
    if approval.follow_up_id is None:
        return None
    fu = await get_follow_up(session, approval.follow_up_id, approval.workspace_id, lock=True)
    if fu.status in CLOSED_STATUSES:
        return fu
    if fu.send_after is not None or await approval_in_state(session, fu, "sending") is not None:
        raise ChaserError("A message is already scheduled or sending.", 409)
    send_after = now + timedelta(seconds=undo_seconds())
    payload = dict(approval.payload_json or {})
    approval.payload_json = {
        **payload,
        "follow_up_id": fu.id,
        "send_state": "scheduled",
        "send_after": send_after.isoformat(),
        "decided_via": decided_via,
    }
    if payload.get("draft"):
        fu.draft_json = payload["draft"]
    fu.send_after = send_after
    fu.status = "handling"
    fu.updated_at = now
    await session.flush()
    txn = await txn_of(session, fu)
    queue_event(
        session,
        "chaser.scheduled",
        agent=ACTOR,
        summary=f"{approval.title} · goes out in {undo_seconds()}s unless you undo",
        tier="green",
        data=_event_data(fu, txn, approval_id=approval.id, send_after=send_after.isoformat()),
    )
    return fu


async def on_message_rejected(session: AsyncSession, approval: Approval, *, now: datetime | None = None) -> None:
    """You said "not now": the loop stays open and the Chaser drafts again later."""
    now = now or clock.now()
    if approval.follow_up_id is None:
        return
    fu = await get_follow_up(session, approval.follow_up_id, approval.workspace_id)
    if fu.status in CLOSED_STATUSES:
        return
    fu.status = "handling"
    fu.next_nudge_at = now + timedelta(days=NOT_NOW_DAYS)
    fu.draft_json = None
    fu.updated_at = now
    append(
        fu,
        conversation_entry(
            at=now,
            who="You",
            direction="note",
            channel="app",
            text=f"Not now — let jer will check again on {day_label(fu.next_nudge_at)}.",
            meta=approval.decision_note,
        ),
    )
    await session.flush()


async def approve_send(
    session: AsyncSession,
    fu_id: int,
    *,
    draft: dict[str, str] | None = None,
    decided_via: str = "ui",
    decided_by: str | None = None,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> FollowUp:
    """Approve the waiting draft (optionally edited) and start the Undo window."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    from backend.services import approvals as approvals_svc  # local: approvals imports this module lazily too

    now = now or clock.now()
    fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
    if fu.status in CLOSED_STATUSES:
        raise ChaserError(f"This follow-up is already {fu.status}.", 409)
    if fu.send_after is not None or await approval_in_state(session, fu, "sending") is not None:
        raise ChaserError("A message is already scheduled or sending.", 409)
    approval = await pending_approval(session, fu)
    if approval is None:
        failed = await approval_in_state(session, fu, "failed")
        if failed is not None:  # retry a send that couldn't go out
            failed.payload_json = {**(failed.payload_json or {}), "send_state": "retry"}
            await session.flush()
            await schedule_send(session, failed, decided_via=decided_via, now=now)
            return fu
        if fu.tab == "supplier_dispute" and fu.draft_json and fu.transaction_id:
            from backend.services import proof_actions

            try:
                approval = await proof_actions.request_credit_note(session, fu.transaction_id, workspace_id=workspace_id)
            except proof_actions.ProofActionError as exc:
                raise ChaserError(str(exc), exc.status_code) from exc
            await link_credit_note(session, approval, now=now)
        else:
            raise ChaserError("There's no drafted message waiting for you here.", 409)
    if approval.status == "blocked":
        raise ChaserError("This message is held back by a red rule. Open it in Approvals to decide.", 409)
    try:
        await approvals_svc.decide(
            session,
            approval.id,
            approvals_svc.DecideInput(
                decision="approve",
                draft=draft,
                decided_via=decided_via,
                decided_by=decided_by or await _owner(session, workspace_id),
            ),
            workspace_id,
        )
    except approvals_svc.DecisionError as exc:
        raise ChaserError(str(exc), exc.status_code) from exc
    return fu


async def undo_send(
    session: AsyncSession,
    fu_id: int,
    *,
    via: str = "ui",
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> FollowUp:
    """Cancel an approved message inside its Undo window. Impossible once it has gone out."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
    approval = await approval_in_state(session, fu, "scheduled")
    send_after = _aware(fu.send_after)
    if approval is None or send_after is None:
        latest = (
            await session.execute(
                select(Approval)
                .where(Approval.follow_up_id == fu.id, Approval.action_type.in_(MESSAGE_ACTIONS))
                .order_by(Approval.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        state = (latest.payload_json or {}).get("send_state") if latest is not None else None
        if latest is not None and latest.status == "approved" and state in ("sending", "sent", "recorded"):
            raise ChaserError("It has already gone out, so it can't be undone.", 409)
        raise ChaserError("There's nothing waiting to go out on this follow-up.", 409)
    if now >= send_after:
        raise ChaserError("Too late — the undo window has closed and it's being sent.", 409)

    owner = await _owner(session, workspace_id)
    approval.status = "pending"
    approval.decided_by = approval.decided_via = approval.decided_at = approval.decision_note = None
    approval.payload_json = {**(approval.payload_json or {}), "send_state": "undone", "send_after": None}
    fu.send_after = None
    fu.status = open_status(fu, now, pending_draft=True)
    fu.updated_at = now
    await session.flush()
    txn = await txn_of(session, fu)
    left = (send_after - now).total_seconds()
    via_label = {"ui": "in the app", "telegram": "on Telegram", "voice": "by voice"}.get(via, "")
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title="You undid the send",
        summary=f"Stopped {left:.0f}s before it went out ({via_label}). The draft is back in Needs your OK.",
        details={"follow_up_id": fu.id, "approval_id": approval.id, "seconds_left": round(left, 1), "via": via},
        tier="amber",
        **_common(fu, txn),
    )
    queue_event(
        session,
        "chaser.undone",
        agent=owner,
        summary=f"Undid the send · {approval.title}",
        tier="amber",
        data=_event_data(fu, txn, approval_id=approval.id),
    )
    await on_message_reopened(session, fu, approval)
    return fu


@dataclass
class Delivery:
    status: str  # sent | recorded | failed
    message_id: str | None = None
    error: str | None = None
    chat_id: str | None = None
    delivered_to: str | None = None
    original_to: str | None = None
    redirected: bool = False
    provider: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)


async def _email_attachments(session: AsyncSession, fu: FollowUp, txn: Transaction | None) -> list[Any]:
    """Load real PDF attachments (invoice/quotation) + DuitNow QR PNG for AR reminders."""
    from backend.channels import duitnow_qr
    from backend.channels.mail import MailAttachment
    from backend.services import ledger

    out: list[MailAttachment] = []
    if txn is not None:
        doc_ids: list[int] = []
        if txn.document_id:
            doc_ids.append(txn.document_id)
        if fu.tab == "supplier_dispute":
            q_doc = (
                await session.execute(
                    select(ProofLink.document_id)
                    .where(ProofLink.transaction_id == txn.id, ProofLink.role == "quotation", ProofLink.document_id.is_not(None))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if q_doc and q_doc not in doc_ids:
                doc_ids.append(q_doc)
        for doc_id in doc_ids:
            doc = await session.get(Document, doc_id)
            if doc is None or not doc.file_path:
                continue
            path = ledger.resolve_document_path(doc.file_path)
            if path is None:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            label = doc.filename or f"{fu.invoice_ref or txn.record_code}.pdf"
            out.append(MailAttachment(filename=label, media_type=doc.media_type or "application/pdf", data=data))
    if fu.tab == "ar_overdue":
        company = await _company(session, fu.workspace_id)
        ref = fu.invoice_ref or (txn.record_code if txn else None)
        qr_bytes = duitnow_qr.generate_duitnow_qr_png(
            merchant_name=company,
            amount_sen=fu.amount_sen,
            invoice_ref=ref,
        )
        out.append(
            MailAttachment(
                filename=duitnow_qr.qr_filename(ref),
                media_type="image/png",
                data=qr_bytes,
                content_id="duitnow-qr",
            )
        )
    return out


async def _email_thread_headers(session: AsyncSession, fu: FollowUp) -> tuple[str | None, str | None]:
    """Return ``(in_reply_to, references)`` from prior emails in this follow-up thread."""
    rows = list(
        (
            await session.execute(
                select(EmailMessage.message_id)
                .where(EmailMessage.follow_up_id == fu.id, EmailMessage.message_id.is_not(None))
                .order_by(EmailMessage.id)
            )
        ).scalars()
    )
    rfc_ids = [mid for mid in rows if mid and mid.startswith("<") and mid.endswith(">")]
    if not rfc_ids:
        return None, None
    return rfc_ids[-1], " ".join(rfc_ids[-10:])


async def deliver(
    fu: FollowUp,
    approval: Approval,
    *,
    attachments: list[Any] | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    company_name: str = "Kopi & Co Sdn Bhd",
) -> Delivery:
    """Hand the approved message to its channel (Email via Fake/SMTP/Resend or Telegram)."""
    draft = dict((approval.payload_json or {}).get("draft") or {})
    attempt = int((approval.payload_json or {}).get("attempt") or fu.attempts + 1)
    if fu.channel == "email":
        from backend.channels import mail

        s = get_settings()
        client = mail.get_mail()
        original_to = (draft.get("to") or fu.recipient_contact or "").strip()
        if not original_to:
            return Delivery("failed", error="No recipient email address on this follow-up.")
        delivered_to, redirected = mail.resolve_recipient(original_to, s)
        from_addr = mail.default_from_addr(s)
        reply_to = s.mail_reply_to.strip() or from_addr
        message_id = (
            f"outbox-{fu.id}-{attempt}"
            if client.name == "fake"
            else mail.make_message_id(from_addr, f"fu-{fu.id}-{attempt}")
        )
        subject = (draft.get("subject") or f"Follow-up: {fu.invoice_ref or fu.counterparty_name}").strip()
        body = draft.get("body", "")
        att_list = list(attachments or [])
        qr_cid = next((getattr(a, "content_id", None) for a in att_list if getattr(a, "content_id", None)), None)
        due_label = f"{fu.due_date.day} {fu.due_date:%b %Y}" if fu.due_date and fu.tab == "ar_overdue" else None
        html_body = mail.render_email_html(
            company_name=company_name,
            subject=subject,
            body=body,
            redirected=redirected,
            original_to=original_to,
            invoice_ref=fu.invoice_ref,
            amount_rm=rm(fu.amount_sen) if fu.amount_sen else None,
            due_date_label=due_label,
            show_bank_details=(fu.tab == "ar_overdue"),
            qr_cid=qr_cid,
        )
        outbound = mail.OutboundEmail(
            to=delivered_to,
            original_to=original_to,
            redirected=redirected,
            from_addr=from_addr,
            reply_to=reply_to,
            subject=subject,
            body=body,
            html_body=html_body,
            message_id=message_id,
            in_reply_to=in_reply_to,
            references=references,
            attachments=att_list,
            follow_up_id=fu.id,
            attempt=attempt,
        )
        try:
            res = await client.send(outbound)
        except mail.MailError as exc:
            return Delivery("failed", error=str(exc), delivered_to=delivered_to, original_to=original_to, redirected=redirected, provider=client.name)
        return Delivery(
            status=res.status,
            message_id=res.message_id,
            delivered_to=res.delivered_to,
            original_to=res.original_to,
            redirected=res.redirected,
            provider=res.provider,
            attachments=[a.summary() for a in outbound.attachments],
        )
    from backend.channels import telegram  # local: channels import services

    chat = fu.recipient_contact or (await staff_recipient())[0] or (get_settings().telegram_owner if current_workspace() == 1 else None)
    if not chat:
        return Delivery("failed", error="No Telegram chat is set up for your staff yet (TELEGRAM_STAFF_CHAT_IDS).")
    try:
        message_id = await telegram.get_telegram().send_message(chat, draft.get("body", ""))
    except telegram.TelegramError as exc:
        return Delivery("failed", error=str(exc), chat_id=chat)
    return Delivery("sent", message_id=message_id, chat_id=chat, provider=telegram.get_telegram().name)


SENT_LABELS = {
    "ar_overdue": ("Reminder sent", "2nd reminder sent", "Overdue statement sent"),
    "missing_receipt": ("Asked {name} on Telegram", "Nudged {name} again", "Nudged {name} again"),
    "supplier_dispute": ("Credit note requested", "Followed up on the credit note", "Followed up on the credit note"),
}


def sent_label(fu: FollowUp, attempt: int) -> str:
    labels = SENT_LABELS[fu.tab]
    return labels[min(attempt, len(labels)) - 1].format(name=fu.recipient_name or "your staff")


async def mark_sent(
    session: AsyncSession,
    fu: FollowUp,
    approval: Approval,
    delivery: Delivery,
    *,
    at: datetime,
    publish: bool = True,
    seeded: bool = False,
) -> None:
    """Record the outcome of a send on the conversation (the outbox), the approval and the audit trail."""
    payload = dict(approval.payload_json or {})
    draft = dict(payload.get("draft") or {})
    attempt = int(payload.get("attempt") or fu.attempts + 1)
    txn = await txn_of(session, fu)
    common = _common(fu, txn, publish)
    channel_label = "Email" if fu.channel == "email" else "Telegram"
    if delivery.status == "failed":
        approval.payload_json = {**payload, "send_state": "failed", "send_error": delivery.error}
        fu.send_after = None
        if fu.status not in CLOSED_STATUSES:
            fu.status = open_status(fu, at, pending_draft=True)
        fu.updated_at = at
        append(fu, conversation_entry(at=at, who="let jer", direction="note", channel=fu.channel, text=draft.get("body", ""),
                                      meta=f"{channel_label} · couldn't send: {delivery.error}", status="failed", attempt=attempt))  # fmt: skip
        await record_step(
            session, actor_type="channel", actor_name=channel_label, step_title=f"Couldn't send on {channel_label}",
            summary=f"{delivery.error} Approve it again to retry.", details={"error": delivery.error, "follow_up_id": fu.id},
            tier="red", at=None if not seeded else at, **common,
        )  # fmt: skip
        if publish:
            queue_event(session, "chaser.failed", agent=ACTOR, summary=f"Couldn't send · {approval.title}", tier="red", data=_event_data(fu, txn))
        return

    fu.attempts = attempt
    fu.send_after = None
    if fu.status not in CLOSED_STATUSES:
        fu.status = "handling"
        fu.next_nudge_at = next_nudge(fu, at)
    fu.draft_json = None
    fu.updated_at = at
    to_addr = delivery.delivered_to or draft.get("to") or fu.recipient_contact
    original_to = delivery.original_to or draft.get("to") or fu.recipient_contact
    approval.payload_json = {
        **payload,
        "send_state": delivery.status,
        "message_id": delivery.message_id,
        "sent_at": at.isoformat(),
        "delivered_to": to_addr,
        "redirected": delivery.redirected,
        "provider": delivery.provider,
    }
    is_reply = bool(payload.get("is_reply"))
    label = "Reply sent" if is_reply else sent_label(fu, attempt)
    if delivery.status == "recorded":
        meta = "Email · recorded in the outbox (email sending is off in v1)"
    elif fu.channel == "email":
        via = f" via {delivery.provider.upper()}" if delivery.provider == "smtp" else f" via {delivery.provider.title()}" if delivery.provider else ""
        redir = f" · demo redirect from {original_to}" if delivery.redirected else ""
        meta = f"Email · sent to {to_addr}{via}{redir}"
    else:
        meta = f"Telegram · delivered to {fu.recipient_name or 'chat'}"
    append(
        fu,
        conversation_entry(
            at=at, who="let jer", direction="out", channel=fu.channel,
            text=(f"{draft['subject']}\n\n" if draft.get("subject") and fu.channel == "email" else "") + draft.get("body", ""),
            meta=meta, status=delivery.status, attempt=attempt, message_id=delivery.message_id,
            to=to_addr, original_to=original_to if delivery.redirected else None, label=label,
        ),
    )  # fmt: skip
    if fu.channel == "email" and not seeded and delivery.message_id:
        from backend.channels.mail import default_from_addr

        existing_msg = (
            await session.execute(
                select(EmailMessage.id).where(
                    EmailMessage.workspace_id == fu.workspace_id,
                    EmailMessage.message_id == delivery.message_id,
                )
            )
        ).scalar_one_or_none()
        if existing_msg is None:
            session.add(
                EmailMessage(
                    workspace_id=fu.workspace_id,
                    message_id=delivery.message_id,
                    in_reply_to=payload.get("in_reply_to"),
                    references=payload.get("references"),
                    direction="out",
                    from_addr=default_from_addr(),
                    to_addr=to_addr or "",
                    original_to_addr=original_to if delivery.redirected else None,
                    subject=draft.get("subject"),
                    body_text=draft.get("body"),
                    follow_up_id=fu.id,
                    approval_id=approval.id,
                    provider=delivery.provider or "fake",
                    status=delivery.status,
                    meta_json={"attempt": attempt, "redirected": delivery.redirected, "attachments": delivery.attachments},
                    created_at=at,
                )
            )
            await session.flush()
    if delivery.status == "recorded":
        step_title, summary = (
            "Logged the email in the outbox",
            f"To {original_to} · “{draft.get('subject', '')}”. Email sending is off in v1, "
            "so nothing left let jer — copy it from here if you want to send it yourself.",
        )
    elif fu.channel == "email":
        redir = f" (demo redirect from {original_to})" if delivery.redirected else ""
        att_note = f" · {len(delivery.attachments)} attachment{'s' if len(delivery.attachments) != 1 else ''}" if delivery.attachments else ""
        step_title, summary = (
            f"Sent email to {to_addr}",
            f"“{draft.get('subject', '')}”{redir}{att_note}.",
        )
    else:
        step_title, summary = (
            f"Sent on Telegram to {fu.recipient_name or 'your staff'}",
            f"“{draft.get('body', '')[:120]}”",
        )
    await record_step(
        session,
        actor_type="channel",
        actor_name=channel_label,
        step_title=step_title,
        summary=summary,
        details={"follow_up_id": fu.id, "approval_id": approval.id, "message_id": delivery.message_id,
                 "chat_id": delivery.chat_id, "to": to_addr, "original_to": original_to if delivery.redirected else None,
                 "redirected": delivery.redirected, "provider": delivery.provider, "attempt": attempt, "status": delivery.status},  # fmt: skip
        tier="green",
        at=at if seeded else None,
        **common,
    )
    if fu.next_nudge_at is not None:
        await record_step(
            session,
            actor_type="agent",
            actor_name=ACTOR,
            step_title=f"Will check again on {day_label(fu.next_nudge_at)}",
            summary=f"{label}. If nothing changes by then, let jer drafts the next nudge for you to check.",
            details={"next_nudge_at": fu.next_nudge_at.isoformat(), "follow_up_id": fu.id},
            at=at + timedelta(seconds=1) if seeded else None,
            **common,
        )
    if publish:
        queue_event(
            session,
            "chaser.sent",
            agent=ACTOR,
            summary=f"{label} · {fu.counterparty_name}" + (" (email logged)" if delivery.status == "recorded" else ""),
            tier="green",
            data=_event_data(fu, txn, approval_id=approval.id, status=delivery.status, to=to_addr),
        )
        if fu.channel == "email" and delivery.status == "sent":
            queue_event(
                session,
                "mail.sent",
                agent="Email",
                summary=f"Email sent to {to_addr} · {draft.get('subject', fu.counterparty_name)}",
                tier="green",
                data=_event_data(fu, txn, approval_id=approval.id, to=to_addr, message_id=delivery.message_id),
            )


async def due_sends(session: AsyncSession, now: datetime) -> list[tuple[int, int]]:
    stmt = (
        select(FollowUp.id, FollowUp.workspace_id)
        .where(FollowUp.send_after.is_not(None), FollowUp.send_after <= now)
        .order_by(FollowUp.send_after)
    )
    return [(fu_id, workspace_id) for fu_id, workspace_id in await session.execute(stmt)]


async def dispatch_due(session: AsyncSession, *, now: datetime | None = None) -> list[int]:
    """Send every approved message whose Undo window has closed. Returns the follow-up ids handled."""
    from backend.services.audit import commit_and_publish

    now = now or clock.now()
    done: list[int] = []
    for fu_id, workspace_id in await due_sends(session, now):
        fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
        send_after = _aware(fu.send_after)
        approval = await approval_in_state(session, fu, "scheduled")
        if send_after is None or send_after > now or approval is None:
            if approval is None:
                fu.send_after = None  # nothing scheduled any more (e.g. undone in the same instant)
            await session.commit()
            continue
        txn = await txn_of(session, fu)
        attachments = None
        in_reply_to = (approval.payload_json or {}).get("in_reply_to")
        references = (approval.payload_json or {}).get("references")
        company_name = "Kopi & Co Sdn Bhd"
        if fu.channel == "email":
            company_name = await _company(session, fu.workspace_id)
            attachments = await _email_attachments(session, fu, txn)
            if not in_reply_to:
                in_reply_to, references = await _email_thread_headers(session, fu)
        if fu.tab == "ar_overdue" and txn is not None:
            await session.refresh(txn)
            balance = await verified_balance(session, txn)
            if balance.amount_sen == 0:
                await close(
                    session, fu, "paid", reason=balance.reason, title="Customer paid",
                    actor_type="agent", actor_name=ACTOR, now=now,
                )
                await commit_and_publish(session)
                continue
            if not (approval.payload_json or {}).get("is_reply"):
                from backend.services.studio_operations import revalidate_reminder

                if await revalidate_reminder(session, fu, txn, approval, balance, now=now):
                    await commit_and_publish(session)
                    continue
        # Claim it first: from here on an undo is refused ("it has already gone out").
        approval.payload_json = {
            **(approval.payload_json or {}),
            "send_state": "sending",
            **({"in_reply_to": in_reply_to} if in_reply_to else {}),
            **({"references": references} if references else {}),
        }
        fu.send_after = None
        await session.commit()
        delivery = await deliver(
            fu,
            approval,
            attachments=attachments,
            in_reply_to=in_reply_to,
            references=references,
            company_name=company_name,
        )
        fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
        await mark_sent(session, fu, approval, delivery, at=now)
        await commit_and_publish(session)
        done.append(fu.id)
    from backend.services import inbox as inbox_svc

    await inbox_svc.dispatch_due_emails(session, now=now)
    return done


# --------------------------------------------------------------------------------------
# closing a loop
# --------------------------------------------------------------------------------------


async def close(
    session: AsyncSession,
    fu: FollowUp,
    status: str,
    *,
    reason: str,
    title: str,
    actor_type: str,
    actor_name: str,
    now: datetime,
    at: datetime | None = None,
    publish: bool = True,
    details: dict[str, Any] | None = None,
    also_record: Transaction | None = None,
) -> None:
    assert status in CLOSED_STATUSES
    stamp = at or now
    txn = await txn_of(session, fu)
    if fu.send_after is not None:
        scheduled = await approval_in_state(session, fu, "scheduled")
        if scheduled is not None:
            scheduled.payload_json = {**(scheduled.payload_json or {}), "send_state": "cancelled", "send_after": None}
            scheduled.decision_note = reason
            await record_step(
                session, actor_type=actor_type, actor_name=actor_name,
                step_title="Cancelled the approved reminder", summary=reason,
                details={"follow_up_id": fu.id, "approval_id": scheduled.id, "reason": reason,
                         "send_state": "cancelled"},
                at=at, **_common(fu, txn, publish),
            )
    for approval in list(
        (
            await session.execute(
                select(Approval).where(
                    Approval.follow_up_id == fu.id,
                    Approval.action_type.in_(MESSAGE_ACTIONS),
                    Approval.status.in_(("pending", "blocked")),
                )
            )
        ).scalars()
    ):
        approval.status = "rejected"
        approval.decided_by, approval.decided_via, approval.decided_at = "let jer", "policy", stamp
        approval.decision_note = f"Not needed — {reason[0].lower()}{reason[1:]}"
    fu.status = status
    fu.reminder_hold_reason = None
    fu.closed_at = stamp
    fu.send_after = None
    fu.next_nudge_at = None
    fu.draft_json = None
    fu.updated_at = stamp
    append(fu, conversation_entry(at=stamp, who=actor_name if actor_type == "human" else "let jer", direction="note",
                                  channel="app", text=reason, meta=title))  # fmt: skip
    await session.flush()
    await record_step(
        session,
        actor_type=actor_type,
        actor_name=actor_name,
        step_title=title,
        summary=f"{reason} The follow-up is closed.",
        details={"follow_up_id": fu.id, "status": status, **(details or {})},
        tier="green",
        at=at,
        **_common(fu, txn, publish),
    )
    if also_record is not None and (txn is None or also_record.id != txn.id):
        await record_step(
            session,
            actor_type="agent",
            actor_name=ACTOR,
            step_title="Closed the missing-receipt follow-up",
            summary=f"This is the receipt let jer asked {fu.recipient_name or 'your staff'} for"
            + (f" ({txn.record_code})." if txn else "."),
            details={"follow_up_id": fu.id},
            tier="green",
            at=at,
            record_code=also_record.record_code,
            transaction_id=also_record.id,
            workspace_id=fu.workspace_id,
            publish=publish,
        )
    if publish:
        queue_event(
            session,
            f"chaser.{status}",
            agent=actor_name,
            summary=f"{title} · {fu.counterparty_name}",
            tier="green",
            data=_event_data(fu, txn, resolved_by=also_record.record_code if also_record else None),
        )


async def mark_paid(
    session: AsyncSession, fu_id: int, *, now: datetime | None = None, workspace_id: int | None = None
) -> FollowUp:
    """Owner says it's settled: a customer paid (AR) or the credit note arrived (dispute)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    fu = await get_follow_up(session, fu_id, workspace_id, lock=True)
    if fu.status in CLOSED_STATUSES:
        raise ChaserError(f"Already {fu.status}.", 409)
    if fu.tab == "missing_receipt":
        raise ChaserError("A missing receipt is closed by the receipt itself — send it on Telegram or upload it.", 409)
    owner = await _owner(session, workspace_id)
    txn = await txn_of(session, fu)
    if fu.tab == "ar_overdue":
        if txn is not None:
            txn.paid_at = now
        await close(
            session, fu, "paid", reason=f"You marked {fu.invoice_ref or 'it'} ({rm(fu.amount_sen)}) as paid.",
            title="You marked it as paid", actor_type="human", actor_name=owner, now=now,
        )  # fmt: skip
    else:
        await close(
            session, fu, "resolved", reason=f"You confirmed the {rm(fu.amount_sen)} credit note from {fu.counterparty_name} arrived.",
            title="You marked the credit note as received", actor_type="human", actor_name=owner, now=now,
        )  # fmt: skip
    return fu


async def close_dispute_for(session: AsyncSession, txn: Transaction, *, reason: str, now: datetime | None = None) -> None:
    """The owner accepted a supplier's new price: the dispute loop (if any) is closed on the same record."""
    fu = await find_for_transaction(session, "supplier_dispute", txn.id, txn.workspace_id)
    if fu is None or fu.status in CLOSED_STATUSES:
        return
    await close(session, fu, "resolved", reason=reason, title="Dispute closed", actor_type="agent", actor_name=ACTOR, now=now or clock.now())


async def record_reply(
    session: AsyncSession,
    fu: FollowUp,
    *,
    who: str,
    text: str,
    channel: str,
    at: datetime,
    meta: str | None = None,
    record_code: str | None = None,
    kind: str | None = None,
    audit_at: datetime | None = None,
    publish: bool = True,
) -> None:
    """An inbound reply (e.g. staff sending the receipt on Telegram) on the loop's conversation + audit trail."""
    append(fu, conversation_entry(at=at, who=who, direction="in", channel=channel, text=text, meta=meta, status="received",
                                  record_code=record_code, kind=kind))  # fmt: skip
    fu.updated_at = at
    await session.flush()
    txn = await txn_of(session, fu)
    await record_step(
        session,
        actor_type="channel",
        actor_name={"telegram": "Telegram", "email": "Email"}.get(channel, "Upload"),
        step_title=f"{who} replied",
        summary=text[:300],
        details={"follow_up_id": fu.id, "record_code": record_code, "kind": kind},
        at=audit_at,
        **_common(fu, txn, publish=publish),
    )


# --------------------------------------------------------------------------------------
# counts (sidebar badge, dashboard)
# --------------------------------------------------------------------------------------


async def needs_you_count(session: AsyncSession, workspace_id: int | None = None) -> int:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(func.count()).select_from(FollowUp).where(
        FollowUp.workspace_id == workspace_id, FollowUp.status.in_(("needs_ok", "over_month"))
    )
    return int((await session.execute(stmt)).scalar_one())
