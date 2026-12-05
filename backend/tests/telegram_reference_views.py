"""Activity feed view for Telegram tests until the dashboard API is mounted.
"""

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import get_session
from backend.models import DEFAULT_WORKSPACE_ID, AuditEvent

router = APIRouter()


def activity_view(ev: AuditEvent) -> dict[str, Any]:
    return {
        "id": ev.id,
        "at": ev.created_at.isoformat() if ev.created_at else None,
        "actor_type": ev.actor_type,
        "actor_name": ev.actor_name,
        "step_title": ev.step_title,
        "summary": ev.summary,
        "tier": ev.tier,
        "record_code": ev.record_code,
    }


# Voice transcript lines are kept on the audit trail (and in GET /api/voice/session/{id}) but would drown the feed.
NOT_A_TRANSCRIPT_LINE = AuditEvent.details_json["kind"].astext.is_distinct_from("voice_line")


async def activity(session: AsyncSession, *, limit: int = 40, workspace_id: int = DEFAULT_WORKSPACE_ID) -> list[dict[str, Any]]:
    stmt = (
        select(AuditEvent)
        .where(AuditEvent.workspace_id == workspace_id, NOT_A_TRANSCRIPT_LINE)
        .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
        .limit(limit)
    )
    return [activity_view(ev) for ev in (await session.execute(stmt)).scalars()]


@router.get("/dashboard/activity")
async def dashboard_activity(limit: int = Query(default=60, ge=1, le=200), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return {"items": await activity(session, limit=limit)}
