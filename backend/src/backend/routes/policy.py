"""Policy rules, workspace settings (cash safety buffer) and the "last month" simulation."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.policy import validate_rule_params
from backend.db import get_session
from backend.models import PolicyRule, WorkspaceSettings
from backend.routes.agent_deps import treasury_check
from backend.services import policy_store
from backend.services.audit import commit_and_publish, record_step

router = APIRouter(tags=["policy"])


def rule_view(rule: PolicyRule, this_month: int) -> dict[str, Any]:
    return {
        "id": rule.id,
        "order_index": rule.order_index,
        "tier": rule.tier,
        "name": rule.name,
        "rule_key": rule.rule_key,
        "params": rule.params_json,
        "enabled": rule.enabled,
        "this_month": this_month,
    }


def settings_view(ws: WorkspaceSettings) -> dict[str, Any]:
    return {
        "company_name": ws.company_name,
        "owner_name": ws.owner_name,
        "safety_buffer_sen": ws.safety_buffer_sen,
        "telegram_chat_id": ws.telegram_chat_id,
    }


async def _workspace_or_404(session: AsyncSession) -> WorkspaceSettings:
    ws = await policy_store.get_workspace(session)
    if ws is None:
        raise HTTPException(status_code=404, detail="Workspace unavailable. Run migrations and restart the API.")
    return ws


@router.get("/policy/rules")
async def get_rules(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    ws = await _workspace_or_404(session)
    rules = await policy_store.list_rules(session)
    counts = await policy_store.rule_counts_this_month(session)
    specs = [policy_store.to_spec(r) for r in rules]
    return {
        "rules": [rule_view(r, counts.get(r.id, 0)) for r in rules],
        "fallback": {"tier": "amber", "label": "Anything else", "outcome": "Wait for owner"},
        "simulation": await policy_store.simulate_history(session, specs),
        "settings": settings_view(ws),
    }


@router.get("/policy/simulation")
async def get_simulation(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await policy_store.simulate_history(session, await policy_store.load_rule_specs(session))


class RuleUpdate(BaseModel):
    enabled: bool | None = None
    params: dict[str, Any] | None = None


def _describe_params(params: dict[str, Any]) -> str:
    parts = []
    for key, value in params.items():
        if key.endswith("_sen"):
            parts.append(f"{key.removesuffix('_sen').replace('_', ' ')} RM {value / 100:,.2f}")
        elif key == "min_confidence":
            parts.append(f"confidence {value:.0%}")
        elif key == "pct":
            parts.append(f"{value:g}%")
        else:
            parts.append(f"{key.replace('_', ' ')} {value}")
    return ", ".join(parts)


@router.put("/policy/rules/{rule_id}")
async def update_rule(rule_id: int, body: RuleUpdate, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rule = await session.get(PolicyRule, rule_id)
    if rule is None or rule.workspace_id != current_workspace():
        raise HTTPException(status_code=404, detail="Rule not found")
    if body.enabled is None and not body.params:
        raise HTTPException(status_code=400, detail="Nothing to update")

    changes: list[str] = []
    before = {"enabled": rule.enabled, "params": dict(rule.params_json)}
    if body.params:
        try:
            clean = validate_rule_params(rule.rule_key, body.params)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        rule.params_json = {**rule.params_json, **clean}
        changes.append(f"set {_describe_params(clean)}")
    if body.enabled is not None and body.enabled != rule.enabled:
        rule.enabled = body.enabled
        changes.append("turned it on" if body.enabled else "turned it off")

    await record_step(
        session,
        actor_type="human",
        actor_name=await policy_store.workspace_owner(session),
        step_title=f"You changed rule #{rule.order_index} {rule.name}",
        summary=("You " + " and ".join(changes) + ".") if changes else "No change.",
        details={"rule_id": rule.id, "before": before, "after": {"enabled": rule.enabled, "params": rule.params_json}},
        tier=rule.tier,
    )
    await commit_and_publish(session)
    counts = await policy_store.rule_counts_this_month(session)
    return {
        "rule": rule_view(rule, counts.get(rule.id, 0)),
        "simulation": await policy_store.simulate_history(session, await policy_store.load_rule_specs(session)),
    }


class SettingsUpdate(BaseModel):
    safety_buffer_sen: int | None = Field(default=None, ge=0, le=10_000_000_000)
    company_name: str | None = Field(default=None, min_length=1, max_length=200)
    owner_name: str | None = Field(default=None, min_length=1, max_length=120)
    # Slice 3: the owner's Telegram chat (only this chat and allow-listed staff chats may talk to the bot)
    telegram_chat_id: str | None = Field(default=None, pattern=r"^-?\d{3,20}$")


@router.put("/workspace/settings")
async def update_settings(
    body: SettingsUpdate, background: BackgroundTasks, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    ws = await _workspace_or_404(session)
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing to update")
    before = settings_view(ws)
    for key, value in changes.items():
        setattr(ws, key, value)
    summary = (
        f"Cash safety buffer is now RM {ws.safety_buffer_sen / 100:,.0f}."
        if "safety_buffer_sen" in changes
        else "Workspace details updated."
    )
    await record_step(
        session,
        actor_type="human",
        actor_name=ws.owner_name,
        step_title="You changed workspace settings",
        summary=summary,
        details={"before": before, "after": settings_view(ws)},
    )
    await commit_and_publish(session)
    if "safety_buffer_sen" in changes:
        background.add_task(treasury_check)  # a new buffer can open (or close) a cash gap
    return settings_view(ws)
