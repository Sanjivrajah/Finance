"""In-process send dispatcher (Slice 3): a small asyncio loop inside the API process.

* every second: send approved messages whose 8s Undo window has closed (``chaser.dispatch_due``)
* every ``CHASER_SCAN_SECONDS``: run the Chaser so due nudges get drafted (always as Amber approvals), then the
  Treasury Sentinel's runway check (Slice 4) so a new day's dip raises its Heads up

Deliberately not a job queue (no worker container, no ``SKIP LOCKED``, no LISTEN/NOTIFY) — those are
Phase C in docs/FUTURE-SCALING.md. A send survives a restart because ``send_after`` lives in Postgres.
"""

from __future__ import annotations

import asyncio
import logging
import time

from backend.config import get_settings
from backend.core import clock
from backend.db import get_session_factory, run_for_workspaces
from backend.services import chaser as chaser_svc

log = logging.getLogger("finance.chaser")

TICK_SECONDS = 1.0


async def tick() -> list[int]:
    async with get_session_factory()() as session:
        return await chaser_svc.dispatch_due(session, now=clock.now())


async def scan() -> None:
    from finance_agents.orchestrator import Orchestrator  # lazy: backend never imports agents at load

    async with get_session_factory()() as session:
        orch = Orchestrator.from_settings()
        await orch.run_chaser(session)
        await orch.run_treasury(session)  # a new day moves the runway: raise / clear the Heads up (once per dip)
    from backend.routes.agent_deps import learner_run

    await learner_run()  # Slice 6a: owner decisions made on Telegram / by voice (the app's routes learn at once)


async def run_forever(stop: asyncio.Event) -> None:
    scan_every = max(10, get_settings().chaser_scan_seconds)
    last_scan = time.monotonic() - scan_every + 5  # first scan ~5s after startup
    while not stop.is_set():
        try:
            await run_for_workspaces(tick)
        except Exception:
            log.exception("Chaser dispatch failed")
        if time.monotonic() - last_scan >= scan_every:
            last_scan = time.monotonic()
            try:
                await run_for_workspaces(scan)
            except Exception:
                log.exception("Chaser scan failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            pass
