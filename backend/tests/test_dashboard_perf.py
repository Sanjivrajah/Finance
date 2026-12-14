"""Regression tests for dashboard SQL query budgets and workspace-scoped cache invalidation."""

from __future__ import annotations

import time

import httpx
import pytest
from sqlalchemy import event

from backend.core.cache import WorkspaceCache, dashboard_cache
from backend.core.events import event_bus
from backend.db import get_database_engine
from backend.tenancy import workspace_scope


def test_workspace_cache_ttl_lru_and_invalidation(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    cache = WorkspaceCache(ttl_seconds=20.0, max_entries=2)

    cache.set(1, "a", {"x": 1})
    cache.set(1, "b", {"x": 2})
    assert cache.get(1, "a") == {"x": 1}

    # Deep copy protects cached value from caller mutation
    val = cache.get(1, "a")
    assert val is not None
    val["x"] = 999
    assert cache.get(1, "a") == {"x": 1}

    # LRU eviction caps size at max_entries=2 ("b" is oldest because "a" was accessed)
    cache.set(2, "c", {"x": 3})
    assert cache.get(1, "b") is None
    assert cache.get(1, "a") == {"x": 1}
    assert cache.get(2, "c") == {"x": 3}

    # Workspace-scoped invalidation leaves other workspaces intact
    cache.invalidate(1)
    assert cache.get(1, "a") is None
    assert cache.get(2, "c") == {"x": 3}

    # TTL expiry
    now[0] += 21.0
    assert cache.get(2, "c") is None


def test_event_bus_invalidates_only_current_workspace() -> None:
    dashboard_cache.invalidate()
    dashboard_cache.set(1, "summary:test", {"v": 1})
    dashboard_cache.set(2, "summary:test", {"v": 2})

    # Live-only pulse (history=False) must NOT bust the cache
    with workspace_scope(1):
        event_bus.publish("agent.step", agent="Collector", summary="pulse", history=False)
    assert dashboard_cache.get(1, "summary:test") == {"v": 1}

    # Committed event (history=True) busts only workspace 1
    with workspace_scope(1):
        event_bus.publish("audit.step", agent="Collector", summary="committed", history=True)
    assert dashboard_cache.get(1, "summary:test") is None
    assert dashboard_cache.get(2, "summary:test") == {"v": 2}
    dashboard_cache.invalidate()


@pytest.mark.asyncio
async def test_dashboard_summary_query_budget_and_cache(client: httpx.AsyncClient) -> None:
    engine = get_database_engine()
    queries: list[str] = []

    def _count_query(_conn, _cursor, statement, _parameters, _context, _executemany) -> None:
        queries.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _count_query)
    try:
        dashboard_cache.invalidate()
        r1 = await client.get("/api/dashboard/summary")
        assert r1.status_code == 200
        cold_count = len(queries)
        # Before optimization this was ~20+ queries; after consolidation cold load stays <= 14.
        assert cold_count <= 14, f"Too many cold SQL queries ({cold_count}): {queries}"

        # Warm cache hit should execute 0 domain SQL queries (at most 1 middleware check)
        queries.clear()
        r2 = await client.get("/api/dashboard/summary")
        assert r2.status_code == 200
        assert r2.json() == r1.json()
        warm_count = len(queries)
        assert warm_count <= 1, f"Expected cache hit with <=1 middleware query, got {warm_count}: {queries}"

        # A real mutation invalidates the cache so the next summary reflects the update
        created = await client.post(
            "/api/commitments",
            json={"name": "Cache Test Rent", "direction": "out", "amount_sen": 150_000, "due_day": 15, "category": "rent"},
        )
        assert created.status_code == 201
        queries.clear()
        r3 = await client.get("/api/dashboard/summary")
        assert r3.status_code == 200
        assert len(queries) > 1  # recomputed after invalidation
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _count_query)
