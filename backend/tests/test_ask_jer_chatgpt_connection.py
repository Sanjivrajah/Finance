"""Drive ChatGPT's authorization-code flow through the owner sign-in API and the MCP transport."""

import base64
import hashlib
import json
from contextlib import asynccontextmanager
from datetime import date
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import httpx2
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import text

from backend.app import create_app
from backend.ask_jer.oauth import APPROVALS_SCOPE, READ_SCOPE, SUPPORTED_SCOPES
from backend.ask_jer.server import create_mcp_app
from backend.config import get_settings
from backend.db import get_database_engine
from backend.models import Transaction
from backend.services import auth

ISSUER = "https://app.example.test"
RESOURCE = "https://ask-jer.example.test/mcp"
CALLBACK = "https://chatgpt.example.test/oauth/callback"
CLIENT = "chatgpt-test"
SECRET = "local-client-secret-used-only-by-tests"
VERIFIER = "deterministic-pkce-test-verifier-with-enough-characters"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
STATE = "demo-client-state"


@pytest.fixture
async def connection(seeded, monkeypatch):
    for key, value in {
        "ASK_JER_OAUTH_ISSUER": ISSUER,
        "ASK_JER_MCP_URL": RESOURCE,
        "ASK_JER_OAUTH_CLIENT_ID": CLIENT,
        "ASK_JER_OAUTH_CLIENT_SECRET": SECRET,
        "ASK_JER_OAUTH_SIGNING_KEY": "isolated-unit-test-signing-key-with-32-plus-characters",
        "ASK_JER_OAUTH_REDIRECT_URIS": f'["{CALLBACK}"]',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(get_settings(), "finance_auth_local_preview", False)

    owners = {email: uuid4() for email in ("first@example.test", "second@example.test")}

    monkeypatch.setattr(get_settings(), "supabase_url", "https://id.example.test")

    async def confirmed_account(transport, request):
        assert request.method == "POST"
        assert str(request.url) == "https://id.example.test/auth/v1/token?grant_type=password"
        credentials = json.loads(request.content)
        assert credentials["password"] == "local-owner-password"
        return httpx.Response(200, json={
            "user": {"id": str(owners[credentials["email"]]), "email_confirmed_at": "2026-01-01T00:00:00Z"},
            "access_token": "synthetic-identity-provider-response",
        })

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", confirmed_account)
    app = create_mcp_app()
    try:
        yield httpx.ASGITransport(app=create_app()), app
    finally:
        async with get_database_engine().begin() as conn:
            for user_id in owners.values():
                await conn.execute(text("DELETE FROM finance_auth.accounts WHERE user_id=:uid"), {"uid": user_id})


async def authorization_request(web, **changes):
    params = {
        "client_id": CLIENT, "redirect_uri": CALLBACK, "scope": READ_SCOPE,
        "code_challenge_method": "S256", "code_challenge": CHALLENGE,
        "response_type": "code", "state": STATE, "resource": RESOURCE,
    }
    return await web.get("/api/oauth/authorize", params=params | changes)


async def start_connection(web, **changes):
    result = await authorization_request(web, **changes)
    assert result.status_code == 303, result.text
    location = urlsplit(result.headers["location"])
    assert location.path == "/auth/connect"
    return parse_qs(location.query)["request"][0]


async def sign_in(web, email):
    response = await web.post("/api/auth/sign-in", json={"email": email, "password": "local-owner-password"})
    assert response.status_code == 204, response.text


async def consent(web, request_id, decision="allow"):
    response = await web.post(
        "/api/oauth/consent", headers={"Origin": ISSUER},
        json={"request": request_id, "decision": decision},
    )
    assert response.status_code == 200, response.text
    callback = urlsplit(response.json()["redirect_uri"])
    assert callback._replace(query="").geturl() == CALLBACK
    params = parse_qs(callback.query)
    assert params["state"] == [STATE] and params["iss"] == [ISSUER]
    return params


async def redeem(client, code, **changes):
    return await client.post(
        "/api/oauth/token", auth=(CLIENT, SECRET),
        data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
            "resource": RESOURCE, "code_verifier": VERIFIER,
        } | changes,
    )


async def refresh(client, token, **changes):
    return await client.post(
        "/api/oauth/token", auth=(CLIENT, SECRET),
        data={"grant_type": "refresh_token", "refresh_token": token, "resource": RESOURCE} | changes,
    )


