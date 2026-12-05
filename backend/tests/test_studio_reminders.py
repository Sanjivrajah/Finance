from datetime import timedelta

import pytest
from sqlalchemy import func, select

from backend.models import Approval, BankLine, Transaction
from backend.services import chaser, studio_operations as studio

from backend.services.studio_skill import make_overdue_skill
from finance_agents.studio_runner import run_skill

pytestmark = pytest.mark.db
SKILL = {"skill_file": make_overdue_skill(30, True), "overdue_days": 30,
         "allowed_tools": ["list_overdue_invoices", "inspect_invoice", "draft_reminder"]}


async def _invoice(session, frozen):
    txn = await session.scalar(select(Transaction).where(Transaction.record_code == "SA-0391"))
    txn.due_date = chaser.kl_date(frozen.now()) - timedelta(days=31)
    follow_up = await chaser.find_for_transaction(session, "ar_overdue", txn.id, txn.workspace_id)
    follow_up.next_nudge_at = frozen.now()
    txn.amount_sen = 100_000
    await session.flush()
    return txn


def _payment(txn, amount, key, *, method="reference"):
    return BankLine(workspace_id=txn.workspace_id, account_name="Finance demo", date=txn.due_date,
                    description="Incoming payment", reference=txn.reference_no, direction="in",
                    amount_sen=amount, matched_transaction_id=txn.id, match_method=method, fingerprint=key)


async def _run(session, frozen, txn, dry_run=False):
    result = await run_skill(session, txn.workspace_id, SKILL, dry_run=dry_run, now=frozen.now())
    return next(row for row in result["findings"] if row["transaction_id"] == txn.id)


async def test_partial_balance_preview_reuse_and_dispatch_revalidation(session, frozen, mail_fake):
    txn = await _invoice(session, frozen)
    session.add(_payment(txn, 60_000, "first"))
    await session.flush()
    count = await session.scalar(select(func.count(Approval.id)))
    preview = await _run(session, frozen, txn, dry_run=True)
    assert preview["balance_sen"] == 40_000 and preview["status"] == "preview"
    assert await session.scalar(select(func.count(Approval.id))) == count
    finding = await _run(session, frozen, txn)
    approval = await session.get(Approval, finding["approval_id"])
    assert approval.status == "pending" and "400" in approval.payload_json["draft"]["body"]
    assert (await _run(session, frozen, txn))["approval_id"] == approval.id

    await chaser.approve_send(session, approval.follow_up_id, now=frozen.now())
    session.add(_payment(txn, 15_000, "second"))
    await session.commit()
    frozen.advance(10)
    await chaser.dispatch_due(session, now=frozen.now())
    await session.refresh(approval)
    assert approval.payload_json["send_state"] == "cancelled"
    assert not mail_fake.outbox
    replacement = await _run(session, frozen, txn)
    assert replacement["approval_id"] != approval.id
    newer = await session.get(Approval, replacement["approval_id"])
    assert newer.status == "pending" and newer.payload_json["amount_sen"] == 25_000


async def test_unclear_payment_and_persistent_hold(session, frozen):
    txn = await _invoice(session, frozen)
    await studio.set_invoice_hold(session, txn.workspace_id, txn.id, "Price disputed", now=frozen.now())
    assert (await _run(session, frozen, txn))["reason"] == "Price disputed"
    session.add(_payment(txn, 60_000, "unclear", method="fuzzy"))
    await session.flush()
    released = await studio.set_invoice_hold(session, txn.workspace_id, txn.id, None, now=frozen.now())
    assert released["balance_sen"] is None and released["approval_id"] is None
    assert (await _run(session, frozen, txn))["status"] == "review"


async def test_next_run_after_send_creates_a_fresh_approval(session, frozen, mail_fake):
    txn = await _invoice(session, frozen)
    first = await _run(session, frozen, txn)
    approval = await session.get(Approval, first["approval_id"])
    await chaser.approve_send(session, approval.follow_up_id, now=frozen.now())
    await session.commit()
    frozen.advance(10)
    assert approval.follow_up_id in await chaser.dispatch_due(session, now=frozen.now())
    assert len(mail_fake.outbox) == 1
    frozen.advance(7 * 24 * 60 * 60)
    second = await _run(session, frozen, txn)
    assert second["status"] == "draft" and second["approval_id"] != first["approval_id"]
    assert len(mail_fake.outbox) == 1


async def test_owner_deferral_survives_preview_and_runs_until_due(session, frozen):
    from backend.services.approvals import DecideInput, decide

    txn = await _invoice(session, frozen)
    first = await _run(session, frozen, txn)
    await decide(session, first["approval_id"], DecideInput(decision="reject"))
    follow_up = await chaser.find_for_transaction(session, "ar_overdue", txn.id, txn.workspace_id)
    frozen.set(follow_up.next_nudge_at - timedelta(seconds=1))
    count = await session.scalar(select(func.count(Approval.id)))
    for dry_run in (True, False):
        deferred = await _run(session, frozen, txn, dry_run=dry_run)
        assert deferred["status"] == "deferred" and deferred["approval_id"] is None
    assert await session.scalar(select(func.count(Approval.id))) == count
    frozen.advance(1)
    fresh = await _run(session, frozen, txn)
    assert fresh["status"] == "draft" and fresh["approval_id"] != first["approval_id"]


async def test_uncertain_balance_cancels_an_approved_reminder(session, frozen, mail_fake):
    txn = await _invoice(session, frozen)
    proposed = await _run(session, frozen, txn)
    approval = await session.get(Approval, proposed["approval_id"])
    await chaser.approve_send(session, approval.follow_up_id, now=frozen.now())
    session.add(_payment(txn, 60_000, "other-reference", method="fuzzy"))
    await session.commit()
    frozen.advance(10)
    await chaser.dispatch_due(session, now=frozen.now())
    await session.refresh(approval)
    assert approval.payload_json["send_state"] == "cancelled"
    assert not mail_fake.outbox
    held = await _run(session, frozen, txn)
    assert held["status"] == "held" and held["balance_sen"] is None


async def test_two_tasks_targeting_new_invoice_share_one_approval(session, frozen):
    import asyncio

    from backend.db import get_session_factory

    invoice = await _invoice(session, frozen)
    loop = await chaser.find_for_transaction(session, "ar_overdue", invoice.id, invoice.workspace_id)
    await session.delete(loop)
    await session.commit()

    async def run():
        async with get_session_factory()() as other:
            result = await _run(other, frozen, invoice)
            await other.commit()
            return result

    first, second = await asyncio.wait_for(asyncio.gather(run(), run()), timeout=15)
    assert {first["status"], second["status"]} == {"draft", "pending"}
    assert first["approval_id"] == second["approval_id"]


async def test_other_unallocated_payment_with_invoice_reference_requires_review(session, frozen):
    txn = await _invoice(session, frozen)
    session.add(_payment(txn, 60_000, "allocated"))
    unmatched = _payment(txn, 15_000, "awaiting-reconciliation")
    unmatched.matched_transaction_id = None
    session.add(unmatched)
    await session.flush()
    finding = await _run(session, frozen, txn)
    assert finding["status"] == "review" and finding["approval_id"] is None
    assert "Reconcile" in finding["reason"]
