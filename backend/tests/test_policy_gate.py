"""Pure Policy Gate tests: ordered DB-style rules, toggles, thresholds and validation."""

from __future__ import annotations

import random

import pytest

from backend.core.policy import PolicyFacts, RuleSpec, default_rules, evaluate_policy, validate_rule_params
from backend.services.policy_store import simulate


def _with(rules: list[RuleSpec], key: str, **changes) -> list[RuleSpec]:
    out = []
    for r in rules:
        if r.rule_key == key:
            params = {**r.params, **changes.pop("params", {})}
            r = RuleSpec(r.rule_key, r.tier, r.name, changes.get("order_index", r.order_index), params, changes.get("enabled", r.enabled), r.id)
        out.append(r)
    return out


def test_six_default_rules_in_plan_order() -> None:
    keys = [r.rule_key for r in default_rules()]
    assert keys == [
        "possible_duplicate",
        "three_way_mismatch",
        "big_amounts",
        "talking_to_outsiders",
        "price_creep",
        "confident_and_small",
    ]
    assert [r.tier for r in default_rules()] == ["red", "red", "amber", "amber", "amber", "green"]


def test_first_matching_rule_wins_and_reports_rule_number() -> None:
    # Duplicate AND big: red duplicate must win because it runs first.
    d = evaluate_policy(PolicyFacts(amount_sen=388_000, is_duplicate=True, confidence=0.99))
    assert (d.tier, d.rule_key, d.order_index, d.approval_status) == ("red", "possible_duplicate", 1, "blocked")

    d = evaluate_policy(PolicyFacts(amount_sen=265_000, confidence=0.96))
    assert (d.tier, d.rule_key, d.order_index) == ("amber", "big_amounts", 3)
    assert "RM 2,650.00" in d.reason and "RM 2,000 cap" in d.reason


def test_boundaries_are_exact() -> None:
    # "over RM 2,000" → exactly RM 2,000 is not big; "under RM 200" → exactly RM 200 is not small
    assert evaluate_policy(PolicyFacts(amount_sen=200_000, confidence=0.99)).rule_key == "fallback"
    assert evaluate_policy(PolicyFacts(amount_sen=200_001, confidence=0.99)).rule_key == "big_amounts"
    assert evaluate_policy(PolicyFacts(amount_sen=19_999, confidence=0.92)).tier == "green"
    assert evaluate_policy(PolicyFacts(amount_sen=20_000, confidence=0.99)).tier == "amber"
    assert evaluate_policy(PolicyFacts(amount_sen=5_000, confidence=0.9199)).tier == "amber"
    # 3-way diff exactly RM 1 is tolerated, RM 1.01 is not
    assert evaluate_policy(PolicyFacts(amount_sen=5_000, confidence=0.99, three_way_diff_sen=100)).tier == "green"
    assert evaluate_policy(PolicyFacts(amount_sen=5_000, three_way_diff_sen=101)).rule_key == "three_way_mismatch"


def test_disabled_rule_is_skipped() -> None:
    rules = _with(default_rules(), "possible_duplicate", enabled=False)
    d = evaluate_policy(PolicyFacts(amount_sen=8_000, confidence=0.97, is_duplicate=True), rules=rules)
    assert d.tier == "green"  # falls through to confident & small


def test_threshold_edits_change_outcome() -> None:
    rules = _with(default_rules(), "big_amounts", params={"over_sen": 500_000})
    assert evaluate_policy(PolicyFacts(amount_sen=265_000, confidence=0.96), rules=rules).rule_key == "fallback"
    rules = _with(default_rules(), "confident_and_small", params={"max_amount_sen": 300_000, "min_confidence": 0.95})
    rules = _with(rules, "big_amounts", enabled=False)
    assert evaluate_policy(PolicyFacts(amount_sen=265_000, confidence=0.96), rules=rules).tier == "green"
    assert evaluate_policy(PolicyFacts(amount_sen=265_000, confidence=0.94), rules=rules).tier == "amber"


def test_rule_order_is_respected() -> None:
    # Move confident & small to the top: a small duplicate would now auto-post (owner's choice).
    rules = _with(default_rules(), "confident_and_small", order_index=0)
    d = evaluate_policy(PolicyFacts(amount_sen=5_000, confidence=0.99, is_duplicate=True), rules=rules)
    assert d.rule_key == "confident_and_small"


