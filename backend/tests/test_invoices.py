"""Invoice Design Template, PDF generation, 8s Undo email send, and closed-loop Ledger/Inbox wiring."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from backend.models import AuditEvent, Document, EmailMessage, Invoice, Transaction
from backend.services import invoices as svc


@pytest.mark.db
async def test_template_crud_and_customer_suggestions(client) -> None:
    res = await client.get("/api/invoices/template")
    assert res.status_code == 200
    tpl = res.json()
    assert tpl["layout_style"] == "classic"
    assert tpl["invoice_prefix"] == "INV-"

    put = await client.put(
        "/api/invoices/template",
        json={
            "layout_style": "modern",
            "accent_color": "#0D9B76",
            "default_terms_days": 30,
            "default_sst_pct": 6,
            "bank_name": "CIMB Bank",
            "bank_account_no": "8001234567",
        },
    )
    assert put.status_code == 200
    updated = put.json()
    assert updated["layout_style"] == "modern"
    assert updated["accent_color"] == "#0D9B76"
    assert updated["default_terms_days"] == 30
    assert updated["default_sst_pct"] == 6

    cust_res = await client.get("/api/invoices/customers", params={"q": "Kedai"})
    assert cust_res.status_code == 200
    customers = cust_res.json()["customers"]
    assert any(c["name"] == "Kedai Maju" and c["email"] == "ali@kedaimaju.my" for c in customers)


def test_integer_sen_totals_math() -> None:
    items, subtotal, discount, sst, total = svc.compute_totals(
        [
            {"description": "Arabica 1kg", "qty": 40, "unit_price_sen": 4_500},
            {"description": "Delivery", "qty": 1, "unit_price_sen": 5_000},
        ],
        discount_sen=5_000,
        sst_pct=6,
    )
    assert len(items) == 2
    assert subtotal == 185_000
    assert discount == 5_000
    assert sst == 10_800  # 6% of RM 1,800.00
    assert total == 190_800


@pytest.mark.db
async def test_invoice_pdf_schedule_undo_and_dispatch_closed_loop(client, session, frozen, mail_fake) -> None:
    # 1. Create draft invoice
    create_res = await client.post(
        "/api/invoices",
        json={
            "customer_name": "Kedai Maju",
            "customer_email": "ali@kedaimaju.my",
            "line_items": [
                {"description": "House Blend Arabica 1kg", "qty": 40, "unit_price_sen": 6_000},
            ],
            "terms_days": 14,
            "sst_pct": 0,
        },
    )
    assert create_res.status_code == 201
    inv = create_res.json()["invoice"]
    inv_id = inv["id"]
    assert inv["status"] == "draft"
    assert inv["total_sen"] == 240_000
    assert inv["invoice_number"].startswith("INV-")

    # 2. Render pure-Python PDF bytes
    pdf_res = await client.get(f"/api/invoices/{inv_id}/pdf")
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert pdf_res.content.startswith(b"%PDF-")

    # 3. Schedule send -> Undo inside 8s window -> reverts to draft & marks EmailMessage undone
    send_res = await client.post(f"/api/invoices/{inv_id}/send", json={})
    assert send_res.status_code == 200
    assert send_res.json()["invoice"]["status"] == "scheduled"
    assert mail_fake.outbox == []

    undo_res = await client.post(f"/api/invoices/{inv_id}/undo-send")
    assert undo_res.status_code == 200
    assert undo_res.json()["undone"] is True
    assert undo_res.json()["invoice"]["status"] == "draft"

    em_undone = (
        await session.execute(select(EmailMessage).where(EmailMessage.id == undo_res.json()["invoice"]["email_message_id"]))
    ).scalar_one()
    assert em_undone.status == "undone"

    # 4. Re-schedule and advance clock past 8s -> dispatch sends PDF email, creates Document + AR Transaction
    send_res_2 = await client.post(f"/api/invoices/{inv_id}/send", json={})
    assert send_res_2.status_code == 200
    frozen.advance(10)
    dispatched = await svc.dispatch_due_invoices(session, now=frozen.now())
    assert inv_id in dispatched

    refreshed = (await session.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert refreshed.status == "sent"
    assert refreshed.document_id is not None
    assert refreshed.transaction_id is not None
    assert len(mail_fake.outbox) == 1
    sent_email = mail_fake.outbox[0]
    assert sent_email.to == "ali@kedaimaju.my"
    assert any(att.filename == f"{refreshed.invoice_number}.pdf" and att.media_type == "application/pdf" for att in sent_email.attachments)

    doc = await session.get(Document, refreshed.document_id)
    assert doc is not None and doc.kind == "invoice"

    txn = await session.get(Transaction, refreshed.transaction_id)
    assert txn is not None
    assert txn.type == "invoice" and txn.direction == "in"
    assert txn.amount_sen == 240_000
    assert txn.reference_no == refreshed.invoice_number

    em = await session.get(EmailMessage, refreshed.email_message_id)
    assert em is not None and em.status == "recorded" and em.document_id == doc.id

    audit_steps = list(
        (await session.execute(select(AuditEvent).where(AuditEvent.record_code == txn.record_code))).scalars()
    )
    assert len(audit_steps) >= 1


@pytest.mark.db
async def test_voice_invoice_prepare_confirm_and_undo(session, frozen, mail_fake) -> None:
    from finance_agents.voice_cfo import VoiceCFO

    cfo = VoiceCFO.from_settings()
    sess = await cfo.start_session(session, now=frozen.now())
    sid = sess["session_id"]

    turn1 = await cfo.turn(
        session, sid, "Invoice Kedai Maju RM 2,400 for 40kg Arabica, due in 14 days", now=frozen.now()
    )
    assert turn1["card"] is not None
    assert turn1["card"]["kind"] == "invoice"
    assert turn1["card"]["state"] == "pending"
    assert "RM 2,400.00" in turn1["reply"]

    inv_id = int(turn1["results"][0]["output"]["invoice_id"])
    inv_draft = await session.get(Invoice, inv_id)
    assert inv_draft is not None and inv_draft.status == "draft"

    turn2 = await cfo.turn(session, sid, "Yes, send it", now=frozen.now())
    assert turn2["results"][0]["status"] == "done"
    inv_sched = (await session.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert inv_sched.status == "scheduled"

    turn3 = await cfo.turn(session, sid, "Undo", now=frozen.now())
    assert turn3["results"][0]["status"] == "done"
    inv_reverted = (await session.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert inv_reverted.status == "draft"
    assert mail_fake.outbox == []
