"""CollectorAgent pipeline against the test DB: writes, duplicate checks, DB policy rules, live events."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from sqlalchemy import func, select

from backend.core.events import event_bus
from backend.models import Approval, AuditEvent, Document, PolicyRule, Transaction
from backend.services.intake import Extraction, build_fields, summary_line
from backend.testing import sample_pdf
from susunai_agents.collector import CollectorAgent
from susunai_agents.extraction import FAKE_PROFILES, FakeExtractor


def _agent() -> CollectorAgent:
    return CollectorAgent(extractor=FakeExtractor())


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def test_capture_file_writes_every_table(session) -> None:
    docs = await _count(session, Document)
    txns = await _count(session, Transaction)
    appr = await _count(session, Approval)
    audit = await _count(session, AuditEvent)
    last_id = event_bus.recent(1)[0].id if event_bus.recent(1) else 0
    name, data, media = sample_pdf("speedmart")
    out = await _agent().capture_file(session, data=data, filename=name, media_type=media)

    assert out.decision.tier == "green"
    assert out.transaction.approval_status == "auto_posted"
    assert out.approval.status == "auto_posted" and out.approval.decided_by == "Susun AI"
    assert out.transaction.document_id == out.document.id
    assert out.document.sha256 and out.document.extracted_json["counterparty_name"] == "99 Speed Mart"
    assert await _count(session, Document) == docs + 1
    assert await _count(session, Transaction) == txns + 1
    assert await _count(session, Approval) == appr + 1
    assert await _count(session, AuditEvent) == audit + 6

    events = [e for e in event_bus.recent(100) if e.id > last_id]
    assert [e.type for e in events][0] == "agent.step"
    assert sum(e.type == "audit.step" for e in events) == 6
    assert events[-1].type == "capture.processed" and events[-1].data["record_code"] == out.transaction.record_code


async def test_duplicate_by_reference_and_by_supplier_amount(session) -> None:
    agent = _agent()
    # Same invoice ref (different bytes so the SHA path is not used)
    out = await agent.capture_text(session, text="Syarikat Maju invoice INV-204 RM 3,880.00")
    assert out.decision.rule_key == "possible_duplicate"
    assert out.duplicate is not None and out.duplicate.transaction.record_code == "SA-0395"
    assert "Same invoice number INV-204" in out.duplicate.reason

    # Same supplier + same amount within 30 days
    out = await agent.capture_text(session, text="Lotus's RM 42.90 susu")
    assert out.decision.tier == "red" and out.duplicate.transaction.record_code == "SA-0410"


async def test_outside_window_is_not_duplicate(session) -> None:
    class OldDated(FakeExtractor):
        async def extract_text(self, *, text: str, doc_kind: str = "text_note") -> Extraction:
            on = date.today() - timedelta(days=45)
            fields = build_fields(doc_kind=doc_kind, counterparty_name="Petronas", reference_no=None, on_date=on, amount_sen=8_640, category="Fuel")
            return Extraction(
                doc_kind=doc_kind, tx_type="expense", counterparty_name="Petronas", date=on, amount_sen=8_640,
                direction="out", category="Fuel", reference_no=None, description=text, confidence=0.95,
                fields=fields, rationale="Old fuel receipt.", summary_line=summary_line(doc_kind, fields),
            )

    out = await CollectorAgent(extractor=OldDated()).capture_text(session, text="old petronas")
    assert out.duplicate is None and out.decision.tier == "green"


async def test_exact_same_file_is_flagged(session) -> None:
    agent = _agent()
    name, data, media = sample_pdf("speedmart")
    first = await agent.capture_file(session, data=data, filename=name, media_type=media)
    second = await agent.capture_file(session, data=data, filename="renamed.pdf", media_type=media)
    assert first.decision.tier == "green"
    assert second.decision.tier == "red"
    assert second.duplicate.reason == f"This exact file was already captured as {first.transaction.record_code}."
    assert second.document.file_path == first.document.file_path


async def test_collector_uses_workspace_db_rules(session) -> None:
    rule = (await session.execute(select(PolicyRule).where(PolicyRule.rule_key == "big_amounts"))).scalar_one()
    rule.params_json = {"over_sen": 300_000}
    await session.commit()
    name, data, media = sample_pdf("aircond")  # RM 2,380 → no longer "big"
    out = await _agent().capture_file(session, data=data, filename=name, media_type=media)
    assert out.decision.rule_key == "fallback"
    assert out.approval.subtitle == "Over RM 200 auto-post limit"
    assert out.approval.matched_rule_id is None


async def test_voice_capture_records_transcript(session) -> None:
    out = await _agent().capture_voice(session, data=b"OggS-voice-note", filename="v.ogg", media_type="audio/ogg")
    assert out.document.kind == "voice_note" and out.document.channel == "voice"
    assert out.approval.payload_json["transcript"]
    steps = (
        await session.execute(
            select(AuditEvent.step_title).where(AuditEvent.transaction_id == out.transaction.id).order_by(AuditEvent.id)
        )
    ).scalars().all()
    assert steps[1] == "Transcribed the voice note"

async def test_two_distinct_invoices_with_same_reference_post_once(session, monkeypatch) -> None:
    # Dates outside the amount-matching window isolate the supplier-reference rule.
    profiles = tuple(
        replace(FAKE_PROFILES[0], keys=(name,), doc_kind="invoice", reference_no="OH20-4890",
                amount_sen=4_890, days_ago=days, confidence=0.99)
        for name, days in (("first", 60), ("second", 0))
    )
    monkeypatch.setattr("susunai_agents.extraction.FAKE_PROFILES", profiles)
    agent = _agent()
    _, pdf, media = sample_pdf("speedmart")
    first = await agent.capture_file(session, data=pdf, filename="first.pdf", media_type=media)
    second = await agent.capture_file(session, data=pdf + b"\n", filename="second.pdf", media_type=media)
    assert first.transaction.amount_sen == 4_890
    assert first.document.extracted_json["currency"] == "MYR"
    assert first.transaction.document_id == first.document.id
    assert first.transaction.approval_status == "auto_posted"
    assert second.document.sha256 != first.document.sha256
    assert second.transaction.approval_status == "blocked"
    assert second.decision.rule_key == "possible_duplicate"
    assert second.duplicate.transaction.id == first.transaction.id
    posted = select(func.count()).select_from(Transaction).where(
        Transaction.reference_no == "OH20-4890", Transaction.approval_status == "auto_posted"
    )
    assert await session.scalar(posted) == 1
