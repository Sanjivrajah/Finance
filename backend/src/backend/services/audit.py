"""Append-only audit trail writer + post-commit live event publishing.

Every capture, agent step, policy decision and human approval calls :func:`record_step`.
Live SSE events are queued on the session and only published by :func:`commit_and_publish`
once the database commit succeeds, so the live feed never shows a step that was rolled back.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace, request_source
from backend.core.events import event_bus
from backend.models import AuditEvent

PENDING_EVENTS_KEY = "finance_pending_events"


def queue_event(
    session: AsyncSession,
    event_type: str,
    *,
    agent: str,
    summary: str,
    tier: str | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    session.info.setdefault(PENDING_EVENTS_KEY, []).append(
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
    investigation_id: str | None = None,
    details: dict[str, Any] | None = None,
    tier: str | None = None,
    at: datetime | None = None,
    workspace_id: int | None = None,
    publish: bool = True,
) -> AuditEvent:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if source := request_source():
        details = {**(details or {}), "source_channel": source}
    event = AuditEvent(
        workspace_id=workspace_id,
        record_code=record_code,
        transaction_id=transaction_id,
        investigation_id=investigation_id,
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
        if investigation_id is not None:
            record_code = f"RUN-{event.id}"
        queue_event(
            session,
            "audit.step",
            agent=actor_name,
            summary=f"{step_title}" + (f" · {record_code}" if record_code else ""),
            tier=tier,
            data={"record_code": record_code, "transaction_id": transaction_id, "actor_type": actor_type},
        )
    return event


async def record_investigation_run(
    session: AsyncSession,
    *,
    investigation_id: str,
    version: int,
    title: str,
    actor_name: str,
    trigger: str,
    outcome: Literal["completed", "incomplete", "failed"],
    finding_count: int | None,
    record_codes: set[str],
    approval_ids: set[int],
    workspace_id: int,
    publish: bool = True,
    at: datetime | None = None,
) -> str:
    """The audit event's primary key also identifies this execution, including empty runs."""
    result = outcome.capitalize()
    if finding_count is not None:
        result += f" with {finding_count} new finding{'s' if finding_count != 1 else ''}"
    event = await record_step(
        session, actor_type="agent", actor_name=actor_name, step_title=title,
        summary=result + ".", investigation_id=investigation_id,
        details={"version": version, "trigger": trigger, "outcome": outcome, "finding_count": finding_count,
                 "record_codes": sorted(record_codes), "approval_ids": sorted(approval_ids)},
        at=at, workspace_id=workspace_id, publish=publish,
    )
    return f"RUN-{event.id}"


async def commit_and_publish(session: AsyncSession) -> None:
    await session.commit()
    publish_pending(session)


def publish_pending(session: AsyncSession) -> None:
    pending = session.info.pop(PENDING_EVENTS_KEY, [])
    for item in pending:
        event_bus.publish(
            item["event_type"],
            agent=item["agent"],
            summary=item["summary"],
            tier=item["tier"],
            data=item["data"],
        )


def discard_pending(session: AsyncSession) -> None:
    session.info.pop(PENDING_EVENTS_KEY, None)
