"""Where the follow-up graph keeps its checkpoints (Slice 6c).

* API process with ``ORCHESTRATOR_ENGINE=langgraph``: :func:`open_postgres` at startup → ``AsyncPostgresSaver`` on a
  small psycopg 3 pool (its own tables, created by ``setup()``). A paused approval survives a restart.
* Tests, CLIs and the seed: an in-process ``InMemorySaver``. If Postgres can't be opened the API falls back to it
  too (logged): a decision then adopts the draft into a fresh thread, so nothing is lost — only the pause point.

psycopg is used only here; the app itself stays on asyncpg.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

log = logging.getLogger("finance.graphs")

_saver: BaseCheckpointSaver[Any] | None = None
_kind: str | None = None
_pool: Any | None = None


def get_checkpointer() -> BaseCheckpointSaver[Any]:
    global _saver, _kind
    if _saver is None:
        _saver, _kind = InMemorySaver(), "memory"
    return _saver


def set_checkpointer(saver: BaseCheckpointSaver[Any] | None, kind: str = "custom") -> None:
    """Use ``saver`` for the follow-up graph (``None`` = back to a fresh in-memory saver on next use)."""
    global _saver, _kind
    _saver, _kind = saver, (kind if saver is not None else None)


def reset_checkpointer() -> None:
    """Tests: forget every thread (a fresh ``InMemorySaver``)."""
    set_checkpointer(None)


def kind() -> str:
    get_checkpointer()
    return _kind or "memory"


def postgres_dsn(database_url: str) -> str:
    """Convert SQLAlchemy/asyncpg connection settings to a psycopg URL."""
    scheme, separator, remainder = database_url.partition("://")
    if not separator:
        return database_url

    dsn = f"{scheme.split('+', 1)[0]}://{remainder}"
    url = urlsplit(dsn)
    parameters = parse_qsl(url.query, keep_blank_values=True)
    asyncpg_ssl_modes = [value for key, value in parameters if key == "ssl"]
    if not asyncpg_ssl_modes:
        return dsn

    libpq_parameters = [(key, value) for key, value in parameters if key != "ssl"]
    if not any(key == "sslmode" for key, _ in libpq_parameters):
        libpq_parameters.append(("sslmode", asyncpg_ssl_modes[-1]))
    return url._replace(query=urlencode(libpq_parameters, quote_via=quote)).geturl()


async def open_postgres(database_url: str, *, setup_timeout: float = 20.0) -> None:
    """Open the pool, create the checkpoint tables (idempotent) and make it the follow-up graph's saver.

    ``setup()`` builds its indexes ``CONCURRENTLY``, which waits for every open transaction in the database. It runs
    on its own connection with a ``lock_timeout`` so an idle-in-transaction client can't hang the API's startup:
    the setup fails fast instead (the caller falls back to in-memory checkpoints and the next start retries)."""
    global _pool
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    dsn = postgres_dsn(database_url)
    conn_kwargs: dict[str, Any] = {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}

    async def migrate() -> None:
        async with await AsyncConnection.connect(dsn, options="-c lock_timeout=5000", **conn_kwargs) as conn:
            await AsyncPostgresSaver(conn).setup()  # type: ignore[arg-type]

    await asyncio.wait_for(migrate(), timeout=setup_timeout)
    pool = AsyncConnectionPool(conninfo=dsn, min_size=1, max_size=4, open=False, kwargs=conn_kwargs)
    await pool.open(wait=True, timeout=5)
    _pool = pool
    set_checkpointer(AsyncPostgresSaver(pool), "postgres")  # type: ignore[arg-type]


async def close() -> None:
    global _pool
    if _pool is not None:
        pool, _pool = _pool, None
        try:
            await pool.close()
        except Exception as exc:  # shutting down anyway
            log.warning("Closing the checkpoint pool failed: %s", exc)
    set_checkpointer(None)
