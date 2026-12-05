"""Approvals queue endpoints (list / inspect / decide / batch-approve)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import get_session
from backend.routes.agent_deps import learner_run, treasury_check
from backend.services import approvals as svc
from backend.services.audit import commit_and_publish, discard_pending

from backend.services.policy_store import workspace_owner

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("")
async def list_approvals(
    tab: Literal["all", "needs_approval", "blocked", "auto_posted"] = "all",
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    rows = await svc.list_approvals(session, tab=tab, search=q)
    return {"items": [svc.approval_view(*row) for row in rows], "counts": await svc.counts(session)}


@router.get("/{approval_id}")
async def get_approval(approval_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    row = await svc.get_approval_row(session, approval_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Approval not found")
    return svc.approval_view(*row)


class DecideBody(BaseModel):
    decision: Literal["approve", "edit_approve", "pick_amount", "reject", "override"]
    reason: str | None = Field(default=None, max_length=500)
    edits: dict[str, Any] | None = None
    amount_sen: int | None = Field(default=None, gt=0)
    draft: dict[str, str] | None = None


@router.post("/{approval_id}/decide")
async def decide(
    approval_id: int, body: DecideBody, background: BackgroundTasks, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    try:
        await svc.decide(
            session,
            approval_id,
            svc.DecideInput(decided_by=await workspace_owner(session), decision=body.decision, reason=body.reason, edits=body.edits, amount_sen=body.amount_sen, draft=body.draft),
        )
        await commit_and_publish(session)
    except svc.DecisionError as exc:
        discard_pending(session)
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    background.add_task(treasury_check)  # an approved / rejected bill changes what's going out
    background.add_task(learner_run)  # Slice 6a: learn from what the owner just corrected
    row = await svc.get_approval_row(session, approval_id)
    assert row is not None
    return {"approval": svc.approval_view(*row), "counts": await svc.counts(session)}


class BatchBody(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=200)


@router.post("/batch-approve")
async def batch_approve(body: BatchBody, background: BackgroundTasks, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    result = await svc.batch_approve(session, body.ids, decided_by=await workspace_owner(session))
    await commit_and_publish(session)
    background.add_task(learner_run)
    return {**result, "counts": await svc.counts(session)}
