"""Run the durable Studio scheduler in the local API process."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from backend.config import get_settings
from backend.db import get_session_factory, run_for_workspaces
from backend.services import studio
from backend.services.audit import commit_and_publish


async def _worker() -> None:
    while True:
        worked = False

        async def tick_workspace() -> None:
            nonlocal worked
            async with get_session_factory()() as session:
                did_work = await studio.tick(session)
                if did_work:
                    await commit_and_publish(session)
                worked = worked or did_work

        try:
            await run_for_workspaces(tick_workspace)
        except Exception:
            logging.getLogger(__name__).exception("Studio scheduler poll failed")
            worked = False
        # Let other tasks acquire a lock between batches. The idle delay also
        # keeps database traffic low when there is nothing due.
        await asyncio.sleep(1 if worked else 10)


@asynccontextmanager
async def studio_lifespan() -> AsyncIterator[None]:
    worker = asyncio.create_task(_worker(), name="studio-scheduler") if get_settings().studio_worker_enabled else None
    try:
        yield
    finally:
        if worker is not None:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
