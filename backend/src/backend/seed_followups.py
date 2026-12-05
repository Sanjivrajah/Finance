"""Slice 3 demo data: customer invoices that are overdue, conversation history, and a seeded Chaser run.

All dates are relative to "now" (like the Slice 1 items) so the Follow-ups screen always looks like the
mockups: RM 9,850 owed by 4 customers — Cafe Bunga 32 days late (over a month, they disputed an item),
Kedai Maju 11 days late (a firmer reminder waits for your OK), Apex Trading 4 days late and Restoran
Selera 11 days late (both being handled) — plus 5 customers who paid this month (RM 6,200).

History is written through the real services (approve → send/record → next nudge) so the Audit trail
of every record shows the same steps a live run would. The Chaser run at the end uses the fake drafter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.demo_docs import customer_invoice, render_pdf
from backend.models import DEFAULT_WORKSPACE_ID, Document, FollowUp, Transaction
from backend.services import approvals as approvals_svc
from backend.services import chaser as svc
from backend.services import ledger
from backend.services.audit import record_step


@dataclass
class History:
    kind: str  # reminder | reply | invoice
    days_after_due: float | None = None  # when (relative to the due date) …
    hours_ago: float | None = None  # … or relative to now
    text: str | None = None  # replies only
    dispute: bool = False


@dataclass
class ArSeed:
    code: str
    ref: str
    customer: str
    contact: str
    email: str
    amount_sen: int
    due_days_ago: int
    habit: tuple[int, int]  # (avg days late, invoices)
    items: list[tuple[str, str]]
    category: str = "Wholesale sales"
    lang: str = "en"
    history: list[History] = field(default_factory=list)
    next_nudge_hours: float | None = None  # override (else the cadence after the last reminder applies)


AR_SEEDS: tuple[ArSeed, ...] = (
    ArSeed("SA-0381", "INV-0997", "Cafe Bunga", "Puan Liza", "liza@cafebunga.my", 140_000, 32, (6, 4),
           [("Pandan layer cake x20", "900.00"), ("Kuih platter x10", "500.00")], category="Catering sales",
           history=[History("invoice"), History("reminder", days_after_due=3), History("reminder", days_after_due=10),
                    History("reply", days_after_due=12, dispute=True,
                            text="Hi, two of the pandan cakes in that order arrived crushed. Can you check before we pay the full amount?")]),
    ArSeed("SA-0386", "INV-1038", "Restoran Selera", "Encik Rahman", "rahman@restoranselera.my", 115_000, 11, (3, 8),
           [("Kopi O beans 1kg x10", "650.00"), ("Teh tarik premix x10", "500.00")], lang="ms",
           history=[History("invoice"), History("reminder", days_after_due=3), History("reminder", hours_ago=50)],
           next_nudge_hours=22),
    ArSeed("SA-0387", "INV-1042", "Kedai Maju", "Encik Ali", "ali@kedaimaju.my", 420_000, 11, (0, 6),
           [("House blend beans 5kg x8", "2,800.00"), ("Arabica single origin 1kg x10", "1,400.00")],
           history=[History("invoice"), History("reminder", days_after_due=4)]),
    ArSeed("SA-0391", "INV-1051", "Apex Trading", "Mr Tan", "tan@apextrading.my", 310_000, 4, (9, 5),
           [("Office coffee subscription Nov", "1,900.00"), ("Espresso machine servicing", "1,200.00")],
           history=[History("invoice"), History("reminder", hours_ago=8)], next_nudge_hours=16),
)  # fmt: skip

# Customers who paid this month (closed loops shown under "Paid this month").
PAID_THIS_MONTH: tuple[tuple[str, str, int, float], ...] = (
    ("Warung Pak Din", "INV-1019", 180_000, 1.6),
    ("Bakeri Mesra", "INV-1024", 145_000, 1.3),
    ("Kopitiam Lama", "INV-1027", 120_000, 1.0),
    ("Gerai Nasi Ani", "INV-1031", 95_000, 0.6),
    ("Dapur Kak Yam", "INV-1033", 80_000, 0.3),
)

ISSUE_TERMS_DAYS = 14
STAFF_NUDGE_HOURS_AGO = 1.0  # Aisyah was asked for the Lim Chong receipt about an hour after the statement import


def _utc(at: datetime) -> datetime:
    return at.astimezone(timezone.utc)


async def seed_customer_invoice(session: AsyncSession, seed: ArSeed, now: datetime) -> Transaction:
    due = (now - timedelta(days=seed.due_days_ago)).date()
    issued = due - timedelta(days=ISSUE_TERMS_DAYS)
    issued_at = datetime.combine(issued, datetime.min.time(), tzinfo=now.tzinfo) + timedelta(hours=10)
    spec = customer_invoice(seed.ref, seed.customer, issued.strftime("%d/%m/%Y"), seed.items, svc.rm(seed.amount_sen))
    data = render_pdf(spec)
    rel = f"seed/{spec.filename}"
    dest = ledger.upload_root() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    doc = Document(
        workspace_id=DEFAULT_WORKSPACE_ID,
        kind="invoice",
        channel="web",
        filename=spec.filename,
        media_type="application/pdf",
        file_path=rel,
        sha256=ledger.sha256_hex(data),
        extracted_json={
            "doc_kind": "invoice",
            "tx_type": "invoice",
            "counterparty_name": seed.customer,
            "reference_no": seed.ref,
            "amount_sen": seed.amount_sen,
            "due_date": due.isoformat(),
            "issued_by": "Kopi & Co Sdn Bhd",
            "customer": {
                "contact_name": seed.contact,
                "email": seed.email,
                "lang": seed.lang,
                "habit": {"avg_days_late": seed.habit[0], "sample": seed.habit[1]},
            },
            "model": "seed",
        },
        confidence=1.0,
    )
    doc.created_at = issued_at
    session.add(doc)
    await session.flush()
    txn = Transaction(
        workspace_id=DEFAULT_WORKSPACE_ID,
        record_code=seed.code,
        document_id=doc.id,
        type="invoice",
        counterparty_name=seed.customer,
        description=", ".join(d for d, _ in seed.items),
        category=seed.category,
        date=issued,
        amount_sen=seed.amount_sen,
        direction="in",
        channel="web",
        reference_no=seed.ref,
        proof_status="receipt_only",  # "Waiting for payment"
        approval_status="approved",
        due_date=due,
    )
    txn.created_at = issued_at
    session.add(txn)
    await session.flush()
    common = {"record_code": txn.record_code, "transaction_id": txn.id, "publish": False}
    await record_step(
        session, actor_type="human", actor_name="Chuan Zhe", step_title=f"You invoiced {seed.customer}",
        summary=f"{seed.ref} · {svc.rm(seed.amount_sen)} · due {svc.day_label(due)} (14-day terms)",
        details={"document_id": doc.id, "due_date": due.isoformat()}, at=issued_at, **common,
    )  # fmt: skip
    await record_step(
        session, actor_type="system", actor_name="Books", step_title="Added to your books",
        summary=f"{seed.category} · {svc.rm(seed.amount_sen)} in · waiting for payment",
        at=issued_at + timedelta(seconds=1), **common,
    )  # fmt: skip
    return txn


async def _seed_reminder(session: AsyncSession, chaser: Any, fu: FollowUp, at: datetime) -> None:
    """One historical message: drafted → approved by you → sent / recorded, exactly like a live run."""
    from finance_agents.chaser import ChaserSummary

    await chaser._draft(session, fu, now=at, at=at, publish=False, summary=ChaserSummary())
    approval = await svc.pending_approval(session, fu)
    assert approval is not None
    approved_at = at + timedelta(minutes=25)
    await approvals_svc.decide(session, approval.id, approvals_svc.DecideInput(decision="approve", at=approved_at))
    sent_at = approved_at + timedelta(seconds=svc.undo_seconds())
    if fu.channel == "email":
        delivery = svc.Delivery("recorded", message_id=f"outbox-{fu.id}-{fu.attempts + 1}")
    else:
        delivery = svc.Delivery("sent", message_id=f"seed-tg-{fu.id}-{fu.attempts + 1}", chat_id=fu.recipient_contact)
    await svc.mark_sent(session, fu, approval, delivery, at=sent_at, publish=False, seeded=True)


async def seed(session: AsyncSession, now: datetime) -> dict[str, Any]:
    from finance_agents.chaser import ChaserAgent, FakeDrafter  # lazy: backend never imports agents at load

    chaser = ChaserAgent(drafter=FakeDrafter())
    now_utc = _utc(now)

    # 1 · customer invoices + their loops and history
    for item in AR_SEEDS:
        txn = await seed_customer_invoice(session, item, now)
        started = datetime.combine(txn.due_date, datetime.min.time(), tzinfo=now.tzinfo) + timedelta(days=1, hours=9)  # type: ignore[arg-type]
        fu, _ = await svc.ensure_follow_up(session, tab="ar_overdue", txn=txn, amount_sen=txn.amount_sen, now=now_utc, at=started, publish=False)
        for h in item.history:
            if h.kind == "invoice":
                svc.append(fu, svc.conversation_entry(
                    at=txn.created_at, who="You", direction="out", channel="email", kind="invoice",
                    text=f"Sent {item.ref} with the DuitNow QR attached.", meta=f"Email · {svc.day_label(txn.created_at)}",
                ))  # fmt: skip
                continue
            when = (
                now - timedelta(hours=h.hours_ago)
                if h.hours_ago is not None
                else started + timedelta(days=(h.days_after_due or 1) - 1, hours=1)
            )
            if h.kind == "reminder":
                await _seed_reminder(session, chaser, fu, when)
            else:
                await svc.record_reply(
                    session, fu, who=item.customer, text=h.text or "", channel="email", at=when,
                    meta=f"Email · {svc.day_label(when)}", kind="dispute" if h.dispute else None, audit_at=when, publish=False,
                )  # fmt: skip
        if item.next_nudge_hours is not None:
            fu.next_nudge_at = now_utc + timedelta(hours=item.next_nudge_hours)

    # 2 · missing receipts (SA-0428 Lim Chong Hardware) + supplier disputes (Ayam Segar INV-552) from the books
    synced_at = now - timedelta(minutes=88)
    await svc.sync(session, now=now_utc, at=synced_at, publish=False, tabs=("missing_receipt", "supplier_dispute"))
    lim = [f for f in await _open(session, "missing_receipt")]
    for fu in lim:
        await _seed_reminder(session, chaser, fu, now - timedelta(hours=STAFF_NUDGE_HOURS_AGO, minutes=26))

    # 3 · customers who already paid this month
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for name, ref, amount, days_ago in PAID_THIS_MONTH:
        paid_at = max(now - timedelta(days=days_ago), month_start + timedelta(hours=1))
        paid_at = min(paid_at, now - timedelta(minutes=5))
        fu = FollowUp(
            workspace_id=DEFAULT_WORKSPACE_ID, tab="ar_overdue", counterparty_name=name, invoice_ref=ref, amount_sen=amount,
            due_date=(paid_at - timedelta(days=5)).date(), status="paid", channel="email", attempts=1,
            recipient_name=f"{name} team", recipient_contact=f"accounts@{svc.slug(name)}.my",
            customer_habit=svc.habit_view(3, 4), closed_at=paid_at, conversation_json=[], language="en",
        )  # fmt: skip
        fu.created_at = fu.updated_at = paid_at - timedelta(days=4)
        svc.append(fu, svc.conversation_entry(at=paid_at - timedelta(days=3), who="Susun AI", direction="out", channel="email",
                                              text=f"Friendly reminder: {ref} ({svc.rm(amount)})", meta="Email · recorded in the outbox",
                                              status="recorded", attempt=1, label="Reminder sent"))  # fmt: skip
        svc.append(fu, svc.conversation_entry(at=paid_at, who="Susun AI", direction="note", channel="app",
                                              text=f"{name} paid {svc.rm(amount)} by DuitNow.", meta="Customer paid"))  # fmt: skip
        session.add(fu)
    await session.flush()

    # 4 · the Chaser's own run this morning: drafts what is due (Kedai Maju's 2nd reminder, Cafe Bunga's statement)
    summary = await chaser.run(session, now=now_utc, at=now - timedelta(minutes=40), publish=False, commit=False)
    total = len((await session.execute(select(FollowUp.id))).scalars().all())
    return {"follow_ups": total, "drafted": len(summary.drafted)}


async def _open(session: AsyncSession, tab: str) -> list[FollowUp]:
    stmt = select(FollowUp).where(FollowUp.tab == tab, FollowUp.status.in_(svc.OPEN_STATUSES)).order_by(FollowUp.id)
    return list((await session.execute(stmt)).scalars())


__all__ = ["seed", "AR_SEEDS", "PAID_THIS_MONTH"]
