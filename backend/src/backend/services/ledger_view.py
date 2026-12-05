"""Read side of the Ledger: entry list, the Proof check detail (3 cards + variance + note) and exports."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.policy import RuleSpec
from backend.models import Approval, BankLine, Document, ProofLink, Transaction
from backend.services import ledger, ledger_edit, reconcile
from backend.services.audit_view import record_title
from backend.services.policy_store import load_rule_specs, param_of
from backend.services.proof import (
    PROOF_FOUND,
    PROOF_LABELS,
    PROOF_REVIEW_RULES,
    PROOF_TONES,
    Artifact,
    Variance,
    compute_variance,
    derive_proof_status,
    explain_variance,
    qty_text,
    rm,
    rm_short,
)

KL = reconcile.KL
HIDDEN = ("merged", "rejected")
MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]  # fmt: skip


def month_label(month: str) -> str:
    year, mon = month.split("-")
    return f"{MONTH_NAMES[int(mon) - 1]} {year}"


def parse_month(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    try:
        year, mon = value.split("-")
        y, m = int(year), int(mon)
    except ValueError as exc:
        raise ValueError("month must look like 2026-11") from exc
    if not (2000 <= y <= 2100 and 1 <= m <= 12):
        raise ValueError("month must look like 2026-11")
    return y, m


def _local(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(KL) if dt.tzinfo else dt.replace(tzinfo=KL)


def money_str(sen: int) -> str:
    """Integer sen → ``1234.50`` without floats."""
    return f"{sen // 100}.{sen % 100:02d}"


def safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formulas in text coming from bank statements / OCR."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


# ------------------------------------------------------------------------------- list


@dataclass
class Entry:
    txn: Transaction
    line: BankLine | None
    when: datetime


async def _entries(session: AsyncSession, workspace_id: int) -> list[Entry]:
    txns = list(
        (
            await session.execute(
                select(Transaction)
                .where(
                    Transaction.workspace_id == workspace_id,
                    Transaction.type != "quotation",
                    Transaction.approval_status.notin_(HIDDEN),
                )
                .order_by(Transaction.id)
            )
        ).scalars()
    )
    lines: dict[int, BankLine] = {}
    for ln in (
        await session.execute(
            select(BankLine)
            .where(BankLine.workspace_id == workspace_id, BankLine.matched_transaction_id.is_not(None))
            .order_by(BankLine.date, BankLine.time, BankLine.id)
        )
    ).scalars():
        lines.setdefault(ln.matched_transaction_id, ln)  # type: ignore[arg-type]
    out: list[Entry] = []
    for t in txns:
        line = lines.get(t.id)
        if line is not None:
            when = datetime.combine(line.date, line.time or time(0, 0), tzinfo=KL)
        elif t.date is not None:
            created = _local(t.created_at)
            when = datetime.combine(t.date, created.time() if created else time(0, 0), tzinfo=KL)
        else:
            when = _local(t.created_at) or datetime.now(KL)
        out.append(Entry(t, line, when))
    out.sort(key=lambda e: (e.when, e.txn.id), reverse=True)
    return out


SOURCE_OF_CHANNEL = {
    "bank": "bank",
    "telegram": "telegram",
    "email": "email",
    "web": "web",
    "text": "text",
    "voice": "voice",
}


_BANK_METHOD = re.compile(
    r"^(?P<method>DuitNow(?:\s+QR)?|IBG|FPX|Instant\s+Transfer|Interbank\s+Giro)\s*"
    r"(?:payment|transfer)?\s*(?:to|from)?\s*(?P<rest>.*)$",
    re.IGNORECASE,
)


def bank_title(description: str) -> str:
    """``DuitNow to Lim Chong Hardware`` → ``Lim Chong Hardware · DuitNow`` (like the Ledger mockup rows)."""
    text = " ".join(description.split())
    m = _BANK_METHOD.match(text)
    if m and m.group("rest").strip():
        method = m.group("method")
        label = {"duitnow": "DuitNow", "ibg": "IBG", "fpx": "FPX"}.get(method.lower().split()[0], method.title())
        return f"{m.group('rest').strip()} · {label}"
    if text.isupper():
        text = text.title()
    return text[:60]


def entry_title(t: Transaction) -> str:
    if reconcile.is_bank_derived(t) and t.description:
        return bank_title(t.description)
    return record_title(t)


def entry_view(
    e: Entry,
    *,
    adjusts_record_code: str | None = None,
    adjustment_count: int = 0,
) -> dict[str, Any]:
    t = e.txn
    status = t.proof_status
    source = SOURCE_OF_CHANNEL.get(t.channel, "web")
    if t.type in ("bill", "invoice") and t.channel not in ("bank",):
        source = "email" if t.channel in ("email", "web") else source
    return {
        "id": t.id,
        "record_code": t.record_code,
        "at": e.when.isoformat(),
        "date": e.when.date().isoformat(),
        "description": entry_title(t),
        "counterparty_name": t.counterparty_name,
        "reference_no": t.reference_no,
        "category": t.category,
        "type": t.type,
        "source": source,
        "direction": t.direction,
        "amount_sen": t.amount_sen,
        "proof_status": status,
        "proof_label": PROOF_LABELS.get(status, status),
        "proof_tone": PROOF_TONES.get(status, "neutral"),
        "approval_status": t.approval_status,
        "has_bank_line": e.line is not None,
        "adjusts_transaction_id": t.adjusts_transaction_id,
        "adjusts_record_code": adjusts_record_code,
        "adjustment_count": adjustment_count,
    }


async def list_ledger(
    session: AsyncSession,
    *,
    month: str | None = None,
    filter: str = "all",
    q: str | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    entries = await _entries(session, workspace_id)
    by_month: dict[str, int] = defaultdict(int)
    for e in entries:
        by_month[f"{e.when.year}-{e.when.month:02d}"] += 1
    months = [
        {"month": m, "label": month_label(m), "count": n} for m, n in sorted(by_month.items(), reverse=True)
    ]
    default_month = max(by_month, key=lambda m: (by_month[m], m)) if by_month else None
    chosen = month or default_month
    ym = parse_month(chosen)
    in_month = [e for e in entries if ym is None or (e.when.year, e.when.month) == ym]

    needle = (q or "").strip().lower()
    if needle:
        in_month = [
            e
            for e in in_month
            if needle
            in " ".join(
                [
                    e.txn.record_code,
                    record_title(e.txn),
                    e.txn.counterparty_name or "",
                    e.txn.reference_no or "",
                    e.txn.category or "",
                    e.line.description if e.line else "",
                    money_str(e.txn.amount_sen),
                    rm(e.txn.amount_sen),
                ]
            ).lower()
        ]
    code_by_id = {e.txn.id: e.txn.record_code for e in entries}
    adj_counts: dict[int, int] = defaultdict(int)
    for e in entries:
        if e.txn.adjusts_transaction_id is not None:
            adj_counts[e.txn.adjusts_transaction_id] += 1

    found = [e for e in in_month if e.txn.proof_status in PROOF_FOUND]
    shown = found if filter == "proof_found" else in_month
    return {
        "month": chosen,
        "month_label": month_label(chosen) if chosen else None,
        "months": months,
        "counts": {
            "all": len(in_month),
            "proof_found": len(found),
            "missing_receipt": sum(e.txn.proof_status == "missing_receipt" for e in in_month),
            "mismatch": sum(e.txn.proof_status == "mismatch" for e in in_month),
        },
        "entries": [
            entry_view(
                e,
                adjusts_record_code=code_by_id.get(e.txn.adjusts_transaction_id)
                if e.txn.adjusts_transaction_id is not None
                else None,
                adjustment_count=adj_counts.get(e.txn.id, 0),
            )
            for e in shown
        ],
        "bank_lines": await _bank_line_stats(session, workspace_id),
    }


async def _bank_line_stats(session: AsyncSession, workspace_id: int) -> dict[str, int]:
    rows = (await session.execute(select(BankLine.matched_transaction_id).where(BankLine.workspace_id == workspace_id))).all()
    return {"total": len(rows), "unmatched": sum(1 for (m,) in rows if m is None)}


# ------------------------------------------------------------------------------- detail


@dataclass
class ProofState:
    txn: Transaction
    doc: Document | None
    lines: list[BankLine]
    quote_doc: Document | None
    quote: Artifact | None
    invoice_doc: Document | None
    invoice: Artifact | None
    owner_links: dict[str, ProofLink]
    bank: Artifact | None
    bank_total: int | None
    variance: Variance | None
    accepted: bool
    note: str
    specs: list[RuleSpec]
    is_slip: bool

    def status(self, *, accepted: bool = False) -> str:
        if self.invoice is None:
            return self.txn.proof_status
        return derive_proof_status(
            has_file="invoice" in self.owner_links or bool(self.invoice_doc and self.invoice_doc.file_path),
            doc_kind=self.invoice_doc.kind if self.invoice_doc else None,
            is_bank_derived=False,
            direction=self.txn.direction,
            has_bank=self.bank_total is not None,
            has_quote=self.quote is not None,
            mismatch=bool(self.variance and self.variance.mismatch and not accepted),
        )


async def load_proof(session: AsyncSession, txn: Transaction, specs: list[RuleSpec] | None = None) -> ProofState:
    specs = specs if specs is not None else await load_rule_specs(session, txn.workspace_id)
    doc = await reconcile.get_document(session, txn.document_id)
    lines = await reconcile.lines_for(session, txn.id)
    owner_links = await reconcile.owner_proof_links(session, txn.id)
    owner_quote = owner_links.get("quotation")
    quote_txn = None
    if owner_quote:
        quote_doc = await reconcile.get_document(session, owner_quote.document_id)
        quote = reconcile.artifact_from_link(owner_quote)
    else:
        qlink = await reconcile.quotation_link(session, txn.id)
        quote_txn = await reconcile.quotation_txn_for_link(session, qlink) if qlink else None
        quote_doc = await reconcile.get_document(session, quote_txn.document_id) if quote_txn else None
        quote = reconcile.artifact_from_txn("quotation", quote_txn, quote_doc) if quote_txn else None
    invoice, invoice_doc = await reconcile.invoice_proof(session, txn, doc, owner_links.get("invoice"))
    is_slip = bool(doc and doc.kind == "bank_slip")
    bank_total = sum(ln.amount_sen for ln in lines) if lines else (txn.amount_sen if is_slip and invoice else None)
    accepted = invoice is not None and await reconcile.was_accepted(session, txn.id, invoice.total_sen)
    variance = (
        compute_variance(
            quote,
            invoice,
            bank_total,
            tolerance_sen=int(param_of(specs, "three_way_mismatch", "max_diff_sen", 100)),
            creep_pct=float(param_of(specs, "price_creep", "pct", 10.0)),
            accepted=bool(accepted),
        )
        if invoice
        else None
    )
    if variance is not None and accepted and quote and invoice:
        per = f"/{invoice.unit}" if invoice.unit else ""
        note = (
            f"You accepted {txn.counterparty_name or 'the supplier'}'s new price"
            + (f" of {rm_short(invoice.unit_price_sen)}{per} (quoted {rm_short(quote.unit_price_sen)}{per})" if invoice.unit_price_sen and quote.unit_price_sen else "")
            + f". It is now treated as matching the quotation ({rm_short(abs(variance.quote_vs_invoice_sen))} more)."
        )
    elif variance is not None:
        note = (None if owner_links else await reconcile.last_note(session, txn.id)) or explain_variance(
            variance, counterparty=txn.counterparty_name, quote=quote, invoice=invoice, bank_total_sen=bank_total
        )
    elif quote is not None:
        note = "The quotation is on file. Add an invoice to compare the totals."
    elif reconcile.is_bank_derived(txn) and txn.direction == "out":
        note = (
            "This payment left your bank but no quotation, invoice or receipt matches it yet. "
            "Upload the receipt and I'll match it automatically."
        )
    elif lines:
        note = "The bank statement shows this payment. No invoice is needed to prove money in."
    else:
        note = "No bank payment matches this yet."
    return ProofState(
        txn=txn,
        doc=doc,
        lines=lines,
        quote_doc=quote_doc,
        quote=quote,
        invoice_doc=invoice_doc,
        invoice=invoice,
        owner_links=owner_links,
        bank=reconcile.bank_artifact(lines),
        bank_total=bank_total,
        variance=variance,
        accepted=bool(accepted),
        note=note,
        specs=specs,
        is_slip=is_slip,
    )


def credit_amount_sen(state: ProofState) -> int:
    """How much the supplier over-charged (vs the quotation, else vs the bank payment)."""
    v = state.variance
    if v is None or state.accepted:
        return 0
    if v.quote_vs_invoice_sen > 0:
        return v.quote_vs_invoice_sen
    if v.bank_vs_invoice_sen > 0:
        return v.bank_vs_invoice_sen
    return 0


def _doc_ref(doc: Document | None) -> dict[str, Any] | None:
    if doc is None:
        return None
    return {
        "id": doc.id,
        "kind": doc.kind,
        "filename": doc.filename,
        "media_type": doc.media_type,
        "has_file": bool(doc.file_path),
        "url": f"/api/documents/{doc.id}/file" if doc.file_path else None,
    }


def _stamp(a: Artifact | None) -> str | None:
    at = _local(a.at) if a and a.at else None
    return at.isoformat() if at else None


def _card_doc(role: str, art: Artifact | None, doc: Document | None, flagged: bool) -> dict[str, Any]:
    title = {"quotation": "Quotation", "invoice": "Invoice"}[role]
    if art is None:
        return {"role": role, "title": title, "present": False, "flagged": False, "document": None}
    lines = []
    if art.label:
        lines.append({"label": "Item", "value": art.label if not art.quantity else f"{art.label} {qty_text(art.quantity, art.unit)}"})
    if art.unit_price_sen is not None:
        lines.append({"label": "Unit price", "value": rm(art.unit_price_sen), "flag": False})
    if art.quantity is not None:
        lines.append({"label": "Qty", "value": qty_text(art.quantity, art.unit)})
    return {
        "role": role,
        "title": title,
        "present": True,
        "flagged": flagged,
        "ref": art.ref,
        "date": art.date.isoformat() if art.date else None,
        "at": _stamp(art),
        "lines": lines,
        "total_sen": art.total_sen,
        "document": _doc_ref(doc),
        "record_code": art.record_code,
    }


def _card_bank(state: ProofState) -> dict[str, Any]:
    if not state.lines and not state.is_slip:
        return {"role": "bank_slip", "title": "Bank slip", "present": False, "flagged": False, "document": None}
    first = state.lines[0] if state.lines else None
    rows: list[dict[str, Any]] = []
    if first is not None:
        rows.append({"label": "To" if first.direction == "out" else "From", "value": state.txn.counterparty_name or first.description[:28]})
        if first.reference:
            rows.append({"label": "Ref", "value": first.reference})
        rows.append({"label": "Status", "value": "Success"})
    if len(state.lines) > 1:
        rows.append({"label": "Payments", "value": str(len(state.lines))})
    total = state.bank_total if first is not None else state.txn.amount_sen
    # Outlined only when the bank disagrees with the invoice (the quotation↔invoice gap outlines the invoice card).
    tolerance = int(param_of(state.specs, "three_way_mismatch", "max_diff_sen", 100))
    flagged = bool(state.variance and not state.accepted and abs(state.variance.bank_vs_invoice_sen) > tolerance)
    method = first.description.split(" ")[0].title() if first else "Bank"
    return {
        "role": "bank_slip",
        "title": "Bank slip",
        "present": True,
        "flagged": flagged,
        "ref": "DuitNow" if first and ("duitnow" in first.description.lower() or (first.reference or "").upper().startswith("DN")) else method,
        "date": first.date.isoformat() if first else None,
        "at": _stamp(state.bank),
        "lines": rows,
        "total_sen": total,
        "document": _doc_ref(state.doc) if state.is_slip else None,
        "lines_count": len(state.lines),
    }


def _connectors(state: ProofState) -> dict[str, str | None]:
    v = state.variance
    quote_invoice: str | None = None
    invoice_bank: str | None = None
    if v is not None and state.quote is not None:
        quote_invoice = "mismatch" if (v.mismatch and (abs(v.quote_vs_invoice_sen) > 0 or v.unit_price_variance_pct > 0)) else "ok"
    if state.bank_total is not None:
        base = state.invoice.total_sen if state.invoice else state.txn.amount_sen
        tolerance = int(param_of(state.specs, "three_way_mismatch", "max_diff_sen", 100))
        invoice_bank = "ok" if base is not None and abs(state.bank_total - base) <= tolerance else "mismatch"
    return {"quote_invoice": quote_invoice, "invoice_bank": invoice_bank}


async def detail(session: AsyncSession, txn: Transaction) -> dict[str, Any]:
    state = await load_proof(session, txn)
    t = txn
    approvals = list(
        (
            await session.execute(
                select(Approval).where(Approval.transaction_id == t.id).order_by(Approval.id)
            )
        ).scalars()
    )
    credit_pending = next(
        (a for a in approvals if a.action_type == "request_credit_note" and a.status == "pending"), None
    )
    primary = next((a for a in approvals if a.action_type != "request_credit_note"), None)
    open_primary = next((a for a in approvals if a.status in ("pending", "blocked") and a.action_type != "request_credit_note"), None)
    v = state.variance
    amount = credit_amount_sen(state)
    paid_line = state.lines[0] if state.lines else None
    paid = ""
    if paid_line is not None:
        when = datetime.combine(paid_line.date, paid_line.time or time(0, 0))
        stamp = f"{when:%-d %b}" + (f", {when:%-I:%M %p}" if paid_line.time else "")
        via = "DuitNow" if "duitnow" in paid_line.description.lower() or (paid_line.reference or "").upper().startswith("DN") else "bank transfer"
        paid = f" · {'paid' if t.direction == 'out' else 'received'} {stamp} by {via}"
    sub = f"{rm(t.amount_sen)}{paid}" + (f" · {t.category}" if t.category else "")

    if t.proof_status == "mismatch" and open_primary is not None and open_primary.status == "blocked":
        pill = {"label": "Held before payment" if not state.lines else "Held · amounts don't match", "tone": "red"}
    elif state.accepted and t.proof_status != "mismatch":
        pill = {"label": "Price accepted", "tone": "green"}
    else:
        pill = {"label": PROOF_LABELS.get(t.proof_status, t.proof_status), "tone": PROOF_TONES.get(t.proof_status, "neutral")}

    inv_card = _card_doc("invoice", state.invoice, state.invoice_doc, bool(v and v.mismatch and any(r.invoice.flag for r in v.rows)))
    quote_card = _card_doc("quotation", state.quote, state.quote_doc, False)
    file_doc = next((doc for doc in (state.invoice_doc, state.doc, state.quote_doc) if doc and doc.file_path), None)

    adj_rows = list(
        (
            await session.execute(
                select(Transaction)
                .where(Transaction.adjusts_transaction_id == t.id, Transaction.approval_status.notin_(HIDDEN))
                .order_by(Transaction.date, Transaction.id)
            )
        ).scalars()
    )
    adj_doc_ids = [a.document_id for a in adj_rows if a.document_id is not None]
    adj_docs: dict[int, Document] = {}
    if adj_doc_ids:
        for d in (await session.execute(select(Document).where(Document.id.in_(adj_doc_ids)))).scalars():
            adj_docs[d.id] = d

    net_amount_sen = t.amount_sen
    adjustments = []
    for a in adj_rows:
        net_amount_sen += a.amount_sen if a.direction == t.direction else -a.amount_sen
        adjustments.append(
            {
                "id": a.id,
                "record_code": a.record_code,
                "date": a.date.isoformat() if a.date else None,
                "amount_sen": a.amount_sen,
                "direction": a.direction,
                "description": a.description,
                "reference_no": a.reference_no,
                "document": _doc_ref(adj_docs.get(a.document_id)) if a.document_id else None,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
        )

    parent_txn = await session.get(Transaction, t.adjusts_transaction_id) if t.adjusts_transaction_id else None
    financial_locked = await ledger_edit.is_financial_locked(session, t)
    editable_fields = sorted(
        ledger_edit.NON_FINANCIAL_FIELDS if financial_locked else ledger_edit.EDITABLE_FIELDS
    )

    return {
        "id": t.id,
        "record_code": t.record_code,
        "type": t.type,
        "title": entry_title(t),
        "subtitle": sub,
        "counterparty_name": t.counterparty_name,
        "description": t.description,
        "reference_no": t.reference_no,
        "due_date": t.due_date.isoformat() if t.due_date else None,
        "direction": t.direction,
        "amount_sen": t.amount_sen,
        "net_amount_sen": net_amount_sen,
        "category": t.category,
        "date": t.date.isoformat() if t.date else None,
        "proof_status": t.proof_status,
        "proof_label": PROOF_LABELS.get(t.proof_status, t.proof_status),
        "approval_status": t.approval_status,
        "financial_locked": financial_locked,
        "editable_fields": editable_fields,
        "adjusts_transaction_id": t.adjusts_transaction_id,
        "adjusts_record_code": parent_txn.record_code if parent_txn else None,
        "adjustments": adjustments,
        "pill": pill,
        "cards": {"quotation": quote_card, "invoice": inv_card, "bank": _card_bank(state)},
        "connectors": _connectors(state),
        "variance": v.to_dict() if v else None,
        "note": state.note,
        # Slice 6b: the company knowledge the note cites (source pill in the Proof check drawer)
        "knowledge_used": (await reconcile.last_knowledge(session, t.id)) if v is not None and not state.accepted and not state.owner_links else [],
        "accepted": state.accepted,
        "approval": (
            {
                "id": (open_primary or primary).id,
                "status": (open_primary or primary).status,
                "tier": (open_primary or primary).tier,
                "title": (open_primary or primary).title,
            }
            if (open_primary or primary)
            else None
        ),
        "actions": {
            "credit_note": {
                "available": amount > 0 and t.proof_status == "mismatch",
                "amount_sen": amount,
                "pending_approval_id": credit_pending.id if credit_pending else None,
            },
            "accept_price": {
                "available": bool(v and v.mismatch and not state.accepted),
                "approves_held_entry": open_primary is not None and (
                    not state.owner_links or (open_primary.payload_json or {}).get("rule_key") in PROOF_REVIEW_RULES
                ),
            },
            "open_file": _doc_ref(file_doc),
        },
        "missing_receipt": t.proof_status == "missing_receipt",
    }


# ------------------------------------------------------------------------------- export

CSV_COLUMNS = [
    "Date", "Time", "Record", "Counterparty", "Description", "Category", "Direction", "Amount (RM)",
    "Amount (sen)", "Proof", "Approval status", "Reference", "Bank reference", "Source",
    "Quotation ref", "Invoice ref", "Variance (RM)", "Adjusts", "Note",
]  # fmt: skip


async def export_ledger(
    session: AsyncSession, *, month: str | None, as_zip: bool, workspace_id: int | None = None
) -> tuple[bytes, str, str]:
    """Return ``(bytes, media_type, filename)`` for the month's ledger as CSV, or a ZIP with the proof files."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    parse_month(month)
    data = await list_ledger(session, month=month, filter="all", workspace_id=workspace_id)
    chosen = data["month"] or "all"
    specs = await load_rule_specs(session, workspace_id)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    proofs: list[tuple[str, Document]] = []
    for row in data["entries"]:
        txn = await session.get(Transaction, row["id"])
        assert txn is not None
        state = await load_proof(session, txn, specs)
        v = state.variance
        diff = credit_amount_sen(state) if v and v.mismatch else 0
        at = datetime.fromisoformat(row["at"])
        writer.writerow(
            [
                row["date"],
                at.strftime("%H:%M") if at.time() != time(0, 0) else "",
                row["record_code"],
                safe_cell(row["counterparty_name"]),
                safe_cell(row["description"]),
                safe_cell(row["category"]),
                "in" if row["direction"] == "in" else "out",
                money_str(row["amount_sen"]),
                row["amount_sen"],
                row["proof_label"],
                row["approval_status"],
                safe_cell(row["reference_no"]),
                safe_cell(state.lines[0].reference if state.lines else ""),
                row["source"],
                safe_cell(state.quote.ref if state.quote else None),
                safe_cell(state.invoice.ref if state.invoice else None),
                money_str(diff) if diff else "",
                row.get("adjusts_record_code") or "",
                safe_cell(state.note if v and v.deviates else ""),
            ]
        )
        for doc in (state.invoice_doc, state.quote_doc, state.doc):
            if doc is not None and doc.file_path:
                proofs.append((row["record_code"], doc))
    csv_bytes = ("\ufeff" + out.getvalue()).encode("utf-8")
    if not as_zip:
        return csv_bytes, "text/csv; charset=utf-8", f"ledger-{chosen}.csv"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"ledger-{chosen}.csv", csv_bytes)
        seen: set[str] = set()
        for code, doc in proofs:
            path = ledger.resolve_document_path(doc.file_path or "")
            if path is None:
                continue
            name = f"proofs/{code}-{doc.kind}-{ledger.safe_filename(doc.filename or path.name)}"
            if name in seen:
                continue
            seen.add(name)
            zf.write(path, name)
    return buf.getvalue(), "application/zip", f"ledger-{chosen}.zip"


def month_bounds(month: str) -> tuple[date, date]:
    y, m = parse_month(month)  # type: ignore[misc]
    start = date(y, m, 1)
    end = date(y + (m == 12), (m % 12) + 1, 1)
    return start, end
