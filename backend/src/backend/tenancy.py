"""Workspace context inherited by request-scoped services and background tasks."""
from contextlib import contextmanager
from contextvars import ContextVar

_active: ContextVar[int | None] = ContextVar("finance_workspace", default=None)


_source: ContextVar[str | None] = ContextVar("finance_request_source", default=None)


def request_source() -> str | None:
    return _source.get()


def scoped_workspace() -> int | None:
    return _active.get()


def current_workspace() -> int:
    return _active.get() or 1


@contextmanager
def workspace_scope(workspace_id: int, *, source: str | None = None):
    token = _active.set(workspace_id)
    source_token = _source.set(source)
    try:
        yield
    finally:
        _source.reset(source_token)
        _active.reset(token)
