"""Append-only audit trail writer + post-commit live event publishing.

Every capture, agent step, policy decision and human approval calls :func:`record_step`.
Live SSE events are queued on the session and only published by :func:`commit_and_publish`
once the database commit succeeds, so the live feed never shows a step that was rolled back.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.events import event_bus
from backend.models import DEFAULT_WORKSPACE_ID, AuditEvent

_PENDING_KEY = "susunai_pending_events"


def queue_event(
    session: AsyncSession,
    event_type: str,
    *,
    agent: str,
    summary: str,
    tier: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    session.info.setdefault(_PENDING_KEY, []).append(
        {"event_type": event_type, "agent": agent, "summary": summary, "tier": tier, "data": data or {}}
    )


async def record_step(
    session: AsyncSession,
    *,
    actor_type: str,
    actor_name: str,
    step_title: str,
    summary: str | None = None,
    record_code: str | None = None,
    transaction_id: int | None = None,
    details: dict[str, Any] | None = None,
    tier: str | None = None,
    at: datetime | None = None,
    workspace_id: int = DEFAULT_WORKSPACE_ID,
    publish: bool = True,
) -> AuditEvent:
    event = AuditEvent(
        workspace_id=workspace_id,
        record_code=record_code,
        transaction_id=transaction_id,
        actor_type=actor_type,
        actor_name=actor_name,
        step_title=step_title,
        summary=summary,
        details_json=details,
        tier=tier,
    )
    if at is not None:
        event.created_at = at
    session.add(event)
    await session.flush()
    if publish:
        queue_event(
            session,
            "audit.step",
            agent=actor_name,
            summary=f"{step_title}" + (f" · {record_code}" if record_code else ""),
            tier=tier,
            data={"record_code": record_code, "transaction_id": transaction_id, "actor_type": actor_type},
        )
    return event


async def commit_and_publish(session: AsyncSession) -> None:
    await session.commit()
    pending = session.info.pop(_PENDING_KEY, [])
    for item in pending:
        event_bus.publish(
            item["event_type"],
            agent=item["agent"],
            summary=item["summary"],
            tier=item["tier"],
            data=item["data"],
        )


def discard_pending(session: AsyncSession) -> None:
    session.info.pop(_PENDING_KEY, None)
