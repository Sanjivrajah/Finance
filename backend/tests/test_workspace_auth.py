"""Exercise cookie sessions and tenant isolation through the normal API and Postgres."""
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from backend.app import create_app
from backend.config import get_settings
from backend.core.events import EventBus
from backend.db import get_database_engine
from backend.services import auth
from backend.tenancy import workspace_scope


@pytest.mark.db
async def test_private_workspaces_and_session_revocation(seeded, monkeypatch):
    users = {email: uuid4() for email in ("first@example.test", "second@example.test")}
    async def provider(credentials, *, signup):
        return None if signup else users[credentials.email]
    monkeypatch.setattr(auth, "verify_credentials", provider)
    monkeypatch.setattr(get_settings(), "finance_auth_local_preview", False)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(transport=transport, base_url="https://owner.test") as first, \
               httpx.AsyncClient(transport=transport, base_url="https://owner.test") as second:
        try:
            assert (await first.get("/api/workspace")).status_code == 401
            for client, email in zip((first, second), users, strict=True):
                details = {"email": email, "password": "sample-password"}
                assert (await client.post("/api/auth/sign-up", json=details)).status_code == 202
                assert (await client.get("/api/auth/session")).status_code == 401
                response = await client.post("/api/auth/sign-in", json=details)
                assert response.status_code == 204
                assert "HttpOnly" in response.headers["set-cookie"] and "Secure" in response.headers["set-cookie"]
                assert (await client.get("/api/auth/session")).status_code == 204
                assert (await client.get("/api/workspace")).json()["workspace_name"] == "My business"
            definition = {"name": "Weekly invoice review", "cron": "0 9 * * 1", "timezone": "Asia/Kuala_Lumpur",
                          "catch_up": "latest", "overdue_days": 0, "skill_file": "List overdue invoices.",
                          "allowed_tools": ["list_overdue_invoices"]}
            plan = await first.post("/api/studio/preview", json={"definition": definition})
            assert plan.status_code == 200, plan.text
            plan = plan.json()
            preview = await first.post("/api/studio/dry-run", json={"definition": plan["definition"],
                                                                   "plan_token": plan["plan_token"]})
            assert preview.status_code == 200, preview.text
            payload = {"definition": plan["definition"], "preview_token": preview.json()["preview_token"]}
            saved = await first.post("/api/studio/tasks", json=payload)
            assert saved.status_code == 200, saved.text
            task = f"/api/studio/tasks/{saved.json()['id']}"
            activated = await first.post(task + "/activate", json={"version": 1, "preview_token": payload["preview_token"]})
            assert activated.status_code == 200, activated.text
            run = await first.post(task + "/run")
            assert run.json()["outcome"] == "completed", run.text
            assert (await second.get("/api/studio/tasks")).json()["tasks"] == []
            assert (await second.get(task + "/runs")).status_code == 404
            assert (await second.post("/api/studio/tasks", json=payload)).status_code == 409
            mem = await first.post("/api/brain/memories", json={"statement": "Delivery requires a signed invoice"})
            assert mem.status_code == 201, mem.text
            resource = "/api/brain/memories/" + str(mem.json()["memory"]["id"])
            assert (await second.get(resource)).status_code == 404
            assert (await second.get("/api/brain/memories")).json()["items"] == []
            assert (await second.get("/api/demo")).status_code == 404
            old = first.cookies.get(auth.COOKIE)
            assert (await first.post("/api/auth/sign-out", headers={"Origin": "https://other.test"})).status_code == 403
            assert (await first.post("/api/auth/sign-out")).status_code == 204
            assert (await first.get(resource, headers={"Cookie": f"{auth.COOKIE}={old}"})).status_code == 401
            await first.post("/api/auth/sign-in", json={"email": next(iter(users)), "password": "sample-password"})
            assert (await first.get(resource)).status_code == 200
            async with get_database_engine().begin() as conn:
                await conn.execute(text("UPDATE finance_auth.sessions SET expires_at=now() WHERE user_id=:id"),
                                   {"id": next(iter(users.values()))})
            assert (await first.get(resource)).status_code == 401
            assert (await second.get("/api/auth/session")).status_code == 204
        finally:
            async with get_database_engine().begin() as conn:
                for user in users.values():
                    await conn.execute(text("DELETE FROM finance_auth.accounts WHERE user_id=:id"), {"id": user})


def test_events_are_private_even_for_open_subscriptions():
    bus = EventBus()
    with workspace_scope(2):
        first = bus.subscribe()
    with workspace_scope(3):
        bus.publish("audit.step", agent="owner", summary="Private")
        assert len(bus.recent()) == 1
    with workspace_scope(2):
        assert first.empty()
        assert bus.recent() == []
