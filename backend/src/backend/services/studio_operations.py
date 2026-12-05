"""Workspace-scoped operations available to a Scheduled Tasks Studio run."""

from datetime import datetime, timedelta
from typing import Literal, TypedDict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Approval, Document, FollowUp, Transaction
from backend.services import chaser
from backend.services.audit import record_step
from backend.services.receivables import Balance, verified_balance


class InvoiceFinding(TypedDict):
    transaction_id: int
    record_code: str
    invoice_ref: str
    customer: str
    days_overdue: int
    balance_sen: int | None
    status: Literal["overdue", "preview", "draft", "pending", "approved", "held", "deferred", "review", "paid"]
    reason: str
    approval_id: int | None


async def _draft(session: AsyncSession, fu: FollowUp, balance: int, now: datetime) -> Approval:
    from finance_agents.chaser import ChaserAgent

    fu.amount_sen = balance
    await session.flush()
    agent = ChaserAgent.from_settings()
    agent.workspace_id = fu.workspace_id
    return await agent.draft_scheduled_reminder(session, fu, now=now)


async def _cancel(session, fu, txn, approval, reason, now):
    scheduled = approval.status == "approved"
    if scheduled:
        approval.payload_json = {**approval.payload_json, "send_state": "cancelled", "send_after": None}
        fu.send_after = None
    else:
        approval.status = "rejected"
        approval.decided_by, approval.decided_via, approval.decided_at = "Finance", "policy", now
    approval.decision_note = reason
    fu.draft_json = None
    fu.updated_at = now
    await record_step(
        session, workspace_id=fu.workspace_id, record_code=txn.record_code, transaction_id=txn.id,
        actor_type="policy", actor_name="Finance", at=now,
        step_title="Cancelled the approved reminder" if scheduled else "Withdrew the reminder draft",
        summary=reason, details={"follow_up_id": fu.id, "approval_id": approval.id, "reason": reason},
    )


async def revalidate_reminder(session, fu, txn, approval, balance: Balance, *, now: datetime) -> bool:
    """While holding the follow-up lock, invalidate stale content before claiming the send."""
    reason = fu.reminder_hold_reason
    if not reason:
        if balance.amount_sen is None:
            reason = balance.reason
            fu.reminder_hold_reason = reason
        elif balance.amount_sen != (approval.payload_json or {}).get("amount_sen"):
            reason = f"The verified balance changed to {chaser.rm(balance.amount_sen)}. Fresh approval is required."
    if not reason:
        return False
    await _cancel(session, fu, txn, approval, reason, now)
    if balance.amount_sen is not None and balance.amount_sen > 0 and not fu.reminder_hold_reason:
        await _draft(session, fu, balance.amount_sen, now)
    return True


async def _customer_email(session, txn):
    doc = await session.get(Document, txn.document_id) if txn.document_id else None
    customer = (doc.extracted_json or {}).get("customer") if doc and doc.workspace_id == txn.workspace_id else None
    return customer.get("email") if isinstance(customer, dict) else None


