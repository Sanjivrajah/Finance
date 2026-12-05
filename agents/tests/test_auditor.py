"""Auditor agent against the test DB: matching tiers, 3-way policy, fake + (stubbed) OpenAI reasoners."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import func, select, update

from backend.config import Settings
from backend.models import Approval, AuditEvent, BankLine, PolicyRule, ProofLink, Transaction
from backend.seed_ledger import statement_csv
from backend.services import bank as bank_svc
from backend.services import policy_store
from backend.services.matcher import LineView, Match, TxnView
from backend.testing import ledger_pdf, sample_pdf
from susunai_agents import auditor as auditor_mod
from susunai_agents.auditor import AuditorAgent, AuditorError, FakeReasoner, OpenAIReasoner, get_reasoner
from susunai_agents.collector import CollectorAgent
from susunai_agents.extraction import FakeExtractor


def _auditor(reasoner=None) -> AuditorAgent:
    return AuditorAgent(reasoner=reasoner or FakeReasoner())


def _collector() -> CollectorAgent:
    return CollectorAgent(extractor=FakeExtractor())


def _dmy(d: date) -> str:
    return d.strftime("%d/%m/%Y")


async def _import(session, csv_text: str, name: str = "s.csv"):
    return await bank_svc.import_statement(session, data=csv_text.encode(), filename=name)


async def _txn(session, code: str) -> Transaction:
    return (await session.execute(select(Transaction).where(Transaction.record_code == code))).scalar_one()


async def _titles(session, code: str) -> list[str]:
    stmt = select(AuditEvent.step_title).where(AuditEvent.record_code == code).order_by(AuditEvent.id)
    return list((await session.execute(stmt)).scalars())


async def _count(session, model) -> int:
    return (await session.execute(select(func.count()).select_from(model))).scalar_one()


async def _rule(session, key: str) -> PolicyRule:
    return (await session.execute(select(PolicyRule).where(PolicyRule.rule_key == key))).scalar_one()


async def _capture_sri(session) -> tuple[str, str]:
    """Import the sample statement, then capture the Sri Murni quotation and invoice (+22% price jump)."""
    await _import(session, statement_csv())
    await _auditor().audit(session)
    name, data, media = ledger_pdf("sri_po121")
    await _collector().capture_file(session, data=data, filename=name, media_type=media)
    name, data, media = ledger_pdf("sri_inv3307")
    out = await _collector().capture_file(session, data=data, filename=name, media_type=media)
    summary = await _auditor().after_capture(session, out)
    assert summary.merged == 1
    return out.transaction.record_code, out.approval.id


# ------------------------------------------------------------------------------------ seed result


async def test_seeded_workspace_was_matched_by_the_auditor(session) -> None:
    ayam = await _txn(session, "SA-0414")
    assert ayam.proof_status == "mismatch" and ayam.approval_status == "blocked"
    links = (
        await session.execute(select(ProofLink.role, ProofLink.total_sen, ProofLink.quantity, ProofLink.unit_price_sen)
                              .where(ProofLink.transaction_id == ayam.id).order_by(ProofLink.id))
    ).all()
    assert [(r, t) for r, t, *_ in links] == [("quotation", 120_000), ("invoice", 142_000), ("bank_slip", 142_000)]
    assert links[0][3] == 6_000 and links[1][3] == 7_100 and links[0][2] == 20
    approval = (await session.execute(select(Approval).where(Approval.transaction_id == ayam.id))).scalar_one()
    assert (approval.tier, approval.agent_name, approval.matched_rule_id) == ("red", "Auditor", (await _rule(session, "three_way_mismatch")).id)
    assert approval.payload_json["facts"]["three_way_diff_sen"] == 22_000
    assert approval.payload_json["variance"]["unit_price_variance_pct"] == 18.3
    # every bank line is explained; the unmatched RM 1,250 outflow became a "missing receipt" record
    assert (await session.execute(select(func.count()).select_from(BankLine).where(BankLine.matched_transaction_id.is_(None)))).scalar_one() == 0
    lim = (await session.execute(select(Transaction).where(Transaction.counterparty_name == "Lim Chong Hardware"))).scalar_one()
    assert (lim.proof_status, lim.amount_sen, lim.channel, lim.approval_status) == ("missing_receipt", 125_000, "bank", "auto_posted")


async def test_audit_is_idempotent(session) -> None:
    events = await _count(session, AuditEvent)
    links = await _count(session, ProofLink)
    summary = await _auditor().audit(session)
    assert (summary.matched, summary.created, summary.merged, summary.evaluated) == (0, 0, 0, [])
    assert await _count(session, AuditEvent) == events + 1 and await _count(session, ProofLink) == links
    # Each execution gets a run receipt. Rechecking unchanged proof adds no transaction steps.
    ayam = await _txn(session, "SA-0414")
    again = await _auditor().audit(session, hint_txn_ids=[ayam.id])
    assert again.evaluated == [] and await _count(session, AuditEvent) == events + 2
    assert summary.run_id != again.run_id


# ------------------------------------------------------------------------------------ policy gate


async def test_rule_2_blocks_before_rule_5_but_rule_5_catches_it_when_2_is_off(session) -> None:
    rule2 = await _rule(session, "three_way_mismatch")
    rule2.enabled = False
    await session.commit()
    code, approval_id = await _capture_sri(session)
    txn = await _txn(session, code)
    approval = await session.get(Approval, approval_id)
    await session.refresh(approval)
    assert (txn.proof_status, txn.approval_status) == ("mismatch", "needs_approval")
    assert (approval.tier, approval.status, approval.matched_rule_id) == ("amber", "pending", (await _rule(session, "price_creep")).id)
    titles = await _titles(session, code)
    assert titles[-1] == "Waited for your approval"
    gate = (await session.execute(select(AuditEvent).where(AuditEvent.record_code == code).order_by(AuditEvent.id.desc()).limit(1))).scalar_one()
    assert gate.summary.startswith("Rule #5 Price creep") and gate.tier == "amber"


async def test_with_both_rules_off_the_mismatch_is_shown_but_nothing_is_held(session) -> None:
    for key in ("three_way_mismatch", "price_creep"):
        (await _rule(session, key)).enabled = False
    await session.commit()
    code, approval_id = await _capture_sri(session)
    txn = await _txn(session, code)
    approval = await session.get(Approval, approval_id)
    await session.refresh(approval)
    assert txn.proof_status == "mismatch"  # still flagged in the Ledger
    assert approval.title != "Sri Murni Packaging · price above quote" and approval.agent_name == "Collector"
    assert "Held it back" not in await _titles(session, code)


async def test_editing_the_rm_1_tolerance_changes_what_counts_as_a_mismatch(session) -> None:
    (await _rule(session, "three_way_mismatch")).params_json = {"max_diff_sen": 25_000}  # RM 250
    (await _rule(session, "price_creep")).params_json = {"pct": 50.0}
    await session.commit()
    code, approval_id = await _capture_sri(session)  # RM 200 gap, +22%: inside both new limits
    assert (await _txn(session, code)).proof_status == "quote_bill_bank"
    before = await policy_store.simulate_history(session, await policy_store.load_rule_specs(session))
    (await _rule(session, "three_way_mismatch")).params_json = {"max_diff_sen": 100}
    after = await policy_store.simulate_history(session, await policy_store.load_rule_specs(session))
    assert after["held_back"] > before["held_back"]
    approval = await session.get(Approval, approval_id)
    assert approval.payload_json["facts"]["three_way_diff_sen"] == 20_000
    assert approval.status == "pending"


async def test_bank_paid_less_than_the_invoice_without_a_quotation(session) -> None:
    code = "SA-0407"  # ChefPro CP-7781, RM 2,650, not paid yet
    chef = await _txn(session, code)
    pay_day = chef.date + timedelta(days=1)
    await _import(session, f"Date,Description,Debit,Credit\n{_dmy(pay_day)},IBG ChefPro Kitchen Supplies,\"2,640.00\",\n")
    summary = await _auditor().audit(session)
    assert summary.by_method == {"name": 1} and summary.mismatches == 1 and summary.blocked == 1
    await session.refresh(chef)
    assert (chef.proof_status, chef.approval_status) == ("mismatch", "blocked")
    approval = (await session.execute(select(Approval).where(Approval.transaction_id == chef.id))).scalar_one()
    assert (approval.tier, approval.title, approval.subtitle) == (
        "red", "ChefPro Kitchen Supplies · amounts don't match", "CP-7781 · RM 10.00 difference",
    )
    assert "only RM 2,640 paid" in approval.rationale and "RM 10 less" in approval.rationale
    assert approval.id == (await session.execute(select(Approval.id).where(Approval.transaction_id == chef.id))).scalar_one()  # upgraded, not duplicated


# ------------------------------------------------------------------------------------ fake-mode fuzzy & split


async def test_split_payment_in_fake_mode_links_both_lines(session) -> None:
    name, data, media = sample_pdf("aircond")  # Sejuk Aircond Services SJK-1193, RM 2,380
    out = await _collector().capture_file(session, data=data, filename=name, media_type=media)
    day = out.transaction.date
    csv_text = (
        "Date,Description,Debit,Credit\n"
        f"{_dmy(day)},DuitNow Sejuk Aircond deposit,\"1,000.00\",\n"
        f"{_dmy(day + timedelta(days=2))},DuitNow Sejuk Aircond balance,\"1,380.00\",\n"
    )
    await _import(session, csv_text)
    summary = await _auditor().audit(session)
    assert summary.by_method == {"split": 2} and summary.created == 0
    await session.refresh(out.transaction)
    assert out.transaction.proof_status == "bill_bank"
    banks = (await session.execute(select(ProofLink).where(ProofLink.transaction_id == out.transaction.id, ProofLink.bank_line_id.is_not(None)))).scalars().all()
    assert sorted(b.total_sen for b in banks) == [100_000, 138_000]
    step = next(t for t in await _titles(session, out.transaction.record_code) if t.startswith("Matched it to"))
    assert step == "Matched it to 2 bank lines"


async def test_fuzzy_match_in_fake_mode() -> None:
    reasoner = FakeReasoner()
    txns = [TxnView(1, "SA-1", "Sri Murni Packaging", "INV-3307", date(2026, 11, 27), 110_000, "out", "bill", True, "email")]
    out = await reasoner.resolve([LineView(5, date(2026, 11, 30), "TRF SRI MURNI PKG", None, 109_500, "out")], txns)
    assert [(m.txn_id, m.method, m.line_ids) for m in out] == [(1, "fuzzy", (5,))]
    assert await reasoner.resolve([LineView(5, date(2026, 11, 30), "Lim Chong Hardware", None, 109_500, "out")], txns) == []


async def test_unmatched_money_out_becomes_missing_receipt_and_money_in_is_just_recorded(session) -> None:
    await _import(session, "Date,Description,Debit,Credit\n01/12/2026,DuitNow to Kedai Runcit Ah Seng,88.00,\n01/12/2026,Customer QR sales,,321.00\n")
    summary = await _auditor().audit(session)
    assert (summary.created, summary.missing_receipts, summary.matched) == (2, 1, 0)
    out_txn = (await session.execute(select(Transaction).where(Transaction.amount_sen == 8_800))).scalar_one()
    in_txn = (await session.execute(select(Transaction).where(Transaction.amount_sen == 32_100))).scalar_one()
    assert (out_txn.proof_status, in_txn.proof_status) == ("missing_receipt", "bank_only")
    assert out_txn.counterparty_name == "Kedai Runcit Ah Seng"
    assert await _titles(session, out_txn.record_code) == ["Found in your bank statement", "Looked for a receipt", "Added to your books"]
    assert (await session.execute(select(Approval).where(Approval.transaction_id == out_txn.id))).first() is None


async def test_a_late_receipt_replaces_the_receipt_less_record(session) -> None:
    await _import(session, f"Date,Description,Debit,Credit\n{_dmy(date.today())},DuitNow to 99 Speed Mart,23.40,\n")
    await _auditor().audit(session)
    bank_txn = (await session.execute(select(Transaction).where(Transaction.channel == "bank", Transaction.amount_sen == 2_340))).scalar_one()
    name, data, media = sample_pdf("speedmart")  # 99 Speed Mart, RM 23.40
    out = await _collector().capture_file(session, data=data, filename=name, media_type=media)
    assert out.duplicate is None  # the bank-only record is not "an earlier copy" of the receipt
    summary = await _auditor().after_capture(session, out)
    assert summary.merged == 1 and summary.created == 0
    await session.refresh(bank_txn)
    assert bank_txn.approval_status == "merged"
    assert (await _txn(session, out.transaction.record_code)).proof_status == "bill_bank"
    assert (await _titles(session, bank_txn.record_code))[-1] == f"Merged into {out.transaction.record_code}"


# ------------------------------------------------------------------------------------ AI mode (stubbed model)


def _txn_row(code: str, name: str, amount: int, day: date) -> Transaction:
    return Transaction(
        workspace_id=1, record_code=code, type="bill", counterparty_name=name, amount_sen=amount, direction="out",
        channel="email", proof_status="receipt_only", approval_status="approved", date=day,
    )  # fmt: skip


async def test_ambiguous_line_is_left_unmatched_in_fake_mode_but_resolved_by_the_model(session, monkeypatch) -> None:
    day = date.today()
    a, b = _txn_row("SA-9001", "Kedai Alpha", 50_000, day), _txn_row("SA-9002", "Kedai Beta", 50_000, day)
    session.add_all([a, b])
    await session.commit()
    await _import(session, f"Date,Description,Debit,Credit\n{_dmy(day)},TRF 8837261,500.00,\n")
    line = (await session.execute(select(BankLine).where(BankLine.description == "TRF 8837261"))).scalar_one()
    fake = await _auditor().audit(session)
    assert fake.matched == 0 and fake.created == 1  # nothing in the text says which supplier → recorded as missing receipt

    # Rewind just that line, then run the same situation with the (stubbed) OpenAI reasoner suggesting the match.
    bank_txn = await session.get(Transaction, line.matched_transaction_id)
    bank_txn.approval_status = "merged"
    line.matched_transaction_id = None
    line.match_method = None
    await session.commit()

    async def fake_run(self, name, instructions, output_type, payload):
        assert "TRF 8837261" in payload and "Kedai Beta" in payload
        return auditor_mod._Plan(
            matches=[
                auditor_mod._Suggestion(
                    line_ids=[line.id],
                    transaction_id=b.id,
                    kind="fuzzy",
                    confidence=0.82,
                    reason="The transfer code belongs to Kedai Beta's standing order",
                )
            ]
        )

    monkeypatch.setattr(OpenAIReasoner, "_run", fake_run)
    reasoner = OpenAIReasoner(Settings(model_provider="openai", openai_api_key="sk-test"))
    summary = await _auditor(reasoner).audit(session)
    assert summary.by_method == {"fuzzy": 1} and summary.created == 0
    step = (
        await session.execute(
            select(AuditEvent).where(AuditEvent.record_code == "SA-9002", AuditEvent.step_title == "Matched it to a bank line")
        )
    ).scalar_one()
    assert "standing order" in step.summary and step.details_json["confidence"] == 0.82
    assert (await _txn(session, "SA-9002")).proof_status == "bank_only"


def test_openai_suggestions_are_validated_before_use() -> None:
    lines = [LineView(1, date(2026, 11, 25), "x", None, 50_000, "out"), LineView(2, date(2026, 11, 25), "y", None, 30_000, "out"),
             LineView(3, date(2026, 11, 25), "z", None, 20_000, "in")]  # fmt: skip
    txns = [TxnView(10, "SA-10", "Alpha", None, date(2026, 11, 24), 50_000, "out", "bill", True, "email"),
            TxnView(11, "SA-11", "Beta", None, date(2026, 11, 24), 80_000, "out", "bill", True, "email")]  # fmt: skip

    def s(**kw):
        base = dict(line_ids=[1], transaction_id=10, kind="fuzzy", confidence=0.9, reason="ok")
        return auditor_mod._Suggestion(**{**base, **kw})

    plan = auditor_mod._Plan(matches=[
        s(),  # valid
        s(line_ids=[999]),  # unknown line
        s(transaction_id=999),  # unknown transaction
        s(line_ids=[3], transaction_id=11),  # wrong direction
        s(line_ids=[2], transaction_id=11, confidence=0.3),  # not confident enough
        s(line_ids=[1, 2], transaction_id=11, kind="fuzzy"),  # a fuzzy match is one line
        s(line_ids=[2], transaction_id=11, kind="split"),  # a split is 2-3 lines
        s(line_ids=[1, 2], transaction_id=11, kind="split"),  # line 1 already used above
    ])  # fmt: skip
    out = OpenAIReasoner._validate(plan, lines, txns)
    assert [(m.txn_id, m.line_ids, m.method) for m in out] == [(10, (1,), "fuzzy")]
    good_split = auditor_mod._Plan(matches=[s(line_ids=[2, 1], transaction_id=11, kind="split", confidence=0.7)])
    assert [(m.txn_id, m.line_ids) for m in OpenAIReasoner._validate(good_split, lines, txns)] == [(11, (2, 1))]  # RM 500 + RM 300 = RM 800
    wrong_total = [txns[0], TxnView(12, "SA-12", "Gamma", None, date(2026, 11, 24), 90_000, "out", "bill", True, "email")]
    assert OpenAIReasoner._validate(
        auditor_mod._Plan(matches=[s(line_ids=[1, 2], transaction_id=12, kind="split")]), lines, wrong_total
    ) == []  # the parts don't add up to the document


async def test_model_failure_degrades_to_exact_rules(session, monkeypatch) -> None:
    async def boom(self, *a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(OpenAIReasoner, "_run", boom)
    reasoner = OpenAIReasoner(Settings(model_provider="openai", openai_api_key="sk-test"))
    day = date.today()
    session.add(_txn_row("SA-9003", "Kedai Gamma", 70_000, day))
    await session.commit()
    await _import(session, f"Date,Description,Debit,Credit\n{_dmy(day)},TRF 7712,\"700.00\",\n{_dmy(day)},DuitNow to Lim Chong Hardware,\"1,251.00\",\n")
    summary = await _auditor(reasoner).audit(session)
    assert summary.llm_error and "network down" in summary.llm_error
    run = await session.get(AuditEvent, int(summary.run_id.removeprefix("RUN-")))
    assert run.details_json["outcome"] == "incomplete"
    assert "SA-9003" in run.details_json["record_codes"]
    assert summary.matched == 1 and summary.by_method == {"amount_date": 1}  # exact rules still worked
    assert summary.created == 1
    skipped = (await session.execute(select(AuditEvent).where(AuditEvent.step_title == "Skipped the AI matching step"))).scalars().all()
    assert len(skipped) == 1 and "only exact rules were used" in skipped[0].summary and skipped[0].record_code is None


async def test_note_falls_back_to_the_verified_template_when_the_model_fails(monkeypatch) -> None:
    async def boom(self, *a, **k):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(OpenAIReasoner, "_run", boom)
    reasoner = OpenAIReasoner(Settings(model_provider="openai", openai_api_key="sk-test"))
    assert await reasoner.note({"supplier": "Ayam Segar"}, "template note") == "template note"

    async def ok(self, name, instructions, output_type, payload):
        assert "Ayam Segar" in payload
        return auditor_mod._Note(note="Ayam Segar  charged more than quoted.\nPlease ask for a RM 220 credit note.")

    monkeypatch.setattr(OpenAIReasoner, "_run", ok)
    facts = {"supplier": "Ayam Segar", "invoice_minus_quote_sen": 22_000}
    assert await reasoner.note(facts, "template") == "Ayam Segar charged more than quoted. Please ask for a RM 220 credit note."
    # Slice 6b: an amount that is neither a computed fact nor in a cited snippet → the verified template
    assert await reasoner.note({"supplier": "Ayam Segar", "invoice_minus_quote_sen": 15_000}, "template") == "template"
    cited = {**facts, "company_knowledge": {"source": "Supplier terms · Ayam Segar", "text": "Credit notes over RM 220.00 need a call."}}
    assert (await reasoner.note({**cited, "invoice_minus_quote_sen": 15_000}, "template")).startswith("Ayam Segar charged")


def test_provider_selection() -> None:
    assert isinstance(get_reasoner(Settings(model_provider="fake")), FakeReasoner)
    with pytest.raises(AuditorError, match="OPENAI_API_KEY"):
        get_reasoner(Settings(model_provider="openai", openai_api_key=""))
    assert isinstance(get_reasoner(Settings(model_provider="openai", openai_api_key="sk-x")), OpenAIReasoner)
    with pytest.raises(AuditorError, match="Unknown MODEL_PROVIDER"):
        get_reasoner(Settings(model_provider="llama"))


def test_openai_reasoner_uses_the_agents_sdk_with_structured_output(monkeypatch) -> None:
    import asyncio

    import agents

    captured: dict = {}

    class FakeResult:
        def final_output_as(self, cls, raise_if_incorrect_type=False):
            return cls(matches=[]) if cls is auditor_mod._Plan else cls(note="n")

    async def fake_run(agent, input, **kw):
        captured["agent"], captured["kw"] = agent, kw
        return FakeResult()

    monkeypatch.setattr(agents.Runner, "run", staticmethod(fake_run))
    reasoner = OpenAIReasoner(Settings(model_provider="openai", openai_api_key="sk-test"))
    out = asyncio.run(reasoner._run("Auditor note", "instr", auditor_mod._Note, "{}"))
    assert out.note == "n" and captured["agent"].output_type is auditor_mod._Note
    assert captured["kw"]["run_config"].tracing_disabled is True
    schema = agents.AgentOutputSchema(auditor_mod._Plan).json_schema()
    assert schema["required"] == ["matches"]


async def test_failed_commit_leaves_one_failed_run(session, monkeypatch) -> None:
    commit = session.commit
    attempts = 0

    async def fail_once():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("could not commit")
        await commit()

    monkeypatch.setattr(session, "commit", fail_once)
    with pytest.raises(RuntimeError, match="could not commit"):
        await _auditor().audit(session, trigger="manual")
    runs = list(await session.scalars(select(AuditEvent).where(
        AuditEvent.investigation_id == "bank-reconciliation",
        AuditEvent.details_json["trigger"].astext == "manual",
    )))
    assert len(runs) == 1
    assert runs[0].details_json["outcome"] == "failed"
    assert runs[0].details_json["finding_count"] is None
