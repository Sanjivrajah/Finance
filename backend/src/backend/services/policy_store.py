"""Policy rules & workspace settings persistence, per-rule counts and the "last month" simulation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.policy import PolicyConfig, PolicyFacts, RuleSpec, evaluate_policy
from backend.models import Approval, PolicyRule, WorkspaceSettings

# Minutes of owner time each automatically handled item saves (used for the simulation blurb).
MINUTES_SAVED_PER_AUTO_ITEM = 2.1


async def get_workspace(session: AsyncSession, workspace_id: int | None = None) -> WorkspaceSettings | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    return await session.get(WorkspaceSettings, workspace_id)


async def list_rules(session: AsyncSession, workspace_id: int | None = None) -> list[PolicyRule]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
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


async def load_rule_specs(session: AsyncSession, workspace_id: int | None = None) -> list[RuleSpec]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    return [to_spec(r) for r in await list_rules(session, workspace_id)]


def param_of(specs: list[RuleSpec], rule_key: str, name: str, default: Any) -> Any:
    for spec in specs:
        if spec.rule_key == rule_key:
            return spec.params.get(name, default)
    return default


async def rule_counts_this_month(
    session: AsyncSession, workspace_id: int | None = None
) -> dict[int, int]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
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


async def workspace_owner(session: AsyncSession) -> str:
    workspace = await get_workspace(session)
    if workspace is None:
        raise ValueError("Workspace is not initialized")
    return workspace.owner_name


async def simulate_history(session: AsyncSession, specs: list[RuleSpec]) -> dict[str, Any]:
    statement = select(Approval.payload_json["facts"], Approval.payload_json["alternatives_sen"], Approval.action_type).where(
        Approval.workspace_id == current_workspace(),
        Approval.payload_json.has_key("facts"),
    )
    sample = []
    for facts, alternatives, action_type in await session.execute(statement):
        if isinstance(facts, dict):
            # Older approvals kept candidate totals and message type outside the gate facts.
            facts.setdefault("requires_owner_input", bool(alternatives) or action_type == "send_reminder")
            sample.append(PolicyFacts.from_dict(facts))
    return simulate(specs, sample)


def simulate(specs: list[RuleSpec], sample: list[PolicyFacts]) -> dict[str, Any]:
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
        "automatic_pct": round(counts["green"] / total * 100) if total else 0,
        "waits_for_you_pct": round(counts["amber"] / total * 100) if total else 0,
        "held_back_pct": round(counts["red"] / total * 100) if total else 0,
        "hours_saved": round(hours, 1),
        "summary": f"About {hours:.1f} hours of your time saved, {counts['amber']} quick approvals.",
    }


def default_policy_rows(workspace_id: int | None = None) -> list[PolicyRule]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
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
