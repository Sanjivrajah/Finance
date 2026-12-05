from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from backend.models import DEFAULT_WORKSPACE_ID, StudioTask
from backend.services import studio

MONDAY = datetime(2026, 12, 7, 1, tzinfo=UTC)  # 09:00 in Kuala Lumpur
WORKSPACE = DEFAULT_WORKSPACE_ID
DEFINITION = {"name": "Overdue review", "cron": "0 9 * * 1", "timezone": "Asia/Kuala_Lumpur",
              "catch_up": "latest", "steps": [{"operation": "test"}]}


@pytest.fixture
def executor(monkeypatch):
    calls = []

    async def execute(session, workspace_id, steps, *, dry_run, now):
        calls.append((dry_run, now, steps))
        return {"steps": [], "findings": [], "approval_ids": []}

    monkeypatch.setattr(studio, "execute_steps", execute)
    return calls


async def test_preview_and_pinned_version(session, frozen, executor):
    frozen.set(MONDAY - timedelta(minutes=1))
    view = await studio.preview(session, WORKSPACE, DEFINITION)
    assert view["next_occurrences"][0] == "2026-12-07T09:00:00+08:00"
    assert await session.scalar(select(func.count()).select_from(StudioTask)) == 0
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)
    changed = await studio.save_version(session, WORKSPACE, {**DEFINITION, "name": "Edited"}, task_id=task["id"])
    assert (changed["active_version"], changed["latest_version"]) == (1, 2)
    run = await studio.run_now(session, WORKSPACE, task["id"], request_key="owner-click")
    replay = await studio.run_now(session, WORKSPACE, task["id"], request_key="owner-click")
    assert (replay["id"], run["version"], run["outcome"]) == (run["id"], 1, "completed")
    assert [call[0] for call in executor] == [True, False]


async def test_restart_coalesces_missed_and_resume_skips_pause(session, frozen, executor):
    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)
    await session.commit()
    session.expunge_all()
    frozen.set(MONDAY + timedelta(days=8))
    await studio.tick(session)
    await studio.tick(session)
    runs = await studio.list_runs(session, WORKSPACE, task["id"])
    assert sorted(row["outcome"] for row in runs) == ["completed", "missed", "missed"]
    assert [r["trigger"] for r in runs if r["outcome"] == "completed"] == ["catch_up"]
    assert executor[0][1] == MONDAY + timedelta(days=8)
    await studio.change_state(session, WORKSPACE, task["id"], "pause")
    frozen.advance(86400 * 14)
    await studio.change_state(session, WORKSPACE, task["id"], "resume")
    await studio.tick(session)
    assert len(await studio.list_runs(session, WORKSPACE, task["id"])) == 3


async def test_schedule_retries_are_bounded(session, frozen, monkeypatch):
    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)

    async def fails(*args, **kwargs):
        raise RuntimeError("test failure")

    monkeypatch.setattr(studio, "execute_steps", fails)
    frozen.set(MONDAY)
    for _ in range(4):
        await studio.tick(session)
    runs = await studio.list_runs(session, WORKSPACE, task["id"])
    assert [(r["outcome"], r["attempts"]) for r in runs] == [("failed", 3)]


@pytest.mark.parametrize("action", ["pause", "disable"])
async def test_state_change_cancels_outstanding_retry(session, frozen, monkeypatch, action):
    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)

    async def fails(*args, **kwargs):
        raise RuntimeError()

    monkeypatch.setattr(studio, "execute_steps", fails)
    frozen.set(MONDAY)
    await studio.tick(session)
    await studio.change_state(session, WORKSPACE, task["id"], action)
    await studio.tick(session)
    assert [(r["outcome"], r["attempts"]) for r in await studio.list_runs(session, WORKSPACE, task["id"])] == [
        ("cancelled", 1)
    ]


async def test_second_worker_cannot_execute_locked_task(session, frozen, monkeypatch):
    import asyncio
    from backend.db import get_session_factory

    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)
    await session.commit()
    frozen.set(MONDAY)
    started = asyncio.Event()
    resume = asyncio.Event()

    async def execute(*args, **kwargs):
        started.set()
        await resume.wait()
        return {"steps": [], "findings": [], "approval_ids": []}

    monkeypatch.setattr(studio, "execute_steps", execute)
    async with get_session_factory()() as rival:
        first = asyncio.create_task(studio.tick(session))
        try:
            await asyncio.wait_for(started.wait(), 5)
            assert not await asyncio.wait_for(studio.tick(rival), 5)
        finally:
            resume.set()
            await first
            await session.commit()
    assert [r["outcome"] for r in await studio.list_runs(session, WORKSPACE, task["id"])] == ["completed"]


@pytest.mark.parametrize("cron,zone", [("0 9 31 2 *", "UTC"), ("9 * *", "UTC"), ("0 9 * * 1", "KL")])
def test_invalid_schedule_is_rejected(cron, zone):
    with pytest.raises(ValueError):
        studio.occurrences({**DEFINITION, "cron": cron, "timezone": zone}, MONDAY)


async def test_each_missed_period_gets_its_own_run(session, frozen, executor):
    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, {**DEFINITION, "catch_up": "each"})
    await studio.activate(session, WORKSPACE, task["id"], 1)
    frozen.set(MONDAY + timedelta(days=8))
    await studio.tick(session)
    await studio.tick(session)
    await studio.tick(session)
    assert [when for _, when, _ in executor] == [MONDAY, MONDAY + timedelta(days=7)]
    runs = await studio.list_runs(session, WORKSPACE, task["id"])
    assert sorted(r["outcome"] for r in runs) == ["completed", "completed", "missed", "missed"]


async def test_failed_operation_rolls_back_its_mutations_and_sse(session, frozen, monkeypatch):
    from backend.models import AuditEvent
    from backend.services.audit import PENDING_EVENTS_KEY, record_step

    frozen.set(MONDAY - timedelta(minutes=1))
    task = await studio.save_version(session, WORKSPACE, DEFINITION)
    await studio.activate(session, WORKSPACE, task["id"], 1)

    async def fail_after_effect(session, *args, **kwargs):
        await record_step(session, actor_type="agent", actor_name="Test", step_title="Uncommitted side effect")
        raise RuntimeError("failure after writes")

    monkeypatch.setattr(studio, "execute_steps", fail_after_effect)
    frozen.set(MONDAY)
    await studio.tick(session)
    assert await session.scalar(select(func.count()).select_from(AuditEvent).where(
        AuditEvent.step_title == "Uncommitted side effect"
    )) == 0
    assert all("Uncommitted side effect" not in event["summary"]
               for event in session.info[PENDING_EVENTS_KEY])
