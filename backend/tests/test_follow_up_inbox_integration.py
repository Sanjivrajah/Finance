"""Finance integration checks for the Follow-ups and Inbox port."""

import asyncio
from datetime import date

import httpx
import pytest

from backend.channels import dispatcher
from backend.core.events import event_bus

pytestmark = pytest.mark.db


async def _kedai(client: httpx.AsyncClient) -> dict:
    listing = (await client.get("/api/follow-ups")).json()
    return next(
        item
        for group in listing["groups"]
        for item in group["items"]
        if item["counterparty_name"] == "Kedai Maju"
    )


async def test_concurrent_approvals_and_dispatch_send_one_reminder(
    client: httpx.AsyncClient, frozen, mail_fake
) -> None:
    kedai = await _kedai(client)
    url = f"/api/follow-ups/{kedai['id']}/approve-send"
    responses = await asyncio.gather(client.post(url), client.post(url))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert mail_fake.outbox == []

    frozen.advance(9)
    results = await asyncio.gather(dispatcher.tick(), dispatcher.tick())
    assert sorted(results) == [[], [kedai["id"]]]
    assert len(mail_fake.outbox) == 1
    assert mail_fake.outbox[0].follow_up_id == kedai["id"]

async def test_bank_payment_cancels_the_approved_reminder_before_dispatch(
    client: httpx.AsyncClient, frozen, mail_fake
) -> None:
    kedai = await _kedai(client)
    url = f"/api/follow-ups/{kedai['id']}"
    response = await client.post(f"{url}/approve-send")
    assert response.status_code == 200, response.text

    csv = (
        "Date,Description,Reference,Debit,Credit\n"
        f'{date.today():%d/%m/%Y},DuitNow from Kedai Maju,INV-1042,,"4,200.00"\n'
    )
    response = await client.post("/api/bank/import", files={"file": ("payment.csv", csv, "text/csv")})
    assert response.status_code == 200, response.text

    frozen.advance(9)
    assert await dispatcher.tick() == []
    assert mail_fake.outbox == []
    assert (await client.get(url)).json()["status"] == "paid"
    approval = (await client.get(f"/api/approvals/{kedai['approval_id']}")).json()
    assert approval["send_state"] == "cancelled"
    steps = (await client.get("/api/audit/SA-0387")).json()["steps"]
    assert "The bank shows RM 4,200.00" in steps[-1]["summary"]
    assert any(event.type == "chaser.paid" for event in event_bus.recent(10))


async def test_mail_simulator_requires_finance_opt_in(client: httpx.AsyncClient, monkeypatch) -> None:
    from backend.config import get_settings

    monkeypatch.setattr(get_settings(), "mail_simulator_enabled", False)
    assert (await client.get("/api/mail/threads")).status_code == 200
    assert (await client.get("/api/mail/status")).json()["simulator"] is False
    response = await client.post("/api/mail/simulate/inbound", data={"sample": "supplier_invoice"})
    assert response.status_code == 404


async def test_startup_runs_one_worker_per_configured_loop(seeded, monkeypatch) -> None:
    from backend import follow_up_runtime, telegram_intake
    from backend.app import create_app
    from backend.channels import mail_poll, telegram_poll
    from backend.config import get_settings

    started: list[str] = []
    stopped: list[str] = []
    all_started = asyncio.Event()

    async def poll(stop: asyncio.Event) -> None:
        name = asyncio.current_task().get_name()
        started.append(name)
        if len(started) == 3:
            all_started.set()
        try:
            await stop.wait()
        finally:
            stopped.append(name)

    async def prepare_telegram() -> bool:
        return True

    async def graph_store() -> None:
        pass

    monkeypatch.setattr(get_settings(), "chaser_loop_enabled", True)
    monkeypatch.setattr(follow_up_runtime, "open_graph_store", graph_store)
    monkeypatch.setattr(follow_up_runtime, "close_graph_store", graph_store)
    monkeypatch.setattr(dispatcher, "run_forever", poll)
    monkeypatch.setattr(mail_poll, "should_poll", lambda: True)
    monkeypatch.setattr(mail_poll, "poll_forever", poll)
    monkeypatch.setattr(telegram_poll, "should_poll", lambda: True)
    monkeypatch.setattr(telegram_poll, "poll_forever", poll)
    monkeypatch.setattr(telegram_intake, "_prepare_polling", prepare_telegram)

    app = create_app()
    async with app.router.lifespan_context(app):
        await asyncio.wait_for(all_started.wait(), timeout=2)
        assert sorted(started) == ["chaser-dispatcher", "imap-poll", "telegram-poll"]
    assert sorted(stopped) == sorted(started)


async def test_telegram_reply_simulator_requires_finance_opt_in(client: httpx.AsyncClient, monkeypatch) -> None:
    from backend.app import create_app
    from backend.config import get_settings

    missing = (await client.get("/api/follow-ups?tab=missing_receipt")).json()
    receipt = next(item for group in missing["groups"] for item in group["items"])
    monkeypatch.setattr(get_settings(), "telegram_simulator_enabled", False)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as disabled:
        follow_up = (await disabled.get(f"/api/follow-ups/{receipt['id']}")).json()
        assert follow_up["actions"]["simulate_reply"] is False
        assert (await disabled.post("/api/telegram/simulate/message")).status_code == 404