def test_fallback_is_amber_never_green() -> None:
    all_off = [RuleSpec(r.rule_key, r.tier, r.name, r.order_index, r.params, False) for r in default_rules()]
    d = evaluate_policy(PolicyFacts(amount_sen=100, confidence=1.0), rules=all_off)
    assert (d.tier, d.rule_key, d.rule_id) == ("amber", "fallback", None)


def test_validate_rule_params() -> None:
    assert validate_rule_params("big_amounts", {"over_sen": "300000"}) == {"over_sen": 300_000}
    assert validate_rule_params("confident_and_small", {"min_confidence": 0.95}) == {"min_confidence": 0.95}
    with pytest.raises(ValueError):
        validate_rule_params("big_amounts", {"over_sen": -1})
    with pytest.raises(ValueError):
        validate_rule_params("big_amounts", {"pct": 10})
    with pytest.raises(ValueError):
        validate_rule_params("confident_and_small", {"min_confidence": 1.5})
    with pytest.raises(ValueError):
        validate_rule_params("price_creep", {"pct": True})
    with pytest.raises(ValueError):
        validate_rule_params("nope", {})


def test_simulation_uses_only_supplied_facts() -> None:
    assert simulate(default_rules(), [])["total"] == 0
    facts = [PolicyFacts(amount_sen=1200, is_duplicate=True)]
    assert simulate(default_rules(), facts)["held_back"] == 1
    assert simulate(_with(default_rules(), "possible_duplicate", enabled=False), facts)["automatic"] == 1


def test_external_message_cannot_match_small_receipt_rule() -> None:
    rules = _with(default_rules(), "talking_to_outsiders", enabled=False)
    facts = PolicyFacts(amount_sen=4_890, confidence=0.99, is_external_message=True)
    decision = evaluate_policy(facts, rules=rules)
    assert (decision.tier, decision.rule_key) == ("amber", "fallback")
    assert simulate(rules, [facts])["waits_for_you"] == 1


def last_month_sample() -> list[PolicyFacts]:
    """Synthetic historical captures for the rule simulation regression."""
    rng = random.Random(20261101)
    facts: list[PolicyFacts] = []
    # 6 duplicates + 3 three-way mismatches (held back)
    facts += [PolicyFacts(amount_sen=rng.randint(30_000, 450_000), confidence=0.95, is_duplicate=True) for _ in range(6)]
    facts += [
        PolicyFacts(amount_sen=rng.randint(80_000, 300_000), confidence=0.94, three_way_diff_sen=rng.randint(500, 30_000))
        for _ in range(3)
    ]
    # 14 big amounts, 12 outbound messages, 4 price creep, 11 fallback (waits for you)
    facts += [PolicyFacts(amount_sen=rng.randint(205_000, 900_000), confidence=0.96) for _ in range(14)]
    facts += [
        PolicyFacts(amount_sen=rng.randint(50_000, 450_000), confidence=0.99, is_external_message=True) for _ in range(12)
    ]
    facts += [
        PolicyFacts(amount_sen=rng.randint(30_000, 190_000), confidence=0.95, unit_price_variance_pct=rng.uniform(11, 25))
        for _ in range(4)
    ]
    facts += [PolicyFacts(amount_sen=rng.randint(20_000, 60_000), confidence=0.97) for _ in range(6)]
    facts += [PolicyFacts(amount_sen=rng.randint(1_500, 18_000), confidence=rng.uniform(0.55, 0.88)) for _ in range(5)]
    # 412 confident & small receipts (automatic)
    facts += [PolicyFacts(amount_sen=rng.randint(450, 19_900), confidence=rng.uniform(0.92, 0.995)) for _ in range(412)]
    return facts


def test_last_month_simulation_matches_mockup_and_reacts_to_rules() -> None:
    sample = last_month_sample()
    assert len(sample) == 462
    sim = simulate(default_rules(), sample)
    assert (sim["automatic"], sim["waits_for_you"], sim["held_back"]) == (412, 41, 9)
    assert (sim["automatic_pct"], sim["waits_for_you_pct"], sim["held_back_pct"]) == (89, 9, 2)
    assert sim["summary"] == "About 14.4 hours of your time saved, 41 quick approvals."

    no_dupes = simulate(_with(default_rules(), "possible_duplicate", enabled=False), sample)
    assert no_dupes["held_back"] == 3
