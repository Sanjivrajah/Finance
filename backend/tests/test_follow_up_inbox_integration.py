"""Finance integration checks for the Follow-ups and Inbox port."""

import asyncio
from datetime import date

import httpx
import pytest

from backend.channels import dispatcher
from backend.core.events import event_bus
from backend.db import get_session_factory
from backend.models import Transaction
from backend.services import chaser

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
    approval_url = f"/api/approvals/{kedai['approval_id']}/decide"
    responses = await asyncio.wait_for(
        asyncio.gather(client.post(url), client.post(approval_url, json={"decision": "approve"})),
        timeout=12,
    )
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert mail_fake.outbox == []

    frozen.advance(9)
    results = await asyncio.gather(dispatcher.tick(), dispatcher.tick())
    assert sorted(results) == [[], [kedai["id"]]]
    assert len(mail_fake.outbox) == 1
    assert mail_fake.outbox[0].follow_up_id == kedai["id"]

async def test_concurrent_follow_up_creation_reuses_the_same_loop(client: httpx.AsyncClient, frozen) -> None:
    kedai = await _kedai(client)
    async with get_session_factory()() as session:
        fu = await chaser.get_follow_up(session, kedai["id"])
        await session.delete(fu)
        await session.commit()
        txn_id = fu.transaction_id

    async def create() -> tuple[int, bool]:
        async with get_session_factory()() as session:
            txn = await session.get(Transaction, txn_id)
            assert txn is not None
            fu, created = await chaser.ensure_follow_up(
                session, tab="ar_overdue", txn=txn, amount_sen=txn.amount_sen, now=frozen.now()
            )
            await session.commit()
            return fu.id, created

    first, second = await asyncio.wait_for(asyncio.gather(create(), create()), timeout=12)
    assert first[0] == second[0]
    assert sorted((first[1], second[1])) == [False, True]


async def test_payment_during_message_preparation_cancels_dispatch(
    client: httpx.AsyncClient, frozen, mail_fake, monkeypatch
) -> None:
    kedai = await _kedai(client)
    url = f"/api/follow-ups/{kedai['id']}"
    response = await client.post(f"{url}/approve-send")
    assert response.status_code == 200, response.text

    prepare_attachments = chaser._email_attachments

    async def prepare_and_record_payment(session, fu, txn):
        attachments = await prepare_attachments(session, fu, txn)
        async with get_session_factory()() as payment:
            invoice = await payment.get(Transaction, txn.id)
            invoice.paid_at = frozen.now()
            await payment.commit()
        return attachments

    monkeypatch.setattr(chaser, "_email_attachments", prepare_and_record_payment)
    frozen.advance(9)
    assert await dispatcher.tick() == []
    assert mail_fake.outbox == []
    assert (await client.get(url)).json()["status"] == "paid"
    approval = (await client.get(f"/api/approvals/{kedai['approval_id']}")).json()
    assert approval["send_state"] == "cancelled"


async def test_delivery_in_progress_blocks_another_reminder_and_preserves_paid_status(
    client: httpx.AsyncClient, frozen, mail_fake, monkeypatch
) -> None:
    kedai = await _kedai(client)
    url = f"/api/follow-ups/{kedai['id']}"
    assert (await client.post(f"{url}/approve-send")).status_code == 200

    deliver = chaser.deliver

    async def deliver_with_concurrent_owner_update(*args, **kwargs):
        outcome = await deliver(*args, **kwargs)
        assert (await client.post(f"{url}/nudge")).status_code == 409
        assert (await client.post(f"{url}/mark-paid")).status_code == 200
        return outcome

    monkeypatch.setattr(chaser, "deliver", deliver_with_concurrent_owner_update)
    frozen.advance(9)
    assert await dispatcher.tick() == [kedai["id"]]
    assert len(mail_fake.outbox) == 1
    follow_up = (await client.get(url)).json()
    assert follow_up["status"] == "paid"
    assert follow_up["next_nudge_at"] is None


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
    assert "The bank shows RM 4,200.00" in approval["decision_note"]
    steps = (await client.get("/api/audit/SA-0387")).json()["steps"]
    cancellations = [s for s in steps if s["step_title"] == "Cancelled the approved reminder"]
    assert len(cancellations) == 1
    cancelled = cancellations[0]["details"]
    assert cancelled["approval_id"] == kedai["approval_id"]
    assert cancelled["follow_up_id"] == kedai["id"]
    assert "The bank shows RM 4,200.00" in cancelled["reason"]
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
        transport=httpx.ASGITransport(app=create_app()), base_url="http://localhost"
    ) as disabled:
        follow_up = (await disabled.get(f"/api/follow-ups/{receipt['id']}")).json()
        assert follow_up["actions"]["simulate_reply"] is False
        assert (await disabled.post("/api/telegram/simulate/message")).status_code == 404
