"""In-process background worker lifecycle (Chaser dispatcher, Telegram poller, IMAP poller).

Allows the Settings screen to hot-reload providers, tokens, and poll intervals without restarting uvicorn.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from backend.config import get_settings
from backend.tenancy import workspace_scope

log = logging.getLogger("finance.workers")


@dataclass
class _ManagedTask:
    name: str
    stop: asyncio.Event
    task: asyncio.Task[None]


_tasks: dict[str, _ManagedTask] = {}
_lock = asyncio.Lock()
_started = False


async def _stop_one(name: str) -> None:
    managed = _tasks.pop(name, None)
    if managed is None:
        return
    managed.stop.set()
    managed.task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await managed.task


def _start_one(name: str, coro_factory: Callable[[asyncio.Event], Awaitable[None]]) -> None:
    stop = asyncio.Event()
    task = asyncio.create_task(coro_factory(stop), name=name)
    _tasks[name] = _ManagedTask(name=name, stop=stop, task=task)


async def _reconcile() -> None:
    """Ensure the running set of background tasks matches current ``get_settings()``."""
    from backend.channels import dispatcher, mail_poll, telegram_poll

    settings = get_settings()

    # Always restart workers cleanly on reconcile so updated credentials/intervals take effect immediately.
    for name in list(_tasks):
        await _stop_one(name)

    if settings.chaser_loop_enabled:
        _start_one("chaser-dispatcher", dispatcher.run_forever)
    from backend.telegram_intake import _prepare_polling, poll_telegram

    with workspace_scope(1):
        if telegram_poll.should_poll() and await _prepare_polling():
            _start_one("telegram-poll", poll_telegram)
        if mail_poll.should_poll():
            _start_one("imap-poll", mail_poll.poll_forever)


async def start_all() -> None:
    global _started
    async with _lock:
        _started = True
        await _reconcile()


async def reload_all() -> dict[str, bool]:
    """Restart background workers to match updated settings (no-op if lifespan hasn't started them, e.g. unit tests)."""
    async with _lock:
        if _started:
            await _reconcile()
        return status()


async def stop_all() -> None:
    global _started
    async with _lock:
        _started = False
        for name in list(_tasks):
            await _stop_one(name)


def status() -> dict[str, bool]:
    """Return whether each managed background worker is currently active."""
    return {
        "chaser_dispatcher": "chaser-dispatcher" in _tasks and not _tasks["chaser-dispatcher"].task.done(),
        "telegram_poll": "telegram-poll" in _tasks and not _tasks["telegram-poll"].task.done(),
        "mail_poll": "imap-poll" in _tasks and not _tasks["imap-poll"].task.done(),
    }
