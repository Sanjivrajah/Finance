"""Slice 6c — the Finance Controller as LangGraph graphs: the capture graph's route and live node pulses, the
follow-up graph's ``interrupt()`` for the owner's OK (approve → Undo window, reject → 2-day pause, undo → waits
again), resuming from a Postgres checkpoint after a "restart", and a broken checkpoint store never losing a decision.
The shared orchestrator / Chaser / Telegram / voice tests run on both engines through the ``engine`` fixture."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select

from backend.config import get_settings
from backend.core import clock
from backend.core.events import event_bus
from backend.models import Approval, FollowUp
from backend.services import approvals as approvals_svc
from backend.services import chaser as svc
from backend.testing import ledger_pdf, use_engine
from finance_agents.chaser import ChaserAgent, FakeDrafter
from finance_agents.graphs import checkpoint, describe
from finance_agents.graphs import follow_up as fg
from finance_agents.orchestrator import Orchestrator


@pytest.fixture
def graph_engine():
    with use_engine("langgraph"):
        yield


async def _fu(session, name: str) -> FollowUp:
    return (await session.execute(select(FollowUp).where(FollowUp.counterparty_name == name))).scalar_one()


async def _state(fu_id: int):
    return await fg.follow_up_graph().aget_state({"configurable": {"thread_id": fg.thread_id(fu_id)}})


def _drain(queue: asyncio.Queue) -> list:
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


async def _decide(session, approval_id: int, decision: str = "approve") -> Approval:
    return await approvals_svc.decide(
        session, approval_id, approvals_svc.DecideInput(decision=decision, decided_via="telegram", reason=None if decision == "approve" else "Not now")
    )  # fmt: skip


# ------------------------------------------------------------------------------------------------ shape


def test_both_graphs_are_described_with_mermaid_and_the_owner_interrupt(graph_engine) -> None:
    out = describe()
    assert out["engine"] == "langgraph" and out["checkpointer"] == "memory"
    capture, follow = out["graphs"]
    assert [n["id"] for n in capture["nodes"]] == ["__start__", "collect", "audit", "chase", "treasury", "__end__"]
    assert {(e["source"], e["target"]) for e in capture["edges"]} >= {("collect", "audit"), ("collect", "__end__"), ("treasury", "__end__")}
    waits = [n for n in follow["nodes"] if n["interrupt"]]
    assert [(n["id"], n["agent"]) for n in waits] == [("wait_for_owner", "You")]
    assert {("wait_for_owner", "schedule_send"), ("wait_for_owner", "pause")} <= {(e["source"], e["target"]) for e in follow["edges"]}
    assert "wait_for_owner" in follow["mermaid"] and "collect -.-> audit" in capture["mermaid"]
    assert "label =" not in follow["mermaid"]  # UI labels stay out of the Mermaid text


def test_engine_setting_is_normalised(monkeypatch) -> None:
    for raw, expected in (("LangGraph", "langgraph"), ("python", "python"), ("nonsense", "python")):
        monkeypatch.setenv("ORCHESTRATOR_ENGINE", raw)
        get_settings.cache_clear()
        assert get_settings().engine == expected
    get_settings.cache_clear()


def test_checkpoint_dsn_adapts_supabase_tls_for_psycopg() -> None:
    from psycopg.conninfo import conninfo_to_dict

    dsn = checkpoint.postgres_dsn(
        "postgresql+asyncpg://finance:p%40ss@pooler.example:5432/postgres?ssl=require&application_name=finance%20agent"
    )
    settings = conninfo_to_dict(dsn)
    assert settings["sslmode"] == "require"
    assert settings["application_name"] == "finance agent"
    assert settings["password"] == "p@ss"


def test_checkpoint_dsn_preserves_explicit_sslmode() -> None:
    dsn = "postgresql://finance@localhost/postgres?sslmode=verify-full"
    assert checkpoint.postgres_dsn(dsn) == dsn
    assert checkpoint.postgres_dsn(f"{dsn}&ssl=require") == dsn


# ------------------------------------------------------------------------------------------------ capture graph


async def test_capture_graph_runs_every_node_and_pulses_them_live(session, graph_engine) -> None:
    queue = event_bus.subscribe()
    try:
        name, data, media = ledger_pdf("lim_chong")
        run = await Orchestrator.from_settings().capture_file(
            session, data=data, filename=name, media_type=media, channel="telegram", sender="Aisyah (Telegram)",
            reply_from={"who": "Aisyah", "chat_id": "200002", "channel": "telegram"},
        )  # fmt: skip
        pulses = [e for e in _drain(queue) if e.type == "agent.step" and e.data.get("graph") == "capture"]
    finally:
        event_bus.unsubscribe(queue)
    assert run.audit is not None and run.audit.merged == 1 and [fu.counterparty_name for fu in run.resolved] == ["Lim Chong Hardware"]
    assert [p.data["node"] for p in pulses] == ["collect", "audit", "chase", "treasury"]
    assert pulses[1].data["record_code"] == run.outcome.transaction.record_code
    assert all(p.id not in {e.id for e in event_bus.recent(100)} for p in pulses)  # live-only: not replayed


async def test_a_refused_upload_ends_the_capture_graph_with_the_same_error(session, graph_engine) -> None:
    from backend.testing import sample_pdf
    from finance_agents.extraction import NotAFinancialDocument

    _name, data, media = sample_pdf("speedmart")
    queue = event_bus.subscribe()
    try:
        with pytest.raises(NotAFinancialDocument):
            await Orchestrator.from_settings().capture_file(session, data=data, filename="team-selfie.pdf", media_type=media)
        nodes = [e.data["node"] for e in _drain(queue) if e.type == "agent.step" and e.data.get("graph") == "capture"]
    finally:
        event_bus.unsubscribe(queue)
    assert nodes == ["collect"]  # route → END: no audit, chase or treasury


# ------------------------------------------------------------------------------------------------ follow-up graph


async def test_a_nudge_pauses_at_wait_for_owner_and_approval_resumes_into_the_undo_window(session, graph_engine) -> None:
    apex = await _fu(session, "Apex Trading")
    approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)
    assert await fg.waiting_for(apex.id) == approval.id
    state = await _state(apex.id)
    assert state.values == {"follow_up_id": apex.id, "approval_id": approval.id, "tier": "amber", "decision": None, "decided_via": None}
    assert state.tasks[0].interrupts[0].value == {"follow_up_id": apex.id, "approval_id": approval.id, "tier": "amber"}

    await _decide(session, approval.id)
    await session.commit()
    state = await _state(apex.id)
    assert state.next == () and (state.values["decision"], state.values["decided_via"]) == ("approved", "telegram")
    await session.refresh(apex)
    await session.refresh(approval)
    assert apex.send_after is not None and apex.status == "handling"
    assert (approval.payload_json["send_state"], approval.payload_json["decided_via"]) == ("scheduled", "telegram")


async def test_not_now_resumes_into_the_two_day_pause(session, graph_engine) -> None:
    apex = await _fu(session, "Apex Trading")
    approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)
    await _decide(session, approval.id, "reject")
    await session.commit()
    assert (await _state(apex.id)).values["decision"] == "rejected"
    await session.refresh(apex)
    assert apex.send_after is None and apex.draft_json is None
    assert apex.next_nudge_at - clock.now() > timedelta(days=1, hours=23)


async def test_undo_puts_the_thread_back_at_wait_for_owner(session, graph_engine) -> None:
    apex = await _fu(session, "Apex Trading")
    approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)
    await _decide(session, approval.id)
    await svc.undo_send(session, apex.id)
    await session.commit()
    assert await fg.waiting_for(apex.id) == approval.id  # the same draft waits for you again
    await _decide(session, approval.id)
    await session.commit()
    await session.refresh(apex)
    assert apex.send_after is not None and await fg.waiting_for(apex.id) is None


async def test_a_seeded_draft_without_a_thread_is_adopted_when_you_decide(session, graph_engine) -> None:
    kedai = await _fu(session, "Kedai Maju")
    pending = await svc.pending_approval(session, kedai)
    assert pending is not None and await fg.waiting_for(kedai.id) is None  # written by the seed, before any graph ran
    await _decide(session, pending.id)
    await session.commit()
    state = await _state(kedai.id)
    assert (state.values["approval_id"], state.values["decision"], state.next) == (pending.id, "approved", ())
    await session.refresh(kedai)
    assert kedai.send_after is not None


async def test_python_engine_never_touches_the_graph(session) -> None:
    with use_engine("python"):
        apex = await _fu(session, "Apex Trading")
        approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)
        await _decide(session, approval.id)
        await session.commit()
        assert (await _state(apex.id)).values == {}
        await session.refresh(apex)
        assert apex.send_after is not None


class _BrokenSaver(InMemorySaver):
    async def aput(self, *args, **kwargs):  # type: ignore[override]
        raise ConnectionError("checkpoint store is down")

    async def aget_tuple(self, config):  # type: ignore[override]
        raise ConnectionError("checkpoint store is down")


async def test_a_broken_checkpoint_store_never_loses_a_draft_or_a_decision(session, graph_engine) -> None:
    checkpoint.set_checkpointer(_BrokenSaver(), "broken")
    try:
        apex = await _fu(session, "Apex Trading")
        approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)  # drafted anyway
        assert approval.status == "pending" and approval.follow_up_id == apex.id
        await _decide(session, approval.id)  # applied directly
        await session.commit()
        await session.refresh(apex)
        assert apex.send_after is not None
    finally:
        checkpoint.reset_checkpointer()


async def test_a_domain_error_inside_the_graph_is_raised_like_the_python_engine(session, graph_engine) -> None:
    kedai = await _fu(session, "Kedai Maju")  # the seed already left a draft waiting for you
    with pytest.raises(svc.ChaserError, match="already waiting"):
        await ChaserAgent(drafter=FakeDrafter()).nudge(session, kedai.id)


async def test_the_pause_survives_a_restart_in_the_postgres_checkpointer(session, graph_engine) -> None:
    url = get_settings().database_url
    await session.commit()  # setup() builds indexes CONCURRENTLY: no transaction of ours may be left open
    await checkpoint.open_postgres(url)
    try:
        apex = await _fu(session, "Apex Trading")
        await checkpoint.get_checkpointer().adelete_thread(fg.thread_id(apex.id))  # earlier runs share this test DB
        approval = await ChaserAgent(drafter=FakeDrafter()).nudge(session, apex.id)
        assert await fg.waiting_for(apex.id) == approval.id
        assert checkpoint.kind() == "postgres"
    finally:
        await checkpoint.close()  # "restart": the pool, saver and compiled graph are gone

    await checkpoint.open_postgres(url)
    try:
        assert await fg.waiting_for(apex.id) == approval.id  # read back from Postgres
        spied: list[dict] = []
        real_invoke = fg.follow_up_graph().ainvoke

        async def spy(inp, *args, **kwargs):
            spied.append({"resume": not isinstance(inp, dict)})
            return await real_invoke(inp, *args, **kwargs)

        fg.follow_up_graph().ainvoke = spy  # type: ignore[method-assign]
        await _decide(session, approval.id)
        await session.commit()
        assert spied == [{"resume": True}]  # resumed from the checkpoint, not adopted into a new cycle
        state = await _state(apex.id)
        assert (state.values["decision"], state.next) == ("approved", ())
        await session.refresh(apex)
        assert apex.send_after is not None
    finally:
        await checkpoint.close()
