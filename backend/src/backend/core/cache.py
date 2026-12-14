"""Bounded, workspace-scoped in-memory TTL cache for expensive read-only views (e.g. dashboard summary).

Invalidated immediately whenever a workspace publishes a committed live event via ``event_bus.publish``
or when the demo workspace is reset, with a short TTL as a safety net.
"""

from __future__ import annotations

import copy
import time
from collections import OrderedDict
from typing import Any


class WorkspaceCache:
    """Small LRU+TTL cache keyed by ``(workspace_id, subkey)``."""

    def __init__(self, *, ttl_seconds: float = 20.0, max_entries: int = 256) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._store: OrderedDict[tuple[int, str], tuple[float, Any]] = OrderedDict()

    def get(self, workspace_id: int, key: str) -> Any | None:
        full_key = (workspace_id, key)
        entry = self._store.get(full_key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._store.pop(full_key, None)
            return None
        self._store.move_to_end(full_key)
        return copy.deepcopy(value)

    def set(self, workspace_id: int, key: str, value: Any) -> None:
        full_key = (workspace_id, key)
        if full_key in self._store:
            self._store.move_to_end(full_key)
        elif len(self._store) >= self.max_entries:
            self._store.popitem(last=False)
        self._store[full_key] = (time.monotonic() + self.ttl_seconds, copy.deepcopy(value))

    def invalidate(self, workspace_id: int | None = None) -> None:
        if workspace_id is None:
            self._store.clear()
            return
        for full_key in [k for k in self._store if k[0] == workspace_id]:
            self._store.pop(full_key, None)


dashboard_cache = WorkspaceCache(ttl_seconds=20.0, max_entries=256)
