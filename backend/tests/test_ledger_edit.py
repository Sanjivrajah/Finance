"""Ledger editing, verified financial lock, linked adjustments, and agent approval flow."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import AuditEvent, Transaction
from backend.services import approvals as approvals_svc
from backend.services import ledger, ledger_edit, reconcile

pytestmark = pytest.mark.db


async def _find_entry(client: httpx.AsyncClient, code: str, month: str | None = None) -> dict:
    months = [month] if month else ["2026-11", "2026-12"]
    for m in months:
        res = await client.get("/api/transactions", params={"month": m})
        assert res.status_code == 200, res.text
        match = next((e for e in res.json()["entries"] if e["record_code"] == code), None)
        if match is not None:
            return match
    raise AssertionError(f"{code} not found in {months}")


async def test_patch_unverified_record_edits_fields_and_writes_audit_diff(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    # SA-0411 (manual text note: missing_receipt, no bank line, no uploaded file)
    entry = await _find_entry(client, "SA-0411")
    old_amount = entry["amount_sen"]

    res = await client.patch(
        f"/api/transactions/{entry['id']}",
        json={
            "category": "Logistics",
            "description": "Updated Grab ride note",
            "amount_sen": old_amount + 500,
            "reason": "Fix typo from note",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["detail"]["financial_locked"] is False
    assert body["detail"]["category"] == "Logistics"
    assert body["detail"]["description"] == "Updated Grab ride note"
    assert body["detail"]["amount_sen"] == old_amount + 500
    assert body["changes"]["amount_sen"] == {"before": old_amount, "after": old_amount + 500}
    assert body["changes"]["category"]["after"] == "Logistics"

    ev = (
        await session.execute(
            select(AuditEvent)
            .where(AuditEvent.transaction_id == entry["id"], AuditEvent.step_title == "Edited ledger entry")
            .order_by(AuditEvent.id.desc())
            .limit(1)
        )
    ).scalar_one()
    assert ev.actor_name == "owner"
    assert ev.created_at is not None
    assert ev.details_json["via"] == "ui"
    assert ev.details_json["reason"] == "Fix typo from note"
    assert ev.details_json["changes"]["amount_sen"] == {"before": old_amount, "after": old_amount + 500}


async def test_verified_record_allows_non_financial_edit_and_blocks_financial_edit(
    client: httpx.AsyncClient,
) -> None:
    # SA-0416 (quote_bill_bank), SA-0407 (receipt_only), SA-0426 (bank_only), SA-0428 (bank-backed missing_receipt)
    entry = await _find_entry(client, "SA-0416", "2026-11")

    # Non-financial edit succeeds
    ok = await client.patch(
        f"/api/transactions/{entry['id']}",
        json={"category": "Raw Ingredients", "description": "Verified chicken supply"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["detail"]["financial_locked"] is True
    assert ok.json()["detail"]["category"] == "Raw Ingredients"

    # Financial edit is blocked with 409 for all proof-backed entries
    for code in ("SA-0416", "SA-0407", "SA-0426", "SA-0428"):
        proof_entry = await _find_entry(client, code)
        blocked = await client.patch(
            f"/api/transactions/{proof_entry['id']}",
            json={"amount_sen": proof_entry["amount_sen"] + 1000},
        )
        assert blocked.status_code == 409, f"{code}: {blocked.text}"
        err = blocked.json()
        assert err["code"] == "verified_record_locked"
        assert "amount_sen" in err["locked_fields"]


async def test_post_linked_adjustment_with_artifact_updates_net_and_skips_matching(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    parent = await _find_entry(client, "SA-0423", "2026-11")
    parent_amount = parent["amount_sen"]
    parent_dir = parent["direction"]
    adj_dir = "in" if parent_dir == "out" else "out"

    pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
    res = await client.post(
        f"/api/transactions/{parent['id']}/adjustments",
        data={
            "amount_sen": "1500",
            "direction": adj_dir,
            "date": "2026-11-28",
            "reason": "Supplier credit note for damaged bag",
            "reference_no": "CN-2026-09",
        },
        files={"file": ("credit-note.pdf", pdf_bytes, "application/pdf")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    detail = body["detail"]
    adj = body["adjustment"]

    assert detail["net_amount_sen"] == parent_amount - 1500
    assert len(detail["adjustments"]) == 1
    assert detail["adjustments"][0]["record_code"] == adj["record_code"]
    assert detail["adjustments"][0]["document"]["filename"] == "credit-note.pdf"
    assert adj["type"] == "adjustment"
    assert adj["adjusts_transaction_id"] == parent["id"]
    assert adj["adjusts_record_code"] == parent["record_code"]

    # Excluded from bank matching candidates and duplicate detection
    candidates = await reconcile.match_candidates(session)
    assert all(c.id != adj["id"] for c in candidates)
    dup = await ledger.find_duplicate(
        session,
        counterparty_name=parent["counterparty_name"],
        amount_sen=1500,
        reference_no="CN-2026-09",
        on_date=date(2026, 11, 28),
        window_days=7,
    )
    assert dup is None


async def test_agent_proposed_edit_and_adjustment_flow_through_approvals(
    client: httpx.AsyncClient, session: AsyncSession
) -> None:
    parent = await _find_entry(client, "SA-0423", "2026-11")
    orig_category = parent["category"]

    # Agent proposes an edit via Telegram -> queues Amber approval without mutating yet
    edit_ap = await ledger_edit.request_transaction_edit(
        session,
        parent["id"],
        {"category": "Maintenance"},
        actor="Telegram",
        via="telegram",
        reason="Owner asked on Telegram",
    )
    await session.commit()

    txn_before = await session.get(Transaction, parent["id"])
    assert txn_before is not None and txn_before.category == orig_category
    assert edit_ap.action_type == "edit_transaction"
    assert edit_ap.status == "pending"

    # Rejecting a proposed edit leaves the parent transaction intact (not rejected)
    adj_ap = await ledger_edit.request_transaction_adjustment(
        session,
        parent["id"],
        amount_sen=2000,
        direction="in",
        adj_date=date(2026, 11, 29),
        reason="Proposed via voice",
        actor="Voice CFO",
        via="voice",
    )
    await session.commit()

    await approvals_svc.decide(
        session,
        adj_ap.id,
        approvals_svc.DecideInput(decision="reject", reason="Wrong amount", decided_via="ui"),
    )
    await session.commit()
    parent_after_reject = await session.get(Transaction, parent["id"])
    assert parent_after_reject is not None and parent_after_reject.approval_status != "rejected"

    # Approving the edit applies it and writes audit trail
    await approvals_svc.decide(
        session,
        edit_ap.id,
        approvals_svc.DecideInput(decision="approve", decided_via="ui", decided_by="Chuan Zhe"),
    )
    await session.commit()
    await session.refresh(parent_after_reject)
    assert parent_after_reject.category == "Maintenance"
