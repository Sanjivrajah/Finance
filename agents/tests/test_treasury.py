"""Treasury Sentinel agent (Slice 4): the model may only write the explanation and rank the invoices to chase —
verified against the computed numbers (same amounts, same refs) with a template fallback — plus the idempotent
Heads up, the Orchestrator wiring, and "Send both reminders" going through the Chaser as Amber approvals."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from backend.config import Settings
from backend.core.clock import FrozenClock, set_clock
from backend.models import Approval, AuditEvent, FollowUp
from backend.services import treasury as t
from finance_agents import treasury as agent_mod
from finance_agents.treasury import (
    FakeExplainer,
    OpenAIExplainer,
    TreasuryAgentError,
    TreasurySentinel,
    _ExplainOut,
)

pytestmark = pytest.mark.usefixtures("engine")  # Slice 6c parity gate: python and langgraph engines

TODAY = date(2026, 12, 2)
KL = ZoneInfo("Asia/Kuala_Lumpur")


def _forecast() -> t.Forecast:
    """The seeded story in miniature: payroll on Friday leaves RM 5,000 short; Kedai Maju + Apex close it."""
    as_of = TODAY - timedelta(days=1)
    acct = t.Account("Kopi & Co Sdn Bhd · Maybank Business 5123 4567 8901", "Maybank Business ···8901", 5_300_000, as_of, 10)

    def owed(fid: int, name: str, ref: str, amount: int, avg: int, due_days_ago: int, disputed: bool = False) -> t.ArItem:
        return t.ar_item(today=TODAY, amount_sen=amount, due=TODAY - timedelta(days=due_days_ago), avg=avg, sample=5, counterparty=name,
                         ref=ref, follow_up=FollowUp(id=fid, status="handling"), disputed=disputed)  # fmt: skip

    inp = t.Inputs(
        today=TODAY,
        buffer_sen=3_000_000,
        cash=t.CashPosition(5_300_000, as_of, [acct], {as_of: 5_300_000}, True),
        sales=t.SalesRate(0, 0, 14, TODAY - timedelta(days=14), as_of, 0, []),
        ar=[
            owed(3, "Kedai Maju", "INV-1042", 420_000, 0, 11),
            owed(4, "Apex Trading", "INV-1051", 310_000, 9, 4),
            owed(1, "Cafe Bunga", "INV-0997", 140_000, 6, 32, disputed=True),
        ],
        bills=[],
        commitments=[t.CommitmentSpec(1, "Payroll", "out", 2_800_000, 4, "payroll", "9 staff")],
    )
    return t.build(inp, 30)


GOOD = _ExplainOut(
    explanation=(
        "Payroll on Friday takes RM 28,000.00 out and leaves you with RM 25,000.00, RM 5,000.00 below your RM 30,000.00 buffer. "
        "Apex Trading (INV-1051, RM 3,100.00) and Kedai Maju (INV-1042, RM 4,200.00) owe you RM 7,300.00; if both pay now "
        "your lowest point is RM 32,300.00."
    ),
    chase_order=["INV-1051", "INV-1042"],
)


def test_the_forecast_fixture_is_the_story() -> None:
    fc = _forecast()
    assert (fc.low.balance_sen, fc.shortfall_sen, fc.suggested) == (2_500_000, 500_000, [3, 4])
    assert t.build(fc.inputs, 30, fc.suggested).low_with_fixes.with_fixes_sen == 3_230_000


async def test_fake_explainer_uses_the_deterministic_template() -> None:
    fc = _forecast()
    out = await FakeExplainer().explain(fc, t.template_explanation(fc))
    assert out.by == "template" and out.ranked_ids == [3, 4]
    assert out.text.startswith("Payroll on Friday 4 Dec takes RM 28,000.00 out and leaves you with RM 25,000.00 — RM 5,000.00 below")
    assert "Kedai Maju (INV-1042, RM 4,200.00) and Apex Trading (INV-1051, RM 3,100.00) owe you RM 7,300.00" in out.text
    assert "Cafe Bunga" not in out.text  # disputed: not suggested


async def test_openai_explainer_runs_the_agents_sdk_with_tracing_off(monkeypatch) -> None:
    import agents

    seen: dict = {}

    async def fake_run(agent, input, max_turns, run_config):  # noqa: A002 - mirrors Runner.run
        seen.update(agent=agent, input=input, run_config=run_config)
        return SimpleNamespace(final_output_as=lambda cls, raise_if_incorrect_type=True: GOOD)

    monkeypatch.setattr(agents.Runner, "run", staticmethod(fake_run))
    explainer = OpenAIExplainer(Settings(model_provider="openai", openai_api_key="sk-test", openai_model_default="gpt-test"))
    fc = _forecast()
    out = await explainer.explain(fc, t.template_explanation(fc))
    assert out.by == "openai:gpt-test" and out.text == GOOD.explanation
    assert out.ranked_ids == [4, 3]  # the model may re-rank the same invoices
    assert seen["agent"].output_type is _ExplainOut and seen["agent"].model == "gpt-test"
    assert seen["run_config"].tracing_disabled is True
    assert seen["agent"].model_settings.reasoning.effort == "low"  # short verified task: keep hidden reasoning cheap
    payload = seen["input"][0]["content"][0]["text"]
    assert '"shortfall": "RM 5,000.00"' in payload and '"invoice_ref": "INV-1042"' in payload and "INV-0997" not in payload


@pytest.mark.parametrize(
    ("out", "reason"),
    [
        (_ExplainOut(explanation=GOOD.explanation.replace("RM 5,000.00", "RM 5,500.00"), chase_order=GOOD.chase_order), "unknown amount"),
        (_ExplainOut(explanation=GOOD.explanation, chase_order=["INV-1042"]), "chase order changes the invoices"),
        (_ExplainOut(explanation=GOOD.explanation, chase_order=["INV-1042", "INV-1051", "INV-0997"]), "chase order changes the invoices"),
        (_ExplainOut(explanation=GOOD.explanation + " Also INV-7777 is due.", chase_order=GOOD.chase_order), "unknown invoice ref"),
        (_ExplainOut(explanation="Payroll on Friday leaves you a bit short of your buffer. Chase Kedai Maju and Apex Trading.",
                     chase_order=GOOD.chase_order), "shortfall missing"),  # fmt: skip
        (_ExplainOut(explanation="**Heads up**: " + GOOD.explanation, chase_order=GOOD.chase_order), "placeholder or markdown"),
        (_ExplainOut(explanation="Short.", chase_order=GOOD.chase_order), "length"),
    ],
)
async def test_unverifiable_model_answers_fall_back_to_the_template(monkeypatch, out, reason) -> None:
    async def bad(self, payload):
        return out

    monkeypatch.setattr(OpenAIExplainer, "_run", bad)
    fc = _forecast()
    assert OpenAIExplainer.verify(fc, out).startswith(reason)
    explainer = OpenAIExplainer(Settings(model_provider="openai", openai_api_key="sk-test"))
    got = await explainer.explain(fc, t.template_explanation(fc))
    assert got.text == t.template_explanation(fc) and got.by.startswith("template (model answer rejected") and got.ranked_ids == [3, 4]


def test_rounded_amounts_from_the_facts_are_allowed() -> None:
    fc = _forecast()
    ok = _ExplainOut(explanation="Payroll on Friday leaves you RM 5,000 short of your RM 30,000 buffer. Chase Kedai Maju (INV-1042) "
                                 "and Apex Trading (INV-1051) for RM 7,300.", chase_order=["INV-1042", "INV-1051"])  # fmt: skip
    assert OpenAIExplainer.verify(fc, ok) is None


async def test_model_errors_fall_back_and_are_not_cached(monkeypatch) -> None:
    calls = {"n": 0}

    async def boom(self, payload):
        calls["n"] += 1
        raise RuntimeError("429 rate limited")

    monkeypatch.setattr(OpenAIExplainer, "_run", boom)
    agent_mod.clear_cache()
    sentinel = TreasurySentinel(explainer=OpenAIExplainer(Settings(model_provider="openai", openai_api_key="sk-test")))
    fc = _forecast()
    first = await sentinel.explain(fc)
    assert first.by == "template (model unavailable)" and first.text == t.template_explanation(fc)
    await sentinel.explain(fc)
    assert calls["n"] == 2  # a passing error isn't pinned in the cache


async def test_good_explanations_are_cached_so_toggling_never_waits(monkeypatch) -> None:
    calls = {"n": 0}

    async def good(self, payload):
        calls["n"] += 1
        return GOOD

    monkeypatch.setattr(OpenAIExplainer, "_run", good)
    agent_mod.clear_cache()
    sentinel = TreasurySentinel(explainer=OpenAIExplainer(Settings(model_provider="openai", openai_api_key="sk-test")))
    fc = _forecast()
    toggled = t.build(fc.inputs, 30, [3])  # a different selection, same facts
    assert (await sentinel.explain(fc)).text == (await sentinel.explain(toggled)).text == GOOD.explanation
    assert calls["n"] == 1


def test_openai_mode_without_a_key_refuses_to_start(monkeypatch) -> None:
    monkeypatch.setattr(agent_mod, "get_settings", lambda: Settings(model_provider="openai", openai_api_key=""))
    with pytest.raises(TreasuryAgentError, match="OPENAI_API_KEY"):
        TreasurySentinel.from_settings()


# --------------------------------------------------------------------------------------- on the seeded demo day


@pytest.fixture
async def demo(migrated_db):
    from backend.db import get_session_factory
    from backend.seed import reset_demo

    set_clock(FrozenClock(datetime(2026, 12, 2, 10, 0, tzinfo=KL).astimezone(timezone.utc)))
    async with get_session_factory()() as s:
        await reset_demo(s)
        yield s
    set_clock(None)


async def _heads_ups(session) -> list[AuditEvent]:
    stmt = select(AuditEvent).where(AuditEvent.actor_name == "Treasury Sentinel", AuditEvent.details_json["kind"].astext == "heads_up")
    return list((await session.execute(stmt)).scalars())


async def test_check_is_idempotent_on_the_seed(demo) -> None:
    sentinel = TreasurySentinel(explainer=FakeExplainer())
    seeded = await _heads_ups(demo)
    assert len(seeded) == 1 and seeded[0].details_json["signature"] == "Payroll|2026-12-04"
    assert seeded[0].details_json["shortfall_sen"] == 537_144 and seeded[0].tier == "amber"
    for _ in range(3):
        result = await sentinel.check(demo)
        assert (result.raised, result.cleared, result.signature) == (False, False, "Payroll|2026-12-04")
    assert len(await _heads_ups(demo)) == 1


async def test_orchestrator_runs_the_sentinel_after_the_chaser(demo) -> None:
    from finance_agents.orchestrator import AGENT_ROSTER, Orchestrator

    orch = Orchestrator.from_settings()
    assert orch.treasury is not None and orch.treasury.chaser is orch.chaser
    assert [a.key for a in AGENT_ROSTER][3] == "treasury"
    result = await orch.run_treasury(demo)
    assert result is not None and result.signature == "Payroll|2026-12-04" and not result.raised


async def test_send_gap_reminders_goes_through_the_chaser_as_amber_approvals(demo) -> None:
    from finance_agents.chaser import ChaserAgent, FakeDrafter

    sentinel = TreasurySentinel(explainer=FakeExplainer(), chaser=ChaserAgent(drafter=FakeDrafter()))
    fc = await sentinel.forecast(demo)
    result = await sentinel.send_gap_reminders(demo)
    assert result.sent == fc.suggested and len(result.sent) == 2 and result.skipped == []
    for fid in result.sent:
        fu = await demo.get(FollowUp, fid)
        await demo.refresh(fu)
        assert fu.send_after is not None and fu.status == "handling"  # the 8s Undo window is running
        msgs = list((await demo.execute(select(Approval).where(Approval.follow_up_id == fid, Approval.status == "approved")
                                         .order_by(Approval.id.desc()).limit(1))).scalars())  # fmt: skip
        assert msgs[0].tier == "amber" and msgs[0].payload_json["send_state"] == "scheduled"
    chase = await t.gap_chase_state(demo, await sentinel.forecast(demo))
    assert set(chase.values()) == {"sending"}


async def test_runway_never_waits_for_the_model(monkeypatch) -> None:
    from backend.core.events import event_bus

    async def good(self, payload):
        return GOOD

    monkeypatch.setattr(OpenAIExplainer, "_run", good)
    agent_mod.clear_cache()
    sentinel = TreasurySentinel(explainer=OpenAIExplainer(Settings(model_provider="openai", openai_api_key="sk-test", openai_model_default="m")))
    fc = _forecast()
    first = await sentinel.explain(fc, wait=False)
    assert first.by == "template (pending)" and first.text == t.template_explanation(fc)  # instant: the verified template
    mark = event_bus.recent(1)[0].id if event_bus.recent(1) else 0
    for task in list(agent_mod._INFLIGHT.values()):
        await task
    assert [e.type for e in event_bus.recent(10) if e.id > mark] == ["treasury.explained"]
    later = await sentinel.explain(fc, wait=False)
    assert (later.by, later.text) == ("openai:m", GOOD.explanation)


def test_reasoning_effort_is_only_sent_to_reasoning_models() -> None:
    from finance_agents.models import model_settings, supports_reasoning

    assert Settings().openai_model_default == "gpt-6-luna" and Settings().openai_reasoning_effort == "low"
    luna = model_settings(Settings(openai_model_default="gpt-6-luna", openai_reasoning_effort="none"))
    assert luna.reasoning is not None and luna.reasoning.effort == "none"
    for old in ("gpt-4.1-mini", "gpt-4o-mini"):
        assert not supports_reasoning(old) and model_settings(Settings(openai_model_default=old)).reasoning is None
    assert model_settings(Settings(openai_model_default="gpt-6-luna", openai_reasoning_effort="")).reasoning is None
    assert model_settings(Settings(openai_model_default="gpt-6-luna", openai_reasoning_effort="turbo")).reasoning is None
