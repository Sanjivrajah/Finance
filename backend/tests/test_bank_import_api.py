"""POST /api/bank/import: parsing, matching, idempotent re-import, bad files and the Collector → Auditor hand-off."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select, text

from backend.core.events import event_bus
from backend.models import AuditEvent, BankLine, Transaction
from backend.seed_ledger import statement_csv
from backend.testing import ledger_pdf, sample_pdf

pytestmark = pytest.mark.db


async def _import(client: httpx.AsyncClient, data: bytes | str, name: str = "statement.csv", ctype: str = "text/csv"):
    raw = data.encode() if isinstance(data, str) else data
    return await client.post("/api/bank/import", files={"file": (name, raw, ctype)})


async def _upload(client: httpx.AsyncClient, name: str, data: bytes) -> dict:
    res = await client.post("/api/capture/file", files={"file": (name, data, "application/pdf")})
    assert res.status_code == 200, res.text
    return res.json()


async def _entry(client: httpx.AsyncClient, code: str) -> dict:
    for month in ("2026-11", "2026-12"):
        for e in (await client.get("/api/transactions", params={"month": month})).json()["entries"]:
            if e["record_code"] == code:
                return e
    raise AssertionError(f"{code} not in the ledger")


async def test_sample_csv_matches_new_lines_and_skips_the_ones_already_imported(client: httpx.AsyncClient) -> None:
    before = event_bus.recent(1)[0].id if event_bus.recent(1) else 0
    res = await _import(client, statement_csv(), "maybank-statement-nov-2026.csv")
    assert res.status_code == 200, res.text
    body = res.json()
    imp, audit = body["import"], body["audit"]
    assert (imp["total_rows"], imp["new_lines"], imp["duplicate_lines"]) == (16, 4, 12)
    assert (imp["period_start"], imp["period_end"]) == ("2026-11-18", "2026-12-01")
    assert imp["money_out_sen"] == 265_000 + 110_000 + 238_000 and imp["money_in_sen"] == 199_000
    assert imp["account_name"].startswith("Kopi & Co Sdn Bhd") and imp["same_file_before"] is False
    assert audit["matched"] == 1 and audit["by_method"] == {"reference": 1}  # ChefPro CP7781 ↔ CP-7781
    assert audit["created"] == 3 and audit["missing_receipts"] == 2  # Sri Murni + Sejuk (money out), daily sales (in)
    assert body["month"] == "2026-12" and body["bank_lines"]["unmatched"] == 0

    chefpro = await _entry(client, "SA-0407")
    assert chefpro["proof_status"] == "bill_bank"
    steps = [s["step_title"] for s in (await client.get("/api/audit/SA-0407")).json()["steps"]]
    assert steps[-2:] == ["Matched it to a bank line", "Compared quotation, invoice and bank"]
    new = [e for e in (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"] if e["record_code"] >= "SA-0430"]
    assert {e["description"]: e["proof_status"] for e in new} == {
        "Sri Murni Packaging · DuitNow": "missing_receipt",
        "Cash deposit daily sales": "bank_only",
    }
    live = [e for e in event_bus.recent(200) if e.id > before]
    assert any(e.type == "auditor.completed" for e in live) and any(e.type == "audit.step" for e in live)


async def test_reimporting_the_same_csv_never_duplicates_lines(client: httpx.AsyncClient, session) -> None:
    csv_text = statement_csv()
    first = (await _import(client, csv_text)).json()
    lines_after_first = (await session.execute(select(func.count()).select_from(BankLine))).scalar_one()
    audit_after_first = (await session.execute(select(func.count()).select_from(AuditEvent))).scalar_one()
    second = (await _import(client, csv_text)).json()
    assert (second["import"]["new_lines"], second["import"]["duplicate_lines"]) == (0, 16)
    assert second["import"]["same_file_before"] is True and second["import"]["document_id"] == first["import"]["document_id"]
    assert second["audit"]["matched"] == 0 and second["audit"]["created"] == 0 and second["audit"]["evaluated"] == []
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(BankLine))).scalar_one() == lines_after_first
    # only the "Imported a bank statement" workspace step was added — no matching noise
    assert (await session.execute(select(func.count()).select_from(AuditEvent))).scalar_one() == audit_after_first + 1
    # an overlapping, differently-named export dedupes line by line
    overlap = "\n".join(csv_text.splitlines()[:9]) + "\n"
    third = (await _import(client, overlap, "nov-part.csv")).json()
    assert third["import"]["new_lines"] == 0 and third["import"]["same_file_before"] is False


async def test_two_identical_lines_on_one_day_are_both_kept(client: httpx.AsyncClient, session) -> None:
    csv_text = "Date,Description,Debit,Credit\n29/11/2026,Toll PLUS,5.00,\n29/11/2026,Toll PLUS,5.00,\n"
    body = (await _import(client, csv_text)).json()
    assert body["import"]["new_lines"] == 2
    assert (await _import(client, csv_text)).json()["import"]["new_lines"] == 0


async def test_bad_files_are_rejected_with_clear_messages(client: httpx.AsyncClient, session) -> None:
    before = (await session.execute(select(func.count()).select_from(BankLine))).scalar_one()
    cases = [
        (b"", "statement.csv", "text/csv", 422, "empty"),
        (b"%PDF-1.4 hello", "statement.csv", "text/csv", 422, "PDF"),
        (b"Name,Colour\nAli,Red\n", "statement.csv", "text/csv", 422, "column headers"),
        (b"Date,Description,Debit,Credit\n31/02/2026,x,1.00,\n", "statement.csv", "text/csv", 422, "Row 2"),
        (b"Date,Description,Debit,Credit\n01/11/2026,x,abc,\n", "statement.csv", "text/csv", 422, "couldn't read the amount"),
        (b"hello", "statement.pdf", "application/pdf", 415, "Upload a CSV"),
        (b"hello", "statement.csv", "image/png", 415, "Upload a CSV"),
    ]
    for data, name, ctype, status, message in cases:
        res = await _import(client, data, name, ctype)
        assert res.status_code == status, (name, res.text)
        assert message in res.json()["detail"], res.json()
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(BankLine))).scalar_one() == before
    assert (await client.post("/api/bank/import")).status_code == 422  # no file at all


async def test_signed_amounts_and_day_first_dates_through_the_api(client: httpx.AsyncClient) -> None:
    raw = "Tarikh,Keterangan,Amaun\n25-Nov-2026,DuitNow to Kedai Ah Seng,\"-RM 1,250.50\"\n26 Nov 2026,Customer payment,\"+RM 300.00\"\n"
    body = (await _import(client, raw)).json()
    assert body["import"]["new_lines"] == 2 and body["import"]["period_start"] == "2026-11-25"
    ledger = (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"]
    row = next(e for e in ledger if e["amount_sen"] == 125_050)
    assert (row["direction"], row["proof_status"], row["date"]) == ("out", "missing_receipt", "2026-11-25")


async def test_collector_triggers_auditor_invoice_then_quotation_order(client: httpx.AsyncClient) -> None:
    """Sri Murni: bank line imported first (missing receipt), then the invoice, then the quotation."""
    await _import(client, statement_csv())
    sri = next(e for e in (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"] if e["description"].startswith("Sri Murni Packaging"))
    assert sri["proof_status"] == "missing_receipt"

    name, data, _ = ledger_pdf("sri_inv3307")
    inv = await _upload(client, name, data)
    assert inv["auditor"]["merged"] == 1 and inv["auditor"]["matched"] == 1
    # the invoice matched the unmatched bank line; with no quotation yet it is simply bill & bank
    assert (await _entry(client, inv["record_code"]))["proof_status"] == "bill_bank"
    old = (await client.get(f"/api/audit/{sri['record_code']}")).json()
    # Slice 3: the Chaser had started asking staff for this receipt; the merge closes that follow-up too.
    assert [s["step_title"] for s in old["steps"]][-2:] == [f"Merged into {inv['record_code']}", "Receipt arrived"]
    assert sri["record_code"] not in [e["record_code"] for e in (await client.get("/api/transactions", params={"month": "2026-11"})).json()["entries"]]

    name, data, _ = ledger_pdf("sri_po121")
    quote = await _upload(client, name, data)
    assert (quote["tier"], quote["rule_key"], quote["status"]) == ("green", "reference_document", "auto_posted")
    assert (quote["approval"]["rule"]["tier"], quote["approval"]["rule"]["name"]) == ("green", "Reference document")
    assert quote["approval"]["title"] == "Sri Murni Packaging · quotation" and quote["duplicate_of"] is None
    assert quote["auditor"]["evaluated"] == [inv["record_code"]]  # the late quotation re-audits the invoice

    detail = (await client.get(f"/api/transactions/{(await _entry(client, inv['record_code']))['id']}")).json()
    assert detail["proof_status"] == "mismatch" and detail["variance"]["total_diff_sen"] == 20_000
    assert detail["variance"]["unit_price_variance_pct"] == 22.2
    assert detail["note"].startswith("Sri Murni Packaging charged RM 0.22/pcs, 22% above the quoted RM 0.18.")
    blocked = (await client.get("/api/approvals", params={"tab": "blocked"})).json()["items"]
    held = next(i for i in blocked if i["record_code"] == inv["record_code"])
    assert (held["title"], held["subtitle"], held["rule"]["order_index"]) == (
        "Sri Murni Packaging · price above quote",
        "PO-121 · +22% vs quotation",
        2,
    )
    assert held["id"] == inv["approval"]["id"]  # Collector's approval was upgraded, not duplicated


@pytest.mark.parametrize("initially_automatic", [False, True])
async def test_collector_triggers_auditor_quotation_then_invoice_order(
    client: httpx.AsyncClient, initially_automatic: bool, engine
) -> None:
    if initially_automatic:
        rules = (await client.get("/api/policy/rules")).json()["rules"]
        small = next(rule for rule in rules if rule["rule_key"] == "confident_and_small")
        update = await client.put(f"/api/policy/rules/{small['id']}", json={"params": {"max_amount_sen": 150_000}})
        assert update.status_code == 200
    await _import(client, statement_csv())
    name, data, _ = ledger_pdf("sri_po121")
    await _upload(client, name, data)
    name, data, _ = ledger_pdf("sri_inv3307")
    inv = await _upload(client, name, data)
    assert inv["auditor"]["merged"] == 1 and inv["auditor"]["mismatches"] == 1 and inv["auditor"]["blocked"] == 1
    assert (inv["tier"], inv["approval"]["status"]) == ("red", "blocked")  # response reflects the Auditor's upgrade
    assert inv["rule_key"] == "three_way_mismatch"
    assert "RM 200.00" in inv["reason"]
    assert inv["approval"]["confidence"] == 0.96
    assert all(inv["approval"][field] is None for field in ("decided_at", "decided_by", "decided_via"))
    queue = (await client.get("/api/approvals", params={"q": inv["record_code"]})).json()["items"]
    assert queue == [inv["approval"]]
    assert inv["approval"]["title"] == "Sri Murni Packaging · price above quote"
    rec = (await client.get(f"/api/audit/{inv['record_code']}")).json()
    titles = [s["step_title"] for s in rec["steps"]]
    i = titles.index("Matched it to a bank line")
    assert titles[i : i + 3] == [
        "Matched it to a bank line",
        "Compared quotation, invoice and bank",
        "Held it back",
    ]
    # Slice 3: then the Chaser opens the supplier dispute and closes the missing-receipt loop it replaced
    assert titles[i + 3 :] == ["Opened a supplier dispute", "Closed the missing-receipt follow-up"]
    assert rec["steps"][i]["details"]["replaces"]  # the receipt-less bank record it replaced


async def test_invoice_matches_an_existing_bank_line_by_reference(client: httpx.AsyncClient) -> None:
    await _import(client, statement_csv())  # includes "DuitNow to Sejuk Aircond Services SJK1193 2,380.00"
    name, data, media = sample_pdf("aircond")
    body = await _upload(client, name, data)
    assert body["rule_key"] == "big_amounts" and body["status"] == "pending"  # still waits for the owner (Slice 1 rule)
    assert body["auditor"]["by_method"] == {"reference": 1} and body["auditor"]["merged"] == 1
    entry = await _entry(client, body["record_code"])
    assert entry["proof_status"] == "bill_bank"


async def test_text_note_matches_a_bank_line_without_a_receipt(client: httpx.AsyncClient) -> None:
    await _import(client, "Date,Description,Debit,Credit\n03/12/2026,Cash withdrawal Ah Seng,24.50,\n")
    res = await client.post("/api/capture/text", json={"text": "Tadi beli ais batu kat Kedai Ah Seng RM 24.50, bayar cash."})
    body = res.json()
    assert body["auditor"]["matched"] == 1 and body["auditor"]["merged"] == 1
    assert (await _entry(client, body["record_code"]))["proof_status"] == "bank_only"


async def test_a_second_payment_of_the_same_invoice_is_held_not_recorded_quietly(client: httpx.AsyncClient, session) -> None:
    # INV-541 (RM 1,360) was paid on 20 Nov. The bank shows the same amount to the same supplier on 23 Nov.
    raw = "Date,Description,Debit,Credit\n23/11/2026,DuitNow to Ayam Segar,\"1,360.00\",\n"
    body = (await _import(client, raw)).json()
    assert body["audit"]["double_payments"] == 1 and body["audit"]["blocked"] == 1
    blocked = (await client.get("/api/approvals", params={"tab": "blocked"})).json()["items"]
    twice = next(i for i in blocked if i["title"] == "Ayam Segar · paid twice?")
    assert (twice["tier"], twice["action_type"], twice["agent_name"]) == ("red", "confirm_duplicate", "Auditor")
    assert twice["duplicate_of"]["record_code"] == "SA-0416" and twice["subtitle"] == "Same amount already paid 20 Nov as SA-0416"
    rec = (await client.get(f"/api/audit/{twice['record_code']}")).json()
    assert [s["step_title"] for s in rec["steps"]] == ["Found in your bank statement", "Looked for a receipt", "Held it back"]
    assert rec["steps"][-1]["tier"] == "red" and rec["steps"][-1]["summary"].startswith("Rule #1 Possible duplicate")
    # an inflow of the same size is never a "double payment"
    assert (await _import(client, "Date,Description,Debit,Credit\n23/11/2026,Customer payment,,\"1,360.00\"\n")).json()["audit"]["double_payments"] == 0


async def test_reset_wipes_bank_data_too(client: httpx.AsyncClient, session) -> None:
    await _import(client, statement_csv())
    from backend.seed import reset_demo

    res = await reset_demo(session)
    assert (res["bank_lines"], res["ledger_docs"]) == (18, 13)
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(BankLine))).scalar_one() == 18
    assert (await session.execute(text("select count(*) from proof_links"))).scalar_one() > 0
    codes = (await session.execute(select(Transaction.record_code).order_by(Transaction.record_code))).scalars().all()
    assert codes[-1] == "SA-0429"
