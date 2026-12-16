import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import NullPool

from backend.config import get_settings
from backend.core.sql_timing import attach_sql_timing
from backend.tenancy import scoped_workspace, workspace_scope


class Base(DeclarativeBase):
    """Shared declarative base for Finance models."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def create_database_engine() -> AsyncEngine:
    settings = get_settings()
    connect_args = {"timeout": 10, "statement_cache_size": 0, "prepared_statement_cache_size": 0}
    if settings.db_null_pool:
        return create_async_engine(settings.database_url, poolclass=NullPool, connect_args=connect_args)
    return create_async_engine(
        settings.database_url,
        pool_size=10,
        max_overflow=10,
        pool_recycle=300,
        connect_args=connect_args,
    )


def set_database_engine(engine: AsyncEngine | None) -> None:
    global _engine, _session_factory
    if engine is not None:
        attach_sql_timing(engine.sync_engine)
    _engine = engine
    _session_factory = None


async def close_database() -> None:
    if _engine is not None:
        await _engine.dispose()
    set_database_engine(None)


def get_database_engine() -> AsyncEngine:
    if _engine is None:
        set_database_engine(create_database_engine())
    assert _engine is not None
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(get_database_engine(), expire_on_commit=False)
    return _session_factory


async def get_session() -> AsyncIterator[AsyncSession]:
    async with get_session_factory()() as session:
        yield session


async def check_db_connection() -> bool:
    try:
        async with get_session_factory()() as session:
            await session.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def run_for_workspaces(callback: Callable[[], Awaitable[object]]) -> None:
    async with get_database_engine().connect() as conn:
        ids = (await conn.execute(text("SELECT id FROM workspace_settings ORDER BY id"))).scalars().all()
    for workspace in ids:
        with workspace_scope(workspace):
            try:
                await callback()
            except Exception:
                logging.getLogger(__name__).exception("Worker failed for workspace %s", workspace)


@event.listens_for(Session, "after_begin")
def scope_transaction(session, transaction, connection):
    workspace = scoped_workspace()
    if workspace is not None and not transaction.nested:
        connection.execute(
            text("SELECT set_config('role', 'let_jer_workspace', true), set_config('app.workspace_id', :workspace, true)"),
            {"workspace": str(workspace)},
        )
