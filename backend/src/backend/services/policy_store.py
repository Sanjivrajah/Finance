"""Policy rules & workspace settings persistence, per-rule counts and the "last month" simulation."""

from __future__ import annotations

import random
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.policy import PolicyConfig, PolicyFacts, RuleSpec, evaluate_policy
from backend.models import DEFAULT_WORKSPACE_ID, Approval, PolicyRule, WorkspaceSettings

# Minutes of owner time each automatically handled item saves (used for the simulation blurb).
MINUTES_SAVED_PER_AUTO_ITEM = 2.1


async def get_workspace(session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID) -> WorkspaceSettings | None:
    return await session.get(WorkspaceSettings, workspace_id)


async def list_rules(session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID) -> list[PolicyRule]:
    stmt = select(PolicyRule).where(PolicyRule.workspace_id == workspace_id).order_by(PolicyRule.order_index)
    return list((await session.execute(stmt)).scalars())


def to_spec(rule: PolicyRule) -> RuleSpec:
    return RuleSpec(
        rule_key=rule.rule_key,
        tier=rule.tier,  # type: ignore[arg-type]
        name=rule.name,
        order_index=rule.order_index,
        params=dict(rule.params_json or {}),
        enabled=rule.enabled,
        id=rule.id,
    )


async def load_rule_specs(session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID) -> list[RuleSpec]:
    return [to_spec(r) for r in await list_rules(session, workspace_id)]


def param_of(specs: list[RuleSpec], rule_key: str, name: str, default: Any) -> Any:
    for spec in specs:
        if spec.rule_key == rule_key:
            return spec.params.get(name, default)
    return default


async def rule_counts_this_month(
    session: AsyncSession, workspace_id: int = DEFAULT_WORKSPACE_ID
) -> dict[int, int]:
    now = datetime.now(timezone.utc)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    stmt = (
        select(Approval.matched_rule_id, func.count())
        .where(
            Approval.workspace_id == workspace_id,
            Approval.created_at >= start,
            Approval.matched_rule_id.is_not(None),
        )
        .group_by(Approval.matched_rule_id)
    )
    return {rule_id: count for rule_id, count in (await session.execute(stmt)).all()}


@lru_cache(maxsize=1)
def last_month_sample() -> tuple[PolicyFacts, ...]:
    """Deterministic stand-in for last month's 462 captured items at Kopi & Co.

    Re-evaluated live against the *current* rules, so toggles and threshold edits change the bar.
    Under the default rules it lands at 412 automatic · 41 waits for you · 9 held back.
    """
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
    return tuple(facts)


def simulate(specs: list[RuleSpec]) -> dict[str, Any]:
    sample = last_month_sample()
    counts = {"green": 0, "amber": 0, "red": 0}
    for facts in sample:
        counts[evaluate_policy(facts, rules=specs).tier] += 1
    total = len(sample)
    hours = counts["green"] * MINUTES_SAVED_PER_AUTO_ITEM / 60
    return {
        "total": total,
        "automatic": counts["green"],
        "waits_for_you": counts["amber"],
        "held_back": counts["red"],
        "automatic_pct": round(counts["green"] / total * 100),
        "waits_for_you_pct": round(counts["amber"] / total * 100),
        "held_back_pct": round(counts["red"] / total * 100),
        "hours_saved": round(hours, 1),
        "summary": f"About {hours:.1f} hours of your time saved, {counts['amber']} quick approvals.",
    }


def default_policy_rows(workspace_id: int = DEFAULT_WORKSPACE_ID) -> list[PolicyRule]:
    from backend.core.policy import default_rules

    return [
        PolicyRule(
            workspace_id=workspace_id,
            order_index=spec.order_index,
            tier=spec.tier,
            name=spec.name,
            rule_key=spec.rule_key,
            params_json=dict(spec.params),
            enabled=True,
        )
        for spec in default_rules(PolicyConfig())
    ]
