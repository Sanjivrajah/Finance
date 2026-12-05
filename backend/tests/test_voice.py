"""Slice 5 · Voice CFO & Demo Scenario Injector (offline: MODEL_PROVIDER=fake, OpenAI replaced by a mock transport).

Covers: the ephemeral-token endpoint never leaks the API key; tool results equal ``treasury.heads_up()`` and the
approvals counts exactly; the two-step confirmation (nothing changes before a real "yes"); voice approval → Amber +
8s Undo + ``decided_via="voice"`` + "You approved it by voice" in the audit trail; red items refused; undo by voice;
``log_cash_expense`` through the Policy Gate; the injector's idempotent, audited scenarios; and the whole fake voice
flow end to end. The demo day is frozen at Wednesday 2 Dec 2026, 10:00 KL (payroll is Friday).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import func, select

from backend.channels import realtime
from backend.config import Settings
from backend.core.clock import FrozenClock, set_clock
from backend.models import Approval, AuditEvent, FollowUp, Transaction
from backend.services import approvals as approvals_svc
from backend.services import treasury as t
from backend.services import voice as vsvc

pytestmark = pytest.mark.usefixtures("engine")  # Slice 6c parity gate: python and langgraph engines

KL = ZoneInfo("Asia/Kuala_Lumpur")
DEMO_NOW = datetime(2026, 12, 2, 10, 0, tzinfo=KL)
SECRET_KEY = "sk-proj-TEST-do-not-leak-0123456789"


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
    realtime.set_transport(None)


@pytest.fixture
async def api(day, monkeypatch):
    from backend.config import get_settings
    monkeypatch.setenv("FINANCE_LOCAL_ADMIN", "true")
    get_settings.cache_clear()
    from backend.app import create_app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://localhost") as c:
        yield c
    get_settings.cache_clear()


def _db():
    from backend.db import get_session_factory

    return get_session_factory()()


async def new_session(api: httpx.AsyncClient) -> str:
    res = await api.post("/api/voice/session")
    assert res.status_code == 200, res.text
    return res.json()["session_id"]


async def say(api: httpx.AsyncClient, sid: str, text: str) -> None:
    """What the Realtime model's input transcription event would deliver for the owner's words."""
    res = await api.post("/api/voice/transcript", json={"session_id": sid, "role": "user", "text": text})
    assert res.status_code == 200, res.text


async def tool(api: httpx.AsyncClient, sid: str, name: str, **arguments) -> dict:
    res = await api.post(f"/api/voice/tools/{name}", json={"session_id": sid, "arguments": arguments})
    assert res.status_code == 200, res.text
    return res.json()


async def kedai(session) -> tuple[Approval, FollowUp, Transaction]:
    fu = (await session.execute(select(FollowUp).where(FollowUp.counterparty_name == "Kedai Maju"))).scalar_one()
    approval = (await session.execute(select(Approval).where(Approval.follow_up_id == fu.id, Approval.status == "pending"))).scalar_one()
    txn = await session.get(Transaction, fu.transaction_id)
    return approval, fu, txn


def steps_of(body: dict) -> list[str]:
    return [s["step_title"] for s in body["steps"]]


# --------------------------------------------------------------------------------------- session & token


@pytest.mark.db
async def test_fake_session_is_deterministic_and_has_no_credential(api: httpx.AsyncClient) -> None:
    body = (await api.post("/api/voice/session")).json()
    assert body["provider"] == "fake" and body["client_secret"] is None and body["connect_url"] is None
    assert body["session_id"].startswith("vs_") and body["undo_seconds"] == 8
    names = [x["name"] for x in body["tools"]]
    assert {"get_summary", "get_cash_runway", "list_approvals", "check_emails", "approve_and_send", "send_gap_reminders",
            "undo_last_send", "log_cash_expense", "stage_chaser_reminder", "confirm_action", "cancel_action"} <= set(names)  # fmt: skip
    assert "Wednesday 2 December 2026" in body["instructions"] and "Manglish" in body["instructions"]
    # the owner's words are audited: the session start is on the trail, under Voice CFO
    async with _db() as s:
        start = await vsvc.session_start(s, body["session_id"])
        assert start is not None and start.actor_name == "Voice CFO" and start.details_json["provider"] == "fake"


def _live_settings(**over) -> Settings:
    return Settings(model_provider="openai", voice_provider="openai", openai_api_key=SECRET_KEY, _env_file=None, **over)


def _mock_openai(captured: list[httpx.Request], *, value: str = "ek_test_123", status: int = 200, error: str | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": error or "nope"}})
        return httpx.Response(200, json={"value": value, "expires_at": 1_800_000_060,
                                         "session": {"id": "sess_1", "model": "gpt-realtime-2.1"}})  # fmt: skip

    return httpx.MockTransport(handler)


@pytest.mark.db
async def test_openai_session_returns_only_an_ephemeral_secret(api: httpx.AsyncClient, monkeypatch) -> None:
    sent: list[httpx.Request] = []
    realtime.set_transport(_mock_openai(sent))
    monkeypatch.setattr("finance_agents.voice_cfo.get_settings", lambda: _live_settings())
    from finance_agents.voice_cfo import VoiceCFO

    async with _db() as s:
        out = await VoiceCFO.from_settings().start_session(s, settings=_live_settings())
    assert out["client_secret"] == {"value": "ek_test_123", "expires_at": 1_800_000_060}
    assert out["connect_url"] == "https://api.openai.com/v1/realtime/calls" and out["model"] == "gpt-realtime-2.1"
    assert SECRET_KEY not in json.dumps(out)  # the real key never leaves the server

    # what we asked OpenAI for: the real key in the header only, a 60 s secret, the pinned GA model, tools baked in
    req = sent[0]
    assert str(req.url) == "https://api.openai.com/v1/realtime/client_secrets"
    assert req.headers["authorization"] == f"Bearer {SECRET_KEY}" and len(req.headers["openai-safety-identifier"]) == 32
    payload = json.loads(req.content)
    assert payload["expires_after"] == {"anchor": "created_at", "seconds": 60}
    cfg = payload["session"]
    assert (cfg["type"], cfg["model"], cfg["audio"]["output"]["voice"]) == ("realtime", "gpt-realtime-2.1", "marin")
    assert cfg["reasoning"] == {"effort": "low"} and cfg["tool_choice"] == "auto"
    assert cfg["audio"]["input"]["transcription"]["model"] == "gpt-4o-mini-transcribe"
    assert {x["name"] for x in cfg["tools"]} == {x["name"] for x in out["tools"]}
    assert SECRET_KEY not in cfg["instructions"]


@pytest.mark.db
async def test_the_route_never_returns_the_api_key_even_when_openai_misbehaves(api: httpx.AsyncClient, monkeypatch) -> None:
    from finance_agents import voice_cfo

    live = _live_settings()
    monkeypatch.setattr(voice_cfo, "get_settings", lambda: live)
    monkeypatch.setattr("backend.channels.realtime.get_settings", lambda: live)
    monkeypatch.setattr("backend.config.get_settings", lambda: live)

    # OpenAI hands back the real key (or anything that isn't an ek_ client secret): refused, never forwarded
    for bad in (SECRET_KEY, "ek-not-quite", ""):
        realtime.set_transport(_mock_openai([], value=bad))
        res = await api.post("/api/voice/session")
        assert res.status_code == 502 and SECRET_KEY not in res.text
    # an auth error that echoes the key is scrubbed
    realtime.set_transport(_mock_openai([], status=401, error=f"Incorrect API key provided: {SECRET_KEY}"))
    res = await api.post("/api/voice/session")
    assert res.status_code == 502 and SECRET_KEY not in res.text and "[key]" in res.text
    # openai mode without a key is a clear 503, not a crash
    monkeypatch.setattr(voice_cfo, "get_settings", lambda: Settings(model_provider="openai", voice_provider="openai", openai_api_key="", _env_file=None))
    res = await api.post("/api/voice/session")
    assert res.status_code == 503 and "OPENAI_API_KEY" in res.json()["detail"]


# --------------------------------------------------------------------------------------- read tools


@pytest.mark.db
async def test_cash_tool_matches_the_forecast_exactly(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    res = await tool(api, sid, "get_cash_runway")
    assert res["status"] == "ok"
    async with _db() as s:
        hu = await t.heads_up(s)
    out = res["output"]
    assert out["cash_today"] == t.rm(hu["cash_today_sen"]) == "RM 53,643.40"
    assert out["lowest_point"] == t.rm(hu["lowest_sen"]) == "RM 24,628.56"
    assert out["shortfall"] == t.rm(hu["shortfall_sen"]) == "RM 5,371.44"
    assert out["safety_buffer"] == t.rm(hu["safety_buffer_sen"]) == "RM 30,000.00"
    assert out["lowest_point_if_they_pay"] == t.rm(hu["lowest_with_fixes_sen"]) == "RM 31,928.56" and out["closes_gap"] is True
    assert out["lowest_point_date"] == "Friday 4 December" and out["cause"].startswith("Payroll · RM 28,000.00")
    assert [c["customer"] for c in out["customers_to_chase"]] == [x["counterparty"] for x in hu["fix_customers"]] == ["Kedai Maju", "Apex Trading"]
    assert out["total_to_chase"] == t.rm(hu["fix_total_sen"]) == "RM 7,300.00"
    for fragment in ("RM 53,643.40", "RM 24,628.56", "RM 5,371.44", "Friday 4 December", "Kedai Maju", "Apex Trading", "RM 31,928.56"):
        assert fragment in res["say"], fragment
    assert "waiting for your OK" in res["say"]  # Kedai Maju's reminder is drafted; Apex's isn't yet


@pytest.mark.db
async def test_approvals_and_summary_tools_match_the_screens(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    counts = (await api.get("/api/approvals")).json()["counts"]
    res = await tool(api, sid, "list_approvals", filter="all")
    assert res["output"]["needs_your_ok"] == counts["needs_approval"] and res["output"]["held_back"] == counts["blocked"]
    listed = {i["approval_id"]: i for i in res["output"]["items"]}
    shown = {a["id"]: a for a in (await api.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"]}
    shown.update({a["id"]: a for a in (await api.get("/api/approvals", params={"tab": "blocked"})).json()["items"]})
    assert set(listed) <= set(shown)
    assert all(i["status"] == ("held back" if shown[k]["status"] == "blocked" else "needs your OK") for k, i in listed.items())
    # Mission Control's own words are read back verbatim
    mc = (await api.get("/api/dashboard/summary")).json()
    summary = await tool(api, sid, "get_summary")
    assert summary["output"]["headline"] == mc["headline"] and summary["output"]["owed_to_you"] == t.rm(mc["owed"]["amount_sen"])
    assert summary["output"]["needs_you_count"] == mc["needs_you_total"]
    assert summary["output"]["recent_email_replies_count"] == 0 and summary["output"]["recent_email_replies"] == []
    one = await tool(api, sid, "list_approvals", counterparty="Kedai Maju")
    assert one["output"]["items"] and all("Kedai" in i["what"] for i in one["output"]["items"])


@pytest.mark.db
async def test_voice_check_emails_summary_and_reply_approval_flow(
    api: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid = await new_session(api)

    # 1. Empty inbox cleanly reported
    empty = await tool(api, sid, "check_emails")
    assert empty["status"] == "ok" and empty["output"]["count"] == 0 and "No new emails" in empty["say"]

    # 2. Customer replies by email (promise to pay) → creates an Amber reply draft
    async with _db() as s:
        _, fu, _ = await kedai(s)
    sim = await api.post(
        "/api/mail/simulate/reply",
        data={"follow_up_id": str(fu.id), "body": "Hi, sorry for the delay — we will pay by Friday."},
    )
    assert sim.status_code == 200, sim.text
    reply_approval_id = sim.json()["approval_id"]

    # 3. Direct tool + FakeVoiceCFO typed turns surface the reply with zero unverified amounts
    res = await tool(api, sid, "check_emails")
    assert res["status"] == "ok" and res["output"]["count"] == 1 and res["output"]["pending_reply_drafts"] == 1
    first_email = res["output"]["emails"][0]
    assert first_email["counterparty"] == "Kedai Maju" and first_email["invoice_ref"] == "INV-1042"
    assert first_email["classification"] == "promise_to_pay"
    assert first_email["reply_draft_waiting"] is True and first_email["approval_id"] == reply_approval_id

    turn_check = (await api.post("/api/voice/turn", json={"session_id": sid, "text": "any new email replies?"})).json()
    assert [r["tool"] for r in turn_check["results"]] == ["check_emails"]
    assert "Kedai Maju" in turn_check["reply"] and "INV-1042" in turn_check["reply"] and turn_check["unverified_amounts"] == []

    turn_who = (await api.post("/api/voice/turn", json={"session_id": sid, "text": "did Kedai Maju reply?"})).json()
    assert [r["tool"] for r in turn_who["results"]] == ["check_emails"]
    assert "Kedai Maju" in turn_who["reply"]

    # 4. get_summary includes concise recent_email_replies count + list
    summary = await tool(api, sid, "get_summary")
    assert summary["output"]["recent_email_replies_count"] == 1
    assert any("Kedai Maju" in line for line in summary["output"]["recent_email_replies"])
    assert "recent email" in summary["say"]

    # 5. Seamless follow-up with approve_and_send still requires confirmation card + spoken yes + 8s Undo
    prep = (await api.post("/api/voice/turn", json={"session_id": sid, "text": "approve the reply to Kedai Maju"})).json()
    assert [r["tool"] for r in prep["results"]] == ["approve_and_send"]
    assert prep["card"]["state"] == "pending" and prep["card"]["title"] == "Send reply to Kedai Maju"

    confirmed = (await api.post("/api/voice/turn", json={"session_id": sid, "text": "yes, send it"})).json()
    assert [r["tool"] for r in confirmed["results"]] == ["confirm_action"] and confirmed["results"][0]["status"] == "done"
    assert confirmed["results"][0]["ui"]["pending_send"][0]["undo_ms_left"] == 8000
    async with _db() as s:
        ap = await s.get(Approval, reply_approval_id)
        assert ap is not None and ap.status == "approved" and ap.tier == "amber" and ap.decided_via == "voice"

    # 6. Best-effort IMAP poll failure in check_emails never crashes the tool
    from backend.channels import mail_poll
    from backend.config import get_settings

    monkeypatch.setenv("MAIL_INBOUND_PROVIDER", "imap")
    get_settings.cache_clear()
    monkeypatch.setattr(mail_poll, "should_poll", lambda *a, **kw: True)

    async def boom(*_a, **_kw):
        raise RuntimeError("IMAP timeout")

    monkeypatch.setattr(mail_poll, "poll_once", boom)
    try:
        res_err = await tool(api, sid, "check_emails")
        assert res_err["status"] == "ok" and res_err["output"]["polled_inbox"] is False
    finally:
        get_settings.cache_clear()


# --------------------------------------------------------------------------------------- two-step confirmation


@pytest.mark.db
async def test_voice_approval_is_two_step_amber_with_undo_and_audited(api: httpx.AsyncClient, tg) -> None:
    sid = await new_session(api)
    async with _db() as s:
        approval, fu, txn = await kedai(s)
        before = approval.id
    await say(api, sid, "approve the reminder to Kedai Maju")
    card = await tool(api, sid, "approve_and_send", counterparty="Kedai Maju")
    assert card["status"] == "confirm" and card["card"]["state"] == "pending" and card["card"]["amount"] == "RM 4,200.00"
    assert card["card"]["title"] == "Send reminder to Kedai Maju" and "INV-1042" in card["card"]["subtitle"]
    assert card["card"]["draft"]["to"] == "ali@kedaimaju.my" and "INV-1042" in card["card"]["draft"]["subject"]
    assert card["card"]["say_hint"] == "or just say “yes, send it”" and card["card"]["confirm_label"] == "Approve & send"
    cid = card["card"]["id"]

    # nothing has changed yet
    async with _db() as s:
        same = await s.get(Approval, before)
        assert same.status == "pending" and same.decided_via is None and (same.payload_json or {}).get("send_state") is None
        assert (await s.get(FollowUp, fu.id)).send_after is None

    # "yes" without the owner having said it → refused
    refused = await tool(api, sid, "confirm_action", confirmation_id=cid)
    assert refused["status"] == "refused" and "clear yes" in refused["say"]
    await say(api, sid, "hmm, what was the amount again?")
    assert (await tool(api, sid, "confirm_action", confirmation_id=cid))["status"] == "refused"
    async with _db() as s:
        assert (await s.get(Approval, before)).status == "pending"

    # an explicit spoken yes → approved by voice, Amber, 8 s Undo
    await say(api, sid, "yes, send it")
    done = await tool(api, sid, "confirm_action", confirmation_id=cid)
    assert done["status"] == "done" and "8 seconds" in done["say"]
    assert done["ui"]["pending_send"][0]["undo_ms_left"] == 8000 and done["card"]["state"] == "confirmed"
    async with _db() as s:
        approved = await s.get(Approval, before)
        assert (approved.status, approved.tier, approved.decided_via) == ("approved", "amber", "voice")
        assert approved.payload_json["send_state"] == "scheduled" and approved.decided_by == "Chuan Zhe"
        assert (await s.get(FollowUp, fu.id)).status == "handling"

    # the audit trail on SA-0387 reads "You approved it by voice", with the yes and the card before it
    trail = (await api.get(f"/api/audit/{txn.record_code}")).json()
    titles = steps_of(trail)
    assert "You approved it by voice" in titles
    assert titles.index("Prepared a confirmation: Send reminder to Kedai Maju") < titles.index("You said yes: Send reminder to Kedai Maju") < titles.index(
        "You approved it by voice")  # fmt: skip
    yes = next(s for s in trail["steps"] if s["step_title"].startswith("You said yes"))
    assert yes["actor_name"] == "You (by voice)" and "yes, send it" in yes["summary"]

    # the same "yes" can't run it twice (double click + spoken yes)
    again = await tool(api, sid, "confirm_action", confirmation_id=cid)
    assert again["status"] == "error" and "already done" in again["say"]
    async with _db() as s:
        n = (await s.execute(select(func.count()).select_from(AuditEvent).where(AuditEvent.step_title == "You approved it by voice",
                                                                                AuditEvent.record_code == txn.record_code))).scalar_one()
        assert n == 1


@pytest.mark.db
async def test_a_yes_said_before_the_card_does_not_count_and_no_cancels(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    await say(api, sid, "yes please")  # said before any card exists
    card = (await tool(api, sid, "approve_and_send", counterparty="Kedai Maju"))["card"]
    assert (await tool(api, sid, "confirm_action", confirmation_id=card["id"]))["status"] == "refused"
    await say(api, sid, "tak nak, nanti dulu")  # BM: "no, later"
    assert (await tool(api, sid, "confirm_action", confirmation_id=card["id"]))["status"] == "refused"  # "no" is never a yes
    cancelled = await tool(api, sid, "cancel_action", confirmation_id=card["id"])
    assert cancelled["status"] == "cancelled" and cancelled["card"]["state"] == "declined"
    async with _db() as s:
        approval, fu, txn = await kedai(s)  # still pending, still not sent
        assert approval.status == "pending" and fu.send_after is None
    assert "You said not now: Send reminder to Kedai Maju" in steps_of((await api.get(f"/api/audit/{txn.record_code}")).json())
    # a declined card can't be revived by a later yes
    await say(api, sid, "yes send it")
    late = await tool(api, sid, "confirm_action", confirmation_id=card["id"])
    assert late["status"] == "error" and "not now" in late["say"]


@pytest.mark.db
async def test_the_owners_request_is_never_mistaken_for_their_yes(api: httpx.AsyncClient) -> None:
    """The Realtime API delivers input transcripts asynchronously: the opening request can land AFTER the card exists."""
    sid = await new_session(api)
    card = (await tool(api, sid, "approve_and_send", counterparty="Kedai Maju"))["card"]
    await say(api, sid, "What's our cash before payroll, and approve the reminder to Kedai Maju")  # arrives late
    res = await tool(api, sid, "confirm_action", confirmation_id=card["id"])
    assert res["status"] == "refused" and "clear yes" in res["say"]
    async with _db() as s:
        assert (await kedai(s))[0].status == "pending"


@pytest.mark.db
async def test_yes_words_in_english_bm_and_manglish() -> None:
    for yes in ("yes, send it", "Yes!", "ya", "boleh lah", "hantar", "ok can", "approve", "approve it", "go ahead", "setuju", "okay",
                "yes please send them", "Ya, hantar", "yes, log it", "you can send it", "you can said it", "you may send it",
                "you can go ahead"):  # fmt: skip
        assert vsvc.is_affirmative(yes), yes
    for no in ("no", "not now", "tak nak", "nanti", "wait", "don't send it", "you can't send it", "yes but wait", "what was the amount?", "hmm", "", "okay, how much?",
               "approve the reminder to Kedai Maju", "What's our cash before payroll, and approve the reminder to Kedai Maju",
               "send the reminder to Apex Trading"):  # fmt: skip
        assert not vsvc.is_affirmative(no), no
    assert vsvc.is_negative("jangan hantar") and vsvc.is_negative("not now") and not vsvc.is_negative("yes send it")


@pytest.mark.db
async def test_card_click_approves_without_a_spoken_yes_and_expired_cards_do_nothing(api: httpx.AsyncClient, day) -> None:
    sid = await new_session(api)
    card = (await tool(api, sid, "approve_and_send", counterparty="Kedai Maju"))["card"]
    res = await api.post(f"/api/voice/confirmations/{card['id']}", json={"session_id": sid, "decision": "confirm"})
    assert res.status_code == 200 and res.json()["status"] == "done"
    async with _db() as s:
        fu_id = (await s.execute(select(FollowUp.id).where(FollowUp.counterparty_name == "Kedai Maju"))).scalar_one()
        row = (await s.execute(select(Approval).where(Approval.follow_up_id == fu_id, Approval.status == "approved")
                               .order_by(Approval.decided_at.desc()))).scalars().first()  # fmt: skip
        assert row is not None and row.decided_via == "ui" and row.payload_json["send_state"] == "scheduled"
    assert any(s.startswith("You clicked Approve") for s in steps_of((await api.get(f"/api/voice/session/{sid}")).json()))

    # a card nobody answers expires after 3 minutes: a late "yes" changes nothing
    sid2 = await new_session(api)
    card2 = (await tool(api, sid2, "send_gap_reminders"))["card"]
    day.advance(181)
    await say(api, sid2, "yes send them")
    stale = await tool(api, sid2, "confirm_action", confirmation_id=card2["id"])
    assert stale["status"] == "error" and "expired" in stale["say"]
    async with _db() as s:
        assert (await s.execute(select(func.count()).select_from(FollowUp).where(FollowUp.send_after.is_not(None)))).scalar_one() <= 1


@pytest.mark.db
async def test_red_items_cannot_be_approved_by_voice(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    async with _db() as s:
        blocked = (await s.execute(select(Approval).where(Approval.status == "blocked").order_by(Approval.id))).scalars().all()
    assert blocked
    for a in blocked:
        res = await tool(api, sid, "approve_and_send", approval_id=a.id)
        assert res["status"] == "refused" and "can't approve that by voice" in res["say"] and res["card"] is None and res["ui"]["open"]["id"] == a.id
        await say(api, sid, "yes approve it")
        assert (await tool(api, sid, "confirm_action"))["status"] == "error"  # there is no card to confirm
    async with _db() as s:
        assert {a.status for a in (await s.execute(select(Approval).where(Approval.id.in_([b.id for b in blocked])))).scalars()} == {"blocked"}
        # nothing the Voice CFO does can approve a held-back item: the service refuses it even when asked directly
        with pytest.raises(approvals_svc.DecisionError):
            await approvals_svc.decide(s, blocked[0].id, approvals_svc.DecideInput(decision="approve", decided_via="voice"))
    trail = (await api.get(f"/api/voice/session/{sid}")).json()
    assert any(x.startswith("Refused by voice: held back") for x in steps_of(trail))
    # a "pick the amount" item needs the screen too (the owner must choose a number, not the model)
    amount = await tool(api, sid, "approve_and_send", counterparty="Mydin")
    assert amount["status"] == "refused" and "148.50" in amount["say"] and "198.50" in amount["say"]


# --------------------------------------------------------------------------------------- undo, gap reminders, expenses


@pytest.mark.db
async def test_undo_by_voice_inside_the_window_and_too_late_after(api: httpx.AsyncClient, day) -> None:
    sid = await new_session(api)
    nothing = await tool(api, sid, "undo_last_send")
    assert nothing["status"] == "error" and "Nothing is in its undo window" in nothing["say"]
    card = (await tool(api, sid, "approve_and_send", counterparty="Kedai Maju"))["card"]
    await say(api, sid, "yes, send it")
    await tool(api, sid, "confirm_action", confirmation_id=card["id"])
    day.advance(3)
    await say(api, sid, "undo!")
    undone = await tool(api, sid, "undo_last_send")
    assert undone["status"] == "done" and "Kedai Maju" in undone["say"] and "didn't go out" in undone["say"]
    async with _db() as s:
        approval, fu, txn = await kedai(s)
        assert approval.status == "pending" and fu.send_after is None and approval.payload_json["send_state"] == "undone"
    undo_step = next(x for x in (await api.get(f"/api/audit/{txn.record_code}")).json()["steps"] if x["step_title"] == "You undid the send")
    assert "by voice" in undo_step["summary"] and undo_step["details"]["via"] == "voice"

    # approve again and let the window close: too late
    card2 = (await tool(api, sid, "approve_and_send", counterparty="Kedai Maju"))["card"]
    await say(api, sid, "yes")
    await tool(api, sid, "confirm_action", confirmation_id=card2["id"])
    day.advance(9)
    late = await tool(api, sid, "undo_last_send")
    assert late["status"] == "error" and "Nothing is in its undo window" in late["say"]


@pytest.mark.db
async def test_gap_reminders_by_voice_stay_amber_and_use_the_chaser(api: httpx.AsyncClient, tg) -> None:
    sid = await new_session(api)
    res = await tool(api, sid, "send_gap_reminders")
    assert res["status"] == "confirm" and res["card"]["title"] == "Send both reminders" and res["card"]["amount"] == "RM 7,300.00"
    assert "RM 31,928.56" in res["say"] and [x["label"] for x in res["card"]["lines"]] == ["Kedai Maju", "Apex Trading"]
    async with _db() as s:
        assert (await s.execute(select(func.count()).select_from(FollowUp).where(FollowUp.send_after.is_not(None)))).scalar_one() == 0
    await say(api, sid, "yes, send them")
    done = await tool(api, sid, "confirm_action")  # the model may omit the id: the open card is used
    assert done["status"] == "done" and len(done["ui"]["pending_send"]) == 2
    assert [f["undo_ms_left"] for f in done["ui"]["pending_send"]] == [8000, 8000]
    async with _db() as s:
        sent = list((await s.execute(select(Approval).where(Approval.status == "approved", Approval.decided_via == "voice"))).scalars())
        assert len(sent) == 2 and {a.tier for a in sent} == {"amber"} and {a.payload_json["send_state"] for a in sent} == {"scheduled"}
    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["fix_line"].startswith("Reminders are going out to Kedai Maju and Apex Trading")
    # asking again changes nothing and doesn't offer to send twice
    again = await tool(api, sid, "send_gap_reminders")
    assert again["status"] == "error" and "already gone out" in again["say"]


@pytest.mark.db
async def test_cash_expense_goes_through_the_collector_and_policy_gate(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    async with _db() as s:
        before = (await s.execute(select(func.count()).select_from(Transaction))).scalar_one()
    card = await tool(api, sid, "log_cash_expense", amount_rm="45", paid_to="Pasar Borong", what="ice")
    assert card["status"] == "confirm" and card["card"]["amount"] == "RM 45.00" and card["card"]["subtitle"] == "Paid to Pasar Borong"
    async with _db() as s:  # nothing written yet
        assert (await s.execute(select(func.count()).select_from(Transaction))).scalar_one() == before
    await say(api, sid, "yes, log it")
    done = await tool(api, sid, "confirm_action", confirmation_id=card["card"]["id"])
    assert done["status"] == "done" and done["output"]["status"] == "auto_posted" and done["output"]["tier"] == "green"
    code = done["output"]["record_code"]
    trail = (await api.get(f"/api/audit/{code}")).json()
    assert any(s["actor_name"] == "Collector" for s in trail["steps"]) and any(s["actor_type"] == "policy" for s in trail["steps"])
    assert trail["status"] == "auto_posted"

    # a big expense is not auto-posted: Rule #3 (over RM 2,000) makes it wait for the owner
    big = await tool(api, sid, "log_cash_expense", amount_rm="2500", paid_to="Mydin", what="a new fridge")
    await say(api, sid, "ya log it")
    bigdone = await tool(api, sid, "confirm_action", confirmation_id=big["card"]["id"])
    assert bigdone["output"]["status"] == "pending" and bigdone["output"]["tier"] == "amber" and "waits for your OK" in bigdone["say"]
    # nonsense is refused up front
    assert (await tool(api, sid, "log_cash_expense", amount_rm="abc", paid_to="X"))["status"] == "error"
    assert (await tool(api, sid, "log_cash_expense", amount_rm="999999", paid_to="X"))["status"] == "error"
    assert (await tool(api, sid, "log_cash_expense", amount_rm="12"))["status"] == "error"  # no payee


@pytest.mark.db
async def test_stage_chaser_reminder_shows_the_exact_text_and_saves_only_on_yes(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    async with _db() as s:
        apex = (await s.execute(select(FollowUp).where(FollowUp.counterparty_name == "Apex Trading"))).scalar_one()
        drafts_before = (await s.execute(select(func.count()).select_from(Approval).where(Approval.follow_up_id == apex.id))).scalar_one()
    card = await tool(api, sid, "stage_chaser_reminder", counterparty="Apex Trading")
    assert card["status"] == "confirm" and "INV-1051" in card["card"]["draft"]["body"] and card["card"]["amount"] == "RM 3,100.00"
    async with _db() as s:  # the preview is not saved
        assert (await s.execute(select(func.count()).select_from(Approval).where(Approval.follow_up_id == apex.id))).scalar_one() == drafts_before
    body = card["card"]["draft"]["body"]
    await say(api, sid, "yes send it")
    done = await tool(api, sid, "confirm_action", confirmation_id=card["card"]["id"])
    assert done["status"] == "done" and done["ui"]["pending_send"][0]["draft"]["body"] == body  # exactly what the card showed
    async with _db() as s:
        sent = (await s.execute(select(Approval).where(Approval.follow_up_id == apex.id, Approval.status == "approved")
                                .order_by(Approval.decided_at.desc()))).scalars().first()  # fmt: skip
        assert sent is not None and sent.tier == "amber" and sent.decided_via == "voice" and sent.payload_json["send_state"] == "scheduled"


@pytest.mark.db
async def test_stage_chaser_reminder_drafts_an_inbox_reply_when_there_is_no_follow_up(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    card = await tool(api, sid, "stage_chaser_reminder", counterparty="Dapur Kak Yam")  # an Inbox thread, no open follow-up
    assert card["status"] == "confirm" and card["card"]["title"] == "Reply to Dapur Kak Yam"
    assert card["card"]["draft"]["to"] == "accounts@dapurkakyam.my" and "INV-1033" in card["card"]["draft"]["body"]
    trail = (await api.get(f"/api/voice/session/{sid}")).json()
    # audited exactly once: by the confirmation card, not again as a plain tool step
    assert [s["kind"] for s in trail["steps"] if "Dapur Kak Yam" in (s["step_title"] or "")] == ["voice_confirmation"]
    await say(api, sid, "yes, send it")
    done = await tool(api, sid, "confirm_action", confirmation_id=card["card"]["id"])
    assert done["status"] == "done" and done["say"].startswith("Done — your reply to Dapur Kak Yam goes out in")


# --------------------------------------------------------------------------------------- transcript & numbers


@pytest.mark.db
async def test_transcripts_are_audited_and_invented_amounts_are_flagged(api: httpx.AsyncClient) -> None:
    sid = await new_session(api)
    await tool(api, sid, "get_cash_runway")
    ok = await api.post("/api/voice/transcript", json={"session_id": sid, "role": "assistant", "text": "Your lowest point is RM 24,629, RM 5,371.44 short."})
    assert ok.json()["unverified_amounts"] == []  # from the tool result (exact or rounded to the ringgit)
    bad = await api.post("/api/voice/transcript", json={"session_id": sid, "role": "assistant", "text": "You'll have RM 99,999.00 left."})
    assert bad.json()["unverified_amounts"] == ["RM 99,999.00"]
    await say(api, sid, "Apa cerita dengan gaji? Cukup ke duit?")
    trail = (await api.get(f"/api/voice/session/{sid}")).json()
    assert [(x["role"]) for x in trail["transcript"]] == ["assistant", "assistant", "user"]
    assert trail["transcript"][1]["unverified_amounts"] == ["RM 99,999.00"]
    async with _db() as s:
        flagged = (await s.execute(select(AuditEvent).where(AuditEvent.step_title == "Voice CFO said", AuditEvent.tier == "amber"))).scalars().all()
        assert len(flagged) == 1 and flagged[0].actor_name == "Voice CFO"
        you = (await s.execute(select(AuditEvent).where(AuditEvent.step_title == "You said"))).scalars().one()
        assert you.actor_name == "You (by voice)" and "Apa cerita" in you.summary
    assert (await api.post("/api/voice/transcript", json={"session_id": "vs_0000000000000000", "role": "user", "text": "hi"})).status_code == 404
    assert (await api.post("/api/voice/transcript", json={"session_id": sid, "role": "user", "text": "  "})).status_code in (400, 422)


@pytest.mark.db
async def test_ending_a_session_records_duration_usage_and_cost(api: httpx.AsyncClient) -> None:
    from finance_agents.voice_cfo import estimate_cost

    sid = await new_session(api)
    res = await api.post(f"/api/voice/session/{sid}/end", json={"duration_ms": 125_000, "usage": {"input_audio": 1000, "output_audio": 2000}})
    assert res.status_code == 200 and res.json()["duration"] == "2:05" and res.json()["cost_usd"] is None  # fake provider: no model, no cost
    assert (await api.post(f"/api/voice/session/{sid}/end", json={"duration_ms": 1})).status_code == 200  # idempotent
    closed = await api.post(f"/api/voice/tools/get_summary", json={"session_id": sid, "arguments": {}})
    assert closed.status_code == 409 and "ended" in closed.json()["detail"]
    # cost maths: list prices per 1M tokens + input transcription by the minute
    usage = {"input_audio": 40_000, "cached_audio": 10_000, "output_audio": 20_000, "input_text": 5_000, "output_text": 1_000}
    cost = estimate_cost("gpt-realtime-2.1", usage, 60_000)
    assert cost == pytest.approx((30_000 * 32 + 10_000 * 0.4 + 20_000 * 64 + 5_000 * 4 + 1_000 * 24) / 1e6 + 0.003, abs=1e-4)
    assert estimate_cost("some-unknown-model", usage, 1) is None


# --------------------------------------------------------------------------------------- the fake voice flow end to end


@pytest.mark.db
async def test_fake_voice_flow_end_to_end(api: httpx.AsyncClient, tg) -> None:
    sid = await new_session(api)

    async def turn(text: str) -> dict:
        res = await api.post("/api/voice/turn", json={"session_id": sid, "text": text})
        assert res.status_code == 200, res.text
        return res.json()

    first = await turn("What's our cash situation before payroll, and approve the reminder to Kedai Maju")
    assert [r["tool"] for r in first["results"]] == ["get_cash_runway", "approve_and_send"]
    assert first["results"][0]["status"] == "ok" and first["results"][1]["status"] == "confirm"
    for fragment in ("RM 53,643.40", "RM 24,628.56", "RM 5,371.44", "Send reminder to Kedai Maju", "RM 4,200.00"):
        assert fragment in first["reply"], fragment
    assert first["unverified_amounts"] == [] and first["card"]["state"] == "pending"
    async with _db() as s:
        approval, fu, _ = await kedai(s)
        assert approval.status == "pending"

    second = await turn("yes, send it")
    assert [r["tool"] for r in second["results"]] == ["confirm_action"] and second["results"][0]["status"] == "done"
    assert "8 seconds" in second["reply"] and second["results"][0]["ui"]["pending_send"][0]["counterparty_name"] == "Kedai Maju"
    async with _db() as s:
        assert (await s.get(Approval, approval.id)).decided_via == "voice"

    third = await turn("undo")
    assert third["results"][0]["tool"] == "undo_last_send" and third["results"][0]["status"] == "done"

    # BM and Manglish reach the same tools
    bm = await turn("Berapa baki duit sebelum gaji?")
    assert bm["results"][0]["tool"] == "get_cash_runway" and "RM 24,628.56" in bm["reply"]
    expense = await turn("Log RM 45 cash for ice at Pasar Borong")
    assert expense["results"][0]["tool"] == "log_cash_expense" and expense["card"]["amount"] == "RM 45.00"
    declined = await turn("tak nak")
    assert declined["results"][0]["tool"] == "cancel_action" and declined["results"][0]["status"] == "cancelled"
    assert "I can tell you about cash" in (await turn("blah blah"))["reply"]

    trail = (await api.get(f"/api/voice/session/{sid}")).json()
    assert [x["role"] for x in trail["transcript"]][:2] == ["user", "assistant"]
    assert trail["steps"][0]["step_title"] == "Voice session started"
    assert len([x for x in trail["transcript"] if x["role"] == "user"]) == 7


# --------------------------------------------------------------------------------------- demo injector


async def _count(model, *where) -> int:
    async with _db() as s:
        return (await s.execute(select(func.count()).select_from(model).where(*where))).scalar_one()


@pytest.mark.db
async def test_injector_lists_scenarios_and_rejects_unknown(api: httpx.AsyncClient) -> None:
    items = (await api.get("/api/demo/scenarios")).json()["items"]
    assert [i["key"] for i in items] == ["faded_receipt", "duplicate_invoice", "customer_payment", "bank_statement"]
    assert not any(i["injected"] for i in items)
    assert (await api.post("/api/demo/inject/not_a_thing")).status_code == 404


@pytest.mark.db
async def test_inject_faded_receipt_and_duplicate_are_idempotent_and_audited(api: httpx.AsyncClient) -> None:
    txns = await _count(Transaction)
    first = await api.post("/api/demo/inject/faded_receipt")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["status"] == "injected" and body["record_code"].startswith("SA-04") and body["open"]["screen"] == "approvals"
    code = body["record_code"]
    async with _db() as s:
        approval = await approvals_svc.get_approval_row(s, body["open"]["id"])
        assert approval[0].action_type == "pick_amount" and approval[0].tier == "amber" and approval[0].status == "pending"
        assert approval[1].channel == "telegram" and approval[1].counterparty_name == "Econsave"
    assert await _count(Transaction) == txns + 1
    again = (await api.post("/api/demo/inject/faded_receipt")).json()
    assert again["status"] == "already_injected" and again["record_code"] == code and await _count(Transaction) == txns + 1
    trail = (await api.get(f"/api/audit/{code}")).json()
    assert "Injected demo scenario: Faded receipt" in steps_of(trail)

    dup = (await api.post("/api/demo/inject/duplicate_invoice")).json()
    assert dup["status"] == "injected" and await _count(Transaction) == txns + 2
    async with _db() as s:
        row = await approvals_svc.get_approval_row(s, dup["open"]["id"])
        assert row[0].tier == "red" and row[0].status == "blocked" and row[0].matched_rule_id is not None
    assert (await api.post("/api/demo/inject/duplicate_invoice")).json()["status"] == "already_injected" and await _count(Transaction) == txns + 2
    listed = {i["key"]: i["injected"] for i in (await api.get("/api/demo/scenarios")).json()["items"]}
    assert listed == {"faded_receipt": True, "duplicate_invoice": True, "customer_payment": False, "bank_statement": False}
    # the markers are on the audit trail as the Demo Injector, and a reset wipes them with the data
    async with _db() as s:
        who = {e.actor_name for e in (await s.execute(select(AuditEvent).where(AuditEvent.step_title.like("Injected demo scenario%")))).scalars()}
        assert who == {"Demo Injector"}
    assert (await api.post("/api/demo/reset")).status_code == 200
    assert not any(i["injected"] for i in (await api.get("/api/demo/scenarios")).json()["items"])


@pytest.mark.db
async def test_inject_customer_payment_closes_the_follow_up_and_moves_the_forecast(api: httpx.AsyncClient) -> None:
    async with _db() as s:
        before = await t.heads_up(s)
    assert before["lowest_sen"] == 2_462_856
    res = await api.post("/api/demo/inject/customer_payment")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "injected" and "Kedai Maju paid INV-1042" in body["summary"] and body["open"]["screen"] == "follow-ups"
    async with _db() as s:
        fu = await s.get(FollowUp, body["open"]["id"])
        assert fu.status == "paid"
        after = await t.heads_up(s)
    assert after["cash_today_sen"] == before["cash_today_sen"] + 420_000  # the DuitNow credit is real bank data now
    assert [c["counterparty"] for c in after["fix_customers"]] == ["Apex Trading"] and after["lowest_sen"] > before["lowest_sen"]
    again = (await api.post("/api/demo/inject/customer_payment")).json()
    assert again["status"] == "already_injected"
    assert await _count(AuditEvent, AuditEvent.step_title.like("Injected demo scenario: Customer payment")) == 1
    # nobody else is paid by accident: an unknown customer is a clear 409, not a silent no-op
    assert (await api.post("/api/demo/inject/customer_payment", json={"customer": "Nobody Sdn Bhd"})).status_code == 409


@pytest.mark.db
async def test_inject_bank_statement_matches_lines_and_is_idempotent(api: httpx.AsyncClient) -> None:
    from backend.models import BankLine

    lines = await _count(BankLine)
    res = await api.post("/api/demo/inject/bank_statement")
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "injected" and "new line" in res.json()["summary"]
    grown = await _count(BankLine)
    assert grown > lines
    again = (await api.post("/api/demo/inject/bank_statement")).json()
    assert again["status"] == "already_injected" and await _count(BankLine) == grown
    # re-uploading the same statement by hand afterwards never duplicates a line either
    from backend.seed_ledger import statement_csv

    manual = await api.post("/api/bank/import", files={"file": ("s.csv", statement_csv().encode(), "text/csv")})
    assert manual.status_code == 200 and await _count(BankLine) == grown
