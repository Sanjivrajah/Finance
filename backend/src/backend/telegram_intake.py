"""Enable the reference Telegram routes and poller in Finance."""

import asyncio
import logging

from fastapi import FastAPI

from backend.channels import telegram_poll
from backend.channels.telegram import BotApiTelegram, get_telegram
from backend.config import get_settings
from backend.db import get_session_factory
from backend.routes import telegram
from backend.services.policy_store import get_workspace

log = logging.getLogger(__name__)


def register_telegram_routes(app: FastAPI) -> None:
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


async def poll_telegram(stop: asyncio.Event) -> None:
    client = get_telegram()
    try:
        await telegram_poll.poll_forever(stop)
    finally:
        if isinstance(client, BotApiTelegram):
            await client.aclose()
