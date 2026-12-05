"""Approvals queue: tabs, search, decide (approve / edit / pick amount / reject / override), batch approve."""

from __future__ import annotations

import httpx
import pytest

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("engine")]  # Slice 6c: python and langgraph engines


async def _find(client: httpx.AsyncClient, title_part: str, tab: str = "all") -> dict:
    items = (await client.get("/api/approvals", params={"tab": tab})).json()["items"]
    return next(i for i in items if title_part in i["title"])


async def _audit_titles(client: httpx.AsyncClient, code: str) -> list[str]:
    rec = (await client.get(f"/api/audit/{code}")).json()
    return [s["step_title"] for s in rec["steps"]]


async def test_tabs_and_counts_match_seed(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/approvals")).json()
    # Slice 2 seed adds: 5 auto-posted quotations + 1 auto-posted Mr DIY receipt, 6 owner-approved invoices,
    # and the Ayam Segar INV-552 price-creep hold (blocked, like the Approvals mockup: Blocked 2).
    # Slice 3 seed adds 2 Chaser reminders waiting for you (Kedai Maju, Cafe Bunga) and 7 already-approved
    # past reminders/nudges in the follow-up histories (decided 9 → 16). Open is now 7, like the mockup's badge.
    # Slice 6a seed adds last week's Econsave receipt the owner re-categorised (SA-0396, decided 16 → 17).
    assert body["counts"] == {
        "all": 16,
        "needs_approval": 5,
        "blocked": 2,
        "auto_posted": 9,
        "decided": 17,
        "open": 7,
    }
    needs = (await client.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"]
    assert {i["title"] for i in needs} == {
        "Mydin · faded receipt",
        "ChefPro Kitchen Supplies · kitchen equipment",
        "Ali · salary advance",
        "Kedai Maju · reminder",
        "Cafe Bunga · overdue statement",
    }
    kedai = next(i for i in needs if i["title"] == "Kedai Maju · reminder")
    assert (kedai["agent_name"], kedai["subtitle"], kedai["amount_sen"], kedai["action_type"]) == (
        "Chaser", "INV-1042 · 11 days late", 420_000, "send_reminder"
    )
    blocked = (await client.get("/api/approvals", params={"tab": "blocked"})).json()["items"]
    assert [b["record_code"] for b in blocked] == ["SA-0412", "SA-0414"]
    assert blocked[0]["duplicate_of"]["record_code"] == "SA-0395"
    assert (blocked[1]["title"], blocked[1]["subtitle"], blocked[1]["agent_name"]) == (
        "Ayam Segar · price above quote",
        "PO-118 · +18% vs quotation",
        "Auditor",
    )
    auto = (await client.get("/api/approvals", params={"tab": "auto_posted"})).json()["items"]
    assert all(a["tier"] == "green" for a in auto) and len(auto) == 9
    assert (await client.get("/api/approvals", params={"tab": "bogus"})).status_code == 422


async def test_search_filters_by_supplier_and_code(client: httpx.AsyncClient) -> None:
    items = (await client.get("/api/approvals", params={"q": "mydin"})).json()["items"]
    assert [i["record_code"] for i in items] == ["SA-0404"]
    items = (await client.get("/api/approvals", params={"q": "SA-0412"})).json()["items"]
    assert len(items) == 1 and items[0]["status"] == "blocked"


async def test_approve_moves_item_and_writes_audit(client: httpx.AsyncClient) -> None:
    kitchen = await _find(client, "ChefPro", "needs_approval")
    res = await client.post(f"/api/approvals/{kitchen['id']}/decide", json={"decision": "approve"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["approval"]["status"] == "approved"
    assert body["approval"]["decided_by"] == "Chuan Zhe" and body["approval"]["decided_via"] == "ui"
    assert body["counts"]["needs_approval"] == 4  # was 5 (incl. the 2 seeded Chaser reminders)
    titles = await _audit_titles(client, kitchen["record_code"])
    assert titles[-2:] == ["You approved it in the app", "Added to your books"]

    again = await client.post(f"/api/approvals/{kitchen['id']}/decide", json={"decision": "approve"})
    assert again.status_code == 409


async def test_edit_and_approve_updates_transaction(client: httpx.AsyncClient) -> None:
    ali = await _find(client, "Ali", "needs_approval")
    res = await client.post(
        f"/api/approvals/{ali['id']}/decide",
        json={"decision": "edit_approve", "edits": {"amount_sen": 45_000, "category": "Staff advance"}},
    )
    assert res.status_code == 200, res.text
    appr = res.json()["approval"]
    assert (appr["amount_sen"], appr["category"], appr["status"]) == (45_000, "Staff advance", "approved")
    rec = (await client.get(f"/api/audit/{ali['record_code']}")).json()
    edit = next(s for s in rec["steps"] if s["step_title"] == "You edited and approved it")
    assert edit["details"]["changes"]["amount_sen"] == {"from": 50_000, "to": 45_000}

    bad = await _find(client, "ChefPro", "needs_approval")
    r = await client.post(f"/api/approvals/{bad['id']}/decide", json={"decision": "edit_approve", "edits": {"amount_sen": 12.5}})
    assert r.status_code == 400
    r = await client.post(f"/api/approvals/{bad['id']}/decide", json={"decision": "edit_approve", "edits": {"record_code": "X"}})
    assert r.status_code == 400
    # failed edits must not leak partial changes
    still = await _find(client, "ChefPro", "needs_approval")
    assert still["amount_sen"] == 265_000 and still["status"] == "pending"


async def test_pick_amount_for_faded_receipt(client: httpx.AsyncClient) -> None:
    mydin = await _find(client, "Mydin", "needs_approval")
    assert mydin["alternatives_sen"] == [14_850, 19_850]
    r = await client.post(f"/api/approvals/{mydin['id']}/decide", json={"decision": "pick_amount", "amount_sen": 17_000})
    assert r.status_code == 400
    r = await client.post(f"/api/approvals/{mydin['id']}/decide", json={"decision": "pick_amount", "amount_sen": 19_850})
    assert r.status_code == 200
    assert r.json()["approval"]["amount_sen"] == 19_850
    assert "You picked the amount" in await _audit_titles(client, "SA-0404")


async def test_reject(client: httpx.AsyncClient) -> None:
    ali = await _find(client, "Ali", "needs_approval")
    r = await client.post(f"/api/approvals/{ali['id']}/decide", json={"decision": "reject", "reason": "Not approved yet"})
    assert r.status_code == 200
    assert r.json()["approval"]["status"] == "rejected"
    rec = (await client.get("/api/audit/SA-0398")).json()
    assert rec["steps"][-1]["step_title"] == "You rejected it"
    assert rec["steps"][-1]["summary"] == "Not approved yet"


async def test_blocked_needs_override_with_reason(client: httpx.AsyncClient) -> None:
    dup = await _find(client, "same invoice twice", "blocked")
    r = await client.post(f"/api/approvals/{dup['id']}/decide", json={"decision": "approve"})
    assert r.status_code == 409
    r = await client.post(f"/api/approvals/{dup['id']}/decide", json={"decision": "override"})
    assert r.status_code == 400
    r = await client.post(
        f"/api/approvals/{dup['id']}/decide",
        json={"decision": "override", "reason": "Second delivery, supplier reused the number"},
    )
    assert r.status_code == 200
    assert r.json()["approval"]["status"] == "approved"
    assert r.json()["approval"]["decision_note"].startswith("Second delivery")
    titles = await _audit_titles(client, "SA-0412")
    assert "You overrode the hold" in titles

    # Override is only for blocked items
    kitchen = await _find(client, "ChefPro", "needs_approval")
    r = await client.post(f"/api/approvals/{kitchen['id']}/decide", json={"decision": "override", "reason": "x"})
    assert r.status_code == 400


async def test_batch_approve_skips_blocked_and_pick_amount(client: httpx.AsyncClient) -> None:
    items = (await client.get("/api/approvals", params={"tab": "all"})).json()["items"]
    open_ids = [i["id"] for i in items if i["status"] in ("pending", "blocked")]
    r = await client.post("/api/approvals/batch-approve", json={"ids": open_ids + [99999]})
    assert r.status_code == 200
    body = r.json()
    approved_titles = {a["title"] for a in body["approved"]}
    # Slice 3: the two Chaser reminders are approved too (each then waits out its own Undo window).
    assert approved_titles == {
        "ChefPro Kitchen Supplies · kitchen equipment",
        "Ali · salary advance",
        "Kedai Maju · reminder",
        "Cafe Bunga · overdue statement",
    }
    reasons = {s["id"]: s["reason"] for s in body["skipped"]}
    assert 99999 in reasons
    assert any("held back" in why for why in reasons.values())
    assert any("pick the right amount" in why for why in reasons.values())
    assert body["counts"]["needs_approval"] == 1 and body["counts"]["blocked"] == 2  # + Ayam Segar price hold


async def test_unknown_approval_404(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/approvals/99999")).status_code == 404
    r = await client.post("/api/approvals/99999/decide", json={"decision": "approve"})
    assert r.status_code == 404
