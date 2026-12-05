import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from asyncpg import PostgresError
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.db import close_database, create_database_engine, set_database_engine
from backend.email_intake import email_intake_lifespan, register_email_intake
from backend.follow_up_runtime import follow_up_lifespan
from backend.invoice_integration import invoice_lifespan, mount_invoicing
from backend.receipt_capture import initialize_workspace, register_capture_routes
from backend.routes import agents, brain, dashboard, follow_ups, studio, treasury, voice
from backend.studio_runtime import studio_lifespan
from backend.telegram_intake import register_telegram_routes, telegram_lifespan


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ready", "unavailable"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_database_engine()
    app.state.database = engine
    set_database_engine(engine)
    try:
        try:
            await initialize_workspace()
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            logging.getLogger(__name__).warning("Workspace initialization failed: %s", type(exc).__name__)
        async with follow_up_lifespan(), telegram_lifespan(), email_intake_lifespan(), invoice_lifespan(), studio_lifespan():
            yield
    finally:
        await close_database()


async def health(request: Request, response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    try:
        async with (
            asyncio.timeout(3),
            request.app.state.database.connect() as connection,
        ):
            await connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, PostgresError, OSError, TimeoutError):
        response.status_code = 503
        return Health(status="degraded", database="unavailable")
    return Health(status="ok", database="ready")



def create_app() -> FastAPI:
    application = FastAPI(title="Finance API", lifespan=lifespan)
    application.add_api_route(
        "/api/health", health, methods=["GET"],
        responses={503: {"model": Health, "description": "Database unavailable"}},
    )
    register_capture_routes(application)
    register_telegram_routes(application)
    register_email_intake(application)
    for module in (follow_ups, dashboard, treasury, agents, voice, brain, studio):
        application.include_router(module.router, prefix="/api")
    mount_invoicing(application)
    return application


app = create_app()
