"""Ledger list, Proof check detail, credit-note request, accept-price and export — through the HTTP API."""

from __future__ import annotations

import csv
import io
import zipfile

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.testing import ledger_pdf

pytestmark = pytest.mark.db

FIXED_NOV = {"SA-0414", "SA-0416", "SA-0418", "SA-0420", "SA-0422", "SA-0423", "SA-0424", "SA-0425",
             "SA-0426", "SA-0427", "SA-0428", "SA-0429"}  # fmt: skip


async def _ledger(client: httpx.AsyncClient, **params) -> dict:
    res = await client.get("/api/transactions", params={"month": "2026-11", **params})
    assert res.status_code == 200, res.text
    return res.json()


async def _by_code(client: httpx.AsyncClient, code: str) -> dict:
    entries = (await _ledger(client))["entries"]
    return next(e for e in entries if e["record_code"] == code)


async def _detail(client: httpx.AsyncClient, code: str) -> dict:
    entry = await _by_code(client, code)
    res = await client.get(f"/api/transactions/{entry['id']}")
    assert res.status_code == 200, res.text
    return res.json()


async def test_ledger_lists_seeded_november_with_real_proof_statuses(client: httpx.AsyncClient) -> None:
    body = await _ledger(client)
    by_code = {e["record_code"]: e for e in body["entries"]}
    assert FIXED_NOV <= set(by_code)
    assert "SA-0413" not in by_code  # quotations are proof, not ledger entries
    status = {c: by_code[c]["proof_status"] for c in FIXED_NOV}
    assert status == {
        "SA-0414": "mismatch",  # Ayam Segar INV-552
        "SA-0416": "quote_bill_bank",
        "SA-0418": "quote_bill_bank",
        "SA-0420": "quote_bill_bank",
        "SA-0422": "quote_bill_bank",
        "SA-0423": "bill_bank",
        "SA-0424": "bill_bank",
        "SA-0425": "bill_bank",
        "SA-0426": "bank_only",  # GrabFood payout (no document needed for money in)
        "SA-0427": "bank_only",  # daily sales deposit
        "SA-0428": "missing_receipt",  # the unmatched RM 1,250 outflow
        "SA-0429": "bank_only",
    }
    lim = by_code["SA-0428"]
    assert (lim["amount_sen"], lim["direction"], lim["proof_label"]) == (125_000, "out", "Missing receipt")
    assert isinstance(lim["amount_sen"], int)
    ayam = by_code["SA-0414"]
    assert (ayam["proof_label"], ayam["proof_tone"], ayam["amount_sen"]) == ("Amounts don't match", "red", 142_000)
    assert ayam["description"] == "Ayam Segar · INV-552" and ayam["date"] == "2026-11-25"
    # newest first, ledger counts are consistent
    assert [e["at"] for e in body["entries"]] == sorted((e["at"] for e in body["entries"]), reverse=True)
    assert body["counts"]["all"] == len(body["entries"])
    assert body["counts"]["missing_receipt"] >= 1 and body["counts"]["mismatch"] >= 1
    assert any(m["month"] == "2026-11" and m["label"] == "November 2026" for m in body["months"])


