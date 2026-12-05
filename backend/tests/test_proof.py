"""3-way comparison: variance table, flags, plain-English note and the proof_status vocabulary (pure)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from backend.core.policy import PolicyFacts, evaluate_policy
from backend.services.proof import Artifact, compute_variance, derive_proof_status, explain_variance


def art(role: str, ref: str, price: int, total: int, qty: str = "20", unit: str = "kg") -> Artifact:
    return Artifact(role=role, ref=ref, date=date(2026, 11, 24), unit=unit, quantity=Decimal(qty), unit_price_sen=price, total_sen=total)


QUOTE = art("quotation", "PO-118", 6_000, 120_000)
INVOICE = art("invoice", "INV-552", 7_100, 142_000)


def test_ayam_segar_variance_numbers_and_flags() -> None:
    v = compute_variance(QUOTE, INVOICE, 142_000)
    assert v.total_diff_sen == 22_000 and v.quote_vs_invoice_sen == 22_000 and v.bank_vs_invoice_sen == 0
    assert round(v.unit_price_variance_pct, 2) == 18.33
    assert v.mismatch is True
    rows = {r.field: r for r in v.rows}
    assert [rows["Quantity"].quotation.text, rows["Quantity"].invoice.text, rows["Quantity"].flagged] == ["20 kg", "20 kg", False]
    assert (rows["Unit price"].quotation.text, rows["Unit price"].invoice.text) == ("RM 60.00", "RM 71.00")
    assert rows["Unit price"].invoice.flag and rows["Unit price"].flagged
    assert [c.text for c in (rows["Total"].quotation, rows["Total"].invoice, rows["Total"].bank)] == [
        "RM 1,200.00",
        "RM 1,420.00",
        "RM 1,420.00",
    ]
    assert rows["Total"].invoice.flag and rows["Total"].bank.flag  # both deviate from the quotation, as in the mockup
    assert rows["Unit price"].bank.text == "—"


def test_ayam_segar_trips_rule_2_before_rule_5() -> None:
    v = compute_variance(QUOTE, INVOICE, 142_000)
    facts = PolicyFacts(
        amount_sen=142_000,
        three_way_diff_sen=v.total_diff_sen,
        unit_price_variance_pct=v.unit_price_variance_pct,
    )
    d = evaluate_policy(facts)
    assert (d.tier, d.rule_key, d.order_index) == ("red", "three_way_mismatch", 2)
    # With rule #2 switched off the same facts fall to rule #5 (amber).
    from backend.core.policy import default_rules

    rules = [r for r in default_rules() if r.rule_key != "three_way_mismatch"]
    d2 = evaluate_policy(PolicyFacts(amount_sen=142_000, unit_price_variance_pct=18.33), rules=rules)
    assert (d2.tier, d2.rule_key) == ("amber", "price_creep")


def test_clean_three_way_match() -> None:
    quote, invoice = art("quotation", "PO-109", 6_800, 136_000), art("invoice", "INV-541", 6_800, 136_000)
    v = compute_variance(quote, invoice, 136_000)
    assert v.mismatch is False and v.deviates is False and not any(r.flagged for r in v.rows)
    assert "agree" in explain_variance(v, counterparty="Ayam Segar", quote=quote, invoice=invoice, bank_total_sen=136_000)


def test_tolerance_is_rm_1_and_price_creep_is_a_percentage() -> None:
    inv = art("invoice", "I", 6_000, 120_050)
    assert compute_variance(QUOTE, inv, 120_050).mismatch is False  # RM 0.50 gap is within tolerance
    assert compute_variance(QUOTE, art("invoice", "I", 6_000, 120_101), 120_101).mismatch is True
    # fewer units at a dearer price: total within RM 1 but the unit price is +25%
    dearer = Artifact("invoice", "I", unit="kg", quantity=Decimal("16"), unit_price_sen=7_500, total_sen=120_000)
    v = compute_variance(QUOTE, dearer, 120_000)
    assert v.total_diff_sen == 0 and v.mismatch is True
    assert any(r.field == "Quantity" and r.invoice.flag for r in v.rows)


def test_accepted_price_clears_the_mismatch_and_flags() -> None:
    v = compute_variance(QUOTE, INVOICE, 142_000, accepted=True)
    assert v.mismatch is False and v.accepted and not any(r.flagged for r in v.rows)


def test_bank_vs_invoice_without_a_quotation() -> None:
    inv = Artifact("invoice", "INV-9", total_sen=265_000)
    v = compute_variance(None, inv, 264_000)
    assert v.bank_vs_invoice_sen == -1_000 and v.mismatch
    note = explain_variance(v, counterparty="ChefPro", quote=None, invoice=inv, bank_total_sen=264_000)
    assert "only RM 2,640 paid" in note and "RM 10 less" in note and "still owed" in note


def test_note_for_the_ayam_segar_case() -> None:
    v = compute_variance(QUOTE, INVOICE, 142_000)
    note = explain_variance(v, counterparty="Ayam Segar", quote=QUOTE, invoice=INVOICE, bank_total_sen=142_000)
    assert note == (
        "Ayam Segar charged RM 71/kg, 18% above the quoted RM 60. You've already paid. "
        "I suggest asking for a RM 220 credit note."
    )


def test_note_before_payment_and_quantity_change() -> None:
    v = compute_variance(QUOTE, INVOICE, None)
    note = explain_variance(v, counterparty="Ayam Segar", quote=QUOTE, invoice=INVOICE, bank_total_sen=None)
    assert "already paid" not in note and "credit note" in note
    more = art("invoice", "I", 6_000, 132_000, qty="22")
    v2 = compute_variance(QUOTE, more, None)
    assert "bills 22 kg but the quotation was for 20 kg" in explain_variance(
        v2, counterparty="Ayam", quote=QUOTE, invoice=more, bank_total_sen=None
    )


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (dict(has_file=True, doc_kind="invoice", has_bank=True, has_quote=True), "quote_bill_bank"),
        (dict(has_file=True, doc_kind="receipt", has_bank=True, has_quote=False), "bill_bank"),
        (dict(has_file=True, doc_kind="bank_slip", has_bank=True, has_quote=False), "bank_only"),
        (dict(has_file=False, doc_kind="text_note", has_bank=True, has_quote=False), "bank_only"),
        (dict(has_file=True, doc_kind="invoice", has_bank=True, has_quote=True, mismatch=True), "mismatch"),
        (dict(has_file=True, doc_kind="invoice", has_bank=False, has_quote=False), "receipt_only"),
        (dict(has_file=False, doc_kind="text_note", has_bank=False, has_quote=False), "missing_receipt"),
        (dict(has_file=False, doc_kind=None, is_bank_derived=True, has_bank=True, direction="out", has_quote=False), "missing_receipt"),
        (dict(has_file=False, doc_kind=None, is_bank_derived=True, has_bank=True, direction="in", has_quote=False), "bank_only"),
    ],
)
def test_proof_status_vocabulary(kwargs: dict, expected: str) -> None:
    base = dict(is_bank_derived=False, direction="out", mismatch=False)
    assert derive_proof_status(**{**base, **kwargs}) == expected
