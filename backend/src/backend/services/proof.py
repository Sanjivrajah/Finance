"""3-way proof comparison (Quotation ↔ Invoice ↔ Bank): variance table, status and plain-English note.

Pure functions over small dataclasses so the Auditor, the Ledger API and the tests share one definition
of "do the three documents agree?". Money is integer sen; quantities are ``Decimal``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

PROOF_LABELS = {
    "quote_bill_bank": "Quote, bill & bank",
    "bill_bank": "Bill & bank",
    "bank_only": "Bank",
    "missing_receipt": "Missing receipt",
    "mismatch": "Amounts don't match",
    "receipt_only": "Waiting for payment",
}
PROOF_TONES = {
    "quote_bill_bank": "green",
    "bill_bank": "green",
    "bank_only": "green",
    "missing_receipt": "amber",
    "mismatch": "red",
    "receipt_only": "neutral",
}
PROOF_FOUND = ("quote_bill_bank", "bill_bank", "bank_only")
PROOF_REVIEW_RULES = ("three_way_mismatch", "price_creep")


def rm(sen: int | float) -> str:
    return f"RM {sen / 100:,.2f}"


def rm_short(sen: int | float) -> str:
    """``RM 71`` for whole ringgit, ``RM 71.50`` otherwise (reads naturally in a sentence)."""
    return f"RM {sen / 100:,.0f}" if int(sen) % 100 == 0 else rm(sen)


def compare_unit_prices(charged: int, quoted: int, unit: str) -> str:
    delta = charged - quoted
    if delta == 0:
        return f"{rm(charged)}/{unit} matches the quoted rate."
    direction = "above" if delta > 0 else "below"
    return f"{rm(charged)}/{unit} is {rm(abs(delta))}/{unit} {direction} the quoted {rm(quoted)}/{unit}."


def qty_text(qty: Decimal | None, unit: str | None) -> str:
    if qty is None:
        return "—"
    text = format(qty.normalize(), "f")  # Decimal("20.000") -> "20"
    return f"{text} {unit}".strip() if unit else text


@dataclass
class Artifact:
    """One of the three proof documents, reduced to what the comparison needs."""

    role: str  # quotation | invoice | bank_slip
    ref: str | None = None
    date: date | None = None
    at: datetime | None = None
    label: str | None = None
    unit: str | None = None
    quantity: Decimal | None = None
    unit_price_sen: int | None = None
    total_sen: int | None = None
    document_id: int | None = None
    bank_line_id: int | None = None
    transaction_id: int | None = None
    record_code: str | None = None


@dataclass
class Cell:
    text: str
    flag: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "flag": self.flag}


@dataclass
class VarianceRow:
    field: str
    quotation: Cell
    invoice: Cell
    bank: Cell

    @property
    def flagged(self) -> bool:
        return self.quotation.flag or self.invoice.flag or self.bank.flag

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "quotation": self.quotation.to_dict(),
            "invoice": self.invoice.to_dict(),
            "bank": self.bank.to_dict(),
            "flagged": self.flagged,
        }


@dataclass
class Variance:
    rows: list[VarianceRow]
    total_diff_sen: int  # largest gap between any two present totals (always >= 0)
    unit_price_variance_pct: float  # invoice unit price vs quotation, + means dearer
    quote_vs_invoice_sen: int  # invoice − quotation (signed)
    bank_vs_invoice_sen: int  # bank − invoice (signed)
    mismatch: bool
    accepted: bool = False
    issues: list[str] = field(default_factory=list)
    has_quote: bool = False
    has_bank: bool = False
    unit_price_comparison: str | None = None

    @property
    def deviates(self) -> bool:
        return self.total_diff_sen != 0 or self.unit_price_variance_pct > 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows": [r.to_dict() for r in self.rows],
            "total_diff_sen": self.total_diff_sen,
            "unit_price_variance_pct": round(self.unit_price_variance_pct, 1),
            "unit_price_comparison": self.unit_price_comparison,
            "quote_vs_invoice_sen": self.quote_vs_invoice_sen,
            "bank_vs_invoice_sen": self.bank_vs_invoice_sen,
            "mismatch": self.mismatch,
            "accepted": self.accepted,
            "issues": self.issues,
        }


def compute_variance(
    quote: Artifact | None,
    invoice: Artifact | None,
    bank_total_sen: int | None,
    *,
    tolerance_sen: int = 100,
    creep_pct: float = 10.0,
    accepted: bool = False,
) -> Variance:
    """Compare quantity, unit price and total across the three proofs."""
    q_total = quote.total_sen if quote else None
    i_total = invoice.total_sen if invoice else None
    quote_vs_invoice = (i_total - q_total) if (q_total is not None and i_total is not None) else 0
    bank_vs_invoice = (bank_total_sen - i_total) if (bank_total_sen is not None and i_total is not None) else 0
    total_diff = max(abs(quote_vs_invoice), abs(bank_vs_invoice))

    q_price = quote.unit_price_sen if quote else None
    i_price = invoice.unit_price_sen if invoice else None
    pct = 0.0
    if q_price and i_price is not None and q_price > 0:
        pct = (i_price - q_price) / q_price * 100

    q_qty = quote.quantity if quote else None
    i_qty = invoice.quantity if invoice else None
    unit = (invoice.unit if invoice and invoice.unit else None) or (quote.unit if quote else None)

    qty_flag = q_qty is not None and i_qty is not None and q_qty != i_qty
    price_flag = q_price is not None and i_price is not None and q_price != i_price
    inv_total_flag = q_total is not None and i_total is not None and abs(i_total - q_total) > tolerance_sen
    baseline = q_total if q_total is not None else i_total
    bank_flag = bank_total_sen is not None and baseline is not None and abs(bank_total_sen - baseline) > tolerance_sen

    def money(v: int | None) -> str:
        return rm(v) if v is not None else "—"

    rows = [
        VarianceRow(
            "Quantity",
            Cell(qty_text(q_qty, unit)),
            Cell(qty_text(i_qty, unit), qty_flag),
            Cell("—"),
        ),
        VarianceRow(
            "Unit price",
            Cell(money(q_price)),
            Cell(money(i_price), price_flag),
            Cell("—"),
        ),
        VarianceRow(
            "Total",
            Cell(money(q_total)),
            Cell(money(i_total), inv_total_flag),
            Cell(money(bank_total_sen), bank_flag),
        ),
    ]

    issues: list[str] = []
    if qty_flag:
        issues.append("quantity")
    if price_flag and pct > 0:
        issues.append("unit price")
    if abs(quote_vs_invoice) > tolerance_sen:
        issues.append("invoice total vs quotation")
    if abs(bank_vs_invoice) > tolerance_sen:
        issues.append("bank vs invoice")

    mismatch = (total_diff > tolerance_sen or pct > creep_pct) and not accepted
    if accepted:
        for row in rows:
            for cell in (row.quotation, row.invoice, row.bank):
                cell.flag = False
    return Variance(
        rows=rows,
        total_diff_sen=total_diff,
        unit_price_variance_pct=pct,
        unit_price_comparison=(
            compare_unit_prices(i_price, q_price, quote.unit)
            if quote and invoice and quote.unit and quote.unit == invoice.unit
            and i_price is not None and q_price is not None and i_price != q_price else None
        ),
        quote_vs_invoice_sen=quote_vs_invoice,
        bank_vs_invoice_sen=bank_vs_invoice,
        mismatch=mismatch,
        accepted=accepted,
        issues=issues,
        has_quote=quote is not None,
        has_bank=bank_total_sen is not None,
    )


def explain_variance(
    variance: Variance,
    *,
    counterparty: str | None,
    quote: Artifact | None,
    invoice: Artifact | None,
    bank_total_sen: int | None,
) -> str:
    """Plain-English "Note from let jer" (deterministic; the LLM may rewrite it in openai mode)."""
    who = counterparty or "The supplier"
    if invoice is None:
        return "I couldn't find the invoice for this payment yet."
    parts: list[str] = []
    i_price, q_price = invoice.unit_price_sen, quote.unit_price_sen if quote else None
    paid = bank_total_sen is not None
    unit = invoice.unit or (quote.unit if quote else None)
    per = f"/{unit}" if unit else ""

    if quote and q_price and i_price is not None and i_price != q_price and q_price > 0:
        pct = variance.unit_price_variance_pct
        direction = "above" if pct > 0 else "below"
        parts.append(
            f"{who} charged {rm_short(i_price)}{per}, {abs(pct):.0f}% {direction} the quoted {rm_short(q_price)}."
        )
    elif quote and invoice.total_sen is not None and quote.total_sen is not None and variance.quote_vs_invoice_sen:
        more = variance.quote_vs_invoice_sen
        parts.append(
            f"{who}'s invoice is {rm_short(abs(more))} {'more' if more > 0 else 'less'} than the quotation "
            f"({rm_short(invoice.total_sen)} vs {rm_short(quote.total_sen)})."
        )
    if (
        quote
        and quote.quantity is not None
        and invoice.quantity is not None
        and quote.quantity != invoice.quantity
    ):
        parts.append(
            f"The invoice bills {qty_text(invoice.quantity, unit)} but the quotation was for "
            f"{qty_text(quote.quantity, unit)}."
        )
    if paid and invoice.total_sen is not None and abs(variance.bank_vs_invoice_sen) > 0:
        gap = variance.bank_vs_invoice_sen
        if gap > 0:
            parts.append(f"The bank shows {rm_short(bank_total_sen or 0)} paid, {rm_short(gap)} more than the invoice.")
        else:
            parts.append(
                f"The bank shows only {rm_short(bank_total_sen or 0)} paid, {rm_short(-gap)} less than the invoice, "
                "so that part is still owed."
            )
    elif paid and variance.quote_vs_invoice_sen > 0:
        parts.append("You've already paid.")

    if not parts:
        return "The quotation, invoice and bank payment agree. Nothing to do."
    if variance.quote_vs_invoice_sen > 0 and variance.mismatch:
        parts.append(f"I suggest asking for a {rm_short(variance.quote_vs_invoice_sen)} credit note.")
    elif variance.bank_vs_invoice_sen > 0 and variance.mismatch:
        parts.append(f"I suggest asking for a {rm_short(variance.bank_vs_invoice_sen)} refund or credit note.")
    elif variance.mismatch:
        parts.append("Please check it before paying.")
    return " ".join(parts)


def derive_proof_status(
    *,
    has_file: bool,
    doc_kind: str | None,
    is_bank_derived: bool,
    direction: str,
    has_bank: bool,
    has_quote: bool,
    mismatch: bool,
) -> str:
    """Real Slice 2 vocabulary: quote_bill_bank | bill_bank | bank_only | missing_receipt | mismatch.

    ``receipt_only`` (a document we hold that the bank hasn't shown yet) is kept from Slice 1 for
    "waiting for payment".
    """
    if mismatch:
        return "mismatch"
    if has_bank:
        if is_bank_derived:
            return "missing_receipt" if direction == "out" else "bank_only"
        if not has_file or doc_kind in ("bank_slip", "text_note", "voice_note"):
            return "bank_only"
        return "quote_bill_bank" if has_quote else "bill_bank"
    return "receipt_only" if has_file else "missing_receipt"
