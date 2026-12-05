"""Policy rules & settings updates, simulation, audit trail listing and append-only guarantee."""

from __future__ import annotations

import asyncio
import csv
import io
import json

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.testing import sample_pdf

pytestmark = pytest.mark.db


async def _rule(client: httpx.AsyncClient, key: str) -> dict:
    rules = (await client.get("/api/policy/rules")).json()["rules"]
    return next(r for r in rules if r["rule_key"] == key)


async def test_rules_listing(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/policy/rules")).json()
    assert [r["order_index"] for r in body["rules"]] == [1, 2, 3, 4, 5, 6]
    assert [r["name"] for r in body["rules"]] == [
        "Possible duplicate",
        "3-way totals disagree",
        "Big amounts",
        "Talking to outsiders",
        "Price creep",
        "Confident & small",
    ]
    assert all(r["enabled"] for r in body["rules"])
    assert body["fallback"]["tier"] == "amber"
    assert body["settings"]["safety_buffer_sen"] == 3_000_000
    assert body["settings"]["company_name"] == "Kopi & Co Sdn Bhd"
    assert body["simulation"]["total"] == sum(body["simulation"][k] for k in ("automatic", "held_back", "waits_for_you"))
    dup = next(r for r in body["rules"] if r["rule_key"] == "possible_duplicate")
    assert dup["this_month"] >= 1  # SA-0412 was blocked today


async def test_rule_edits_change_live_capture_outcome(client: httpx.AsyncClient, session) -> None:
    big = await _rule(client, "big_amounts")
    small = await _rule(client, "confident_and_small")

    r = await client.put(f"/api/policy/rules/{big['id']}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["rule"]["enabled"] is False
    r = await client.put(f"/api/policy/rules/{small['id']}", json={"params": {"max_amount_sen": 300_000}})
    assert r.status_code == 200
    assert r.json()["rule"]["params"] == {"min_confidence": 0.92, "max_amount_sen": 300_000}
    assert r.json()["simulation"]["total"] > 0

    name, data, media = sample_pdf("aircond")  # RM 2,380 @ 96% → now confident & small
    body = (await client.post("/api/capture/file", files={"file": (name, data, media)})).json()
    assert (body["tier"], body["rule_key"]) == ("green", "confident_and_small")

    # Rule changes are audited (workspace-level events, no record code)
    rows = (
        await session.execute(
            text("SELECT step_title, summary FROM audit_events WHERE record_code IS NULL ORDER BY id")
        )
    ).all()
    assert ("You changed rule #3 Big amounts", "You turned it off.") in [tuple(r) for r in rows]
    assert any("max amount RM 3,000.00" in (r[1] or "") for r in rows)


async def test_rule_validation(client: httpx.AsyncClient) -> None:
    big = await _rule(client, "big_amounts")
    assert (await client.put(f"/api/policy/rules/{big['id']}", json={"params": {"over_sen": -5}})).status_code == 422
    assert (await client.put(f"/api/policy/rules/{big['id']}", json={"params": {"over_sen": 100.5}})).status_code == 422
    assert (await client.put(f"/api/policy/rules/{big['id']}", json={"params": {"pct": 5}})).status_code == 422
    assert (await client.put(f"/api/policy/rules/{big['id']}", json={})).status_code == 400
    assert (await client.put("/api/policy/rules/9999", json={"enabled": False})).status_code == 404


async def test_safety_buffer_update(client: httpx.AsyncClient, session) -> None:
    r = await client.put("/api/workspace/settings", json={"safety_buffer_sen": 3_500_000})
    assert r.status_code == 200 and r.json()["safety_buffer_sen"] == 3_500_000
    assert (await client.get("/api/workspace")).json()["safety_buffer_sen"] == 3_500_000
    assert (await client.put("/api/workspace/settings", json={"safety_buffer_sen": -1})).status_code == 422
    row = (
        await session.execute(
            text("SELECT summary FROM audit_events WHERE step_title = 'You changed workspace settings'")
        )
    ).scalar_one()
    assert row == "Cash safety buffer is now RM 35,000."
    # restore so later non-DB tests see the default
    await client.put("/api/workspace/settings", json={"safety_buffer_sen": 3_000_000})


async def test_audit_trail_records_and_filters(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/audit", params={"days": 0})).json()
    codes = [r["record_code"] for r in body["records"]]
    # 10 Slice 1 records + 13 Slice 2 documents + 4 records the Auditor created from bank lines
    # + 4 Slice 3 customer invoices the Chaser is following up (Cafe Bunga, Restoran Selera, Kedai Maju, Apex)
    # + Slice 6a's re-categorised Econsave receipt (SA-0396)
    assert len(codes) == 32 and "SA-0412" in codes and "SA-0414" in codes and "SA-0387" in codes
    assert {"Collector", "Auditor"} <= set(body["actors"])

    week = (await client.get("/api/audit")).json()["records"]
    week_codes = {r["record_code"] for r in week}
    assert "SA-0415" not in week_codes  # old record with no recent activity
    assert "SA-0395" in week_codes  # older record with a recent audit step

    red = (await client.get("/api/audit", params={"tier": "red", "days": 0})).json()["records"]
    assert [r["record_code"] for r in red] == ["SA-0412", "SA-0414"]  # duplicate INV-204 + Ayam Segar price hold
    q = (await client.get("/api/audit", params={"q": "mydin"})).json()["records"]
    assert [r["record_code"] for r in q] == ["SA-0404"]
    by_agent = (await client.get("/api/audit", params={"agent": "Books", "days": 0})).json()["records"]
    assert {r["record_code"] for r in by_agent} >= {"SA-0409", "SA-0410", "SA-0411"}

    rec = (await client.get("/api/audit/SA-0412")).json()
    assert rec["title"] == "Syarikat Maju · INV-204"
    # 5 Slice 1 steps + the Auditor's cross-channel check ("the bank shows one INV-204 payment, not two")
    assert rec["step_count"] == len(rec["steps"]) == 6
    assert rec["steps"][-1]["step_title"] == "Checked the bank for a second payment"
    assert rec["steps"][-1]["actor_name"] == "Auditor"
    assert [s["actor_name"] for s in rec["steps"]][:4] == ["Telegram", "Collector", "Collector", "Your rules"]
    read = rec["steps"][1]
    assert {f["label"] for f in read["details"]["fields"]} >= {"Supplier", "Invoice no.", "Total"}
    times = [s["at"] for s in rec["steps"]]
    assert times == sorted(times)
    assert (await client.get("/api/audit/SA-9999")).status_code == 404


async def test_audit_events_are_append_only(session) -> None:
    with pytest.raises(DBAPIError, match="append-only"):
        await session.execute(text("UPDATE audit_events SET summary = 'tampered' WHERE id = 1"))
    await session.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        await session.execute(text("DELETE FROM audit_events WHERE id = 1"))
    await session.rollback()


async def test_admin_disabled_by_default(client: httpx.AsyncClient, monkeypatch) -> None:
    from backend.config import get_settings
    monkeypatch.delenv("FINANCE_LOCAL_ADMIN")
    get_settings.cache_clear()
    assert (await client.get("/api/settings")).status_code == 404
    assert (await client.post("/api/demo/reset")).status_code == 404


async def test_lower_confidence_threshold_still_requires_amount_selection(client: httpx.AsyncClient) -> None:
    small = await _rule(client, "confident_and_small")
    update = await client.put(f"/api/policy/rules/{small['id']}", json={"params": {"min_confidence": 0.5}})
    assert update.status_code == 200
    before = update.json()["simulation"]
    response = await client.post("/api/capture/file", files={"file": sample_pdf("econsave_faded")})
    assert response.status_code == 200
    capture = response.json()
    assert (capture["tier"], capture["status"], capture["approval"]["action_type"]) == ("amber", "pending", "pick_amount")
    after = (await client.get("/api/policy/simulation")).json()
    assert after["waits_for_you"] == before["waits_for_you"] + 1
    assert after["automatic"] == before["automatic"]


async def test_capture_decision_is_searchable_and_exportable(client: httpx.AsyncClient) -> None:
    name, data, media = sample_pdf("aircond")
    capture = (await client.post("/api/capture/file", files={"file": (name, data, media)})).json()
    code = capture["record_code"]
    run_id = capture["auditor"]["run_id"]
    run = (await client.get(f"/api/audit/{run_id}")).json()["steps"][0]["details"]
    assert run["trigger"] == "capture" and code in run["record_codes"]
    decided = await client.post(f"/api/approvals/{capture['approval']['id']}/decide", json={"decision": "approve"})
    assert decided.status_code == 200
    records = (await client.get("/api/audit", params={"q": code, "agent": "Collector", "tier": "amber"})).json()["records"]
    assert [record["record_code"] for record in records] == [code]
    steps = records[0]["steps"]
    assert any(step["actor_type"] == "policy" and "2,000" in step["summary"] for step in steps)
    assert any(step["actor_name"] == "Chuan Zhe" and step["actor_type"] == "human" for step in steps)
    export = await client.get(f"/api/audit/{code}/export.csv")
    assert export.status_code == 200
    rows = list(csv.DictReader(io.StringIO(export.text)))
    assert [row["step"] for row in rows] == [step["step_title"] for step in steps]
    assert [json.loads(row["details"]) for row in rows] == [step["details"] for step in steps]


async def test_bank_import_run_without_findings_can_be_traced(client: httpx.AsyncClient) -> None:
    files = {"file": ("bank.csv", "Date,Description,Reference,Debit,Credit\n01/12/2026,Deposit,REF-OH8,,7.12\n", "text/csv")}
    first = (await client.post("/api/bank/import", files=files)).json()["audit"]
    second = (await client.post("/api/bank/import", files=files)).json()["audit"]
    assert first["run_id"] != second["run_id"]
    params = {"q": second["run_id"], "agent": "Auditor", "days": 0, "include_runs": True}
    records = (await client.get("/api/audit", params=params)).json()["records"]
    assert len(records) == 1
    run = records[0]
    assert (await client.get(f"/api/audit/{run['record_code']}")).json() == run
    details = run["steps"][0]["details"]
    assert details["run_id"] == second["run_id"]
    assert details["investigation_id"] == "bank-reconciliation"
    assert details["version"] == 1 and details["trigger"] == "bank_import"
    assert details["outcome"] == "completed" and details["finding_count"] == 0


async def test_seed_is_idempotent(client: httpx.AsyncClient) -> None:
    first = (await client.post("/api/demo/reset")).json()
    await client.post("/api/capture/text", json={"text": "beli ais RM 5 kat Kedai Ah Seng"})
    second = (await client.post("/api/demo/reset")).json()
    assert first == second
    assert second["items"] == 11 and second["memories"] == 1  # Slice 6a: SA-0396 + the Econsave lesson it started
    codes = [r["record_code"] for r in (await client.get("/api/audit", params={"days": 0})).json()["records"]]
    assert "SA-0430" not in codes


async def test_demo_reset_allows_inflight_treasury_read(client: httpx.AsyncClient, session) -> None:
    # Treasury reads follow-ups before commitments in the same transaction.
    await session.execute(text("SELECT id FROM follow_ups LIMIT 1"))
    reset = asyncio.create_task(client.post("/api/demo/reset"))
    try:
        await asyncio.sleep(0.2)
        await session.execute(text("SET LOCAL lock_timeout = '500ms'"))
        await session.execute(text("SELECT id FROM commitments LIMIT 1"))
    finally:
        await session.rollback()
        response = await reset
    assert response.status_code == 200
    assert response.json()["items"] == 11