async def _finding(session: AsyncSession, txn: Transaction, *, now: datetime, draft: bool,
                   dry_run: bool) -> InvoiceFinding:
    fu = await chaser.find_for_transaction(session, "ar_overdue", txn.id, txn.workspace_id)
    if draft and not dry_run and fu is not None:
        fu = await chaser.get_follow_up(session, fu.id, txn.workspace_id, lock=True)
    balance = await verified_balance(session, txn)
    row: InvoiceFinding = {
        "transaction_id": txn.id, "record_code": txn.record_code, "invoice_ref": txn.reference_no or txn.record_code,
        "customer": txn.counterparty_name or "Unknown customer", "days_overdue": (chaser.kl_date(now) - txn.due_date).days,
        "balance_sen": balance.amount_sen, "status": "overdue", "reason": balance.reason, "approval_id": None,
    }
    if balance.amount_sen == 0:
        if draft and not dry_run and fu and fu.status not in chaser.CLOSED_STATUSES:
            await chaser.close(session, fu, "paid", reason=balance.reason, title="Customer paid",
                               actor_type="agent", actor_name="Finance", now=now)
        return {**row, "status": "paid"}
    if fu and fu.reminder_hold_reason:
        return {**row, "status": "held", "reason": fu.reminder_hold_reason}
    if fu and fu.status in chaser.CLOSED_STATUSES:
        return {**row, "status": "review", "reason": "The follow-up is closed. Confirm the invoice status."}
    if not draft:
        return {**row, "status": "review" if balance.amount_sen is None else "overdue"}
    if not dry_run and fu is None and balance.amount_sen is not None:
        if not await _customer_email(session, txn):
            return {**row, "status": "review", "reason": "Confirm the customer's email on the invoice."}
        fu, _ = await chaser.ensure_follow_up(session, tab="ar_overdue", txn=txn, amount_sen=balance.amount_sen, now=now)
        fu = await chaser.get_follow_up(session, fu.id, txn.workspace_id, lock=True)
        if fu.reminder_hold_reason:
            return {**row, "status": "held", "reason": fu.reminder_hold_reason}
    if fu is not None:
        approval = await chaser.approval_in_state(session, fu, "scheduled", "sending", "failed")
        if approval:
            if (approval.payload_json or {}).get("send_state") == "failed":
                return {**row, "status": "review", "reason": "Review the failed delivery before drafting again.", "approval_id": approval.id}
            return {**row, "status": "review" if balance.amount_sen is None else "approved",
                    "reason": "An approved delivery already exists for this invoice.", "approval_id": approval.id}
        pending = await chaser.pending_approval(session, fu)
        if pending:
            if pending.payload_json.get("is_reply"):
                return {**row, "status": "review", "reason": "A customer reply is awaiting a decision.",
                        "approval_id": pending.id}
            if balance.amount_sen is not None and pending.payload_json.get("amount_sen") == balance.amount_sen:
                if pending.status == "blocked":
                    return {**row, "status": "review", "reason": "The Policy Gate held this reminder for review.", "approval_id": pending.id}
                return {**row, "status": "pending", "reason": "Reused the existing reminder approval.", "approval_id": pending.id}
            if not dry_run:
                await _cancel(session, fu, txn, pending, "The earlier reminder amount is no longer verified.", now)
    if balance.amount_sen is None:
        return {**row, "status": "review"}
    if not await _customer_email(session, txn):
        return {**row, "status": "review", "reason": "Confirm the customer's email on the invoice."}
    if fu and fu.next_nudge_at and now < fu.next_nudge_at:
        return {**row, "status": "deferred",
                "reason": f"The next reminder check is due {chaser.day_label(fu.next_nudge_at)} "
                          f"at {fu.next_nudge_at.astimezone(chaser.KL):%H:%M} MYT."}
    if dry_run:
        return {**row, "status": "preview", "reason": "Would draft a reminder for owner approval."}
    approval = await _draft(session, fu, balance.amount_sen, now)
    if approval.status == "blocked":
        return {**row, "status": "review", "reason": "The Policy Gate held this reminder for review.", "approval_id": approval.id}
    return {**row, "status": "draft", "reason": "Drafted a reminder for owner approval.", "approval_id": approval.id}


class SkillToolError(ValueError):
    """A requested tool or record falls outside the owner's activated scope."""


