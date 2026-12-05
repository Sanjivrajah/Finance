"""Local Telegram long-polling (Slice 3): ``getUpdates`` in a background task of the API process.

Started from the FastAPI lifespan only when ``TELEGRAM_PROVIDER=telegram`` and ``TELEGRAM_BOT_TOKEN`` is set.
No webhook, no public URL, no Business Connected Mode (see docs/FUTURE-SCALING.md, Phase C).
"""

from __future__ import annotations

import asyncio
import logging

from backend.channels import telegram_bot
from backend.channels.telegram import BotApiTelegram, TelegramError, get_telegram
from backend.config import get_settings

log = logging.getLogger("finance.telegram")

POLL_TIMEOUT_SECONDS = 25


def should_poll() -> bool:
    s = get_settings()
    return s.telegram_provider == "telegram" and bool(s.telegram_bot_token)


async def poll_forever(stop: asyncio.Event) -> None:
    client = get_telegram()
    if not isinstance(client, BotApiTelegram):
        log.warning("Telegram polling not started: %s", getattr(client, "reason", "provider is not 'telegram'"))
        return
    try:
        me = await client.get_me()
        log.warning("Telegram bot @%s is listening (long-polling).", me.get("username"))
    except TelegramError as exc:
        log.warning("Telegram bot can't start: %s", exc)
        return
    offset: int | None = None
    backoff = 2.0
    while not stop.is_set():
        try:
            updates = await client.get_updates(offset, POLL_TIMEOUT_SECONDS)
            backoff = 2.0
        except TelegramError as exc:
            log.warning("Telegram getUpdates failed (retrying in %.0fs): %s", backoff, exc)
            try:
                await asyncio.wait_for(stop.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                pass
            backoff = min(backoff * 2, 60.0)
            continue
        for update in updates:
            offset = int(update.get("update_id", 0)) + 1
            try:
                await telegram_bot.handle_update(update)
            except Exception:  # one bad update must never stop the bot
                log.exception("Telegram update %s failed", update.get("update_id"))
