"""Enable the reference Telegram routes and poller in Finance."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from backend.channels import telegram_poll
from backend.channels.telegram import BotApiTelegram, get_telegram, set_telegram
from backend.config import get_settings
from backend.db import get_session_factory
from backend.routes import telegram
from backend.services.policy_store import get_workspace

log = logging.getLogger(__name__)


def register_telegram_routes(app: FastAPI) -> None:
    settings = get_settings()
    if settings.telegram_provider == "telegram" or settings.telegram_simulator_enabled:
        app.include_router(telegram.router, prefix="/api")


async def _prepare_polling() -> bool:
    try:
        async with get_session_factory()() as session:
            workspace = await get_workspace(session)
            if workspace is None:
                log.warning("Telegram polling skipped: initialize the Finance workspace first.")
                return False
            owner = get_settings().telegram_owner_chat_id.strip()
            if owner and workspace.telegram_chat_id != owner:
                workspace.telegram_chat_id = owner
                await session.commit()
    except Exception as exc:
        log.warning("Telegram polling skipped: workspace unavailable (%s).", type(exc).__name__)
        return False
    return True


@asynccontextmanager
async def telegram_lifespan() -> AsyncIterator[None]:
    if not telegram_poll.should_poll() or not await _prepare_polling():
        yield
        return

    client = get_telegram()
    stop = asyncio.Event()
    task = asyncio.create_task(telegram_poll.poll_forever(stop), name="telegram-poll")
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        try:
            with suppress(asyncio.CancelledError):
                await task
        finally:
            if isinstance(client, BotApiTelegram):
                await client.aclose()
            set_telegram(None)
