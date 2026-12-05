"""Workspace-scoped task versions, persisted schedule cursors and atomic local runs."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from agents.exceptions import MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError, ModelTimeoutError
from croniter import CroniterError, croniter
from openai import APIConnectionError, APIError, AuthenticationError, PermissionDeniedError, RateLimitError
from sqlalchemy import Integer, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import clock
from backend.models import Approval, StudioRun, StudioTask, StudioTaskVersion
from backend.services import audit
from backend.services.studio_skill import Definition, stored_definition

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
# Bound work per transaction when recovering a minute schedule after a long outage.
MISSED_BATCH = 64


class StudioConflict(ValueError):
    """The requested transition is no longer available."""


def occurrences(definition: dict, after: datetime, count: int = 3) -> list[datetime]:
    expression = definition.get("cron")
    if not isinstance(expression, str) or len(expression) > 100 or len(expression.split()) != 5:
        raise ValueError("Use a five-field cron schedule.")
    if not croniter.is_valid(expression, strict=True) or any(
        token.lower().startswith(("r", "h")) for field in expression.split() for token in field.split(",")
    ):
        raise ValueError("Choose a valid repeating cron schedule.")
    try:
        zone = ZoneInfo(definition["timezone"])
    except (ZoneInfoNotFoundError, TypeError, ValueError, KeyError):
        raise ValueError("Choose an IANA time zone, such as Asia/Kuala_Lumpur.") from None
    try:
        iterator = croniter(expression, after.astimezone(zone))
        return [iterator.get_next(datetime) for _ in range(count)]
    except (CroniterError, OverflowError):
        raise ValueError("This schedule has no supported future occurrence.") from None


def _validate(definition: dict) -> list[datetime]:
    Definition.model_validate(definition)
    return occurrences(definition, clock.now())


async def _task(session: AsyncSession, workspace_id: int, task_id: int, *, lock: bool = False) -> StudioTask:
    query = select(StudioTask).where(StudioTask.workspace_id == workspace_id, StudioTask.id == task_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    task = await session.scalar(query)
    if task is None:
        raise LookupError("Task not found.")
    return task


async def _version(session: AsyncSession, task_id: int, number: int) -> StudioTaskVersion:
    version = await session.get(StudioTaskVersion, (task_id, number))
    if version is None:
        raise LookupError("Task version not found.")
    return version


async def get_skill_file(session: AsyncSession, workspace_id: int, task_id: int, version: int) -> str:
    await _task(session, workspace_id, task_id)
    selected = await _version(session, task_id, version)
    return stored_definition(selected.definition)["skill_file"]


async def run_skill(session: AsyncSession, workspace_id: int, definition: dict, *, dry_run: bool, now: datetime) -> dict:
    # The agents package imports backend services. Load its entry point after initialization.
    from finance_agents.studio_runner import run_skill as run_agent

    return await run_agent(session, workspace_id, definition, dry_run=dry_run, now=now)


async def preview(session: AsyncSession, workspace_id: int, definition: dict, *, task_id: int | None = None) -> dict:
    upcoming = _validate(definition)
    task = await _task(session, workspace_id, task_id) if task_id is not None else None
    try:
        result = await run_skill(session, workspace_id, definition, dry_run=True, now=clock.now())
    except (APIError, MaxTurnsExceeded, ModelBehaviorError, ModelRefusalError, ModelTimeoutError) as exc:
        if isinstance(exc, (AuthenticationError, PermissionDeniedError)):
            reason = "Check the configured API key and model access, then preview again."
        elif isinstance(exc, RateLimitError):
            reason = "Check the model provider quota or retry after its rate limit clears."
        elif isinstance(exc, (APIConnectionError, ModelTimeoutError)):
            reason = "Check the connection to the model provider and preview again."
        else:
            reason = "Check the configured model and skill instructions, then preview again."
        result = {"planner": "openai", "outcome": "incomplete", "summary": f"Preview could not finish. {reason}",
                  "steps": [], "findings": [], "approval_ids": []}
    return {"task_id": task_id, "version": task.latest_version + 1 if task else 1, "definition": definition,
            "next_occurrences": [at.isoformat() for at in upcoming], "example": result}


async def _event(session: AsyncSession, task: StudioTask, title: str, **details: Any) -> None:
    await audit.record_step(session, actor_type="system", actor_name="Scheduled Tasks Studio", step_title=title,
                            workspace_id=task.workspace_id, details={"task_id": task.id, **details})


def _run_view(run: StudioRun) -> dict:
    return {"id": run.id, "task_id": run.task_id, "version": run.version, "trigger": run.trigger,
            "scheduled_at": run.scheduled_at.isoformat(), "created_at": run.created_at.isoformat(),
            "outcome": run.outcome, "attempts": run.attempts, "result": run.result,
            "error": run.result.get("error"), "reason": run.result.get("reason"), "timezone": run.result.get("timezone")}


async def _task_view(session: AsyncSession, task: StudioTask) -> dict:
    latest = stored_definition((await _version(session, task.id, task.latest_version)).definition)
    active = stored_definition((await _version(session, task.id, task.active_version)).definition) if task.active_version else None
    last = await session.scalar(select(StudioRun).where(StudioRun.task_id == task.id).order_by(StudioRun.id.desc()).limit(1))
    # Reused drafts can appear on many runs. Count the underlying approval once.
    ids = select(func.jsonb_array_elements_text(StudioRun.result["approval_ids"]).cast(Integer)).where(
        StudioRun.task_id == task.id
    )
    pending, ready = (await session.execute(select(
        func.count().filter(Approval.status.in_(("pending", "blocked"))),
        func.count().filter(Approval.status == "approved", Approval.payload_json["send_state"].astext == "scheduled"),
    ).where(Approval.workspace_id == task.workspace_id, Approval.id.in_(ids)))).one()
    return {"id": task.id, "name": latest["name"], "state": task.state, "version": task.active_version,
            "latest_version": task.latest_version, "active_version": task.active_version, "definition": latest,
            "active_definition": active, "next_run": task.next_run.isoformat() if task.next_run else None,
            "last_run": _run_view(last) if last else None, "pending_drafts": pending, "approved_sends": ready}


async def list_tasks(session: AsyncSession, workspace_id: int) -> list[dict]:
    rows = (await session.scalars(select(StudioTask).where(StudioTask.workspace_id == workspace_id)
                                  .order_by(StudioTask.id.desc()))).all()
    return [await _task_view(session, row) for row in rows]


async def get_task(session: AsyncSession, workspace_id: int, task_id: int) -> dict:
    return await _task_view(session, await _task(session, workspace_id, task_id))


async def list_runs(session: AsyncSession, workspace_id: int, task_id: int) -> list[dict]:
    await _task(session, workspace_id, task_id)
    runs = await session.scalars(select(StudioRun).where(StudioRun.task_id == task_id)
                                 .order_by(StudioRun.id.desc()))
    return [_run_view(run) for run in runs]


async def save_version(session: AsyncSession, workspace_id: int, definition: dict, *, task_id: int | None = None) -> dict:
    _validate(definition)
    if task_id is None:
        task = StudioTask(workspace_id=workspace_id, state="draft", latest_version=0)
        session.add(task)
        await session.flush()
    else:
        task = await _task(session, workspace_id, task_id, lock=True)
        if (await _version(session, task.id, task.latest_version)).definition == definition:
            return await _task_view(session, task)
    task.latest_version += 1
    session.add(StudioTaskVersion(task_id=task.id, version=task.latest_version, definition=definition))
    await _event(session, task, "Saved task version", version=task.latest_version)
    return await _task_view(session, task)


async def _stop_retry(session: AsyncSession, task: StudioTask, reason: str) -> None:
    query = select(StudioRun).where(StudioRun.task_id == task.id, StudioRun.outcome == "retrying")
    for run in await session.scalars(query):
        run.outcome = "cancelled"
        run.result = {**run.result, "reason": reason}
        await _event(session, task, "Stopped task retry", run_id=run.id, version=run.version, reason=reason)


async def _enable(session: AsyncSession, task: StudioTask, version: int) -> dict:
    selected = await _version(session, task.id, version)
    task.next_run = occurrences(selected.definition, clock.now(), 1)[0].astimezone(UTC)
    task.active_version = version
    task.state = "active"
    await _event(session, task, "Activated task", version=version)
    return await _task_view(session, task)


async def activate(session: AsyncSession, workspace_id: int, task_id: int, version: int) -> dict:
    task = await _task(session, workspace_id, task_id, lock=True)
    if version != task.latest_version:
        raise StudioConflict("A newer draft is available. Preview the latest version.")
    if task.state == "active" and version == task.active_version:
        return await _task_view(session, task)
    await _stop_retry(session, task, "The owner activated a new schedule.")
    return await _enable(session, task, version)


async def change_state(session: AsyncSession, workspace_id: int, task_id: int, action: str) -> dict:
    task = await _task(session, workspace_id, task_id, lock=True)
    if action == "resume" and task.state == "paused":
        return await _enable(session, task, task.active_version)
    if action == "pause" and task.state == "active":
        task.state = "paused"
    elif action == "disable" and task.state != "disabled":
        task.state = "disabled"
    else:
        raise StudioConflict(f"Cannot {action} a {task.state} task.")
    task.next_run = None
    await _stop_retry(session, task, f"The owner {task.state} this schedule.")
    await _event(session, task, f"Task {task.state}", version=task.active_version)
    return await _task_view(session, task)


async def _existing(session: AsyncSession, task_id: int, key: str) -> StudioRun | None:
    return await session.scalar(select(StudioRun).where(StudioRun.task_id == task_id, StudioRun.occurrence_key == key))


async def _execute(session: AsyncSession, task: StudioTask, key: str, trigger: str, scheduled_at: datetime,
                   evaluated_at: datetime) -> StudioRun:
    run = await _existing(session, task.id, key)
    if run is None:
        run = StudioRun(task_id=task.id, version=task.active_version, occurrence_key=key, trigger=trigger,
                        scheduled_at=scheduled_at, outcome="retrying", result={}, attempts=0)
        session.add(run)
    elif run.outcome != "retrying":
        return run
    version = await _version(session, task.id, run.version)
    run.attempts += 1
    await session.flush()
    # Local effects share this transaction with the run. On rollback also remove
    # events generated by the failed attempt from the post-commit SSE queue.
    previous_events = list(session.info.get(audit.PENDING_EVENTS_KEY, []))
    try:
        async with session.begin_nested():
            result = await run_skill(session, task.workspace_id, stored_definition(version.definition),
                                     dry_run=False, now=evaluated_at)
            run.result = {**result, "timezone": version.definition["timezone"], "evaluated_at": evaluated_at.isoformat()}
            run.outcome = result.get("outcome", "completed")
    except Exception as exc:
        log.exception("Studio task %s run %s failed", task.id, run.id)
        session.info[audit.PENDING_EVENTS_KEY] = previous_events
        run.outcome = "failed" if run.attempts >= MAX_ATTEMPTS or trigger == "manual" else "retrying"
        run.result = {"error": f"The task could not finish ({type(exc).__name__}).", "evaluated_at": evaluated_at.isoformat(),
                      "timezone": version.definition["timezone"],
                      "steps": [], "findings": [], "approval_ids": []}
    await _event(session, task, f"Task run {run.outcome}", run_id=run.id, version=run.version, trigger=run.trigger,
                 attempt=run.attempts, outcome=run.outcome)
    return run


async def run_now(session: AsyncSession, workspace_id: int, task_id: int, *, request_key: str) -> dict:
    if not isinstance(request_key, str) or not request_key.strip() or len(request_key) > 150:
        raise ValueError("Supply a valid request key for this run.")
    task = await _task(session, workspace_id, task_id, lock=True)
    key = f"manual:{request_key}"
    prior = await _existing(session, task.id, key)
    if prior is not None:
        return _run_view(prior)
    if not task.active_version or task.state == "disabled":
        raise StudioConflict("Activate the task before running it.")
    now = clock.now()
    return _run_view(await _execute(session, task, key, "manual", now, now))


async def _missed(session: AsyncSession, task: StudioTask, scheduled_at: datetime, timezone: str) -> None:
    key = f"missed:{scheduled_at.isoformat()}"
    if await _existing(session, task.id, key) is None:
        session.add(StudioRun(task_id=task.id, version=task.active_version, occurrence_key=key, trigger="scheduled",
                              scheduled_at=scheduled_at, outcome="missed", attempts=0,
                              result={"timezone": timezone, "reason": "The scheduled time passed while the worker was unavailable."}))
        await _event(session, task, "Missed task occurrence", version=task.active_version,
                     scheduled_at=scheduled_at.isoformat())


async def tick(session: AsyncSession, *, now: datetime | None = None) -> bool:
    """Claim one due task. Holds its row until operations and schedule cursor commit together."""
    now = now or clock.now()
    task = await session.scalar(select(StudioTask).where(StudioTask.state == "active", StudioTask.next_run <= now)
                                .order_by(StudioTask.next_run, StudioTask.id).limit(1).with_for_update(skip_locked=True)
                                .execution_options(populate_existing=True))
    if task is None:
        return False
    definition = (await _version(session, task.id, task.active_version)).definition
    for _ in range(MISSED_BATCH):
        due = task.next_run.astimezone(UTC)
        following = occurrences(definition, due, 1)[0].astimezone(UTC)
        key = f"due:{due.isoformat()}"
        retry = await _existing(session, task.id, key)
        missed = now - due >= timedelta(minutes=1)
        if missed and retry is None:
            await _missed(session, task, due, definition["timezone"])
        if retry is not None or definition["catch_up"] == "each" or following > now:
            trigger = retry.trigger if retry else ("catch_up" if missed else "scheduled")
            evaluated_at = due if definition["catch_up"] == "each" else now
            run = await _execute(session, task, key, trigger, due, evaluated_at)
            if run.outcome != "retrying":
                task.next_run = following
            break
        task.next_run = following
    await session.flush()
    return True
