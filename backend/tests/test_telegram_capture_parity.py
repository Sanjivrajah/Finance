"""Exercise the OH-4 handoff between the two real capture endpoints."""

import asyncio

import httpx
import pytest
from sqlalchemy import select

from backend.app import create_app
from backend.config import get_settings
from backend.models import Document, WorkspaceSettings
from backend import telegram_intake
from backend.testing import sample_pdf


@pytest.mark.db
@pytest.mark.parametrize("first_channel", ["web", "telegram"])
async def test_same_receipt_across_web_and_telegram_reuses_proof(client, session, tg, engine, first_channel):
    upload = sample_pdf("speedmart")

    async def capture(channel):
        if channel == "web":
            result = await client.post("/api/capture/file", files={"file": upload})
            assert result.status_code == 200, result.text
            return result.json()["approval"]

        result = await client.post("/api/telegram/simulate/message", data={"role": "staff"}, files={"file": upload})
        assert result.status_code == 200, result.text
        captured = result.json()["result"]
        assert captured["ok"] and captured["kind"] == "file"
        approvals = await client.get("/api/approvals", params={"q": captured["record_code"]})
        return next(item for item in approvals.json()["items"] if item["record_code"] == captured["record_code"])

    second_channel = "telegram" if first_channel == "web" else "web"
    first = await capture(first_channel)
    second = await capture(second_channel)

    assert (first["tier"], first["status"], first["amount_sen"]) == ("green", "auto_posted", 2340)
    assert (second["tier"], second["status"], second["amount_sen"]) == ("red", "blocked", 2340)
    assert second["duplicate_of"]["record_code"] == first["record_code"]

    ids = (first["document"]["id"], second["document"]["id"])
    assert ids[0] != ids[1]
    docs = (await session.execute(select(Document).where(Document.id.in_(ids)).order_by(Document.id))).scalars().all()
    assert [doc.channel for doc in docs] == [first_channel, second_channel]
    assert docs[0].sha256 == docs[1].sha256
    assert docs[0].file_path and docs[0].file_path == docs[1].file_path
    for approval in (first, second):
        response = await client.get(approval["document"]["url"])
        assert response.status_code == 200 and response.content == upload[1]
        audit = (await client.get(f"/api/audit/{approval['record_code']}")).json()
        assert audit["steps"][0]["details"]["sha256"] == docs[0].sha256


async def test_simulator_requires_local_opt_in(monkeypatch):
    monkeypatch.delenv("TELEGRAM_SIMULATOR_ENABLED", raising=False)
    get_settings.cache_clear()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://localhost") as client:
            result = await client.post("/api/telegram/simulate/message", data={"sample": "lim_chong_receipt"})
        assert result.status_code == 404
    finally:
        get_settings.cache_clear()



@pytest.mark.db
async def test_configured_poller_starts_and_stops_with_the_api(monkeypatch, session, tg):
    monkeypatch.setenv("TELEGRAM_PROVIDER", "telegram")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "unused-test-token")
    monkeypatch.setenv("TELEGRAM_OWNER_CHAT_ID", "123456")
    get_settings.cache_clear()
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def poll(stop):
        started.set()
        try:
            await stop.wait()
        finally:
            if stop.is_set():
                stopped.set()

    monkeypatch.setattr(telegram_intake, "get_telegram", lambda: tg)
    monkeypatch.setattr(telegram_intake.telegram_poll, "poll_forever", poll)
    try:
        from backend.services import runtime_workers
        await runtime_workers.start_all()
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            owner = await session.scalar(select(WorkspaceSettings.telegram_chat_id))
            assert owner == "123456"
        finally:
            await runtime_workers.stop_all()
        assert stopped.is_set()
    finally:
        get_settings.cache_clear()
