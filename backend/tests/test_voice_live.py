"""Voice CFO on GPT-Live (``VOICE_PROVIDER=live``), offline: OpenAI's ``POST /v1/live/sessions`` is a mock transport.

Covers: the session start returns no credential at all (only where to post the SDP offer); our backend creates the
Live call with the key, the voice prompt and the Responses delegation (backend model, rules, the same Voice CFO
tools) and limits what the browser's data channel may send; one call per session; upstream errors never leak the
key; the shared two-step confirmation still needs the owner's own "yes"; the per-minute + backend-token cost; and
the "it's sent / done" claim check on the Voice CFO's transcript lines.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from backend.channels import live
from backend.config import Settings
from backend.core.clock import FrozenClock, set_clock
from backend.services import voice as vsvc

pytestmark = pytest.mark.usefixtures("engine")  # Slice 6c parity gate: python and langgraph engines

KL = ZoneInfo("Asia/Kuala_Lumpur")
DEMO_NOW = datetime(2026, 12, 2, 10, 0, tzinfo=KL)
SECRET_KEY = "sk-proj-TEST-do-not-leak-0123456789"
OFFER = "v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n"
ANSWER = "v=0\r\no=- 3 4 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\na=sendrecv\r\n"


def _live_settings(**over) -> Settings:
    values = {"model_provider": "openai", "voice_provider": "live", "openai_api_key": SECRET_KEY, **over}
    return Settings(_env_file=None, **values)


@pytest.fixture
async def day(migrated_db: None):
    from backend.db import get_session_factory
    from backend.seed import reset_demo

    clk = FrozenClock(DEMO_NOW.astimezone(timezone.utc))
    set_clock(clk)
    async with get_session_factory()() as s:
        await reset_demo(s)
    yield clk
    set_clock(None)
    live.set_transport(None)


@pytest.fixture
async def api(day, monkeypatch):
    from backend.app import create_app

    settings = _live_settings()
    monkeypatch.setattr("finance_agents.voice_cfo.get_settings", lambda: settings)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://localhost") as c:
        yield c


def _mock_live(captured: list[httpx.Request], *, status: int = 201, body: dict | None = None, error: str | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if status >= 400:
            return httpx.Response(status, json={"error": {"message": error or "nope"}})
        return httpx.Response(status, json=body or {"session": {"id": "live_123"}, "transport": {"type": "webrtc", "sdp": ANSWER}})

    return httpx.MockTransport(handler)


async def start(api: httpx.AsyncClient) -> dict:
    res = await api.post("/api/voice/session")
    assert res.status_code == 200, res.text
    return res.json()


async def connect(api: httpx.AsyncClient, sid: str, sdp: str = OFFER) -> httpx.Response:
    return await api.post(f"/api/voice/session/{sid}/connect", json={"sdp": sdp})


def _db():
    from backend.db import get_session_factory

    return get_session_factory()()


# --------------------------------------------------------------------------------------- session & call


@pytest.mark.db
async def test_live_session_start_returns_no_credential_only_where_to_connect(api: httpx.AsyncClient) -> None:
    body = await start(api)
    sid = body["session_id"]
    assert body["provider"] == "live" and body["model"] == "gpt-live-1.1" and body["backend_model"] == "gpt-6-luna"
    assert body["client_secret"] is None and body["connect_url"] == f"/api/voice/session/{sid}/connect"
    assert SECRET_KEY not in json.dumps(body)
    async with _db() as s:
        ev = await vsvc.session_start(s, sid)
    assert ev is not None and ev.details_json["provider"] == "live"
    assert ev.details_json["backend"] == {"model": "gpt-6-luna", "service_tier": ""} and "gpt-6-luna" in ev.summary


@pytest.mark.db
async def test_connect_creates_the_live_call_server_side_with_delegated_tools(api: httpx.AsyncClient) -> None:
    from finance_agents.voice_cfo import TOOLS

    sent: list[httpx.Request] = []
    live.set_transport(_mock_live(sent))
    sid = (await start(api))["session_id"]
    res = await connect(api, sid)
    assert res.status_code == 200, res.text
    out = res.json()
    assert out == {"session_id": sid, "live_session_id": "live_123", "sdp": ANSWER}
    assert res.headers["cache-control"] == "no-store" and SECRET_KEY not in res.text

    req = sent[0]
    assert str(req.url) == "https://api.openai.com/v1/live/sessions" and req.headers["authorization"] == f"Bearer {SECRET_KEY}"
    payload = json.loads(req.content)
    assert payload["transport"] == {"type": "webrtc", "sdp": OFFER}
    cfg = payload["session"]
    assert cfg["model"] == "gpt-live-1.1" and cfg["audio"] == {"output": {"voice": "marin"}}
    assert len(cfg["safety_identifier"]) == 32 and SECRET_KEY not in json.dumps(cfg)
    # the voice prompt says how to speak and when to delegate; the business rules live in the backend prompt
    assert "Delegation policy:" in cfg["instructions"] and "Wednesday 2 December 2026" in cfg["instructions"]
    assert "Kedai Maju" in cfg["instructions"]  # names the owner may say, for recognition
    assert cfg["delegation"]["type"] == "responses"
    backend = cfg["delegation"]["responses"]
    assert backend["model"] == "gpt-6-luna" and backend["reasoning"] == {"effort": "low"} and "service_tier" not in backend
    assert backend["tool_choice"] == "auto" and backend["parallel_tool_calls"] is True
    assert [t["name"] for t in backend["tools"]] == [t["name"] for t in TOOLS]
    assert all(t["strict"] is False and t["type"] == "function" for t in backend["tools"])
    for must in ("never add, subtract, round", "confirm_action", "red rule", "voice model"):
        assert must in backend["instructions"], must
    # the page can't rewrite the session: no session.update from the browser's data channel
    allowed = cfg["client"]["data_channel"]["allowed_client_events"]
    assert "session.update" not in allowed and {"response.item.create", "response.create", "session.close"} <= set(allowed)

    async with _db() as s:
        assert await vsvc.live_connected(s, sid)
        steps = [e for e in await vsvc.steps(s, sid) if (e.details_json or {}).get("tool") == vsvc.LIVE_CONNECT]
    assert len(steps) == 1 and steps[0].details_json["output"]["live_session_id"] == "live_123"


@pytest.mark.db
async def test_one_call_per_session_and_only_for_live_sessions(api: httpx.AsyncClient, monkeypatch) -> None:
    sent: list[httpx.Request] = []
    live.set_transport(_mock_live(sent))
    sid = (await start(api))["session_id"]
    assert (await connect(api, sid)).status_code == 200
    again = await connect(api, sid)
    assert again.status_code == 409 and "already connected" in again.json()["detail"] and len(sent) == 1
    # an offer that isn't SDP never reaches OpenAI
    sid2 = (await start(api))["session_id"]
    bad = await connect(api, sid2, sdp="not an sdp offer at all")
    assert bad.status_code == 400 and len(sent) == 1
    # a Realtime or simulated session can't open a Live call
    monkeypatch.setattr("finance_agents.voice_cfo.get_settings", lambda: Settings(model_provider="fake", _env_file=None))
    fake_sid = (await start(api))["session_id"]
    assert (await connect(api, fake_sid)).status_code == 409 and len(sent) == 1
    assert (await connect(api, "vs_0000000000000000")).status_code == 404


@pytest.mark.db
async def test_upstream_errors_never_leak_the_key(api: httpx.AsyncClient, monkeypatch) -> None:
    live.set_transport(_mock_live([], status=401, error=f"Incorrect API key provided: {SECRET_KEY}"))
    sid = (await start(api))["session_id"]
    res = await connect(api, sid)
    assert res.status_code == 502 and SECRET_KEY not in res.text and "[key]" in res.text
    async with _db() as s:
        assert not await vsvc.live_connected(s, sid)  # a failed call can be retried
    # an answer that isn't an SDP answer (or echoes the key) is not forwarded
    for body in ({"session": {"id": "live_1"}, "transport": {"sdp": SECRET_KEY}}, {"session": {"id": "bad id!"}, "transport": {"sdp": ANSWER}}):
        live.set_transport(_mock_live([], body=body))
        res = await connect(api, (await start(api))["session_id"])
        assert res.status_code == 502 and SECRET_KEY not in res.text
    # live mode without a key is a clear 503 before anything is created
    monkeypatch.setattr("finance_agents.voice_cfo.get_settings", lambda: _live_settings(openai_api_key=""))
    res = await api.post("/api/voice/session")
    assert res.status_code == 503 and "OPENAI_API_KEY" in res.json()["detail"]


# --------------------------------------------------------------------------------------- the same guardrails


@pytest.mark.db
async def test_a_delegated_confirm_still_needs_the_owners_own_yes(api: httpx.AsyncClient) -> None:
    sid = (await start(api))["session_id"]

    async def line(role: str, text: str) -> dict:
        res = await api.post("/api/voice/transcript", json={"session_id": sid, "role": role, "text": text})
        assert res.status_code == 200, res.text
        return res.json()

    async def tool(name: str, **arguments) -> dict:
        res = await api.post(f"/api/voice/tools/{name}", json={"session_id": sid, "arguments": arguments, "call_id": "call_1"})
        assert res.status_code == 200, res.text
        return res.json()

    await line("user", "approve the reminder to Kedai Maju")
    card = await tool("approve_and_send", counterparty="Kedai Maju")
    assert card["status"] == "confirm" and card["card"]["state"] == "pending"
    # the backend model calling confirm_action on its own is refused: no yes after the card
    assert (await tool("confirm_action"))["status"] == "refused"
    # the voice model claiming success before anything ran is flagged
    claim = await line("assistant", "I've sent the reminder to Kedai Maju.")
    assert claim["unconfirmed_claim"] is True
    # a longer "no …" is a new request for the voice model, not a short "not now" for the app to run
    assert (await line("user", "no wait, what about Apex Trading first then?"))["control_intent"] is None
    assert (await line("user", "not now"))["control_intent"] == "cancel_action"
    # the owner's short yes is recognised from their own words, so the app runs it (the server re-checks it)
    yes = await line("user", "yes, send it")
    assert yes["control_intent"] == "confirm_action"
    done = await tool("confirm_action")
    assert done["status"] == "done" and done["card"]["state"] == "confirmed"
    again = await tool("confirm_action")  # the backend model handing the same yes over later changes nothing
    assert again["status"] == "error" and again["output"]["card_state"] == "confirmed"
    ok = await line("assistant", "Done — the reminder to Kedai Maju goes out in 8 seconds.")
    assert ok["unconfirmed_claim"] is False and ok["unverified_amounts"] == []
    # with no card open, a yes is just conversation; "undo" is always the undo control
    assert (await line("user", "yes"))["control_intent"] is None
    assert (await line("user", "undo"))["control_intent"] == "undo_last_send"


@pytest.mark.db
async def test_end_prices_voice_minutes_plus_backend_tokens(api: httpx.AsyncClient) -> None:
    sid = (await start(api))["session_id"]
    usage = {"live_seconds": 60, "backend_input": 10_000, "backend_cached": 2_000, "backend_output": 500}
    res = await api.post(f"/api/voice/session/{sid}/end", json={"duration_ms": 62_000, "usage": usage})
    assert res.status_code == 200, res.text
    # 1 min x $0.05 + (8,000 x $0.10 + 2,000 x $0.01 + 500 x $0.50) / 1M
    assert res.json()["cost_usd"] == 0.0511 and res.json()["duration"] == "1:02"


# --------------------------------------------------------------------------------------- claim detection (pure)


@pytest.mark.parametrize(
    ("text", "claim"),
    [
        ("I've sent the reminder to Kedai Maju.", True),
        ("Done — it goes out in 8 seconds.", True),
        ("Sent!", True),
        ("It's approved and in your books.", True),
        ("Okay, the expense has been logged as SA-0431.", True),
        ("Reminder dah hantar.", True),
        ("Nothing has been sent yet.", False),
        ("Once you say yes, it's sent.", False),
        ("I haven't sent anything.", False),
        ("Shall I send the reminder to Kedai Maju?", False),
        ("Say 'yes, send it' or tap Approve & send.", False),
        ("OK, not now — nothing was changed.", False),
        ("Your cash today is RM 53,643.40.", False),
        ("Belum dihantar lagi.", False),
    ],
)
def test_claims_completion(text: str, claim: bool) -> None:
    assert vsvc.claims_completion(text) is claim
