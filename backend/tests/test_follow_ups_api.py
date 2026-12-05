"""Slice 3 · Follow-ups through the HTTP API: tabs, drawer, approve & send with the 8s Undo window,
undo vs. sent, mark paid, nudge, the Policy Gate on outbound messages, and Mission Control numbers.

Time never really passes: the ``frozen`` clock is advanced instead of sleeping.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from backend.models import Approval, FollowUp, Transaction
from backend.services import chaser as chaser_svc

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("engine")]  # Slice 6c: python and langgraph engines


async def _tab(client: httpx.AsyncClient, tab: str = "ar_overdue") -> dict:
    res = await client.get("/api/follow-ups", params={"tab": tab})
    assert res.status_code == 200, res.text
    return res.json()


def _rows(body: dict) -> dict[str, dict]:
    return {r["counterparty_name"]: r for g in body["groups"] for r in g["items"]}


async def _fu(client: httpx.AsyncClient, name: str, tab: str = "ar_overdue") -> dict:
    row = _rows(await _tab(client, tab))[name]
    return (await client.get(f"/api/follow-ups/{row['id']}")).json()


async def _steps(client: httpx.AsyncClient, code: str) -> list[dict]:
    return (await client.get(f"/api/audit/{code}")).json()["steps"]


# --------------------------------------------------------------------------------------- lists & drawer


async def test_drawer_displays_historical_assistant_name_without_rewriting_messages(client, session) -> None:
    detail = await _fu(client, "Kedai Maju")
    follow_up = await session.get(FollowUp, detail["id"])
    entry = follow_up.conversation_json[0]
    follow_up.conversation_json = [
        dict(entry, who="Susun AI", direction="out"),
        dict(entry, who="Finance", direction="note"),
        dict(entry, who="Finance", direction="in"),
    ]
    await session.commit()

    response = await client.get(f"/api/follow-ups/{follow_up.id}")
    assert response.status_code == 200
    assert [e["who"] for e in response.json()["conversation"]] == ["let jer", "let jer", "Finance"]
    await session.refresh(follow_up)
    assert follow_up.conversation_json[0]["who"] == "Susun AI"


async def test_customers_tab_matches_the_mockup(client: httpx.AsyncClient) -> None:
    body = await _tab(client)
    s = body["summary"]
    assert (s["headline"], s["open_amount_sen"], s["open_count"]) == ("RM 9,850 owed to you", 985_000, 4)
    assert s["subline"] == "let jer is following up with 4 customers. 1 is over a month late and needs you first."
    assert [(a["label"], a["amount_sen"]) for a in s["aging"]] == [
        ("Up to a week", 310_000),
        ("1–2 weeks", 535_000),
        ("Over a month", 140_000),
    ]
    assert (s["closed_label"], s["closed_amount_sen"], body["closed"]["count"]) == ("Collected this month", 620_000, 5)
    groups = {g["key"]: [r["counterparty_name"] for r in g["items"]] for g in body["groups"]}
    assert groups == {
        "over_month": ["Cafe Bunga"],
        "needs_ok": ["Kedai Maju"],
        "handling": ["Restoran Selera", "Apex Trading"],
    }
    rows = _rows(body)
    cafe, kedai, apex, selera = rows["Cafe Bunga"], rows["Kedai Maju"], rows["Apex Trading"], rows["Restoran Selera"]
    assert (cafe["age_days"], cafe["status_title"], cafe["status_detail"]) == (
        32, "Overdue statement ready", "They disputed 1 item · call suggested"
    )
    assert (kedai["ref_label"], kedai["age_days"], kedai["amount_sen"]) == ("INV-1042", 11, 420_000)
    assert (kedai["status_title"], kedai["status_detail"]) == ("Reminder ready", "Waiting for you to approve")
    assert apex["age_days"] == 4 and apex["status_detail"] == "Email outbox · Next nudge in 16 hours"
    assert selera["status_title"] == "2nd reminder logged"
    assert body["counts"] == {"ar_overdue": 4, "missing_receipt": 1, "supplier_dispute": 1}
    assert sorted(body["approvable_ids"]) == sorted([cafe["id"], kedai["id"]])


async def test_missing_receipt_and_dispute_tabs(client: httpx.AsyncClient) -> None:
    mr = await _tab(client, "missing_receipt")
    lim = _rows(mr)["Lim Chong Hardware"]
    assert (lim["status"], lim["record_code"], lim["amount_sen"], lim["channel"]) == ("handling", "SA-0428", 125_000, "telegram")
    assert lim["status_title"] == "Asked Aisyah on Telegram"
    needs = next(g for g in mr["groups"] if g["key"] == "needs_ok")
    assert needs["count"] == 0  # empty state: "All clear. Nothing waiting for you."

    disputes = await _tab(client, "supplier_dispute")
    ayam = _rows(disputes)["Ayam Segar"]
    assert (ayam["status"], ayam["status_title"], ayam["amount_sen"], ayam["approval_id"]) == (
        "needs_ok", "Credit note draft ready", 22_000, None
    )  # no request_credit_note approval exists yet → "draft ready"
    detail = (await client.get(f"/api/follow-ups/{ayam['id']}")).json()
    assert detail["draft"]["subject"] == "Credit note request for INV-552 (RM 220.00)" and detail["actions"]["approve_send"]


async def test_drawer_has_habit_timeline_draft_and_attachments(client: httpx.AsyncClient) -> None:
    d = await _fu(client, "Kedai Maju")
    assert d["habit"]["label"] == "On time" and d["habit"]["sub"] == "last 6 invoices"
    assert d["kpi"]["label"] == "Owed" and d["kpi"]["sub"].startswith("INV-1042 · due ")
    conv = d["conversation"]
    assert conv[0]["text"] == "Sent INV-1042 with the DuitNow QR attached."
    assert conv[1]["status"] == "recorded" and "email sending is off in v1" in conv[1]["meta"]
    draft = d["draft"]
    assert (draft["to"], draft["subject"], draft["editable"]) == ("ali@kedaimaju.my", "INV-1042 is now 11 days overdue", True)
    assert draft["body"].startswith("Hi Encik Ali,") and "INV-1042 for RM 4,200.00 was due on" in draft["body"]
    assert [a["label"] for a in draft["attachments"]] == ["INV-1042.pdf", "DuitNow QR"]
    assert (await client.get(draft["attachments"][0]["url"])).content.startswith(b"%PDF")
    assert d["footnote"].startswith("If still unpaid on ") and "overdue statement" in d["footnote"]
    assert d["actions"] == {
        "approve_send": True, "undo_send": False, "nudge": False, "mark_paid": True,
        "mark_paid_label": "Mark as paid", "simulate_reply": False,
    }  # fmt: skip
    assert d["approval"]["tier"] == "amber" and "usually pays on time" in d["approval"]["rationale"]
    assert d["approval"]["note"] == "Drafted a firmer second reminder. Waiting for your OK before sending."
    assert (await client.get("/api/follow-ups/99999")).status_code == 404
    assert (await client.get("/api/follow-ups", params={"tab": "nope"})).status_code == 422


# --------------------------------------------------------------------------------------- approve, undo, send


async def test_approve_send_then_undo_inside_the_window(client: httpx.AsyncClient, frozen, tg) -> None:
    kedai = await _fu(client, "Kedai Maju")
    res = await client.post(
        f"/api/follow-ups/{kedai['id']}/approve-send",
        json={"draft": {"subject": "INV-1042 · friendly second reminder"}},
    )
    assert res.status_code == 200, res.text
    fu = res.json()["follow_up"]
    assert (fu["status"], fu["undo_ms_left"], fu["actions"]["undo_send"]) == ("handling", 8000, True)
    assert fu["status_title"] == "Approved · sending" and fu["draft"]["subject"] == "INV-1042 · friendly second reminder"
    approval = (await client.get(f"/api/approvals/{kedai['approval']['id']}")).json()
    assert (approval["status"], approval["decided_via"], approval["send_state"]) == ("approved", "ui", "scheduled")

    frozen.advance(5)
    async with _session() as s:
        assert await chaser_svc.dispatch_due(s) == []  # still inside the window: nothing goes out
    undo = await client.post(f"/api/follow-ups/{kedai['id']}/undo-send")
    assert undo.status_code == 200, undo.text
    back = undo.json()["follow_up"]
    assert (back["status"], back["undo_ms_left"], back["approval"]["status"]) == ("needs_ok", 0, "pending")
    assert back["draft"]["subject"] == "INV-1042 · friendly second reminder"  # your edit is kept
    steps = await _steps(client, "SA-0387")
    assert steps[-1]["step_title"] == "You undid the send" and "3s before it went out" in steps[-1]["summary"]
    assert tg.outbox == []
    again = await client.post(f"/api/follow-ups/{kedai['id']}/undo-send")
    assert again.status_code == 409 and "nothing waiting" in again.json()["detail"]


async def test_after_8_seconds_it_is_sent_and_can_no_longer_be_undone(client: httpx.AsyncClient, frozen, tg) -> None:
    kedai = await _fu(client, "Kedai Maju")
    assert (await client.post(f"/api/follow-ups/{kedai['id']}/approve-send")).status_code == 200
    frozen.advance(8.01)
    late = await client.post(f"/api/follow-ups/{kedai['id']}/undo-send")
    assert late.status_code == 409 and "Too late" in late.json()["detail"]

    async with _session() as s:
        assert await chaser_svc.dispatch_due(s) == [kedai["id"]]
        assert await chaser_svc.dispatch_due(s) == []  # sent exactly once
    sent = (await client.get(f"/api/follow-ups/{kedai['id']}")).json()
    assert (sent["status"], sent["attempts"], sent["status_title"]) == ("handling", 2, "2nd reminder logged · just now")
    last = sent["conversation"][-1]
    assert (last["direction"], last["status"], last["channel"], last["to"]) == ("out", "recorded", "email", "ali@kedaimaju.my")
    assert last["message_id"] == f"outbox-{kedai['id']}-2"
    assert sent["next_nudge_at"] is not None and sent["draft"] is None
    gone = await client.post(f"/api/follow-ups/{kedai['id']}/undo-send")
    assert gone.status_code == 409 and "already gone out" in gone.json()["detail"]
    titles = [s["step_title"] for s in await _steps(client, "SA-0387")]
    assert titles[-3:-1] == ["You approved it in the app", "Logged the email in the outbox"]
    assert titles[-1].startswith("Will check again on")
    assert tg.outbox == []  # email is never really sent in v1 (and never through Telegram)
    # the Customers tab now shows the mockup's empty state under "Needs your OK"
    needs = next(g for g in (await _tab(client))["groups"] if g["key"] == "needs_ok")
    assert needs["count"] == 0


async def test_staff_nudge_goes_out_on_telegram_only_after_approval(client: httpx.AsyncClient, frozen, tg) -> None:
    lim = _rows(await _tab(client, "missing_receipt"))["Lim Chong Hardware"]
    res = await client.post(f"/api/follow-ups/{lim['id']}/nudge")
    assert res.status_code == 200, res.text
    fu = res.json()["follow_up"]
    assert fu["status"] == "needs_ok" and fu["approval"]["tier"] == "amber"
    assert fu["draft"]["to"] == "Aisyah on Telegram" and "Lim Chong Hardware" in fu["draft"]["body"]
    # the owner got the draft on Telegram with inline buttons — but nothing went to staff yet
    owner_msgs = [m for m in tg.outbox if m.chat_id == "100001"]
    assert owner_msgs and owner_msgs[-1].buttons[0][0][1] == f"ap:{fu['approval']['id']}"
    assert not [m for m in tg.outbox if m.chat_id == "200002"]
    assert (await client.post(f"/api/follow-ups/{lim['id']}/nudge")).status_code == 409  # one draft at a time

    assert (await client.post(f"/api/follow-ups/{lim['id']}/approve-send")).status_code == 200
    frozen.advance(9)
    async with _session() as s:
        await chaser_svc.dispatch_due(s)
    staff = [m for m in tg.outbox if m.chat_id == "200002"]
    assert len(staff) == 1 and "RM 1,250.00" in staff[0].text
    detail = (await client.get(f"/api/follow-ups/{lim['id']}")).json()
    assert detail["conversation"][-1]["message_id"] == staff[0].message_id
    assert "Sent on Telegram to Aisyah" in [s["step_title"] for s in await _steps(client, "SA-0428")]


async def test_failed_telegram_send_can_be_retried(client: httpx.AsyncClient, frozen, tg) -> None:
    lim = _rows(await _tab(client, "missing_receipt"))["Lim Chong Hardware"]
    await client.post(f"/api/follow-ups/{lim['id']}/nudge")
    await client.post(f"/api/follow-ups/{lim['id']}/approve-send")
    tg.fail_next = "Bad Request: chat not found"
    frozen.advance(9)
    async with _session() as s:
        await chaser_svc.dispatch_due(s)
    failed = (await client.get(f"/api/follow-ups/{lim['id']}")).json()
    assert (failed["status"], failed["status_title"]) == ("needs_ok", "Couldn't send")
    assert (await client.post(f"/api/follow-ups/{lim['id']}/approve-send")).status_code == 200  # retry
    frozen.advance(9)
    async with _session() as s:
        await chaser_svc.dispatch_due(s)
    assert (await client.get(f"/api/follow-ups/{lim['id']}")).json()["status"] == "handling"
    assert len([m for m in tg.outbox if m.chat_id == "200002"]) == 1


async def test_approving_in_approvals_also_uses_the_undo_window(client: httpx.AsyncClient, frozen, tg) -> None:
    cafe = await _fu(client, "Cafe Bunga")
    res = await client.post(f"/api/approvals/{cafe['approval']['id']}/decide", json={"decision": "approve"})
    assert res.status_code == 200
    assert res.json()["approval"]["follow_up_id"] == cafe["id"] and res.json()["approval"]["send_state"] == "scheduled"
    step = (await _steps(client, "SA-0381"))[-1]
    assert "goes out in 8 seconds unless you undo it" in step["summary"]
    assert (await client.post(f"/api/follow-ups/{cafe['id']}/undo-send")).status_code == 200
    assert (await client.get(f"/api/follow-ups/{cafe['id']}")).json()["status"] == "over_month"


async def test_rejecting_a_reminder_pauses_the_loop(client: httpx.AsyncClient, frozen) -> None:
    kedai = await _fu(client, "Kedai Maju")
    r = await client.post(f"/api/approvals/{kedai['approval']['id']}/decide", json={"decision": "reject", "reason": "I'll call Ali"})
    assert r.status_code == 200
    d = (await client.get(f"/api/follow-ups/{kedai['id']}")).json()
    assert (d["status"], d["status_title"], d["draft"]) == ("handling", "Paused by you", None)
    assert d["conversation"][-1]["meta"] == "I'll call Ali"


# --------------------------------------------------------------------------------------- policy gate


async def test_every_external_message_is_amber_even_with_rule_4_switched_off(client: httpx.AsyncClient, frozen, tg) -> None:
    rules = (await client.get("/api/policy/rules")).json()["rules"]
    by = {r["rule_key"]: r for r in rules}
    await client.put(f"/api/policy/rules/{by['talking_to_outsiders']['id']}", json={"enabled": False})
    await client.put(f"/api/policy/rules/{by['big_amounts']['id']}", json={"enabled": False})
    await client.put(f"/api/policy/rules/{by['confident_and_small']['id']}", json={"params": {"max_amount_sen": 10_000_000}})

    apex = _rows(await _tab(client))["Apex Trading"]
    res = await client.post(f"/api/follow-ups/{apex['id']}/nudge")
    assert res.status_code == 200, res.text
    approval = (await client.get(f"/api/approvals/{res.json()['follow_up']['approval']['id']}")).json()
    assert (approval["tier"], approval["status"], approval["action_type"]) == ("amber", "pending", "send_reminder")
    policy_step = (await _steps(client, "SA-0391"))[-1]
    assert policy_step["step_title"] == "Waited for your approval" and policy_step["tier"] == "amber"
    assert policy_step["details"]["facts"]["is_external_message"] is True
    async with _session() as s:  # nothing is auto-sent: there is no scheduled send without your OK
        assert await chaser_svc.dispatch_due(s) == []
    # every message approval the Chaser ever created is amber (or red), never green / auto_posted
    async with _session() as s:
        tiers = set((await s.execute(select(Approval.tier).where(Approval.action_type.in_(chaser_svc.MESSAGE_ACTIONS)))).scalars())
    assert tiers <= {"amber", "red"}


async def test_rule_4_reason_is_shown_when_it_is_on(client: httpx.AsyncClient) -> None:
    cafe = await _fu(client, "Cafe Bunga")
    step = next(s for s in reversed(await _steps(client, "SA-0381")) if s["actor_name"] == "Your rules")
    assert step["summary"].startswith("Rule #4 Talking to outsiders") and cafe["approval"]["tier"] == "amber"


# --------------------------------------------------------------------------------------- mark paid, disputes


async def test_mark_paid_closes_the_loop_and_cancels_the_draft(client: httpx.AsyncClient, session) -> None:
    kedai = await _fu(client, "Kedai Maju")
    res = await client.post(f"/api/follow-ups/{kedai['id']}/mark-paid")
    assert res.status_code == 200, res.text
    assert res.json()["follow_up"]["status"] == "paid" and res.json()["counts"]["ar_overdue"] == 3
    approval = (await client.get(f"/api/approvals/{kedai['approval']['id']}")).json()
    assert approval["status"] == "rejected" and approval["decision_note"].startswith("Not needed")
    txn = (await session.execute(select(Transaction).where(Transaction.record_code == "SA-0387"))).scalar_one()
    assert txn.paid_at is not None
    body = await _tab(client)
    assert body["summary"]["open_amount_sen"] == 565_000 and body["summary"]["closed_amount_sen"] == 1_040_000
    assert "Kedai Maju" in [r["counterparty_name"] for r in body["closed"]["items"]]
    assert (await _steps(client, "SA-0387"))[-1]["step_title"] == "You marked it as paid"
    assert (await client.post(f"/api/follow-ups/{kedai['id']}/mark-paid")).status_code == 409
    lim = _rows(await _tab(client, "missing_receipt"))["Lim Chong Hardware"]
    assert (await client.post(f"/api/follow-ups/{lim['id']}/mark-paid")).status_code == 409


async def test_supplier_dispute_approve_send_creates_and_sends_the_credit_note(client: httpx.AsyncClient, frozen, tg) -> None:
    ayam = _rows(await _tab(client, "supplier_dispute"))["Ayam Segar"]
    res = await client.post(f"/api/follow-ups/{ayam['id']}/approve-send", json={"draft": {"to": "billing@ayamsegar.my"}})
    assert res.status_code == 200, res.text
    fu = res.json()["follow_up"]
    assert fu["approval"]["send_state"] == "scheduled" and fu["draft"]["to"] == "billing@ayamsegar.my"
    approval = (await client.get(f"/api/approvals/{fu['approval']['id']}")).json()
    assert (approval["action_type"], approval["agent_name"], approval["status"]) == ("request_credit_note", "Auditor", "approved")
    frozen.advance(8.5)
    async with _session() as s:
        assert await chaser_svc.dispatch_due(s) == [ayam["id"]]
    sent = (await client.get(f"/api/follow-ups/{ayam['id']}")).json()
    assert (sent["status"], sent["status_title"]) == ("handling", "Credit note request logged · just now")
    # the books are untouched: the invoice is still held by the 3-way rule
    detail = (await client.get(f"/api/transactions/{approval['transaction_id']}")).json()
    assert detail["approval_status"] == "blocked"
    titles = [s["step_title"] for s in await _steps(client, "SA-0414")]
    assert "You asked for a RM 220 credit note" in titles and "Logged the email in the outbox" in titles


async def test_credit_note_requested_from_the_ledger_joins_the_dispute(client: httpx.AsyncClient, frozen) -> None:
    ayam = _rows(await _tab(client, "supplier_dispute"))["Ayam Segar"]
    a = (await client.post(f"/api/transactions/{ayam['transaction_id']}/request-credit-note")).json()["approval"]
    assert a["follow_up_id"] == ayam["id"]
    row = _rows(await _tab(client, "supplier_dispute"))["Ayam Segar"]
    assert (row["approval_id"], row["status_title"]) == (a["id"], "Credit note request ready")
    # accepting the new price instead closes the dispute
    await client.post(f"/api/transactions/{ayam['transaction_id']}/accept-price", json={})
    closed = (await client.get(f"/api/follow-ups/{ayam['id']}")).json()
    assert closed["status"] == "resolved"


async def test_a_bank_payment_closes_the_customer_follow_up(client: httpx.AsyncClient) -> None:
    from datetime import date

    raw = f"Date,Description,Reference,Debit,Credit\n{date.today():%d/%m/%Y},DuitNow from Kedai Maju,INV-1042,,\"4,200.00\"\n"
    res = await client.post("/api/bank/import", files={"file": ("kedai.csv", raw.encode(), "text/csv")})
    assert res.status_code == 200, res.text
    assert res.json()["chaser"]["closed"][0]["status"] == "paid"
    rows = _rows(await _tab(client))
    assert "Kedai Maju" not in rows
    steps = await _steps(client, "SA-0387")
    assert steps[-1]["step_title"] == "Customer paid" and "The bank shows RM 4,200.00 from Kedai Maju" in steps[-1]["summary"]


# --------------------------------------------------------------------------------------- Mission Control


async def test_dashboard_summary_numbers(client: httpx.AsyncClient) -> None:
    s = (await client.get("/api/dashboard/summary")).json()
    assert s["owed"] == {"amount_sen": 985_000, "count": 4, "subline": "4 invoices · let jer is following up"}
    approvals = (await client.get("/api/approvals")).json()["counts"]
    assert s["needs_you_total"] == approvals["open"] == 7
    assert s["follow_ups_needing_you"] == 3  # Cafe Bunga, Kedai Maju, Ayam Segar
    assert s["needs_you"][0]["kind"] == "duplicate" and s["needs_you"][0]["tier"] == "red"
    kedai = next(n for n in s["needs_you"] if n["title"].startswith("Kedai Maju"))
    assert kedai["target"]["screen"] == "follow-ups" and kedai["title"] == "Kedai Maju is 11 days late on INV-1042"
    mismatch = next(n for n in s["needs_you"] if n["kind"] == "mismatch")
    assert mismatch["target"]["screen"] == "ledger"
    h = s["handled"]
    assert h["pct"] == round(h["handled"] / h["total"] * 100) and 0 < h["pct"] < 100 and len(h["bars"]) == 14
    hu = s["heads_up"]  # Slice 4 replaced the placeholder with the Treasury Sentinel's runway
    assert hu["available"] is True and hu["safety_buffer_sen"] == 3_000_000 and hu["owed_sen"] == 985_000
    assert s["greeting"].startswith("Selamat ") and s["greeting"].endswith("Chuan Zhe.")
    assert s["activity"] and s["activity"][0]["at"] >= s["activity"][-1]["at"]
    feed = (await client.get("/api/dashboard/activity", params={"limit": 5})).json()["items"]
    assert len(feed) == 5 and feed[0]["at"] >= feed[-1]["at"]
    ws = (await client.get("/api/workspace")).json()
    assert ws["follow_ups_needing_you"] == 3 and ws["open_approvals"] == 7

    fin = s["finances"]
    totals = (await client.get("/api/dashboard/totals")).json()
    assert totals == {k: v for k, v in fin.items() if k not in {"cash_on_hand_sen", "cash_subline"}}
    assert isinstance(fin["month_label"], str) and fin["month_label"]
    assert isinstance(fin["cash_on_hand_sen"], int) and fin["cash_on_hand_sen"] == hu["cash_today_sen"]
    assert isinstance(fin["money_in_sen"], int) and isinstance(fin["money_in_count"], int)
    assert isinstance(fin["money_out_sen"], int) and isinstance(fin["money_out_count"], int)
    assert fin["owed_sen"] == 985_000 and fin["owed_count"] == 4

    impact = s["agent_impact"]
    assert impact["auto_handled"]["pct"] == h["pct"] and impact["auto_handled"]["count"] == h["handled"]
    assert isinstance(impact["caught"]["count"], int) and impact["caught"]["count"] > 0
    assert isinstance(impact["caught"]["protected_sen"], int) and impact["caught"]["protected_sen"] > 0
    assert impact["chased"]["amount_sen"] == 985_000 and impact["chased"]["count"] == 4


async def test_sends_publish_live_events(client: httpx.AsyncClient, frozen) -> None:
    from backend.core.events import event_bus

    kedai = await _fu(client, "Kedai Maju")
    before = event_bus.recent(1)[0].id if event_bus.recent(1) else 0
    await client.post(f"/api/follow-ups/{kedai['id']}/approve-send")
    frozen.advance(9)
    async with _session() as s:
        await chaser_svc.dispatch_due(s)
    types = [e.type for e in event_bus.recent(50) if e.id > before]
    assert "chaser.scheduled" in types and "chaser.sent" in types and "audit.step" in types


def _session():
    from backend.db import get_session_factory

    return get_session_factory()()


async def test_seed_is_idempotent(session) -> None:
    from backend.seed import reset_demo

    first = await reset_demo(session)
    second = await reset_demo(session)
    assert first == second and first["follow_ups"] == 11 and first["reminders_drafted"] == 2
    n = len((await session.execute(select(FollowUp.id))).scalars().all())
    assert n == 11