class InvoiceSkillTools:
    """The complete invoice tool surface available to one run, bound to its saved permissions."""

    def __init__(self, session: AsyncSession, workspace_id: int, definition: dict, *, dry_run: bool, now: datetime):
        self.session = session
        self.workspace_id = workspace_id
        self.now = now
        self.dry_run = dry_run
        self.days = definition["overdue_days"]
        if type(self.days) is not int or not 0 <= self.days <= 3650:
            raise ValueError("Choose an overdue threshold between 0 and 3650 days.")
        self.allowed_tools = frozenset(definition["allowed_tools"])
        if not self.allowed_tools <= {"list_overdue_invoices", "inspect_invoice", "draft_reminder"}:
            raise ValueError("The skill requests an unavailable tool.")
        self.listed_ids: set[int] = set()
        self.inspected_ids: set[int] = set()

    def _eligible(self):
        return select(Transaction).where(
            Transaction.workspace_id == self.workspace_id, Transaction.type == "invoice", Transaction.direction == "in",
            Transaction.due_date < chaser.kl_date(self.now) - timedelta(days=self.days),
            Transaction.paid_at.is_(None), Transaction.approval_status.notin_(("rejected", "merged")),
        )

    async def invoke(self, tool: str, invoice_id: int | None) -> list[InvoiceFinding] | InvoiceFinding:
        if tool not in self.allowed_tools:
            raise SkillToolError("The saved skill has no permission to use this tool.")
        if tool == "list_overdue_invoices":
            if invoice_id is not None:
                raise SkillToolError("The invoice list accepts no record ID.")
            invoices = (await self.session.scalars(self._eligible().order_by(Transaction.id))).all()
            rows = []
            for txn in invoices:
                row = await _finding(self.session, txn, now=self.now, draft=False, dry_run=True)
                if row["status"] != "paid":
                    rows.append(row)
            self.listed_ids = {row["transaction_id"] for row in rows}
            return rows
        if type(invoice_id) is not int or invoice_id not in self.listed_ids:
            raise SkillToolError("Choose an invoice returned by this run's scoped search.")
        if tool == "draft_reminder" and invoice_id not in self.inspected_ids:
            raise SkillToolError("Inspect the invoice and its existing approval before drafting.")
        txn = await self.session.scalar(self._eligible().where(Transaction.id == invoice_id)
                                       .execution_options(populate_existing=True))
        if txn is None:
            raise SkillToolError("The invoice no longer meets this skill's scope.")
        # Inspection uses the same checks as a draft, without changing follow-ups or approvals.
        preview = self.dry_run or tool == "inspect_invoice"
        row = await _finding(self.session, txn, now=self.now, draft=True, dry_run=preview)
        if tool == "inspect_invoice":
            self.inspected_ids.add(invoice_id)
            if row["status"] == "preview":
                row = {**row, "status": "overdue", "reason": "Verified unpaid balance. A new reminder can be drafted."}
        return row


async def set_invoice_hold(session: AsyncSession, workspace_id: int, transaction_id: int, reason: str | None, *, now: datetime):
    """Hold or release a specific invoice across all future reminder runs."""
    txn = await session.scalar(select(Transaction).where(
        Transaction.workspace_id == workspace_id, Transaction.id == transaction_id, Transaction.type == "invoice",
        Transaction.direction == "in", Transaction.due_date.is_not(None),
    ))
    if txn is None:
        raise chaser.ChaserError("Invoice not found.", 404)
    if reason is not None and (not reason.strip() or len(reason) > 1000):
        raise chaser.ChaserError("Enter a hold reason of up to 1,000 characters.")
    fu, _ = await chaser.ensure_follow_up(session, tab="ar_overdue", txn=txn, amount_sen=txn.amount_sen, now=now)
    fu = await chaser.get_follow_up(session, fu.id, workspace_id, lock=True)
    if reason is None and not fu.reminder_hold_reason:
        raise chaser.ChaserError("This invoice has no reminder hold.", 409)
    if txn.due_date >= chaser.kl_date(now) or txn.paid_at or fu.status in chaser.CLOSED_STATUSES:
        raise chaser.ChaserError("Only an open overdue invoice can be held or released.", 409)
    if (await verified_balance(session, txn)).amount_sen == 0:
        raise chaser.ChaserError("The invoice is fully paid.", 409)
    if await chaser.approval_in_state(session, fu, "sending"):
        raise chaser.ChaserError("Delivery has already started.", 409)
    fu.reminder_hold_reason = reason.strip() if reason else None
    if reason:
        approval = await chaser.pending_approval(session, fu) or await chaser.approval_in_state(session, fu, "scheduled")
        if approval and not approval.payload_json.get("is_reply"):
            await _cancel(session, fu, txn, approval, reason, now)
    await record_step(session, actor_type="human", actor_name="Owner", workspace_id=workspace_id,
                      record_code=txn.record_code, transaction_id=txn.id, at=now,
                      step_title="Held invoice reminders" if reason else "Released invoice reminder hold",
                      summary=reason or "Rechecked the current balance.", details={"follow_up_id": fu.id})
    return await _finding(session, txn, now=now, draft=False, dry_run=False)
