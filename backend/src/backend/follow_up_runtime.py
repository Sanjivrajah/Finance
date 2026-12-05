"""Own the graph store and reloadable workers for the API process."""
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.util import find_spec

from backend.routes.agent_deps import close_graph_store, open_graph_store
from backend.services import runtime_workers


@asynccontextmanager
async def follow_up_lifespan() -> AsyncIterator[None]:
    if find_spec("finance_agents") is None:
        yield
        return

    await open_graph_store()
    try:
        await runtime_workers.start_all()
        yield
    finally:
        await runtime_workers.stop_all()
        await close_graph_store()
