"""FastAPI application factory for SusunAI2."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.config import get_settings
from backend.routes import (
    agents,
    approvals,
    audit,
    bank,
    brain,
    capture,
    dashboard,
    demo,
    documents,
    events,
    follow_ups,
    health,
    invoices,
    mail,
    policy,
    settings as settings_route,
    telegram,
    transactions,
    treasury,
    voice,
)
from backend.services import runtime_workers

log = logging.getLogger("susunai")


async def _apply_telegram_owner() -> None:
    """``TELEGRAM_OWNER_CHAT_ID`` (if set) becomes the workspace's owner chat."""
    owner = get_settings().telegram_owner_chat_id.strip()
    if not owner:
        return
    from backend.db import get_session_factory
    from backend.services import policy_store

    async with get_session_factory()() as session:
        ws = await policy_store.get_workspace(session)
        if ws is not None and ws.telegram_chat_id != owner:
            ws.telegram_chat_id = owner
            await session.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    if settings.auto_seed_demo:
        try:
            from backend.db import get_session_factory
            from backend.seed import seed_if_empty

            async with get_session_factory()() as session:
                if await seed_if_empty(session):
                    log.warning("Seeded demo workspace Kopi & Co Sdn Bhd")
        except Exception as exc:  # DB down or not migrated — API still starts
            log.warning("Demo auto-seed skipped: %s", exc)
    with contextlib.suppress(Exception):
        await _apply_telegram_owner()

    # Slice 6c: the follow-up graph's checkpoints (only with ORCHESTRATOR_ENGINE=langgraph), before any loop runs.
    from backend.routes.agent_deps import close_graph_store, open_graph_store

    store = await open_graph_store()
    if store:
        log.warning("Finance Controller engine: LangGraph (checkpoints: %s)", store)

    # Slice 3 background work inside the API process: managed by runtime_workers so Settings can hot-reload them.
    await runtime_workers.start_all()
    try:
        yield
    finally:
        await runtime_workers.stop_all()
        with contextlib.suppress(Exception):
            await close_graph_store()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=f"{settings.app_name} API", version="0.6.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/")
    async def root() -> dict[str, str]:
        return {"app": settings.app_name, "docs": "/docs", "health": "/api/health"}

    for module in (
        health, events, capture, documents, approvals, policy, audit, demo, bank, transactions,
        follow_ups, dashboard, telegram, mail, invoices, treasury, voice, brain, agents, settings_route,
    ):  # fmt: skip
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
