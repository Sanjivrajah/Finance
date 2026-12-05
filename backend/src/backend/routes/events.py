"""SSE live event stream for Agent activity on Mission Control."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Request
from sse_starlette.sse import EventSourceResponse

from backend.core.events import event_bus
from backend.workspace_access import session_events

router = APIRouter(tags=["events"])


@router.get("/events/stream")
async def stream_events(request: Request) -> EventSourceResponse:
    async def generator() -> AsyncIterator[dict[str, str]]:
        queue = event_bus.subscribe()
        try:
            for item in event_bus.recent(limit=20):
                yield {
                    "id": str(item.id),
                    "event": item.type,
                    "data": json.dumps(item.to_dict()),
                }

            while not await request.is_disconnected():
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield {
                        "id": str(item.id),
                        "event": item.type,
                        "data": json.dumps(item.to_dict()),
                    }
                except asyncio.TimeoutError:
                    yield {"event": "heartbeat", "data": "{}"}
        finally:
            event_bus.unsubscribe(queue)

    return EventSourceResponse(session_events(request, generator()))
