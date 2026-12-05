"""Exercise cookie sessions and tenant isolation through the normal API and Postgres."""
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from backend.app import create_app
from backend.config import get_settings
from backend.core.events import EventBus
from backend.db import get_database_engine, get_session_factory
from backend.models import Transaction
from backend.services import auth
from backend.tenancy import workspace_scope
from backend.testing import sample_pdf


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
            mem = await first.post("/api/brain/memories", json={"statement": "Delivery requires a signed invoice"})
            assert mem.status_code == 201, mem.text
            resource = "/api/brain/memories/" + str(mem.json()["memory"]["id"])
            assert (await second.get(resource)).status_code == 404
            assert (await second.get("/api/brain/memories")).json()["items"] == []
            assert (await second.get("/api/demo")).status_code == 404

            workspace = await auth.session_workspace(first.cookies.get(auth.COOKIE))
            assert workspace is not None
            with workspace_scope(workspace):
                async with get_session_factory()() as session:
                    entry = Transaction(
                        workspace_id=workspace, record_code="SA-1000", type="expense", amount_sen=4890,
                        direction="out", channel="web", proof_status="missing_receipt", approval_status="approved",
                    )
                    session.add(entry)
                    await session.commit()
            proof_path = f"/api/transactions/{entry.id}/proof/invoice"
            fields = {"reference_no": "INV-1000", "total_sen": 4890}
            assert (await second.put(proof_path, data=fields)).status_code == 404
            pdf = sample_pdf("speedmart")
            saved = await first.put(proof_path, data=fields, files={"file": pdf})
            assert saved.status_code == 200, saved.text
            invoice = saved.json()["detail"]["cards"]["invoice"]
            assert invoice["ref"] == "INV-1000" and invoice["total_sen"] == 4890
            assert (await first.get(invoice["document"]["url"])).content == pdf[1]
            assert (await second.get(invoice["document"]["url"])).status_code == 404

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
