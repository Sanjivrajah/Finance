"""Connect the reference receipt routes to the Finance API."""

import logging

from fastapi import FastAPI

from backend.config import get_settings
from backend.db import get_session_factory
from backend.routes import approvals, audit, bank, capture, documents, events, policy
from backend.routes.health import workspace_summary

log = logging.getLogger(__name__)


async def seed_capture_demo() -> None:
    if not get_settings().auto_seed_demo:
        return
    from backend.seed import seed_if_empty

    try:
        async with get_session_factory()() as session:
            await seed_if_empty(session)
    except Exception as exc:
        log.warning("Demo auto-seed skipped: %s", exc)


def register_capture_routes(app: FastAPI) -> None:
    for module in (capture, bank, documents, approvals, audit, policy, events):
        app.include_router(module.router, prefix="/api")
    app.add_api_route("/api/workspace", workspace_summary, methods=["GET"])
