"""Lightweight in-process SSE event bus for live agent activity."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from backend.core.cache import dashboard_cache
from backend.tenancy import current_workspace


@dataclass(frozen=True)
class LiveEvent:
    id: int
    type: str
    agent: str
    summary: str
    tier: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EventBus:
    """In-memory pub/sub for local dev & single-instance runs (swappable to PG LISTEN/NOTIFY later)."""

    def __init__(self, max_history: int = 100) -> None:
        self._seq = 0
        self._history: deque[tuple[int, LiveEvent]] = deque(maxlen=max_history)
        self._subscribers: dict[asyncio.Queue[LiveEvent], int] = {}

    def publish(
        self,
        event_type: str,
        *,
        agent: str,
        summary: str,
        tier: str | None = None,
        data: dict[str, Any] | None = None,
        history: bool = True,
    ) -> LiveEvent:
        """``history=False`` is for live-only pulses (e.g. which graph node is running) that would be stale on replay
        and would push real activity out of the short replay buffer."""
        self._seq += 1
        event = LiveEvent(
            id=self._seq,
            type=event_type,
            agent=agent,
            summary=summary,
            tier=tier,
            data=data or {},
        )
        if history:
            workspace = current_workspace()
            self._history.append((workspace, event))
            dashboard_cache.invalidate(workspace)
        for queue, workspace in list(self._subscribers.items()):
            if workspace != current_workspace():
                continue
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return event

    def recent(self, limit: int = 20) -> list[LiveEvent]:
        return [event for workspace, event in self._history if workspace == current_workspace()][-limit:]

    def subscribe(self) -> asyncio.Queue[LiveEvent]:
        queue: asyncio.Queue[LiveEvent] = asyncio.Queue(maxsize=200)
        self._subscribers[queue] = current_workspace()
        return queue

    def unsubscribe(self, queue: asyncio.Queue[LiveEvent]) -> None:
        self._subscribers.pop(queue, None)


event_bus = EventBus()
