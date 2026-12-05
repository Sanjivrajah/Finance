"""A Supabase account can open books only after assignment to this deployment."""

import httpx
import pytest
from fastapi import Request

from backend.app import create_app
from backend.config import get_settings
from backend.services import web_auth
from backend.workspace_access import session_events

ORIGIN = "https://letjer.example.test"
OWNER = "f2281e1c-74a1-49dc-8af6-d56253f70ea4"
OTHER = "103aee7b-e839-4ab5-bbe4-8386d60d10e2"


@pytest.fixture
async def web_client(monkeypatch, migrated_db):
    monkeypatch.setenv("WEB_AUTH_ENABLED", "true")
    monkeypatch.setenv("WEB_AUTH_ORIGIN", ORIGIN)
    monkeypatch.setenv("WEB_AUTH_WORKSPACE_MEMBERS", OWNER)
    monkeypatch.setenv("CORS_ORIGINS", "https://other.example.test")
    monkeypatch.setenv("SUPABASE_URL", "https://identity.example.test")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "synthetic")
    get_settings.cache_clear()

    async def identity_exchange(path, payload, params, *, fallback_status):
        user_id = OWNER if payload["email"] == "owner@example.test" else OTHER
        return {"user": {"id": user_id}, "access_token": "synthetic", "expires_in": 3600}

    monkeypatch.setattr(web_auth, "exchange", identity_exchange)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url=ORIGIN) as client:
            yield client
    finally:
        get_settings.cache_clear()


async def sign_in(client, email):
    response = await client.post("/api/auth/sign-in", json={"email": email, "password": "example-password"},
                                 headers={"Origin": ORIGIN})
    assert response.status_code == 204


async def test_finance_endpoints_require_an_assigned_account(web_client):
    routes = [
        ("GET", "/api/workspace"),
        ("GET", "/api/documents/1/file"),
        ("GET", "/api/invoices/1/pdf"),
        ("GET", "/api/events/stream"),
        ("GET", "/api/invoices/events"),
        ("POST", "/api/approvals/1/decide"),
        ("GET", "/api/export/ledger"),
        ("POST", "/api/voice/session"),
    ]
    for method, path in routes:
        denied = await web_client.request(method, path)
        assert denied.status_code == 401
        assert "no-store" in denied.headers["cache-control"]
    assert (await web_client.get("/api/health")).status_code == 200

    await sign_in(web_client, "new-owner@example.test")
    for method, path in routes:
        assert (await web_client.request(method, path)).status_code == 403
    assert (await web_client.get("/api/auth/session")).status_code == 403

    await sign_in(web_client, "owner@example.test")
    response = await web_client.get("/api/capture/status")
    assert response.status_code == 200
    assert "private" in response.headers["cache-control"] and "no-store" in response.headers["cache-control"]
    cross_origin = await web_client.get("/api/capture/status", headers={"Origin": "https://other.example.test"})
    assert "access-control-allow-origin" not in cross_origin.headers
    for headers in [{}, {"Origin": "https://other.example.test"}]:
        response = await web_client.post("/api/approvals/1/decide", headers=headers)
        assert response.status_code == 403
    # A same-origin request gets as far as the actual endpoint's required body validation.
    assert (await web_client.post("/api/approvals/1/decide", headers={"Origin": ORIGIN})).status_code == 422


async def test_open_event_feed_stops_after_sign_out(web_client):
    await sign_in(web_client, "owner@example.test")
    cookie = web_client.build_request("GET", "/api/events/stream").headers["cookie"]
    stream_request = Request({"type": "http", "headers": [(b"cookie", cookie.encode())]})
    closed = False

    async def feed():
        nonlocal closed
        try:
            yield "first event"
            yield "private update after logout"
        finally:
            closed = True

    stream = session_events(stream_request, feed())
    assert await anext(stream) == "first event"
    assert (await web_client.post("/api/auth/sign-out", headers={"Origin": ORIGIN})).status_code == 204
    assert await anext(stream, None) is None
    assert closed
