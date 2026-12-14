"""Idempotent demo seed for Kopi & Co Sdn Bhd (Slices 1 and 2).

Wipes the demo tables and re-creates the same realistic workspace every time::

    uv run python -m backend.seed          # from backend/
    curl -X POST localhost:8000/api/demo/reset

Seeds: workspace settings (RM 30,000 buffer), the 6 default policy rules, and 10 captured items
that exercise every tier — a blocked duplicate ``INV-204``, a faded Mydin receipt (RM 148.50 or
RM 198.50?), a RM 2,650 kitchen equipment bill over the cap, auto-posted clean receipts, and
owner-approved history — each with a full step-by-step audit trail.

Slice 2 adds (see ``backend.seed_ledger``): Ayam Segar quotation ``PO-118`` + invoice ``INV-552`` (+18% price
creep, RM 220 gap, blocked), clean quotation → invoice → bank matches, bank-only lines, one unmatched
RM 1,250 outflow with no receipt, and bank lines for the Slice 1 items — all matched by the Auditor.

Slice 3 adds (see ``backend.seed_followups``): four overdue customer invoices (RM 9,850 owed — Kedai Maju
``INV-1042`` with a reminder waiting for your OK, Cafe Bunga over a month late), five customers who paid
this month, a Telegram nudge to Aisyah for the Lim Chong Hardware receipt, the Ayam Segar credit-note
dispute, and a seeded Chaser run — each with conversation history and the same audit steps as a live run.

Slice 4 adds (see ``backend.seed_treasury``): recurring commitments — Payroll RM 28,000 (9 staff, 4th), Shop rent
RM 6,500 (1st), EPF / SOCSO RM 4,180 (15th) — and the Treasury Sentinel's morning check, which raises the
"Heads up" that payroll drops cash below the RM 30,000 buffer.

Slice 6a runs the real Learner over the seeded trail. Slice 6b (see ``backend.seed_knowledge``) seeds the company
knowledge first — the profile, Ayam Segar / Sri Murni supplier terms, Kedai Maju customer terms and the "receipts
within 48 h" SOP — so the seeded Auditor note, credit-note request and Chaser drafts cite it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from backend import seed_followups, seed_knowledge, seed_ledger, seed_treasury
from backend.channels.telegram import fake_telegram
from backend.config import get_settings
from backend.core import clock
from backend.core.events import event_bus
from backend.core.policy import PolicyConfig, PolicyFacts, evaluate_policy
from backend.db import get_session_factory
from backend.demo_docs import demo_documents, render_pdf
from backend.models import DEFAULT_WORKSPACE_ID, InvoiceTemplate, WorkspaceSettings
from backend.services import approvals as approvals_svc
from backend.services import ledger
from backend.services.audit import discard_pending
from backend.services.intake import CaptureSource, Extraction, build_fields, record_capture, summary_line
from backend.services.policy_store import default_policy_rows, load_rule_specs, param_of

SEED_TABLES = (
    "studio_runs",
    "studio_task_versions",
    "studio_tasks",
    "invoices",
    "invoice_templates",
    "kb_chunks",
    "kb_documents",
    "memory_evidence",
    "memories",
    "email_messages",
    "commitments",
    "follow_ups",
    "proof_links",
    "bank_lines",
    "audit_events",
    "approvals",
    "transactions",
    "documents",
    "policy_rules",
    "workspace_settings",
)


@dataclass
class SeedItem:
    code: str
    days_ago: float
    channel: str
    kind: str
    tx_type: str
    counterparty: str
    amount_sen: int
    direction: str
    category: str
    description: str
    confidence: float
    rationale: str
    doc_date_days_ago: int | None = None
    reference_no: str | None = None
    doc_key: str | None = None
    items: int | None = None
    alternatives_sen: list[int] = field(default_factory=list)
    title_hint: str | None = None
    document_warning: str | None = None
    transcript: str | None = None
    sender: str = "Chuan Zhe"
    decide: str | None = None  # approve | edit_approve | reject
    decide_after_hours: float = 2.0
    edits: dict[str, str] | None = None  # for decide="edit_approve"


def _items(today: date) -> list[SeedItem]:
    return [
        SeedItem(
            code="SA-0395",
            days_ago=20,
            doc_date_days_ago=20,
            channel="email",
            kind="invoice",
            tx_type="bill",
            counterparty="Syarikat Maju",
            amount_sen=388_000,
            direction="out",
            category="Coffee beans",
            description="Arabica 5kg x6, Robusta 5kg x4",
            reference_no="INV-204",
            doc_key="inv_204",
            items=2,
            confidence=0.97,
            rationale="Supplier invoice for November beans. All fields were clear.",
            sender="accounts@syarikatmaju.my",
            decide="approve",
            decide_after_hours=3,
        ),
        SeedItem(
            # Slice 6a: the owner moved last week's Econsave receipt to "Kopi ingredients" — the Learner's first
            # piece of evidence (1 of 2). A second correction makes it a memory the Collector uses.
            code="SA-0396",
            days_ago=9,
            doc_date_days_ago=9,
            channel="telegram",
            kind="receipt",
            tx_type="expense",
            counterparty="Econsave",
            amount_sen=3_860,
            direction="out",
            category="Ingredients",
            description="Evaporated milk x6, condensed milk x6",
            reference_no="3310-0871",
            doc_key="econsave_nov",
            items=2,
            confidence=0.88,
            rationale="Milk for the bar from Econsave. The receipt was slightly creased, so I read it with 88% confidence.",
            sender="Aisyah (staff)",
            decide="edit_approve",
            decide_after_hours=1.5,
            edits={"category": "Kopi ingredients"},
        ),
        SeedItem(
            code="SA-0398",
            days_ago=6.5,
            doc_date_days_ago=7,
            channel="text",
            kind="text_note",
            tx_type="claim",
            counterparty="Ali",
            amount_sen=50_000,
            direction="out",
            category="Salary advance",
            description="Ali minta advance gaji RM500, bagi cash semalam",
            confidence=0.9,
            rationale="Ali took a RM 500 cash advance on his salary. There's no receipt for cash, so I logged it from your message.",
        ),
        SeedItem(
            code="SA-0401",
            days_ago=6,
            doc_date_days_ago=6,
            channel="web",
            kind="bank_slip",
            tx_type="income",
            counterparty="Kedai Kopi Jaya",
            amount_sen=125_000,
            direction="in",
            category="Wholesale sales",
            description="DuitNow transfer · wholesale beans Nov",
            reference_no="DN20261126-8812",
            doc_key="duitnow",
            items=1,
            confidence=0.97,
            rationale="DuitNow slip from Kedai Kopi Jaya for wholesale beans.",
            decide="approve",
            decide_after_hours=1,
        ),
        SeedItem(
            code="SA-0403",
            days_ago=5,
            doc_date_days_ago=5,
            channel="email",
            kind="bank_slip",
            tx_type="income",
            counterparty="GrabFood",
            amount_sen=321_055,
            direction="in",
            category="Delivery sales",
            description="GrabFood weekly payout 18–24 Nov",
            reference_no="GF-PO-55120",
            confidence=0.98,
            rationale="Weekly GrabFood payout statement, net of commission.",
            sender="payouts@grab.com",
            decide="approve",
            decide_after_hours=5,
        ),
        SeedItem(
            code="SA-0404",
            days_ago=4,
            doc_date_days_ago=4,
            channel="telegram",
            kind="receipt",
            tx_type="expense",
            counterparty="Mydin",
            amount_sen=14_850,
            alternatives_sen=[14_850, 19_850],
            direction="out",
            category="Packaging",
            description="Paper boxes 8oz, cups 12oz, lids",
            reference_no="0081-4471",
            doc_key="mydin_faded",
            items=3,
            confidence=0.61,
            title_hint="faded receipt",
            document_warning="Total is faded on the thermal paper",
            rationale=(
                "The total on this thermal receipt is faded — it reads RM 1?8.50. The clear lines add up to "
                "RM 148.50, but a faint 'Penutup cawan RM 50.00' line would make it RM 198.50."
            ),
            sender="Aisyah (staff)",
        ),
        SeedItem(
            code="SA-0407",
            days_ago=3,
            doc_date_days_ago=5,
            channel="email",
            kind="invoice",
            tx_type="bill",
            counterparty="ChefPro Kitchen Supplies",
            amount_sen=265_000,
            direction="out",
            category="Kitchen equipment",
            description="Commercial blender 2L, milk frothing jug set",
            reference_no="CP-7781",
            doc_key="kitchen",
            items=2,
            confidence=0.96,
            rationale="New blender and frothing jugs for the bar. All fields were clear.",
            sender="billing@chefpro.my",
        ),
        SeedItem(
            code="SA-0409",
            days_ago=2,
            doc_date_days_ago=2,
            channel="telegram",
            kind="receipt",
            tx_type="expense",
            counterparty="Petronas",
            amount_sen=8_640,
            direction="out",
            category="Fuel",
            description="RON95 42.35L · delivery van",
            reference_no="22-918",
            doc_key="petronas",
            items=1,
            confidence=0.96,
            rationale="Fuel for the delivery van.",
            sender="Ravi (driver)",
        ),
        SeedItem(
            code="SA-0410",
            days_ago=1,
            doc_date_days_ago=1,
            channel="web",
            kind="receipt",
            tx_type="expense",
            counterparty="Lotus's",
            amount_sen=4_290,
            direction="out",
            category="Ingredients",
            description="Fresh milk 2L x4, sugar 1kg x2",
            reference_no="7719-02",
            doc_key="tesco",
            items=2,
            confidence=0.97,
            rationale="Milk and sugar top-up for the bar.",
        ),
        SeedItem(
            code="SA-0411",
            days_ago=0.25,
            doc_date_days_ago=0,
            channel="text",
            kind="text_note",
            tx_type="expense",
            counterparty="Grab",
            amount_sen=1_800,
            direction="out",
            category="Transport",
            description="grab pi pasar borong ambil sayur rm18",
            confidence=0.94,
            rationale="Grab ride to the wholesale market, logged from your message.",
        ),
        SeedItem(
            code="SA-0412",
            days_ago=0.1,
            doc_date_days_ago=20,
            channel="telegram",
            kind="invoice",
            tx_type="bill",
            counterparty="Syarikat Maju",
            amount_sen=388_000,
            direction="out",
            category="Coffee beans",
            description="Arabica 5kg x6, Robusta 5kg x4",
            reference_no="INV-204",
            doc_key="inv_204",
            items=2,
            confidence=0.97,
            rationale="Syarikat Maju sent INV-204 again on Telegram.",
            sender="Syarikat Maju (Telegram)",
        ),
    ]


async def _seed_item(session: AsyncSession, item: SeedItem, now: datetime) -> None:
    at = now - timedelta(days=item.days_ago)
    on_date = (now - timedelta(days=item.doc_date_days_ago or 0)).date()
    source = CaptureSource(channel=item.channel, kind=item.kind, sender=item.sender)
    if item.doc_key:
        spec = demo_documents()[item.doc_key]
        data = render_pdf(spec)
        sha = ledger.sha256_hex(data)
        rel = f"seed/{spec.filename}"
        dest = ledger.upload_root() / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        source.filename, source.media_type, source.file_path, source.sha256 = spec.filename, "application/pdf", rel, sha

    fields = build_fields(
        doc_kind=item.kind,
        counterparty_name=item.counterparty,
        reference_no=item.reference_no,
        on_date=on_date,
        amount_sen=item.amount_sen,
        category=item.category,
        alternatives_sen=item.alternatives_sen,
        amount_note=item.document_warning,
    )
    extraction = Extraction(
        doc_kind=item.kind,
        tx_type=item.tx_type,
        counterparty_name=item.counterparty,
        date=on_date,
        amount_sen=item.amount_sen,
        direction=item.direction,
        category=item.category,
        reference_no=item.reference_no,
        description=item.description,
        confidence=item.confidence,
        fields=fields,
        rationale=item.rationale,
        summary_line=summary_line(item.kind, fields, item.items),
        alternatives_sen=item.alternatives_sen,
        title_hint=item.title_hint,
        document_warning=item.document_warning,
        transcript=item.transcript,
        model="seed",
        took_ms=2_800,
    )

    specs = await load_rule_specs(session)
    window = int(param_of(specs, "possible_duplicate", "window_days", 30))
    dup = await ledger.find_duplicate(
        session,
        counterparty_name=item.counterparty,
        amount_sen=item.amount_sen,
        reference_no=item.reference_no,
        on_date=on_date,
        window_days=window,
    )
    facts = PolicyFacts(
        amount_sen=item.amount_sen, confidence=item.confidence,
        is_duplicate=dup is not None, requires_owner_input=bool(item.alternatives_sen),
    )
    decision = evaluate_policy(facts, rules=specs)
    outcome = await record_capture(
        session,
        source=source,
        extraction=extraction,
        facts=facts,
        decision=decision,
        duplicate=dup,
        specs=specs,
        record_code=item.code,
        at=at,
        publish=False,
    )
    if item.decide:
        await approvals_svc.decide(
            session,
            outcome.approval.id,
            approvals_svc.DecideInput(
                decision=item.decide,  # type: ignore[arg-type]
                edits=item.edits,
                at=at + timedelta(hours=item.decide_after_hours),
            ),
        )


class DemoResetBusy(Exception):
    """Another database transaction is still using the demo tables."""


async def _truncate_demo_tables(session: AsyncSession) -> None:
    tables = ", ".join(SEED_TABLES)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 10
    while True:
        try:
            # A worker can read several tables in a different order. Release all
            # partial locks via the savepoint so that worker can finish.
            async with session.begin_nested():
                await session.execute(text(f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE NOWAIT"))
            break
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != "55P03":  # lock_not_available
                raise
            if loop.time() >= deadline:
                raise DemoResetBusy("The workspace is busy. Try resetting again.") from exc
            await asyncio.sleep(0.05)
    await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


async def reset_demo(session: AsyncSession) -> dict[str, int]:
    """Wipe and re-seed the demo workspace. Safe to run repeatedly."""
    from backend.core.cache import dashboard_cache

    dashboard_cache.invalidate()
    await session.execute(text("LOCK TABLE finance_auth.accounts IN ACCESS EXCLUSIVE MODE"))
    if await session.scalar(text("SELECT EXISTS (SELECT FROM finance_auth.accounts)")):
        raise RuntimeError("Demo reset requires a database without registered accounts.")
    await _truncate_demo_tables(session)
    cfg = PolicyConfig()
    session.add(
        WorkspaceSettings(
            id=DEFAULT_WORKSPACE_ID,
            company_name="Kopi & Co Sdn Bhd",
            owner_name="Chuan Zhe",
            safety_buffer_sen=cfg.safety_buffer_sen,
            telegram_chat_id=get_settings().telegram_owner,  # TELEGRAM_OWNER_CHAT_ID (or the fake owner chat)
        )
    )
    await session.flush()
    session.add(
        InvoiceTemplate(
            workspace_id=DEFAULT_WORKSPACE_ID,
            layout_style="classic",
            accent_color="#1D4ED8",
            company_name="Kopi & Co Sdn Bhd",
            ssm_number="202101034812 (1435112-K)",
            company_address="42, Jalan Telawi 3, Bangsar Baru\n59100 Kuala Lumpur",
            company_email="finance@kopico.my",
            company_phone="+60 3-2284 7120",
            show_logo=True,
            invoice_prefix="INV-",
            next_number=1052,
            default_terms_days=14,
            default_sst_pct=0,
            bank_name="Maybank Islamic",
            bank_account_name="Kopi & Co Sdn Bhd",
            bank_account_no="5123 4567 8901",
            show_duitnow_qr=True,
            duitnow_id="202101034812",
            footer_notes="Thank you for your business. Please include the invoice number in your DuitNow or bank transfer reference.",
        )
    )
    session.add_all(default_policy_rows())
    await session.flush()

    now = clock.now().astimezone(ZoneInfo("Asia/Kuala_Lumpur"))  # tests can freeze the clock for a fixed demo day
    # Slice 6b first: the Auditor's notes, the credit-note request and the Chaser's drafts cite the agreed terms.
    knowledge = await seed_knowledge.seed(session, now)
    items = _items(now.date())
    for item in items:
        await _seed_item(session, item, now)
    ledger_docs = await seed_ledger.seed_documents(session)
    bank = await seed_ledger.seed_bank(session, now)
    chase = await seed_followups.seed(session, now)
    cash = await seed_treasury.seed(session, now)
    brain = await _seed_brain(session)
    discard_pending(session)
    await session.commit()
    fake_telegram().reset()
    counts = await approvals_svc.counts(session)
    event_bus.publish("demo.reset", agent="System", summary="Demo workspace reset for Kopi & Co Sdn Bhd")
    return {
        "items": len(items),
        "ledger_docs": ledger_docs,
        "bank_lines": bank["bank_lines"],
        "bank_matched": bank["matched"],
        "follow_ups": chase["follow_ups"],
        "reminders_drafted": chase["drafted"],
        "commitments": cash["commitments"],
        "memories": brain["memories"],
        **knowledge,
        **counts,
    }


async def _seed_brain(session: AsyncSession) -> dict[str, int]:
    """Slice 6a: the real Learner reads the seeded audit trail, exactly as it would live (proves replay works)."""
    from finance_agents.learner import Learner  # lazy: backend never imports agents at load

    summary = await Learner().run(session, publish=False, commit=False, replay_times=True)
    return {"memories": len(summary.created) + len(summary.activated)}


async def seed_if_empty(session: AsyncSession) -> bool:
    """Seed only when the workspace row is missing (used on API startup)."""
    if await session.get(WorkspaceSettings, DEFAULT_WORKSPACE_ID) is not None:
        return False
    await reset_demo(session)
    return True


async def _main() -> None:
    async with get_session_factory()() as session:
        result = await reset_demo(session)
    print(f"Seeded Kopi & Co Sdn Bhd: {result}")


if __name__ == "__main__":
    asyncio.run(_main())
