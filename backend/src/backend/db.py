import os

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for Finance models."""


def create_database_engine() -> AsyncEngine:
    database_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://finance:finance@127.0.0.1:5432/finance",
    )
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"timeout": 2},
    )