async def assert_access_rejected(app, token):
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app)) as http:
        rejected = await http.post(
            RESOURCE, headers={"Authorization": f"Bearer {token}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "get_profile", "arguments": {}}},
        )
        assert rejected.status_code == 401
        assert "resource_metadata=" in rejected.headers["www-authenticate"]


@asynccontextmanager
async def mcp_connection(app, token):
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), headers={"Authorization": f"Bearer {token}"}
    ) as http:
        async with streamable_http_client(RESOURCE, http_client=http) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=10) as client:
                await client.initialize()
                yield client


async def read_own_invoice(app, token, customer):
    async with mcp_connection(app, token) as client:
        result = await client.call_tool("list_overdue_invoices", {})
        assert not result.is_error, result.content
        assert [row["customer"] for row in result.structured_content["invoices"]] == [customer]
        detail = await client.call_tool("get_receivable_invoice", {"source_reference": "AJ-CHAT-1"})
        assert not detail.is_error
        assert detail.structured_content["customer"] == customer
        profile = await client.call_tool("get_profile", {})
        assert not profile.is_error
        return profile.structured_content["id"]


@pytest.mark.db
async def test_chatgpt_connects_to_the_signed_in_owners_invoices(connection, session):
    web_transport, mcp = connection
    async with mcp.router.lifespan_context(mcp):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=mcp)) as http:
            challenge = await http.post(RESOURCE, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert challenge.status_code == 401
            metadata = await http.get("https://ask-jer.example.test/.well-known/oauth-protected-resource/mcp")
            assert metadata.json()["authorization_servers"] == [ISSUER]
            assert metadata.json()["resource"] == RESOURCE

        async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as client:
            metadata = (await client.get("/.well-known/oauth-authorization-server")).json()
            assert metadata["scopes_supported"] == list(SUPPORTED_SCOPES)
            assert metadata["issuer"] == ISSUER
            assert metadata["authorization_endpoint"] == ISSUER + "/api/oauth/authorize"
            assert metadata["token_endpoint"] == ISSUER + "/api/oauth/token"
            assert "S256" in metadata["code_challenge_methods_supported"]

            profiles = []
            for email, customer in (("first@example.test", "Kopi"), ("second@example.test", "Kedai")):
                async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as web:
                    request_id = await start_connection(web)
                    preview = "/api/oauth/consent"
                    assert (await web.get(preview, params={"request": request_id})).status_code == 401
                    await sign_in(web, email)
                    grant = await web.get(preview, params={"request": request_id})
                    assert grant.status_code == 200 and grant.json()["scope"] == READ_SCOPE
                    workspace = await auth.session_workspace(web.cookies[auth.COOKIE])
                    session.add(Transaction(
                        workspace_id=workspace, record_code="AJ-CHAT-1", reference_no="INV-001",
                        type="invoice", direction="in", amount_sen=2500, channel="web",
                        proof_status="receipt_only", approval_status="approved", counterparty_name=customer,
                        date=date(2020, 1, 1), due_date=date(2020, 1, 2),
                    ))
                    await session.commit()
                    code = (await consent(web, request_id))["code"][0]
                    response = await redeem(client, code)
                    assert response.status_code == 200, response.text
                    assert response.headers["cache-control"] == "no-store"
                    tokens = response.json()
                    assert tokens["scope"] == READ_SCOPE and tokens["token_type"].lower() == "bearer"
                    profile = await read_own_invoice(mcp, tokens["access_token"], customer)
                    assert profile
                    profiles.append(profile)

                    renewed = await refresh(client, tokens["refresh_token"])
                    assert renewed.status_code == 200, renewed.text
                    assert renewed.json()["refresh_token"] != tokens["refresh_token"]
                    assert await read_own_invoice(mcp, renewed.json()["access_token"], customer) == profile
                    reconnected_code = (await consent(web, await start_connection(web)))["code"][0]
                    reconnected = await redeem(client, reconnected_code)
                    assert reconnected.status_code == 200

                    repeated = await refresh(client, tokens["refresh_token"])
                    assert repeated.status_code == 400 and repeated.json()["error"] == "invalid_grant"
                    await assert_access_rejected(mcp, renewed.json()["access_token"])
                    revoked = await refresh(client, renewed.json()["refresh_token"])
                    assert revoked.status_code == 400 and revoked.json()["error"] == "invalid_grant"
                    assert await read_own_invoice(mcp, reconnected.json()["access_token"], customer) == profile
            assert profiles[0] != profiles[1]


@pytest.mark.db
async def test_chatgpt_consent_and_code_binding(connection):
    web_transport, _ = connection
    async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as web:
        await sign_in(web, "first@example.test")
        declined = await consent(web, await start_connection(web), "deny")
        assert declined["error"] == ["access_denied"] and "code" not in declined

        invalid_callback = await authorization_request(web, redirect_uri=CALLBACK + "/unexpected")
        assert invalid_callback.status_code == 400
        assert "location" not in invalid_callback.headers
        for change, expected in (
            ({"scope": "other:read"}, "invalid_scope"),
            ({"scope": APPROVALS_SCOPE}, "invalid_scope"),
            ({"resource": "https://elsewhere.example.test/mcp"}, "invalid_target"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
        ):
            rejected = await authorization_request(web, **change)
            assert rejected.status_code == 303
            returned = urlsplit(rejected.headers["location"])
            assert returned._replace(query="").geturl() == CALLBACK
            assert parse_qs(returned.query) == {"state": [STATE], "error": [expected], "iss": [ISSUER]}
        for override in (
            {"code_verifier": "a-different-pkce-verifier-with-more-than-43-characters"},
            {"redirect_uri": CALLBACK + "/unexpected"},
            {"resource": "https://elsewhere.example.test/mcp"},
        ):
            code = (await consent(web, await start_connection(web)))["code"][0]
            denied = await redeem(web, code, **override)
            assert denied.status_code == 400 and "access_token" not in denied.json()
        code = (await consent(web, await start_connection(web)))["code"][0]
        assert (await redeem(web, code)).status_code == 200
        replay = await redeem(web, code)
        assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"


@pytest.mark.db
async def test_chatgpt_token_expiry_and_browser_consent_binding(connection):
    web_transport, app = connection
    async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as web:
        await sign_in(web, "first@example.test")
        request_id = await start_connection(web)
        async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as other_browser:
            await sign_in(other_browser, "second@example.test")
            denied = await other_browser.post(
                "/api/oauth/consent", headers={"Origin": ISSUER},
                json={"request": request_id, "decision": "allow"},
            )
            assert denied.is_client_error and "redirect_uri" not in denied.json()

        viewed = await web.get("/api/oauth/consent", params={"request": request_id})
        assert viewed.status_code == 200
        await sign_in(web, "second@example.test")
        switched = await web.post(
            "/api/oauth/consent", headers={"Origin": ISSUER},
            json={"request": request_id, "decision": "allow"},
        )
        assert switched.is_client_error and "redirect_uri" not in switched.json()

        code = (await consent(web, await start_connection(web)))["code"][0]
        tokens = (await redeem(web, code)).json()
        async with get_database_engine().begin() as conn:
            await conn.execute(text("""
                UPDATE finance_auth.oauth_grants SET access_expires_at=now()
                WHERE user_id = (SELECT user_id FROM finance_auth.sessions WHERE digest=:digest)
            """), {"digest": auth.digest(web.cookies[auth.COOKIE])})
        async with app.router.lifespan_context(app):
            for invalid in (tokens["access_token"], "invalid-example-access-token", web.cookies[auth.COOKIE]):
                await assert_access_rejected(app, invalid)

@pytest.mark.db
async def test_approval_read_requires_separate_consent(connection):
    web_transport, _ = connection
    both = f"{READ_SCOPE} {APPROVALS_SCOPE}"
    async with httpx.AsyncClient(transport=web_transport, base_url=ISSUER) as web:
        await sign_in(web, "first@example.test")
        code = (await consent(web, await start_connection(web)))["code"][0]
        refused = await redeem(web, code, scope=both)
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_scope"
        invoice_only = (await redeem(web, code)).json()
        refused = await refresh(web, invoice_only["refresh_token"], scope=both)
        assert refused.status_code == 400 and refused.json()["error"] == "invalid_scope"
        assert (await refresh(web, invoice_only["refresh_token"])).json()["scope"] == READ_SCOPE

        request_id = await start_connection(web, scope=f"{APPROVALS_SCOPE} {READ_SCOPE}")
        info = await web.get("/api/oauth/consent", params={"request": request_id})
        assert info.json()["scope"] == both
        code = (await consent(web, request_id))["code"][0]
        combined = (await redeem(web, code)).json()
        assert combined["scope"] == both
        assert (await refresh(web, combined["refresh_token"])).json()["scope"] == both
