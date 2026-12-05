from contextlib import asynccontextmanager

import pytest
from asyncpg import InvalidPasswordError
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from backend.app import app


@pytest.mark.parametrize(
    "database_error",
    [
        None,
        OperationalError(None, None, OSError("connection refused")),
        InvalidPasswordError("password authentication failed"),
    ],
    ids=["ready", "connection-refused", "invalid-password"],
)
def test_health(monkeypatch, database_error):
    queries = []

    class Database:
        @asynccontextmanager
        async def connect(self):
            if database_error is not None:
                raise database_error
            yield self

        async def execute(self, statement):
            queries.append(str(statement))

        async def dispose(self):
            pass

    async def initialize_workspace():
        pass

    monkeypatch.setattr("backend.app.initialize_workspace", initialize_workspace)
    monkeypatch.setattr("backend.app.create_database_engine", Database)
    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.headers["Cache-Control"] == "no-store"
    if database_error is None:
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "database": "ready"}
        assert queries == ["SELECT 1"]
    else:
        assert response.status_code == 503
        assert response.json() == {"status": "degraded", "database": "unavailable"}
        assert queries == []
