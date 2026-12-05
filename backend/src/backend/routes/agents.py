"""How let jer works (Slice 6c): the finance controller's graphs, for Mission Control."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.db import get_session
from backend.models import Approval
from backend.routes.agent_deps import describe_graphs
from backend.services.chaser import MESSAGE_ACTIONS

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("/graph")
async def graph(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Both graphs — the capture graph and the follow-up graph — as Mermaid (``draw_mermaid``) plus nodes and edges.
    ``engine`` says which one is running (``python`` = the same steps as a hard-coded chain). ``waiting_for_owner``
    is how many drafted messages are paused for your OK right now."""
    waiting = (
        await session.execute(
            select(func.count())
            .select_from(Approval)
            .where(
                Approval.workspace_id == current_workspace(),
                Approval.action_type.in_(MESSAGE_ACTIONS),
                Approval.status.in_(("pending", "blocked")),
            )
        )
    ).scalar_one()
    return {**describe_graphs(), "waiting_for_owner": int(waiting)}
