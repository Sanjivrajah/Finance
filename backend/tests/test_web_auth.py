"""Exercise the browser account contract with a deterministic GoTrue token exchange."""

import base64
import hashlib
import json
from urllib.parse import urlsplit

import httpx
import pytest

from backend.app import create_app
from backend.config import get_settings
from backend.services import web_auth

ORIGIN = "https://let-jer.example"
USER_ID = "2871eff0-f65f-4c1e-ba91-e4c06450c322"
EMAIL = "owner@example.test"
PASSWORD = "example-only-password"


@pytest.fixture
async def browser(migrated_db, monkeypatch):
    settings = {
        "WEB_AUTH_ENABLED": "true", "WEB_AUTH_ORIGIN": ORIGIN,
        "SUPABASE_URL": "https://accounts.example", "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_fixture",
        "WEB_AUTH_WORKSPACE_MEMBERS": USER_ID,
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                     base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
            yield client
    finally:
        get_settings.cache_clear()


def mock_provider(monkeypatch, respond):
    def exchange(request):
        assert request.url.host == "accounts.example"
        assert request.headers["apikey"] == "sb_publishable_fixture"
        return respond(request, json.loads(request.content))

    monkeypatch.setattr(web_auth, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(exchange)))


def signed_in():
    return httpx.Response(200, json={"user": {"id": USER_ID}, "expires_in": 1800,
                                    "access_token": "provider-access", "refresh_token": "provider-refresh"})


async def test_email_login_rotates_and_revokes_opaque_session(browser, monkeypatch):
    def respond(request, data):
        assert request.url.params["grant_type"] == "password"
        if data != {"email": EMAIL, "password": PASSWORD}:
            return httpx.Response(400, json={"error_code": "invalid_credentials"})
        return signed_in()

    mock_provider(monkeypatch, respond)
    assert (await browser.get("/api/auth/session")).status_code == 401
    assert (await browser.post("/api/auth/sign-in", json={"email": EMAIL, "password": "wrong"})).status_code == 401
    login = await browser.post("/api/auth/sign-in", json={"email": EMAIL, "password": PASSWORD})
    assert login.status_code == 204 and not login.content
    cookie = next(value for value in login.headers.get_list("set-cookie") if value.startswith("__Host-let-jer-session="))
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    assert "provider-" not in cookie and USER_ID not in cookie and cookie.startswith("__Host-")
    assert (await browser.get("/api/auth/session")).json() == {"user": {"id": USER_ID}}
    first = browser.cookies.get("__Host-let-jer-session")
    assert (await browser.post("/api/auth/sign-in", json={"email": EMAIL, "password": PASSWORD})).status_code == 204
    second = browser.cookies.get("__Host-let-jer-session")
    assert first != second
    second_cookie = {"Cookie": f"__Host-let-jer-session={second}"}
    assert (await browser.get("/api/auth/session", headers={"Cookie": f"__Host-let-jer-session={first}"})).status_code == 401
    assert (await browser.post("/api/auth/sign-out", headers={"Origin": "https://other.example"})).status_code == 403
    assert (await browser.get("/api/auth/session")).status_code == 200
    assert (await browser.post("/api/auth/sign-out")).status_code == 204
    assert (await browser.get("/api/auth/session", headers=second_cookie)).status_code == 401


async def test_email_confirmation_binds_callback_to_browser_and_state(browser, monkeypatch):
    challenge = ""
    redirect_to = ""
    exchanges = []

    def respond(request, data):
        nonlocal challenge, redirect_to
        if request.url.path == "/auth/v1/signup":
            assert data["code_challenge_method"] == "s256"
            challenge = data["code_challenge"]
            redirect_to = request.url.params["redirect_to"]
            return httpx.Response(200, json={"id": USER_ID})
        assert request.url.params["grant_type"] == "pkce" and data["auth_code"] == "fixture-code"
        verifier = data["code_verifier"]
        assert base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=") == challenge
        exchanges.append(verifier)
        return signed_in()

    mock_provider(monkeypatch, respond)
    status = await browser.post("/api/auth/sign-up", json={"email": EMAIL, "password": PASSWORD})
    assert status.status_code == 202
    assert (await browser.get("/api/auth/session")).status_code == 401
    assert urlsplit(redirect_to).netloc == "let-jer.example"
    actual = redirect_to + "&code=fixture-code"
    unbound = await browser.get(actual, headers={"Cookie": ""})
    assert unbound.headers["location"] == "/auth/sign-in?error=confirmation" and not exchanges
    wrong_state = await browser.get("/api/auth/callback?state=wrong&code=fixture-code")
    assert wrong_state.headers["location"] == "/auth/sign-in?error=confirmation" and not exchanges
    valid = await browser.get(actual)
    assert valid.headers["location"] == "/#mission-control" and valid.status_code == 303
    assert valid.headers["cache-control"] == "private, no-store" and len(exchanges) == 1
    assert (await browser.get("/api/auth/session")).json() == {"user": {"id": USER_ID}}
    assert (await browser.get(actual)).headers["location"] == "/auth/sign-in?error=confirmation" and len(exchanges) == 1
    await browser.post("/api/auth/sign-out")


async def test_autoconfirm_signup_and_input_errors(browser, monkeypatch):
    def respond(request, data):
        assert request.url.path == "/auth/v1/signup"
        if data["email"] == "throttled@example.test":
            return httpx.Response(429)
        return signed_in()

    mock_provider(monkeypatch, respond)
    data = {"email": EMAIL, "password": PASSWORD}
    for path in ("sign-up", "sign-in", "sign-out"):
        assert (await browser.post("/api/auth/" + path, json=data, headers={"Origin": "null"})).status_code == 403
    invalid = await browser.post("/api/auth/sign-up", json={**data, "email": []})
    assert invalid.status_code == 422 and PASSWORD not in invalid.text
    assert (await browser.post("/api/auth/sign-up", json={**data, "password": "short"})).status_code == 422
    assert (await browser.post("/api/auth/sign-up", json={**data, "email": "throttled@example.test"})).status_code == 429
    assert (await browser.post("/api/auth/sign-up", json=data)).status_code == 204
    assert (await browser.get("/api/auth/session")).json() == {"user": {"id": USER_ID}}
    await browser.post("/api/auth/sign-out")
