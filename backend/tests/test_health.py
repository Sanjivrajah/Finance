"""Slice 0 smoke tests for FastAPI routes and PolicyGate."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.core.events import EventBus
from backend.core.policy import PolicyFacts, evaluate_policy


def test_health_and_workspace_endpoints() -> None:
    client = TestClient(create_app())

    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["app"] == "SusunAI"
    assert body["model_provider"] == "fake"

    ws = client.get("/api/workspace")
    assert ws.status_code == 200
    ws_body = ws.json()
    assert ws_body["workspace_name"] == "Kopi & Co Sdn Bhd"
    assert ws_body["currency"] == "MYR"
    assert ws_body["safety_buffer_sen"] == 3_000_000
    assert "Voice CFO" in ws_body["active_agents"]


def test_policy_gate_six_rules() -> None:
    # Red: duplicate
    d1 = evaluate_policy(PolicyFacts(amount_sen=388_000, is_duplicate=True))
    assert d1.tier == "red"
    assert d1.rule_key == "possible_duplicate"

    # Red: 3-way mismatch > RM 1
    d2 = evaluate_policy(PolicyFacts(amount_sen=142_000, three_way_diff_sen=22_000))
    assert d2.tier == "red"
    assert d2.rule_key == "three_way_mismatch"

    # Amber: outbound message even if small
    d3 = evaluate_policy(PolicyFacts(amount_sen=5_000, confidence=0.99, is_external_message=True))
    assert d3.tier == "amber"
    assert d3.rule_key == "talking_to_outsiders"

    # Amber: big amount (> RM 2,000)
    d4 = evaluate_policy(PolicyFacts(amount_sen=265_000, confidence=0.98))
    assert d4.tier == "amber"
    assert d4.rule_key == "big_amounts"

    # Amber: price creep (> 10%)
    d5 = evaluate_policy(PolicyFacts(amount_sen=142_000, unit_price_variance_pct=18.0))
    assert d5.tier == "amber"
    assert d5.rule_key == "price_creep"

    # Green: confident (>= 92%) & small (< RM 200)
    d6 = evaluate_policy(PolicyFacts(amount_sen=8_640, confidence=0.96))
    assert d6.tier == "green"
    assert d6.rule_key == "confident_and_small"

    # Fallback: medium amount / lower confidence -> amber (never green)
    d7 = evaluate_policy(PolicyFacts(amount_sen=14_850, confidence=0.72))
    assert d7.tier == "amber"
    assert d7.rule_key == "fallback"


def test_event_bus_publishes_and_buffers() -> None:
    bus = EventBus(max_history=5)
    ev = bus.publish("agent.step", agent="Collector", summary="Read Mydin receipt", tier="amber")
    assert ev.id == 1
    assert len(bus.recent()) == 1
    assert bus.recent()[0].agent == "Collector"


@pytest.mark.db
async def test_agents_graph_describes_both_graphs_on_either_engine(engine: str, client) -> None:
    """Slice 6c: GET /api/agents/graph — Mermaid + nodes / edges for Mission Control's "How Susun AI works"."""
    assert (await client.get("/api/health")).json()["orchestrator_engine"] == engine
    body = (await client.get("/api/agents/graph")).json()
    assert body["engine"] == engine
    assert body["checkpointer"] == ("memory" if engine == "langgraph" else None)
    assert body["waiting_for_owner"] == 2  # the seed's drafts waiting for your OK (Kedai Maju, Cafe Bunga)
    graphs = {g["key"]: g for g in body["graphs"]}
    assert set(graphs) == {"capture", "follow_up"}
    assert [n["id"] for n in graphs["capture"]["nodes"] if not n["id"].startswith("__")] == ["collect", "audit", "chase", "treasury"]
    owner = next(n for n in graphs["follow_up"]["nodes"] if n["interrupt"])
    assert (owner["id"], owner["label"]) == ("wait_for_owner", "Your OK")
    assert graphs["follow_up"]["mermaid"].startswith("---") and "wait_for_owner -.-> schedule_send" in graphs["follow_up"]["mermaid"]