async def test_every_slice1_item_with_a_bank_payment_is_proven(client: httpx.AsyncClient) -> None:
    everything = (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"]
    dec = (await client.get("/api/transactions", params={"month": "2026-12"})).json()["entries"]
    by_code = {e["record_code"]: e for e in everything + dec}
    assert by_code["SA-0395"]["proof_status"] == "bill_bank"  # INV-204 paid by IBG
    assert by_code["SA-0409"]["proof_status"] == "bill_bank" and by_code["SA-0410"]["proof_status"] == "bill_bank"
    assert by_code["SA-0398"]["proof_status"] == "bank_only"  # Ali's cash advance (message + bank line)
    assert by_code["SA-0401"]["proof_status"] == "bank_only" and by_code["SA-0403"]["proof_status"] == "bank_only"
    assert by_code["SA-0407"]["proof_status"] == "receipt_only"  # ChefPro: not paid yet
    assert by_code["SA-0412"]["proof_status"] == "receipt_only"  # the duplicate INV-204: bank shows ONE payment
    assert by_code["SA-0411"]["proof_status"] == "missing_receipt"  # RM 18 Grab, no receipt, no bank line


async def test_proof_found_filter_search_and_month_validation(client: httpx.AsyncClient) -> None:
    found = await _ledger(client, filter="proof_found")
    codes = {e["record_code"] for e in found["entries"]}
    assert "SA-0416" in codes and "SA-0426" in codes
    assert "SA-0414" not in codes and "SA-0428" not in codes
    assert all(e["proof_status"] in ("quote_bill_bank", "bill_bank", "bank_only") for e in found["entries"])
    assert found["counts"]["proof_found"] == len(found["entries"])  # counts don't change with the filter
    ayam = await _ledger(client, q="ayam")
    assert {e["record_code"] for e in ayam["entries"]} == {"SA-0414", "SA-0416"}
    amount = await _ledger(client, q="1250.00")
    assert "SA-0428" in {e["record_code"] for e in amount["entries"]}
    assert (await client.get("/api/transactions", params={"month": "2026-13"})).status_code == 422
    assert (await client.get("/api/transactions", params={"month": "nov"})).status_code == 422
    assert (await client.get("/api/transactions", params={"filter": "bogus"})).status_code == 422
    assert (await client.get("/api/transactions/99999")).status_code == 404


async def test_proof_check_detail_for_ayam_segar(client: httpx.AsyncClient) -> None:
    d = await _detail(client, "SA-0414")
    assert d["title"] == "Ayam Segar · INV-552"
    assert d["pill"] == {"label": "Held · amounts don't match", "tone": "red"}
    assert d["subtitle"].startswith("RM 1,420.00 · paid 25 Nov, 11:05 AM by DuitNow")
    q, i, b = d["cards"]["quotation"], d["cards"]["invoice"], d["cards"]["bank"]
    assert (q["ref"], q["total_sen"], q["present"]) == ("PO-118", 120_000, True)
    assert (i["ref"], i["total_sen"], i["flagged"]) == ("INV-552", 142_000, True)
    assert (b["ref"], b["total_sen"], b["present"]) == ("DuitNow", 142_000, True)
    assert {"label": "Ref", "value": "INV552"} in b["lines"] and {"label": "To", "value": "Ayam Segar"} in b["lines"]
    assert any(line["value"] == "RM 60.00" for line in q["lines"]) and any(line["value"] == "RM 71.00" for line in i["lines"])
    assert d["connectors"] == {"quote_invoice": "mismatch", "invoice_bank": "ok"}
    v = d["variance"]
    assert [r["field"] for r in v["rows"]] == ["Quantity", "Unit price", "Total"]  # no Supplier TIN row in v1
    assert v["total_diff_sen"] == 22_000 and v["unit_price_variance_pct"] == 18.3 and v["mismatch"] is True
    unit = next(r for r in v["rows"] if r["field"] == "Unit price")
    assert unit["invoice"] == {"text": "RM 71.00", "flag": True} and unit["quotation"]["text"] == "RM 60.00"
    assert d["note"].startswith("Ayam Segar charged RM 71/kg, 18% above the quoted RM 60.")
    # Slice 6b: the note cites what was agreed, from the company knowledge base
    assert d["note"].endswith(
        "I suggest asking for a RM 220 credit note. Per Supplier terms · Ayam Segar: “Quotation PO-118: ayam kampung at "
        "RM 60.00 per kg, 20 kg per order (RM 1,200.00 per delivery).”"
    )
    assert d["actions"]["credit_note"] == {"available": True, "amount_sen": 22_000, "pending_approval_id": None}
    assert d["actions"]["accept_price"]["available"] is True
    assert d["actions"]["open_file"]["url"].endswith("/file")
    assert d["approval"]["status"] == "blocked" and d["approval"]["tier"] == "red"
    # the 3 proofs are stored as proof_links
    assert (await client.get(f"/api/audit/SA-0414")).json()["step_count"] >= 6


async def test_ayam_segar_blocked_by_rule_2_not_rule_5(client: httpx.AsyncClient) -> None:
    items = (await client.get("/api/approvals", params={"tab": "blocked"})).json()["items"]
    ayam = next(i for i in items if i["record_code"] == "SA-0414")
    assert (ayam["tier"], ayam["status"], ayam["agent_name"]) == ("red", "blocked", "Auditor")
    assert (ayam["rule"]["order_index"], ayam["rule"]["name"]) == (2, "3-way totals disagree")
    assert ayam["amount_sen"] == 142_000 and ayam["title"] == "Ayam Segar · price above quote"
    assert ayam["rationale"].startswith("Ayam Segar charged RM 71/kg")
    rec = (await client.get("/api/audit/SA-0414")).json()
    titles = [s["step_title"] for s in rec["steps"]]
    # one timeline: Collector's capture steps, then the Auditor's matching + comparison, then the gate,
    # then (Slice 3) the Chaser opening the supplier dispute with a credit-note draft ready
    assert titles[:3] == ["PDF received from sales@ayamsegar.my", "Read the invoice", "Checked for duplicates"]
    assert titles[-4:] == ["Matched it to a bank line", "Compared quotation, invoice and bank", "Held it back", "Opened a supplier dispute"]
    assert rec["steps"][-1]["actor_name"] == "Chaser"
    gate = rec["steps"][-2]
    assert gate["actor_name"] == "Your rules" and gate["tier"] == "red"
    assert gate["summary"] == "Rule #2 3-way totals disagree: 3-way totals disagree by RM 220.00 (limit RM 1)."
    assert gate["details"]["facts"]["three_way_diff_sen"] == 22_000
    assert round(gate["details"]["facts"]["unit_price_variance_pct"], 1) == 18.3
    cmp_step = rec["steps"][-3]
    assert cmp_step["actor_name"] == "Auditor" and cmp_step["tier"] == "red"
    assert cmp_step["details"]["variance"]["mismatch"] is True
    assert "Auditor" in rec["actors"]


async def test_clean_three_way_and_bank_only_details(client: httpx.AsyncClient) -> None:
    clean = await _detail(client, "SA-0416")
    assert clean["pill"] == {"label": "Quote, bill & bank", "tone": "green"}
    assert clean["connectors"] == {"quote_invoice": "ok", "invoice_bank": "ok"}
    assert clean["variance"]["mismatch"] is False and not any(r["flagged"] for r in clean["variance"]["rows"])
    assert clean["actions"]["credit_note"]["available"] is False and clean["actions"]["accept_price"]["available"] is False
    assert "agree" in clean["note"]

    missing = await _detail(client, "SA-0428")
    assert missing["missing_receipt"] is True and missing["variance"] is None
    assert missing["cards"]["invoice"]["present"] is False and missing["cards"]["quotation"]["present"] is False
    assert missing["cards"]["bank"]["total_sen"] == 125_000
    assert "no quotation, invoice or receipt matches" in missing["note"]
    assert missing["actions"]["credit_note"]["available"] is False
    rec = (await client.get("/api/audit/SA-0428")).json()
    titles = [s["step_title"] for s in rec["steps"]]
    assert titles[:-1] == [
        "Found in your bank statement",
        "Looked for a receipt",
        "Added to your books",
        # Slice 3: the Chaser asks staff for the receipt on Telegram (approved by you, then sent)
        "Started chasing the receipt",
        "Drafted a message to Aisyah",
        "Waited for your approval",
        "You approved it in the app",
        "Sent on Telegram to Aisyah",
    ]
    assert titles[-1].startswith("Will check again on ")

    inflow = await _detail(client, "SA-0426")
    assert inflow["proof_label"] == "Bank" and "No invoice is needed" in inflow["note"]


async def test_request_credit_note_queues_an_amber_approval_and_sends_nothing(client: httpx.AsyncClient) -> None:
    entry = await _by_code(client, "SA-0414")
    res = await client.post(f"/api/transactions/{entry['id']}/request-credit-note")
    assert res.status_code == 200, res.text
    body = res.json()
    a = body["approval"]
    assert (a["tier"], a["status"], a["action_type"], a["agent_name"]) == ("amber", "pending", "request_credit_note", "Auditor")
    assert a["title"] == "Ayam Segar · credit note request" and a["subtitle"] == "INV-552 · ask for RM 220.00 back"
    assert a["amount_sen"] == 22_000 and a["record_code"] == "SA-0414"
    assert a["for_agent"] == "Chaser"
    draft = a["draft"]
    assert set(draft) == {"channel", "to", "subject", "body"}
    assert draft["subject"] == "Credit note request for INV-552 (RM 220.00)"
    assert "RM 71.00/kg" in draft["body"] and "PO-118" in draft["body"] and "RM 220.00" in draft["body"]
    assert draft["body"].rstrip().endswith("Kopi & Co Sdn Bhd")
    assert body["detail"]["actions"]["credit_note"]["pending_approval_id"] == a["id"]
    assert body["counts"]["needs_approval"] == 6  # 5 seeded (incl. 2 Chaser reminders) + this request

    # only an approval was queued — the books and the held invoice are untouched
    d = await _detail(client, "SA-0414")
    assert d["proof_status"] == "mismatch" and d["approval_status"] == "blocked"

    rec = (await client.get("/api/audit/SA-0414")).json()
    tail = rec["steps"][-3:]
    assert [(s["actor_name"], s["step_title"]) for s in tail] == [
        ("Chuan Zhe", "You asked for a RM 220 credit note"),
        ("Auditor", "Drafted a credit note request"),
        ("Your rules", "Waited for your approval"),
    ]
    assert tail[2]["tier"] == "amber" and tail[2]["summary"].startswith("Rule #4 Talking to outsiders")
    assert tail[2]["details"]["facts"]["is_external_message"] is True
    assert len([r for r in (await client.get("/api/audit", params={"days": 0})).json()["records"] if r["record_code"] == "SA-0414"]) == 1

    again = await client.post(f"/api/transactions/{entry['id']}/request-credit-note")
    assert again.status_code == 409 and again.json()["approval_id"] == a["id"]
    assert "already waiting" in again.json()["detail"]

    nothing = await _by_code(client, "SA-0416")
    r = await client.post(f"/api/transactions/{nothing['id']}/request-credit-note")
    assert r.status_code == 409 and "nothing to ask" in r.json()["detail"]
    quote = next(i for i in (await client.get("/api/approvals", params={"tab": "all"})).json()["items"] if i["record_code"] == "SA-0413")
    assert (await client.post(f"/api/transactions/{quote['transaction_id']}/request-credit-note")).status_code == 404


async def test_credit_note_draft_is_editable_and_approving_it_does_not_touch_the_books(client: httpx.AsyncClient) -> None:
    entry = await _by_code(client, "SA-0414")
    a = (await client.post(f"/api/transactions/{entry['id']}/request-credit-note")).json()["approval"]
    r = await client.post(
        f"/api/approvals/{a['id']}/decide",
        json={"decision": "approve", "draft": {"to": "billing@ayamsegar.my", "body": ""}},
    )
    assert r.status_code == 400 and "can't be empty" in r.json()["detail"]
    r = await client.post(
        f"/api/approvals/{a['id']}/decide",
        json={"decision": "approve", "draft": {"to": "billing@ayamsegar.my", "subject": "Credit note for INV-552"}},
    )
    assert r.status_code == 200, r.text
    approved = r.json()["approval"]
    assert approved["status"] == "approved"
    assert approved["draft"]["to"] == "billing@ayamsegar.my" and approved["draft"]["subject"] == "Credit note for INV-552"
    assert "RM 220.00" in approved["draft"]["body"]  # untouched fields are kept
    d = await _detail(client, "SA-0414")
    assert d["approval_status"] == "blocked" and d["proof_status"] == "mismatch"  # still held: only the message was approved
    step = (await client.get("/api/audit/SA-0414")).json()["steps"][-1]
    assert step["step_title"] == "You edited the draft and approved it"
    assert "Nothing has been sent yet" in step["summary"]
    assert step["details"]["changes"]["to"]["to"] == "billing@ayamsegar.my"
    assert (await client.post(f"/api/approvals/{a['id']}/decide", json={"decision": "approve"})).status_code == 409

    # drafts can't be attached to ordinary approvals
    other = next(
        i
        for i in (await client.get("/api/approvals", params={"tab": "needs_approval"})).json()["items"]
        if i["action_type"] == "post_transaction"
    )
    r = await client.post(f"/api/approvals/{other['id']}/decide", json={"decision": "approve", "draft": {"body": "x"}})
    assert r.status_code == 400


async def test_rejecting_a_credit_note_does_not_reject_the_invoice(client: httpx.AsyncClient) -> None:
    entry = await _by_code(client, "SA-0414")
    a = (await client.post(f"/api/transactions/{entry['id']}/request-credit-note")).json()["approval"]
    r = await client.post(f"/api/approvals/{a['id']}/decide", json={"decision": "reject", "reason": "I'll call them"})
    assert r.status_code == 200 and r.json()["approval"]["status"] == "rejected"
    assert (await _detail(client, "SA-0414"))["approval_status"] == "blocked"
    steps = (await client.get("/api/audit/SA-0414")).json()["steps"]
    rejected = [st for st in steps if st["step_title"] == "You rejected it"]
    assert rejected and rejected[-1]["summary"] == "I'll call them"
    # Slice 6a: the Learner notes the reason as a *proposed* preference (used only if the owner confirms it)
    assert steps[-1]["actor_name"] == "Learner" and steps[-1]["step_title"] == "Started learning"
    # and the owner can ask again
    assert (await client.post(f"/api/transactions/{entry['id']}/request-credit-note")).status_code == 200


async def test_accept_price_resolves_the_mismatch_and_is_audited(client: httpx.AsyncClient) -> None:
    entry = await _by_code(client, "SA-0414")
    credit = (await client.post(f"/api/transactions/{entry['id']}/request-credit-note")).json()["approval"]
    res = await client.post(f"/api/transactions/{entry['id']}/accept-price", json={"reason": "Chicken prices went up"})
    assert res.status_code == 200, res.text
    d = res.json()["detail"]
    assert d["proof_status"] == "quote_bill_bank" and d["approval_status"] == "approved" and d["accepted"] is True
    assert d["pill"] == {"label": "Price accepted", "tone": "green"}
    assert d["variance"]["mismatch"] is False and not any(r["flagged"] for r in d["variance"]["rows"])
    assert d["note"].startswith("You accepted Ayam Segar's new price of RM 71/kg (quoted RM 60/kg)")
    assert d["actions"]["accept_price"]["available"] is False and d["actions"]["credit_note"]["available"] is False
    assert (await _by_code(client, "SA-0414"))["proof_status"] == "quote_bill_bank"

    items = {i["id"]: i for i in (await client.get("/api/approvals", params={"tab": "all"})).json()["items"]}
    held = next(i for i in items.values() if i["record_code"] == "SA-0414" and i["action_type"] == "post_transaction")
    assert (held["status"], held["decided_by"], held["decision_note"]) == ("approved", "Chuan Zhe", "Chicken prices went up")
    assert items[credit["id"]]["status"] == "rejected"  # the pending credit note request is withdrawn
    assert "Not needed" in items[credit["id"]]["decision_note"]

    steps = (await client.get("/api/audit/SA-0414")).json()["steps"]
    accept = next(s for s in steps if s["step_title"] == "You accepted the new price")
    assert accept["actor_name"] == "Chuan Zhe" and "RM 71/kg instead of the quoted RM 60/kg" in accept["summary"]
    assert accept["details"]["reason"] == "Chicken prices went up" and "withdrew the credit note request" in accept["details"]["also"]
    assert steps[-1]["step_title"] == "Added to your books"

    assert (await client.post(f"/api/transactions/{entry['id']}/accept-price")).status_code == 409
    clean = await _by_code(client, "SA-0416")
    assert (await client.post(f"/api/transactions/{clean['id']}/accept-price")).status_code == 409


async def test_export_csv_and_zip(client: httpx.AsyncClient) -> None:
    res = await client.get("/api/export/ledger", params={"month": "2026-11"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert 'filename="ledger-2026-11.csv"' in res.headers["content-disposition"]
    text = res.content.decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert list(rows[0]) == [
        "Date", "Time", "Record", "Counterparty", "Description", "Category", "Direction", "Amount (RM)",
        "Amount (sen)", "Proof", "Approval status", "Reference", "Bank reference", "Source",
        "Quotation ref", "Invoice ref", "Variance (RM)", "Adjusts", "Note",
    ]  # fmt: skip
    by = {r["Record"]: r for r in rows}
    ayam = by["SA-0414"]
    assert (ayam["Amount (RM)"], ayam["Amount (sen)"], ayam["Proof"]) == ("1420.00", "142000", "Amounts don't match")
    assert (ayam["Quotation ref"], ayam["Invoice ref"], ayam["Variance (RM)"], ayam["Bank reference"]) == ("PO-118", "INV-552", "220.00", "INV552")
    assert "credit note" in ayam["Note"] and ayam["Date"] == "2026-11-25" and ayam["Time"] == "11:05"
    assert by["SA-0428"]["Proof"] == "Missing receipt" and by["SA-0428"]["Direction"] == "out"
    assert by["SA-0428"]["Description"] == "Lim Chong Hardware · DuitNow" and by["SA-0428"]["Counterparty"] == "Lim Chong Hardware"
    assert by["SA-0426"]["Direction"] == "in"
    assert len(rows) == (await _ledger(client))["counts"]["all"]

    zres = await client.get("/api/export/ledger", params={"month": "2026-11", "format": "zip"})
    assert zres.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zres.content)) as zf:
        names = zf.namelist()
        assert "ledger-2026-11.csv" in names
        assert any(n.startswith("proofs/SA-0414-invoice-") and n.endswith("INV-552.pdf") for n in names)
        assert any(n.startswith("proofs/SA-0414-quotation-") and n.endswith("PO-118.pdf") for n in names)
        assert zf.read([n for n in names if "SA-0414-invoice" in n][0]).startswith(b"%PDF")
    assert (await client.get("/api/export/ledger", params={"month": "oops"})).status_code == 422
    assert (await client.get("/api/export/ledger", params={"format": "xlsx"})).status_code == 422


async def test_owner_can_add_and_edit_proof_on_a_bank_entry(client: httpx.AsyncClient) -> None:
    bank = await _detail(client, "SA-0428")
    proof = f"/api/transactions/{bank['id']}/proof"
    quote = await client.put(f"{proof}/quotation", data={
        "reference_no": "Q-248", "date": "2026-11-20", "total_sen": 125_000,
    })
    assert quote.status_code == 200, quote.text
    assert quote.json()["detail"]["cards"]["quotation"]["ref"] == "Q-248"
    assert quote.json()["detail"]["cards"]["quotation"]["at"] is None
    assert quote.json()["detail"]["proof_status"] == "missing_receipt"

    pdf = ledger_pdf("ayam_inv552")
    invoice = await client.put(f"{proof}/invoice", data={
        "reference_no": "INV-248", "date": "2026-11-25", "total_sen": 142_000,
    }, files={"file": pdf})
    assert invoice.status_code == 200, invoice.text
    detail = invoice.json()["detail"]
    assert detail["proof_status"] == "mismatch"
    assert detail["cards"]["bank"] == bank["cards"]["bank"] | {"flagged": True}
    assert detail["connectors"] == {"quote_invoice": "mismatch", "invoice_bank": "mismatch"}
    doc = detail["cards"]["invoice"]["document"]
    assert (await client.get(doc["url"])).content == pdf[1]

    credit = await client.post(f"/api/transactions/{bank['id']}/request-credit-note")
    assert credit.status_code == 200, credit.text
    fields = {"reference_no": "INV-248-A", "date": "2026-11-26", "total_sen": 125_000}
    for _ in range(2):
        saved = await client.put(f"{proof}/invoice", data=fields)
        assert saved.status_code == 200, saved.text

    refreshed = await _detail(client, "SA-0428")
    assert refreshed["proof_status"] == "quote_bill_bank"
    assert refreshed["amount_sen"] == 125_000 and refreshed["financial_locked"]
    assert refreshed["approval_status"] == bank["approval_status"]
    card = refreshed["cards"]["invoice"]
    assert (card["ref"], card["date"], card["total_sen"], card["document"]) == ("INV-248-A", "2026-11-26", 125_000, doc)
    assert refreshed["actions"]["credit_note"]["pending_approval_id"] is None
    steps = (await client.get("/api/audit/SA-0428")).json()["steps"]
    edits = [step for step in steps if step["step_title"] == "Edited invoice proof"]
    assert len(edits) == 1
    assert edits[0]["details"]["before"]["total_sen"] == 142_000
    assert edits[0]["details"]["after"]["total_sen"] == 125_000
    assert edits[0]["details"]["withdrawn_credit_note_drafts"] == [credit.json()["approval"]["id"]]

    exported = await client.get("/api/export/ledger", params={"month": "2026-11", "format": "zip"})
    with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
        assert archive.read(f"proofs/SA-0428-invoice-{pdf[0]}") == pdf[1]
        csv_text = archive.read("ledger-2026-11.csv").decode("utf-8-sig")
        row = next(row for row in csv.DictReader(io.StringIO(csv_text)) if row["Record"] == "SA-0428")
        assert (row["Quotation ref"], row["Invoice ref"], row["Amount (sen)"]) == ("Q-248", "INV-248-A", "125000")


async def test_editing_captured_proof_preserves_its_file_and_transaction(client: httpx.AsyncClient, session: AsyncSession) -> None:
    from finance_agents.auditor import AuditorAgent

    existing = await _detail(client, "SA-0416")
    path = f"/api/transactions/{existing['id']}/proof/quotation"
    before = existing["cards"]["quotation"]
    invalid = await client.put(path, data={"total_sen": 0})
    assert invalid.status_code == 422
    rejected_file = await client.put(path, data={"total_sen": 125_080}, files={"file": ("quote.pdf", b"text", "application/pdf")})
    assert rejected_file.status_code == 415
    assert (await _detail(client, "SA-0416"))["cards"]["quotation"] == before

    edit = await client.put(path, data={"reference_no": "Q-CORRECTED", "date": before["date"], "total_sen": before["total_sen"]})
    assert edit.status_code == 200, edit.text
    await AuditorAgent.from_settings().audit(session, hint_txn_ids=[existing["id"]], publish=False)
    saved = await _detail(client, "SA-0416")
    assert saved["cards"]["quotation"]["ref"] == "Q-CORRECTED"
    assert saved["cards"]["quotation"]["lines"] == before["lines"]
    assert saved["cards"]["quotation"]["document"] == before["document"]
    assert saved["cards"]["invoice"] == existing["cards"]["invoice"]
    assert saved["amount_sen"] == existing["amount_sen"]


def test_csv_cells_cannot_inject_formulas() -> None:
    from backend.services.ledger_view import money_str, safe_cell

    assert safe_cell("=HYPERLINK(\"http://evil\")") == "'=HYPERLINK(\"http://evil\")"
    assert safe_cell("-1+1") == "'-1+1" and safe_cell("@SUM(A1)") == "'@SUM(A1)" and safe_cell("Ayam") == "Ayam"
    assert safe_cell(None) == ""
    assert money_str(5) == "0.05" and money_str(142_000) == "1420.00" and money_str(123_456_789) == "1234567.89"
