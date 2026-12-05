import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from asyncpg import PostgresError
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.db import create_database_engine


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ready", "unavailable"]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    engine = create_database_engine()
    app.state.database = engine
    try:
        yield
    finally:
        await engine.dispose()


app = FastAPI(title="Finance API", lifespan=lifespan)


@app.get(
    "/api/health",
    responses={503: {"model": Health, "description": "Database unavailable"}},
)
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
