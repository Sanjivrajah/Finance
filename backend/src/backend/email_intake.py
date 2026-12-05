"""Enable the pinned inbound email routes and IMAP worker in Finance."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from backend.channels import mail_poll
from backend.config import get_settings
from backend.routes import mail_intake


def register_email_intake(app: FastAPI) -> None:
    settings = get_settings()
    if settings.mail_simulator_enabled or mail_poll.should_poll(settings):
        app.include_router(mail_intake.router, prefix="/api")


@asynccontextmanager
async def email_intake_lifespan() -> AsyncIterator[None]:
    if not mail_poll.should_poll():
        yield
        return

    stop = asyncio.Event()
    task = asyncio.create_task(mail_poll.poll_forever(stop), name="imap-poll")
    try:
        yield
    finally:
        stop.set()
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
