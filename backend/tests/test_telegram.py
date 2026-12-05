"""Slice 3 · Telegram bot in fake mode: inbound receipts close the loop (Collector → Auditor merge → Chaser),
inline buttons approve as ``decided_via="telegram"``, unknown chats are refused, and the token never leaks."""

from __future__ import annotations

import logging

import httpx
import pytest
from sqlalchemy import func, select

from backend.channels import telegram_bot
from backend.channels.telegram import BotApiTelegram, TelegramError
from backend.models import FollowUp, Transaction

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("engine")]  # Slice 6c: python and langgraph engines


async def _lim(client: httpx.AsyncClient) -> dict:
    body = (await client.get("/api/follow-ups", params={"tab": "missing_receipt"})).json()
    return next(r for g in body["groups"] for r in g["items"] if r["counterparty_name"] == "Lim Chong Hardware")


async def test_staff_sends_the_receipt_and_the_missing_receipt_loop_closes(client: httpx.AsyncClient, tg) -> None:
    lim = await _lim(client)
    res = await client.post("/api/telegram/simulate/message", data={"role": "staff", "sample": "lim_chong_receipt"})
    assert res.status_code == 200, res.text
    body = res.json()
    result = body["result"]
    assert (result["ok"], result["role"], result["kind"], result["resolved"]) == (True, "staff", "file", [lim["id"]])
    new_code = result["record_code"]
    assert new_code == "SA-0430"

    # the Collector read it from Telegram, the Auditor merged the receipt-less SA-0428 into it
    entry = next(e for e in (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"] if e["record_code"] == new_code)
    assert (entry["source"], entry["proof_status"], entry["amount_sen"]) == ("telegram", "bill_bank", 125_000)
    assert "SA-0428" not in [e["record_code"] for e in (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"]]

    fu = (await client.get(f"/api/follow-ups/{lim['id']}")).json()
    assert fu["status"] == "resolved"
    assert [c["direction"] for c in fu["conversation"]][-2:] == ["in", "note"]
    assert fu["conversation"][-2]["who"] == "Aisyah" and fu["conversation"][-2]["record_code"] == new_code

    old = [s["step_title"] for s in (await client.get("/api/audit/SA-0428")).json()["steps"]]
    assert old[-3:] == ["Aisyah replied", f"Merged into {new_code}", "Receipt arrived"]
    new = (await client.get(f"/api/audit/{new_code}")).json()["steps"]
    assert new[0]["step_title"] == "PDF received from Aisyah (Telegram)" and new[0]["actor_name"] == "Telegram"
    assert new[-1]["step_title"] == "Closed the missing-receipt follow-up"

    replies = body["bot_replies"]
    staff = [m for m in replies if m["chat_id"] == "200002"]
    owner = [m for m in replies if m["chat_id"] == "100001"]
    assert staff and staff[0]["text"].startswith("Terima kasih Aisyah! ✅") and new_code in staff[0]["text"]
    assert owner and "Reconciled as" in owner[0]["text"]
    assert (await client.get("/api/follow-ups", params={"tab": "missing_receipt"})).json()["counts"]["missing_receipt"] == 0


async def test_staff_evidence_cancels_a_scheduled_nudge(client: httpx.AsyncClient, frozen, tg) -> None:
    from backend.channels import dispatcher

    lim = await _lim(client)
    url = f"/api/follow-ups/{lim['id']}"
    assert (await client.post(f"{url}/nudge")).status_code == 200
    detail = (await client.get(url)).json()
    assert (await client.post(f"{url}/approve-send")).status_code == 200

    res = await client.post("/api/telegram/simulate/message", data={"role": "staff", "sample": "lim_chong_receipt"})
    assert res.status_code == 200, res.text
    assert res.json()["result"]["resolved"] == [lim["id"]]
    frozen.advance(9)
    assert await dispatcher.tick() == []
    assert (await client.get(url)).json()["status"] == "resolved"
    approval = (await client.get(f"/api/approvals/{detail['approval_id']}")).json()
    assert approval["send_state"] == "cancelled"


async def test_a_photo_named_by_its_caption_also_matches(client: httpx.AsyncClient, tg) -> None:
    from backend.demo_docs import ledger_documents, render_pdf

    fid = tg.add_file(render_pdf(ledger_documents()["lim_chong"]))  # bytes don't matter in fake mode, the name does
    msg = {
        "message_id": 7,
        "chat": {"id": 200002},
        "from": {"id": 200002, "first_name": "Aisyah"},
        "caption": "resit lim chong",
        "document": {"file_id": fid, "file_unique_id": fid, "file_name": None, "mime_type": "application/pdf"},
    }
    out = await telegram_bot.handle_update({"update_id": 1, "message": msg})
    assert out["ok"] and out["resolved"]


async def test_an_unrelated_photo_is_filed_but_the_receipt_is_still_missing(client: httpx.AsyncClient, tg) -> None:
    jpeg = b"\xff\xd8\xff\xe0" + b"random-groceries-photo" * 10
    res = await client.post(
        "/api/telegram/simulate/message",
        data={"role": "staff"},
        files={"file": ("photo.jpg", jpeg, "image/jpeg")},
    )
    body = res.json()
    assert body["result"]["ok"] and body["result"]["resolved"] == []
    text = body["bot_replies"][0]["text"]
    assert text.startswith("Got it — filed as") and "still looking for the receipt for RM 1,250.00 to Lim Chong Hardware" in text
    assert (await _lim(client))["status"] == "handling"


async def test_voice_note_from_staff_goes_to_capture_voice(client: httpx.AsyncClient, tg) -> None:
    res = await client.post(
        "/api/telegram/simulate/message",
        data={"role": "staff"},
        files={"file": ("note.ogg", b"OggS-fake-voice-bytes", "audio/ogg")},
    )
    out = res.json()["result"]
    assert out["ok"] and out["kind"] == "voice"
    steps = (await client.get(f"/api/audit/{out['record_code']}")).json()["steps"]
    assert steps[0]["step_title"] == "Voice note received from Aisyah (Telegram)"
    assert steps[1]["step_title"] == "Transcribed the voice note"


async def test_unknown_chats_are_refused_and_nothing_is_processed(client: httpx.AsyncClient, session, tg) -> None:
    before = (await session.execute(select(func.count()).select_from(Transaction))).scalar_one()
    res = await client.post("/api/telegram/simulate/message", data={"role": "unknown", "sample": "lim_chong_receipt"})
    body = res.json()
    assert (body["result"]["kind"], body["result"]["ok"], body["result"]["role"]) == ("rejected", False, None)
    assert "private bot" in body["bot_replies"][0]["text"] and "999999" in body["bot_replies"][0]["text"]
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Transaction))).scalar_one() == before
    assert (await _lim(client))["status"] == "handling"
    # strangers can't press approval buttons either
    kedai = next(i for i in (await client.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"] if i["title"] == "Kedai Maju · reminder")
    cb = (await client.post("/api/telegram/simulate/callback", json={"data": f"ap:{kedai['id']}", "role": "unknown"})).json()
    assert cb["result"]["ok"] is False
    assert (await client.get(f"/api/approvals/{kedai['id']}")).json()["status"] == "pending"


async def test_owner_approves_from_inline_buttons(client: httpx.AsyncClient, frozen, tg) -> None:
    res = await client.post("/api/telegram/simulate/message", data={"role": "owner", "text": "/pending"})
    msgs = res.json()["bot_replies"]
    assert len(msgs) == 2  # Kedai Maju's reminder + Cafe Bunga's statement, each with buttons
    kedai_msg = next(m for m in msgs if "Kedai Maju" in m["text"])
    assert "RM 4,200.00" in kedai_msg["text"] and "ali@kedaimaju.my" in kedai_msg["text"]
    approve_data = kedai_msg["buttons"][0][0][1]
    assert approve_data.startswith("ap:")
    approval_id = int(approve_data.split(":")[1])

    # staff can't approve
    staff = (await client.post("/api/telegram/simulate/callback", json={"data": approve_data, "role": "staff"})).json()
    assert staff["result"]["ok"] is False and staff["answers"][0][1] == "Only the owner can approve messages."

    cb = (await client.post("/api/telegram/simulate/callback", json={"data": approve_data})).json()
    assert cb["result"]["ok"] and cb["answers"][0][1] == "Approved — sending in 8s"
    approval = (await client.get(f"/api/approvals/{approval_id}")).json()
    assert (approval["status"], approval["decided_via"], approval["decided_by"]) == ("approved", "telegram", "Chuan Zhe")
    assert approval["send_state"] == "scheduled"
    step = next(s for s in reversed((await client.get("/api/audit/SA-0387")).json()["steps"]) if s["actor_type"] == "human")
    assert step["step_title"] == "You approved it on Telegram" and step["details"]["via"] == "telegram"
    undo_button = cb["bot_replies"][0]["buttons"][0][0]
    assert undo_button == ["↩️ Undo", f"un:{approval['follow_up_id']}"]

    # pressing Approve twice is harmless
    again = (await client.post("/api/telegram/simulate/callback", json={"data": approve_data})).json()
    assert again["answers"][0][1] == "Already approved."

    undo = (await client.post("/api/telegram/simulate/callback", json={"data": undo_button[1]})).json()
    assert undo["result"]["ok"] and undo["answers"][0][1] == "Undone — nothing was sent."
    assert (await client.get(f"/api/approvals/{approval_id}")).json()["status"] == "pending"
    titles = [s["step_title"] for s in (await client.get("/api/audit/SA-0387")).json()["steps"]]
    assert titles[-1] == "You undid the send"


async def test_owner_rejects_from_telegram(client: httpx.AsyncClient, tg) -> None:
    kedai = next(i for i in (await client.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"] if i["title"] == "Kedai Maju · reminder")
    cb = (await client.post("/api/telegram/simulate/callback", json={"data": f"rj:{kedai['id']}"})).json()
    assert cb["result"]["ok"]
    a = (await client.get(f"/api/approvals/{kedai['id']}")).json()
    assert (a["status"], a["decided_via"]) == ("rejected", "telegram")
    # only message approvals can be decided from Telegram
    chef = next(i for i in (await client.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"] if i["title"].startswith("ChefPro"))
    cb = (await client.post("/api/telegram/simulate/callback", json={"data": f"ap:{chef['id']}"})).json()
    assert cb["result"]["ok"] is False and (await client.get(f"/api/approvals/{chef['id']}")).json()["status"] == "pending"


async def test_help_status_and_outbox(client: httpx.AsyncClient, tg) -> None:
    r = (await client.post("/api/telegram/simulate/message", data={"role": "staff", "text": "hello"})).json()
    assert "Send a photo or PDF" in r["bot_replies"][0]["text"] and "/pending" not in r["bot_replies"][0]["text"]
    st = (await client.get("/api/telegram/status")).json()
    assert st == {"provider": "fake", "connected": True, "problem": None, "owner_chat_set": True, "staff": [{"name": "Aisyah"}], "simulator": True}
    assert len((await client.get("/api/telegram/outbox")).json()["messages"]) == 1


async def test_bot_token_never_appears_in_errors_or_logs(caplog, monkeypatch) -> None:
    token = "123456:SECRET-TOKEN-abc"
    bot = BotApiTelegram(token, 1024)

    async def boom(*_a, **_k):
        raise RuntimeError(f"connection refused for https://api.telegram.org/bot{token}/sendMessage")

    monkeypatch.setattr(bot._http, "post", boom)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(TelegramError) as exc:
        await bot.send_message("1", "hi")
    assert token not in str(exc.value) and "<bot-token>" in str(exc.value)
    assert token not in caplog.text
    assert logging.getLogger("httpx").level >= logging.WARNING
    with pytest.raises(TelegramError, match="TELEGRAM_BOT_TOKEN is empty"):
        BotApiTelegram("", 1024)


async def test_follow_up_recipient_is_the_allow_listed_staff_chat(session) -> None:
    fu = (await session.execute(select(FollowUp).where(FollowUp.tab == "missing_receipt"))).scalar_one()
    assert (fu.recipient_contact, fu.recipient_name, fu.channel) == ("200002", "Aisyah", "telegram")


async def test_a_non_financial_photo_is_not_filed(client: httpx.AsyncClient, session, tg) -> None:
    """Real bug from a phone test: a screenshot sent to the bot became "Unknown payee · SA-0430"."""
    before = (await session.execute(select(func.count()).select_from(Transaction))).scalar_one()
    res = await client.post(
        "/api/telegram/simulate/message",
        data={"role": "owner", "caption": "funny meme"},
        files={"file": ("photo.jpg", b"\xff\xd8\xff\xe0meme-bytes", "image/jpeg")},
    )
    body = res.json()
    assert (body["result"]["kind"], body["result"]["ok"], body["result"]["record_code"]) == ("not_financial", False, None)
    assert body["bot_replies"][0]["text"].startswith("That doesn't look like a receipt or invoice")
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(Transaction))).scalar_one() == before
    step = (await client.get("/api/dashboard/activity", params={"limit": 1})).json()["items"][0]
    assert step["step_title"] == "Didn't file it: not a receipt or invoice" and step["record_code"] is None

    # the web upload says so too (422, nothing filed)
    r = await client.post("/api/capture/file", files={"file": ("selfie.jpg", b"\xff\xd8\xff\xe0selfie", "image/jpeg")})
    assert r.status_code == 422 and "doesn't look like a receipt" in r.json()["detail"]


async def test_private_owner_text_uses_ask_jer_and_replays_decisions_once(client, frozen, tg):
    async def send(text, role="owner"):
        response = await client.post("/api/telegram/simulate/message", data={"role": role, "text": text})
        return response.json()["result"]

    cash = await send("What is our cash situation before payroll?")
    assert cash["kind"] == "conversation" and "RM" in cash["replies"][0]
    assert (await send("What is our cash situation?", "staff"))["kind"] == "text"
    draft = await send("Approve the reminder to Kedai Maju")
    assert "Reply yes" in draft["replies"][0] and "ali@kedaimaju.my" in draft["replies"][0]
    assert "not now" in (await send("no"))["replies"][0].lower()
    await send("Approve the reminder to Kedai Maju")
    update = {"message": {"message_id": 777, "chat": {"id": 100001, "type": "private"},
                          "from": {"id": 100001}, "text": "yes"}}
    first = await telegram_bot.handle_update(update)
    assert first["ok"] and "8" in first["replies"][0]
    assert (await telegram_bot.handle_update(update))["replies"] == first["replies"]
    undo = (await send("undo"))["replies"][0].lower()
    assert "undone" in undo or "undo" in undo


async def test_model_answers_a_freeform_followup_using_prior_chat_and_tool_data(client, tg, monkeypatch):
    import json
    from openai import AsyncOpenAI
    from backend.config import get_settings
    from finance_agents import telegram_chat

    calls = []

    def completion(request):
        messages = json.loads(request.content)["messages"]
        calls.append(messages)
        if len(calls) == 1:
            answer = {"tool_calls": [{"id": "lookup", "type": "function",
                                     "function": {"name": "get_cash_runway", "arguments": "{}"}}]}
        elif len(calls) == 2:
            answer = {"content": json.loads(messages[-1]["content"])["say"]}
        else:
            assert any(line["role"] == "assistant" and "RM" in line["content"] for line in messages)
            answer = {"content": "The safety buffer is the cash you aim to keep available."}
        return httpx.Response(200, json={"id": "test", "created": 0, "model": "test", "object": "chat.completion",
                                         "choices": [{"index": 0, "message": {"role": "assistant", **answer},
                                                      "finish_reason": "tool_calls" if "tool_calls" in answer else "stop"}]})

    monkeypatch.setattr(get_settings(), "model_provider", "openai")
    monkeypatch.setattr(telegram_chat, "AsyncOpenAI", lambda **kw: AsyncOpenAI(
        api_key="offline-test", http_client=httpx.AsyncClient(transport=httpx.MockTransport(completion))))
    for question, expected in [("Can we keep the lights on?", "RM"), ("What does that buffer mean?", "cash you aim")]:
        res = await client.post("/api/telegram/simulate/message", data={"role": "owner", "text": question})
        assert expected in res.json()["result"]["replies"][0]
    assert len(calls) == 3
