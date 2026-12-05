"""Determine the collectible MYR balance from a posted invoice and its payment evidence."""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import BankLine, Transaction


@dataclass(frozen=True)
class Balance:
    amount_sen: int | None
    reason: str


async def verified_balance(session: AsyncSession, txn: Transaction) -> Balance:
    if txn.paid_at is not None:
        return Balance(0, "Marked as paid.")
    if txn.approval_status not in ("approved", "auto_posted") or txn.amount_sen <= 0:
        return Balance(None, "Review the invoice amount and posting status.")
    if txn.reference_no:
        reference = txn.reference_no.strip().lower()
        other_payment = await session.scalar(select(BankLine.id).where(
            BankLine.workspace_id == txn.workspace_id, BankLine.direction == "in",
            func.lower(func.trim(BankLine.reference)) == reference,
            BankLine.matched_transaction_id.is_distinct_from(txn.id),
        ).limit(1))
        if other_payment is not None:
            return Balance(None, "Reconcile the other incoming payment with this invoice reference.")
    adjustments = (await session.scalars(select(Transaction).where(
        Transaction.workspace_id == txn.workspace_id,
        Transaction.adjusts_transaction_id == txn.id,
        Transaction.approval_status.notin_(("rejected", "merged")),
    ))).all()
    if any(adj.approval_status not in ("approved", "auto_posted") for adj in adjustments):
        return Balance(None, "A linked adjustment is awaiting a decision.")
    total = txn.amount_sen + sum(adj.amount_sen if adj.direction == "in" else -adj.amount_sen for adj in adjustments)
    lines = (await session.scalars(select(BankLine).where(
        BankLine.workspace_id == txn.workspace_id, BankLine.matched_transaction_id == txn.id,
    ).order_by(BankLine.date, BankLine.id))).all()
    if any(line.direction != "in" or line.amount_sen <= 0 for line in lines):
        return Balance(None, "Review the linked payment direction and amount.")
    received = sum(line.amount_sen for line in lines)
    if received > total:
        return Balance(None, "Linked payments or adjustments exceed the invoice total.")
    if any(line.match_method not in ("reference", "amount_date", "split") for line in lines):
        return Balance(None, "Confirm which invoice the linked payment belongs to.")
    if received == total:
        if not lines:
            return Balance(0, "Approved adjustments settled the invoice.")
        if len(lines) == 1:
            from backend.services.chaser import day_label, rm

            return Balance(0, f"The bank shows {rm(received)} from {txn.counterparty_name} on {day_label(lines[0].date)}.")
        return Balance(0, "Linked bank payments cover the full invoice balance.")
    # A partial match based on a similar name or amount cannot establish which invoice was paid.
    if any(
        line.match_method != "reference" or not txn.reference_no or
        (line.reference or "").strip().casefold() != txn.reference_no.strip().casefold()
        for line in lines
    ):
        return Balance(None, "Confirm which invoice the partial payment belongs to.")
    if lines:
        other_invoice = await session.scalar(select(Transaction.id).where(
            Transaction.workspace_id == txn.workspace_id, Transaction.type == "invoice",
            Transaction.direction == "in", Transaction.id != txn.id,
            Transaction.approval_status.notin_(("rejected", "merged")),
            func.lower(func.trim(Transaction.reference_no)) == txn.reference_no.strip().lower(),
        ).limit(1))
        if other_invoice is not None:
            return Balance(None, "More than one invoice has the payment reference. Confirm the allocation.")
    return Balance(total - received, "Verified against the posted invoice and linked payments.")
