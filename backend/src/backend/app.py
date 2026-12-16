import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from asyncpg import PostgresError
from fastapi import Depends, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.ask_jer import authorization
from backend.core.sql_timing import SqlTimingMiddleware
from backend.workspace_access import WorkspaceAccess
from backend.routes import auth
from backend.config import get_settings
from backend.db import close_database, create_database_engine, get_database_engine, set_database_engine
from backend.email_intake import register_email_intake
from backend.follow_up_runtime import follow_up_lifespan
from backend.invoice_integration import invoice_lifespan, mount_invoicing
from backend.local_admin import require_local_admin
from backend.receipt_capture import initialize_workspace, register_capture_routes
from backend.routes import agents, brain, dashboard, demo, follow_ups, settings, studio, treasury, voice
from backend.studio_runtime import studio_lifespan
from backend.telegram_intake import register_telegram_routes


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    app: str
    model_provider: str
    telegram_provider: str
    mail_provider: str
    mail_inbound_provider: str
    orchestrator_engine: str
    database_connected: bool
    database: Literal["ready", "unavailable"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_database_engine()
    app.state.database = engine
    set_database_engine(engine)
    try:
        try:
            if get_settings().finance_auth_local_preview and get_settings().auto_seed_demo and get_settings().finance_local_admin:
                from backend.db import get_session_factory
                from backend.seed import seed_if_empty

                async with get_session_factory()() as session:
                    await seed_if_empty(session)
            else:
                await initialize_workspace()
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            logging.getLogger(__name__).warning("Workspace initialization failed: %s", type(exc).__name__)
        async with follow_up_lifespan(), invoice_lifespan(), studio_lifespan():
            yield
    finally:
        await close_database()


async def health(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    try:
        async with (
            asyncio.timeout(3),
            get_database_engine().connect() as connection,
        ):
            await connection.execute(text("SELECT 1"))
    except (SQLAlchemyError, PostgresError, OSError, TimeoutError):
        response.status_code = 503
    ready = response.status_code != 503
    cfg = get_settings()
    return Health(status="ok" if ready else "degraded", database="ready" if ready else "unavailable",
                  app=cfg.app_name, model_provider=cfg.model_provider, telegram_provider=cfg.telegram_provider,
                  mail_provider=cfg.mail_provider, mail_inbound_provider=cfg.mail_inbound_provider,
                  orchestrator_engine=cfg.engine, database_connected=ready)


class _NonStreamGZipMiddleware:
    """Compress JSON/API payloads while leaving SSE streams unbuffered."""

    def __init__(self, app, minimum_size: int = 1000) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope.get("path", "").endswith(("/events/stream", "/invoices/events")):
            return await self.app(scope, receive, send)
        return await self.gzip(scope, receive, send)


def create_app() -> FastAPI:
    application = FastAPI(title="let jer API", lifespan=lifespan)
    application.add_api_route(
        "/api/health", health, methods=["GET"],
        responses={503: {"model": Health, "description": "Database unavailable"}},
    )
    application.add_middleware(_NonStreamGZipMiddleware, minimum_size=1000)
    application.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list,
                               allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

    @application.get("/")
    async def root():
        return {"app": get_settings().app_name, "docs": "/docs", "health": "/api/health"}

    for local_router in (demo.router, settings.router):
        application.include_router(local_router, prefix="/api", dependencies=[Depends(require_local_admin)])
    application.include_router(auth.router)
    application.include_router(authorization.router)
    application.add_middleware(WorkspaceAccess)
    application.add_middleware(SqlTimingMiddleware)
    register_capture_routes(application)
    register_telegram_routes(application)
    register_email_intake(application)
    for module in (follow_ups, dashboard, treasury, agents, voice, brain, studio):
        application.include_router(module.router, prefix="/api")
    mount_invoicing(application)
    return application


app = create_app()
