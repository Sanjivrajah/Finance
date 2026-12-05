"""Chaser agent (Slice 3): EN/BM drafts with polite escalation, payment habits, the model drafter with a
verified template fallback, idempotent runs, the Policy Gate on every message, and the Orchestrator."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from backend.config import Settings
from backend.models import Approval, Document, FollowUp, PolicyRule, Transaction
from backend.services import chaser as svc
from susunai_agents.chaser import (
    ChaserAgent,
    DraftContext,
    FakeDrafter,
    OpenAIDrafter,
    _DraftOut,
    describe,
    template_draft,
)
from susunai_agents.orchestrator import Orchestrator

pytestmark = pytest.mark.usefixtures("engine")  # Slice 6c parity gate: python and langgraph engines

TODAY = date(2026, 12, 2)


def ctx(**kw) -> DraftContext:
    base = dict(
        tab="ar_overdue", language="en", channel="email", counterparty="Kedai Maju", contact_name="Encik Ali",
        to="ali@kedaimaju.my", amount_sen=420_000, invoice_ref="INV-1042", due_date=date(2026, 11, 21), days_late=11,
        attempt=1, habit=svc.habit_view(0, 6), company="Kopi & Co Sdn Bhd", owner="Chuan Zhe", today=TODAY,
    )  # fmt: skip
    base.update(kw)
    return DraftContext(**base)


# --------------------------------------------------------------------------------------- templates


def test_friendly_first_reminder_mentions_amount_ref_due_date_and_habit() -> None:
    d = template_draft(ctx())
    assert d["subject"] == "Friendly reminder: INV-1042 (RM 4,200.00)"
    body = d["body"]
    assert body.startswith("Hi Encik Ali,") and "INV-1042 for RM 4,200.00" in body and "due on 21 Nov" in body
    assert "It's not like you to be late" in body  # usually pays on time
    assert "DuitNow QR" in body and body.endswith("Terima kasih,\nKopi & Co Sdn Bhd")


def test_escalation_by_attempt_number() -> None:
    second = template_draft(ctx(attempt=2))
    assert second["subject"] == "INV-1042 is now 11 days overdue"
    assert second["body"] == (
        "Hi Encik Ali,\n\nINV-1042 for RM 4,200.00 was due on 21 Nov. You can pay in seconds with the DuitNow QR "
        "attached. If anything's unclear, just reply here.\n\nTerima kasih,\nKopi & Co Sdn Bhd"
    )  # the mockup's firmer second reminder
    third = template_draft(ctx(attempt=3, days_late=32, disputed_items=1))
    assert third["subject"] == "Statement of account: INV-1042 is 32 days overdue"
    assert "statement of account is attached" in third["body"] and "quick call" in third["body"]
    assert "Thanks for flagging the item" in third["body"] and "by 5 Dec" in third["body"]
    for d in (second, third):
        assert "legal" not in d["body"].lower()


def test_habitual_late_payers_get_a_when_question_not_a_lecture() -> None:
    late = ctx(attempt=2, habit=svc.habit_view(9, 5), counterparty="Apex Trading", contact_name="Mr Tan")
    d = template_draft(late)
    assert "Could you let us know when we can expect payment?" in d["body"]
    assert "9 days" not in d["body"]  # never shame the customer about their habit
    title, subtitle, step, note = describe(late)
    assert (title, subtitle, step) == ("Apex Trading · reminder", "INV-1042 · 11 days late", "Drafted a firmer second reminder")
    assert "Apex Trading usually pays 9 days late." in note and "nothing is sent until you approve it" in note


def test_bahasa_melayu_drafts() -> None:
    bm = ctx(language="ms", counterparty="Restoran Selera", contact_name="Encik Rahman", invoice_ref="INV-1038", amount_sen=115_000)
    one, two, three = (template_draft(ctx(**{**bm.__dict__, "attempt": n})) for n in (1, 2, 3))
    assert one["subject"] == "Peringatan mesra: INV-1038 (RM 1,150.00)" and one["body"].startswith("Salam Encik Rahman,")
    assert two["subject"] == "INV-1038 kini lewat 11 hari" and "tamat tempoh pada 21 Nov" in two["body"]
    assert three["subject"].startswith("Penyata akaun:") and "panggilan telefon" in three["body"]


def test_missing_receipt_nudges_are_short_telegram_messages() -> None:
    staff = ctx(tab="missing_receipt", channel="telegram", language="ms", counterparty="Lim Chong Hardware",
                contact_name="Aisyah", to="Aisyah on Telegram", amount_sen=125_000, invoice_ref=None,
                due_date=date(2026, 11, 26), habit=None)  # fmt: skip
    first = template_draft(staff)
    assert first["channel"] == "telegram" and first["subject"] == ""
    assert first["body"].startswith("Hi Aisyah, boleh tolong hantar resit untuk bayaran RM 1,250.00 kepada Lim Chong Hardware pada 26 Nov?")
    assert "last call" in template_draft(ctx(**{**staff.__dict__, "attempt": 3}))["body"]
    en = template_draft(ctx(**{**staff.__dict__, "language": "en", "attempt": 2}))
    assert en["body"].startswith("Hi Aisyah, reminder: Susun AI still needs the Lim Chong Hardware receipt (RM 1,250.00, 26 Nov).")
    assert describe(staff)[0] == "Lim Chong Hardware · ask for receipt"


# --------------------------------------------------------------------------------------- model drafter


async def test_openai_drafter_uses_a_verified_model_draft(monkeypatch) -> None:
    async def good(self, payload):
        assert '"amount": "RM 4,200.00"' in payload and '"attempt_number": 2' in payload
        return _DraftOut(subject="INV-1042 — gentle reminder", body="Hi Encik Ali, INV-1042 for RM 4,200.00 was due on 21 Nov and is now overdue. The DuitNow QR is attached.\n\nTerima kasih,\nKopi & Co Sdn Bhd")

    monkeypatch.setattr(OpenAIDrafter, "_run", good)
    drafter = OpenAIDrafter(Settings(model_provider="openai", openai_api_key="sk-test", openai_model_default="gpt-test"))
    c = ctx(attempt=2)
    draft, by = await drafter.draft(c, template_draft(c))
    assert by == "openai:gpt-test" and draft["subject"] == "INV-1042 — gentle reminder" and draft["to"] == "ali@kedaimaju.my"


@pytest.mark.parametrize(
    "out",
    [
        _DraftOut(subject="Reminder", body="Hi Encik Ali, your invoice INV-1042 for RM 4,000.00 is overdue. Please pay soon, thanks."),
        _DraftOut(subject="Reminder", body="Hi [Customer], INV-1042 for RM 4,200.00 is overdue. Terima kasih, Kopi & Co"),
        _DraftOut(subject="x", body="short"),
    ],
)
async def test_openai_drafter_falls_back_to_the_template_when_unverifiable(monkeypatch, out) -> None:
    async def bad(self, payload):
        return out

    monkeypatch.setattr(OpenAIDrafter, "_run", bad)
    drafter = OpenAIDrafter(Settings(model_provider="openai", openai_api_key="sk-test"))
    c = ctx(attempt=2)
    draft, by = await drafter.draft(c, template_draft(c))
    assert draft == template_draft(c) and by.startswith("template (model draft rejected")


async def test_openai_drafter_survives_model_errors(monkeypatch) -> None:
    async def boom(self, payload):
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(OpenAIDrafter, "_run", boom)
    drafter = OpenAIDrafter(Settings(model_provider="openai", openai_api_key="sk-test"))
    c = ctx()
    assert await drafter.draft(c, template_draft(c)) == (template_draft(c), "template (model unavailable)")


# --------------------------------------------------------------------------------------- the agent on the seed


async def _count(session, model, *where) -> int:
    return (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


async def test_rerunning_the_chaser_is_idempotent(session) -> None:
    agent = ChaserAgent(drafter=FakeDrafter())
    fus, msgs = await _count(session, FollowUp), await _count(session, Approval, Approval.action_type == "send_reminder")
    for _ in range(3):
        summary = await agent.run(session, publish=False)
        assert (summary.created, summary.drafted, summary.closed) == ([], [], [])
    assert await _count(session, FollowUp) == fus == 11
    assert await _count(session, Approval, Approval.action_type == "send_reminder") == msgs
    assert await _count(session, Approval, Approval.action_type == "send_reminder", Approval.status == "pending") == 2


async def test_a_new_overdue_invoice_gets_one_follow_up_and_one_friendly_draft(session) -> None:
    now = datetime.now(timezone.utc)
    doc = Document(workspace_id=1, kind="invoice", channel="web", filename="INV-1060.pdf", confidence=1.0,
                   extracted_json={"customer": {"contact_name": "Cik Mei", "email": "mei@tehtarik.my", "habit": {"avg_days_late": 2, "sample": 3}}})  # fmt: skip
    session.add(doc)
    await session.flush()
    session.add(Transaction(workspace_id=1, record_code="SA-0392", document_id=doc.id, type="invoice", counterparty_name="Teh Tarik Place",
                            amount_sen=88_000, direction="in", channel="web", reference_no="INV-1060", proof_status="receipt_only",
                            approval_status="approved", date=date.today() - timedelta(days=20), due_date=date.today() - timedelta(days=6)))  # fmt: skip
    session.add(Transaction(workspace_id=1, record_code="SA-0393", type="invoice", counterparty_name="Not Due Yet Sdn Bhd",
                            amount_sen=50_000, direction="in", channel="web", reference_no="INV-1061", proof_status="receipt_only",
                            approval_status="approved", date=date.today(), due_date=date.today() + timedelta(days=14)))  # fmt: skip
    await session.commit()

    agent = ChaserAgent(drafter=FakeDrafter())
    summary = await agent.run(session, now=now, publish=False)
    assert len(summary.created) == 1 and len(summary.drafted) == 1
    fu = await session.get(FollowUp, summary.created[0])
    assert (fu.counterparty_name, fu.status, fu.recipient_contact, fu.recipient_name) == ("Teh Tarik Place", "needs_ok", "mei@tehtarik.my", "Cik Mei")
    assert fu.customer_habit["label"] == "2 days late"
    approval = await session.get(Approval, summary.drafted[0])
    assert (approval.tier, approval.status, approval.agent_name, approval.follow_up_id) == ("amber", "pending", "Chaser", fu.id)
    assert approval.payload_json["attempt"] == 1 and approval.payload_json["facts"]["is_external_message"] is True
    assert approval.payload_json["draft"]["subject"] == "Friendly reminder: INV-1060 (RM 880.00)"
    again = await agent.run(session, now=now, publish=False)
    assert again.created == [] and again.drafted == []


async def test_no_message_is_ever_automatic_even_with_rule_4_off(session) -> None:
    for rule in (await session.execute(select(PolicyRule))).scalars():
        if rule.rule_key in ("talking_to_outsiders", "big_amounts"):
            rule.enabled = False
        if rule.rule_key == "confident_and_small":
            rule.params_json = {"min_confidence": 0.5, "max_amount_sen": 100_000_000}
    await session.commit()
    agent = ChaserAgent(drafter=FakeDrafter())
    apex = (await session.execute(select(FollowUp).where(FollowUp.counterparty_name == "Apex Trading"))).scalar_one()
    approval = await agent.nudge(session, apex.id)
    assert (approval.tier, approval.status) == ("amber", "pending")
    assert approval.payload_json["rule_key"] == "confident_and_small"  # the gate said green…
    lim = (await session.execute(select(FollowUp).where(FollowUp.tab == "missing_receipt"))).scalar_one()
    staff = await agent.nudge(session, lim.id)
    assert (staff.tier, staff.status) == ("amber", "pending")  # …but a message on your behalf always waits for you
    assert staff.payload_json["facts"]["is_external_message"] is False


async def test_nudge_refuses_duplicates_and_closed_loops(session) -> None:
    agent = ChaserAgent(drafter=FakeDrafter())
    kedai = (await session.execute(select(FollowUp).where(FollowUp.counterparty_name == "Kedai Maju"))).scalar_one()
    with pytest.raises(svc.ChaserError, match="already waiting"):
        await agent.nudge(session, kedai.id)
    await session.rollback()
    paid = (await session.execute(select(FollowUp).where(FollowUp.status == "paid").limit(1))).scalar_one()
    with pytest.raises(svc.ChaserError, match="already paid"):
        await agent.nudge(session, paid.id)
    await session.rollback()
    ayam = (await session.execute(select(FollowUp).where(FollowUp.tab == "supplier_dispute"))).scalar_one()
    with pytest.raises(svc.ChaserError, match="approve it to send"):
        await agent.nudge(session, ayam.id)


async def test_due_nudges_are_drafted_when_their_time_comes(session) -> None:
    agent = ChaserAgent(drafter=FakeDrafter())
    apex = (await session.execute(select(FollowUp).where(FollowUp.counterparty_name == "Apex Trading"))).scalar_one()
    later = apex.next_nudge_at + timedelta(minutes=1)
    summary = await agent.run(session, now=later, publish=False)
    drafted = [await session.get(Approval, i) for i in summary.drafted]
    assert [a.title for a in drafted if a.follow_up_id == apex.id] == ["Apex Trading · reminder"]
    assert drafted[0].payload_json["attempt"] == 2


# --------------------------------------------------------------------------------------- orchestrator


async def test_orchestrator_runs_collector_auditor_chaser_and_closes_the_missing_receipt(session) -> None:
    from backend.testing import ledger_pdf

    orch = Orchestrator.from_settings()
    assert orch.collector and orch.auditor and orch.chaser
    name, data, media = ledger_pdf("lim_chong")
    run = await orch.capture_file(
        session, data=data, filename=name, media_type=media, channel="telegram", sender="Aisyah (Telegram)",
        reply_from={"who": "Aisyah", "chat_id": "200002", "channel": "telegram"},
    )  # fmt: skip
    assert run.audit is not None and run.audit.merged == 1
    assert [fu.counterparty_name for fu in run.resolved] == ["Lim Chong Hardware"]
    lim = (await session.execute(select(FollowUp).where(FollowUp.tab == "missing_receipt"))).scalar_one()
    assert lim.status == "resolved" and lim.closed_at is not None
    pending = await _count(session, Approval, Approval.follow_up_id == lim.id, Approval.status == "pending")
    assert pending == 0


# --------------------------------------------------------------------------------------- verifier (found in a live run)


def _staff_ctx() -> DraftContext:
    return ctx(tab="missing_receipt", channel="telegram", language="ms", counterparty="Lim Chong Hardware",
               contact_name="Aisyah", to="Aisyah on Telegram", amount_sen=125_000, invoice_ref=None,
               due_date=date(2026, 11, 26), habit=None)  # fmt: skip


def test_verifier_rejects_a_staff_nudge_that_makes_a_paid_bill_sound_unpaid() -> None:
    c = _staff_ctx()
    # a real gpt-4.1-mini draft: "sebelum 26 Nov" turns money we already paid into a deadline
    bad = _DraftOut(subject="", body="Aisyah, boleh tolong check resit untuk pembayaran RM 1,250.00 kepada Lim Chong Hardware yang sepatutnya dibuat sebelum 26 Nov? Terima kasih!")
    assert OpenAIDrafter.verify(c, bad) == "says it is unpaid"
    good = _DraftOut(subject="", body="Aisyah, kita dah bayar RM 1,250.00 kepada Lim Chong Hardware pada 26 Nov, tapi belum dapat gambar resit tu. Boleh upload ya? Terima kasih!")
    assert OpenAIDrafter.verify(c, good) is None
    assert "ALREADY PAID RM 1,250.00 to Lim Chong Hardware on 26 Nov" in c.to_prompt()["situation"]
    assert "days_late" not in c.to_prompt()  # a paid bill is never "late"


def test_verifier_lets_a_staff_nudge_say_previously() -> None:
    c = _staff_ctx()
    # a real gpt-6-luna draft (Dec 2026): "sebelum ini" = "previously", not a deadline
    ok = _DraftOut(subject="", body="Hai Aisyah, susulan mesej saya sebelum ini, boleh hantar gambar resit bayaran RM 1,250.00 kepada Lim Chong Hardware pada 26 Nov? Bayaran ini sudah dibuat. Terima kasih!")
    assert OpenAIDrafter.verify(c, ok) is None
    again = _DraftOut(subject="", body="Hi Aisyah, as I mentioned before this, could you upload the receipt for the RM 1,250.00 we paid Lim Chong Hardware on 26 Nov? Thanks!")
    assert OpenAIDrafter.verify(c, again) is None
    deadline = _DraftOut(subject="", body="Aisyah, tolong hantar resit RM 1,250.00 kepada Lim Chong Hardware sebelum 26 Nov ya. Terima kasih!")
    assert OpenAIDrafter.verify(c, deadline) == "says it is unpaid"


def test_verifier_requires_the_due_date_on_customer_reminders() -> None:
    c = ctx(attempt=2)
    no_date = _DraftOut(subject="INV-1042", body="Hi Encik Ali, INV-1042 for RM 4,200.00 is overdue. The DuitNow QR is attached. Terima kasih, Kopi & Co")
    assert OpenAIDrafter.verify(c, no_date) == "date missing"
    ok = _DraftOut(subject="INV-1042", body="Hi Encik Ali, INV-1042 for RM 4,200.00 was due on 21 Nov. The DuitNow QR is attached. Terima kasih, Kopi & Co")
    assert OpenAIDrafter.verify(c, ok) is None


# --------------------------------------------------------------------------------------- inbound email triage


def test_extract_promised_date_handles_en_and_bm() -> None:
    from susunai_agents.chaser import extract_promised_date

    thu = date(2026, 12, 3)  # Thursday
    assert extract_promised_date("We will pay tomorrow morning", thu) == date(2026, 12, 4)
    assert extract_promised_date("Akan bayar esok", thu) == date(2026, 12, 4)
    assert extract_promised_date("Will settle by Friday", thu) == date(2026, 12, 4)
    assert extract_promised_date("Paying on 10 Dec", thu) == date(2026, 12, 10)
    assert extract_promised_date("Transfer on 2026-12-15", thu) == date(2026, 12, 15)
    assert extract_promised_date("Settle in 3 days", thu) == date(2026, 12, 6)


async def test_triage_inbound_email_classifies_intents_offline() -> None:
    from backend.channels.mail import InboundEmail
    from susunai_agents.chaser import triage_inbound_email

    fu = FollowUp(
        id=1, workspace_id=1, tab="ar_overdue", counterparty_name="Kedai Maju", invoice_ref="INV-1042",
        amount_sen=420_000, status="handling", channel="email", recipient_name="Encik Ali",
        recipient_contact="ali@kedaimaju.my", language="en", attempts=1,
    )
    today = date(2026, 12, 3)

    promise = await triage_inbound_email(
        fu=fu,
        inbound=InboundEmail(
            message_id="<1@x>", from_addr="ali@kedaimaju.my", from_name="Encik Ali",
            to_addr="finance@kopico.com", subject="Re: INV-1042", body_text="Sorry, will pay by Friday!",
        ),
        company="Kopi & Co Sdn Bhd", today=today, captured_records=[], use_openai=False,
    )
    assert promise.intent == "promise_to_pay" and promise.promised_date == date(2026, 12, 4)
    assert "4 Dec" in promise.reply_body and "Kopi & Co Sdn Bhd" in promise.reply_body

    dispute = await triage_inbound_email(
        fu=fu,
        inbound=InboundEmail(
            message_id="<2@x>", from_addr="ali@kedaimaju.my", from_name="Encik Ali",
            to_addr="finance@kopico.com", subject="Re: INV-1042", body_text="Two boxes arrived damaged, please deduct RM 200.",
        ),
        company="Kopi & Co Sdn Bhd", today=today, captured_records=[], use_openai=False,
    )
    assert dispute.intent == "dispute" and dispute.entry_kind == "dispute"

    ooo = await triage_inbound_email(
        fu=fu,
        inbound=InboundEmail(
            message_id="<3@x>", from_addr="ali@kedaimaju.my", from_name="Encik Ali",
            to_addr="finance@kopico.com", subject="Auto: Out of office", body_text="I am on annual leave until 8 Dec.",
        ),
        company="Kopi & Co Sdn Bhd", today=today, captured_records=[], use_openai=False,
    )
    assert ooo.intent == "out_of_office" and ooo.promised_date == date(2026, 12, 8) and ooo.reply_body == ""
