"""Workspace context inherited by request-scoped services and background tasks."""
from contextlib import contextmanager
from contextvars import ContextVar

_active: ContextVar[int | None] = ContextVar("finance_workspace", default=None)


def scoped_workspace() -> int | None:
    return _active.get()


def current_workspace() -> int:
    return _active.get() or 1


@contextmanager
def workspace_scope(workspace_id: int):
    token = _active.set(workspace_id)
    try:
        yield
    finally:
        _active.reset(token)
