"""Dev-only per-request SQL query counter & Server-Timing header middleware.

Active only when ``finance_local_admin`` or ``finance_auth_local_preview`` is enabled so
internal query counts and timings are never exposed in production.
"""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass

from sqlalchemy import event
from sqlalchemy.engine import Engine
from starlette.datastructures import MutableHeaders

from backend.config import get_settings

logger = logging.getLogger("backend.sql_timing")


@dataclass
class _SqlStats:
    queries: int = 0
    duration_ms: float = 0.0


_current_stats: ContextVar[_SqlStats | None] = ContextVar("sql_timing_stats", default=None)
_ATTACHED_ATTR = "_let_jer_sql_timing_attached"


def attach_sql_timing(sync_engine: Engine) -> None:
    """Attach cursor timing hooks once per SQLAlchemy sync engine."""
    if getattr(sync_engine, _ATTACHED_ATTR, False):
        return

    @event.listens_for(sync_engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany) -> None:
        if _current_stats.get() is not None:
            conn.info.setdefault("_sql_start_times", []).append(time.perf_counter())

    @event.listens_for(sync_engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany) -> None:
        stats = _current_stats.get()
        starts = conn.info.get("_sql_start_times")
        if stats is None or not starts:
            return
        elapsed_ms = (time.perf_counter() - starts.pop()) * 1000.0
        stats.queries += 1
        stats.duration_ms += elapsed_ms

    setattr(sync_engine, _ATTACHED_ATTR, True)


class SqlTimingMiddleware:
    """Attach ``Server-Timing: db;dur=...;desc="N queries"`` to /api/* responses in local dev."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if not path.startswith("/api/") or path.endswith(("/events/stream", "/invoices/events")):
            return await self.app(scope, receive, send)
        cfg = get_settings()
        if not (cfg.finance_local_admin or cfg.finance_auth_local_preview):
            return await self.app(scope, receive, send)

        stats = _SqlStats()
        token = _current_stats.set(stats)
        started = time.perf_counter()

        async def send_with_timing(message) -> None:
            if message["type"] == "http.response.start":
                total_ms = (time.perf_counter() - started) * 1000.0
                headers = MutableHeaders(scope=message)
                noun = "query" if stats.queries == 1 else "queries"
                headers["Server-Timing"] = (
                    f'db;dur={stats.duration_ms:.1f};desc="{stats.queries} {noun}", '
                    f"total;dur={total_ms:.1f}"
                )
                logger.info(
                    "%s %s -> %d %s (db=%.1fms, total=%.1fms)",
                    scope.get("method", "GET"),
                    path,
                    stats.queries,
                    noun,
                    stats.duration_ms,
                    total_ms,
                )
            await send(message)

        try:
            await self.app(scope, receive, send_with_timing)
        finally:
            _current_stats.reset(token)
