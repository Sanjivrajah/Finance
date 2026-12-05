"""Run Follow-ups and Inbox delivery alongside Finance's existing intake workers."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from importlib.util import find_spec

from backend.channels import dispatcher
from backend.config import get_settings
from backend.routes.agent_deps import close_graph_store, open_graph_store


@asynccontextmanager
async def follow_up_lifespan() -> AsyncIterator[None]:
    # The API-only deployment installs the backend without the agent package.
    if find_spec("susunai_agents") is None:
        yield
        return

    await open_graph_store()
    stop = asyncio.Event()
    task = (
        asyncio.create_task(dispatcher.run_forever(stop), name="chaser-dispatcher")
        if get_settings().chaser_loop_enabled
        else None
    )
    try:
        yield
    finally:
        try:
            if task is not None:
                stop.set()
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        finally:
            await close_graph_store()
