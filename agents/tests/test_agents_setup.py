"""Verify OpenAI Agents SDK availability and direct backend connection."""

from __future__ import annotations

import importlib

from backend.core.policy import PolicyFacts
from susunai_agents import AGENT_ROSTER
from susunai_agents.orchestrator import propose_with_policy


def test_openai_agents_sdk_not_shadowed() -> None:
    sdk = importlib.import_module("agents")
    assert hasattr(sdk, "Agent") and hasattr(sdk, "Runner")


def test_five_specialist_agents_registered() -> None:
    keys = [a.key for a in AGENT_ROSTER]
    # Slice 6a adds the Learner (it learns from the owner's decisions; it never acts on the books itself).
    assert keys == ["collector", "auditor", "chaser", "treasury", "voice_cfo", "learner"]


def test_agent_calls_backend_policy_directly() -> None:
    decision = propose_with_policy(
        agent_name="Collector",
        summary="Petronas fuel RM 86.40",
        facts=PolicyFacts(amount_sen=8_640, confidence=0.96),
    )
    assert decision.tier == "green"
    assert decision.rule_key == "confident_and_small"
