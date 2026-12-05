"""Agents test fixtures (reuses the backend's isolated test DB harness)."""

from __future__ import annotations

from backend.testing import configure_test_env, prepare_test_database

configure_test_env()

import pytest  # noqa: E402

from backend.db import get_session_factory  # noqa: E402
from backend.seed import reset_demo  # noqa: E402

_STATE: dict[str, object] = {}


@pytest.fixture(scope="session")
def migrated_db() -> None:
    if "skip" not in _STATE:
        _STATE["skip"] = prepare_test_database()
    if _STATE["skip"]:
        pytest.skip(str(_STATE["skip"]))


@pytest.fixture
async def session(migrated_db: None):
    async with get_session_factory()() as s:
        await reset_demo(s)
        yield s


@pytest.fixture(params=["python", "langgraph"])
def engine(request: pytest.FixtureRequest, caplog: pytest.LogCaptureFixture):
    """Slice 6c parity gate: run the test on both Finance Controller engines (fresh in-memory checkpoints). On the
    graph engine, a decision that fell back to the direct call (a broken checkpoint) fails the test."""
    from backend.testing import graph_fallbacks, use_engine

    with use_engine(request.param):
        yield request.param
    assert graph_fallbacks(caplog.records) == []
