"""Slice 2 demo data: quotations / invoices, the Maybank-style statement, and the seeded Auditor run.

* ``seed_documents`` captures the Ayam Segar quotation ``PO-118`` + invoice ``INV-552`` (+18% price creep,
  RM 220 gap) and a set of clean quotation → invoice pairs through the normal intake path.
* ``seed_bank`` imports the November statement plus bank lines for the Slice 1 items, then runs the
  **Auditor in fake mode** so the seeded ledger is exactly what a real import would produce.
* ``statement_csv`` renders the same statement (plus a few *new* lines) as ``samples/maybank-statement-nov-2026.csv``::

      uv run python -m backend.seed_ledger ../samples
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import csv
import io

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.policy import PolicyDecision, PolicyFacts, evaluate_policy
from backend.demo_docs import ledger_documents, render_pdf
from backend.models import Transaction
from backend.services import approvals as approvals_svc
from backend.services import bank as bank_svc
from backend.services import ledger
from backend.services.bank_csv import ParsedLine, ParsedStatement, parse_statement
from backend.services.intake import CaptureSource, Extraction, build_fields, record_capture, summary_line
from backend.services.policy_store import load_rule_specs, param_of

KL = ZoneInfo("Asia/Kuala_Lumpur")
ACCOUNT = "Kopi & Co Sdn Bhd · Maybank Business 5123 4567 8901"
OPENING_BALANCE_SEN = 5_248_010


# --------------------------------------------------------------------------------------
# Bank statement fixture
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    day: date
    at: time
    description: str
    amount_sen: int
    direction: str  # in | out
    reference: str = ""
    new: bool = False  # only in the sample CSV, not seeded


def _r(d: str, t: str, desc: str, amount_rm: str, direction: str, ref: str = "", new: bool = False) -> Row:
    day, month = int(d.split("/")[0]), int(d.split("/")[1])
    hh, mm = (int(x) for x in t.split(":"))
    ringgit, _, frac = amount_rm.replace(",", "").partition(".")
    return Row(date(2026, month, day), time(hh, mm), desc, int(ringgit) * 100 + int((frac + "00")[:2]), direction, ref, new)


STATEMENT_ROWS: tuple[Row, ...] = (
    _r("18/11", "06:00", "GrabFood payout week 46", "2,980.40", "in", "GF-PO-54817"),
    _r("18/11", "13:12", "MR DIY SS15 debit card purchase", "64.90", "out"),
    _r("19/11", "21:55", "Cash deposit daily sales", "2,140.00", "in"),
    _r("20/11", "08:20", "DuitNow to Ayam Segar", "1,360.00", "out", "INV541"),
    _r("21/11", "11:48", "IBG payment Syarikat Maju", "980.00", "out", "INV-298"),
    _r("22/11", "14:30", "DuitNow from Syarikat Jaya catering", "1,500.00", "in", "INV-K231"),
    _r("23/11", "09:00", "FPX Unifi Business monthly", "249.00", "out"),
    _r("25/11", "11:05", "DuitNow to Ayam Segar", "1,420.00", "out", "INV552"),
    _r("26/11", "09:30", "FPX TNB electricity", "618.40", "out"),
    _r("26/11", "15:41", "DuitNow to Lim Chong Hardware", "1,250.00", "out"),
    _r("26/11", "18:10", "Cash deposit daily sales", "1,865.30", "in"),
    _r("27/11", "16:20", "IBG payment Syarikat Maju", "1,250.80", "out", "INV-311"),
    # ---- new in the sample CSV (not yet seeded) ----
    _r("28/11", "10:12", "IBG payment ChefPro Kitchen Supplies", "2,650.00", "out", "CP7781", new=True),
    _r("30/11", "17:45", "DuitNow to Sri Murni Packaging", "1,100.00", "out", "INV3307", new=True),
    _r("30/11", "21:40", "Cash deposit daily sales", "1,990.00", "in", new=True),
    _r("01/12", "09:20", "DuitNow to Sejuk Aircond Services", "2,380.00", "out", "SJK1193", new=True),
)


def _with_balances(rows: tuple[Row, ...]) -> list[tuple[Row, int]]:
    balance = OPENING_BALANCE_SEN
    out: list[tuple[Row, int]] = []
    for row in sorted(rows, key=lambda r: (r.day, r.at)):
        balance += row.amount_sen if row.direction == "in" else -row.amount_sen
        out.append((row, balance))
    return out


def _money(sen: int) -> str:
    return f"{sen // 100:,}.{sen % 100:02d}"


def statement_csv(rows: tuple[Row, ...] = STATEMENT_ROWS) -> str:
    """A Maybank-style export: preamble, day-first dates, separate debit / credit columns, balance."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Account Name", ACCOUNT])
    w.writerow(["Statement Period", "18/11/2026 - 01/12/2026"])
    w.writerow(["Opening Balance (RM)", _money(OPENING_BALANCE_SEN)])
    w.writerow([])
    w.writerow(["Date", "Time", "Description", "Reference", "Debit (RM)", "Credit (RM)", "Balance (RM)"])
    for row, balance in _with_balances(rows):
        w.writerow(
            [
                row.day.strftime("%d/%m/%Y"),
                row.at.strftime("%H:%M"),
                row.description,
                row.reference,
                _money(row.amount_sen) if row.direction == "out" else "",
                _money(row.amount_sen) if row.direction == "in" else "",
                _money(balance),
            ]
        )
    return out.getvalue()


def seeded_statement() -> ParsedStatement:
    """The already-imported part of the statement, parsed exactly as an upload would be."""
    seeded = tuple(r for r in STATEMENT_ROWS if not r.new)
    return parse_statement(statement_csv(seeded).encode(), default_account=ACCOUNT)


# --------------------------------------------------------------------------------------
# Documents
# --------------------------------------------------------------------------------------


def _li(description: str, qty: float, unit: str, unit_price_sen: int) -> dict[str, Any]:
    return {
        "description": description,
        "quantity": qty,
        "unit": unit,
        "unit_price_sen": unit_price_sen,
        "total_sen": int(round(qty * unit_price_sen)),
    }


@dataclass
class LedgerDoc:
    code: str
    doc_key: str
    kind: str  # quotation | invoice | receipt
    tx_type: str  # quotation | bill | invoice | expense
    counterparty: str
    reference_no: str
    on: date
    at: time
    amount_sen: int
    category: str
    description: str
    rationale: str
    direction: str = "out"
    line_items: list[dict[str, Any]] = field(default_factory=list)
    po_reference: str | None = None
    channel: str = "email"
    sender: str = "accounts@supplier.my"
    confidence: float = 0.97
    approve: bool = False


def _d(day: int, month: int = 11) -> date:
    return date(2026, month, day)


LEDGER_DOCS: tuple[LedgerDoc, ...] = (
    LedgerDoc("SA-0413", "ayam_po118", "quotation", "quotation", "Ayam Segar", "PO-118", _d(10), time(15, 20), 120_000,
              "Ingredients", "Ayam kampung 20 kg @ RM 60.00", "Quotation PO-118 from Ayam Segar: 20 kg of chicken at RM 60.00 per kg.",
              line_items=[_li("Ayam kampung", 20, "kg", 6_000)], sender="sales@ayamsegar.my"),
    LedgerDoc("SA-0414", "ayam_inv552", "invoice", "bill", "Ayam Segar", "INV-552", _d(24), time(9, 14), 142_000,
              "Ingredients", "Ayam kampung 20 kg @ RM 71.00", "Ayam Segar invoice INV-552 for 20 kg of chicken at RM 71.00 per kg, against quotation PO-118.",
              line_items=[_li("Ayam kampung", 20, "kg", 7_100)], po_reference="PO-118", sender="sales@ayamsegar.my"),
    LedgerDoc("SA-0415", "ayam_po109", "quotation", "quotation", "Ayam Segar", "PO-109", _d(4), time(10, 5), 136_000,
              "Ingredients", "Ayam kampung 20 kg @ RM 68.00", "Quotation PO-109 from Ayam Segar: 20 kg of chicken at RM 68.00 per kg.",
              line_items=[_li("Ayam kampung", 20, "kg", 6_800)], sender="sales@ayamsegar.my"),
    LedgerDoc("SA-0416", "ayam_inv541", "invoice", "bill", "Ayam Segar", "INV-541", _d(19), time(16, 40), 136_000,
              "Ingredients", "Ayam kampung 20 kg @ RM 68.00", "Ayam Segar invoice INV-541 matches the quoted RM 68.00 per kg.",
              line_items=[_li("Ayam kampung", 20, "kg", 6_800)], po_reference="PO-109", sender="sales@ayamsegar.my", approve=True),
    LedgerDoc("SA-0417", "maju_po130", "quotation", "quotation", "Syarikat Maju", "PO-130", _d(6), time(9, 30), 98_000,
              "Coffee beans", "Robusta beans 5kg x 4 @ RM 245.00", "Quotation PO-130 from Syarikat Maju for 4 bags of Robusta beans.",
              line_items=[_li("Robusta beans 5kg", 4, "bag", 24_500)], sender="accounts@syarikatmaju.my"),
    LedgerDoc("SA-0418", "maju_inv298", "invoice", "bill", "Syarikat Maju", "INV-298", _d(20), time(11, 2), 98_000,
              "Coffee beans", "Robusta beans 5kg x 4 @ RM 245.00", "Syarikat Maju invoice INV-298 matches quotation PO-130.",
              line_items=[_li("Robusta beans 5kg", 4, "bag", 24_500)], po_reference="PO-130", sender="accounts@syarikatmaju.my", approve=True),
    LedgerDoc("SA-0419", "maju_po134", "quotation", "quotation", "Syarikat Maju", "PO-134", _d(10), time(14, 15), 125_080,
              "Coffee beans", "Arabica beans 5kg x 4 @ RM 312.70", "Quotation PO-134 from Syarikat Maju for 4 bags of Arabica beans.",
              line_items=[_li("Arabica beans 5kg", 4, "bag", 31_270)], sender="accounts@syarikatmaju.my"),
    LedgerDoc("SA-0420", "maju_inv311", "invoice", "bill", "Syarikat Maju", "INV-311", _d(26), time(10, 20), 125_080,
              "Coffee beans", "Arabica beans 5kg x 4 @ RM 312.70", "Syarikat Maju invoice INV-311 matches quotation PO-134.",
              line_items=[_li("Arabica beans 5kg", 4, "bag", 31_270)], po_reference="PO-134", sender="accounts@syarikatmaju.my", approve=True),
    LedgerDoc("SA-0421", "jaya_qt18", "quotation", "quotation", "Syarikat Jaya", "QT-18", _d(14), time(11, 0), 150_000,
              "Catering sales", "Catering 50 pax @ RM 30.00", "Our quotation QT-18 to Syarikat Jaya for 50 pax catering.",
              direction="in", line_items=[_li("Catering", 50, "pax", 3_000)], channel="web", sender="Chuan Zhe"),
    LedgerDoc("SA-0422", "jaya_invk231", "invoice", "invoice", "Syarikat Jaya", "INV-K231", _d(20), time(17, 30), 150_000,
              "Catering sales", "Catering 50 pax @ RM 30.00", "Our invoice INV-K231 to Syarikat Jaya, as quoted in QT-18.",
              direction="in", line_items=[_li("Catering", 50, "pax", 3_000)], po_reference="QT-18", channel="web", sender="Chuan Zhe", approve=True),
    LedgerDoc("SA-0423", "tnb", "invoice", "bill", "TNB", "2210-4471", _d(24), time(8, 0), 61_840,
              "Utilities", "Electricity Oct–Nov", "TNB electricity bill for the shop.", sender="bill@tnb.com.my", approve=True),
    LedgerDoc("SA-0424", "unifi", "invoice", "bill", "Unifi Business", "UB-88213", _d(20), time(7, 45), 24_900,
              "Utilities", "Business fibre 500Mbps", "Monthly Unifi Business fibre.", sender="billing@unifi.com.my", approve=True),
    LedgerDoc("SA-0425", "mrdiy", "receipt", "expense", "Mr DIY", "5521-09", _d(18), time(13, 5), 6_490,
              "Repairs & maintenance", "Kitchen rack and clamps", "Kitchen rack for the back counter.", channel="telegram",
              sender="Aisyah (staff)", confidence=0.97),
)


async def seed_documents(session: AsyncSession) -> int:
    specs = await load_rule_specs(session)
    window = int(param_of(specs, "possible_duplicate", "window_days", 30))
    docs = ledger_documents()
    for item in LEDGER_DOCS:
        at = datetime.combine(item.on, item.at, tzinfo=KL)
        spec = docs[item.doc_key]
        data = render_pdf(spec)
        rel = f"seed/{spec.filename}"
        dest = ledger.upload_root() / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        source = CaptureSource(
            channel=item.channel,
            kind=item.kind,
            sender=item.sender,
            filename=spec.filename,
            media_type="application/pdf",
            file_path=rel,
            sha256=ledger.sha256_hex(data),
        )
        fields = build_fields(
            doc_kind=item.kind,
            counterparty_name=item.counterparty,
            reference_no=item.reference_no,
            on_date=item.on,
            amount_sen=item.amount_sen,
            category=item.category,
        )
        extraction = Extraction(
            doc_kind=item.kind,
            tx_type=item.tx_type,
            counterparty_name=item.counterparty,
            date=item.on,
            amount_sen=item.amount_sen,
            direction=item.direction,
            category=item.category,
            reference_no=item.reference_no,
            description=item.description,
            confidence=item.confidence,
            fields=fields,
            rationale=item.rationale,
            summary_line=summary_line(item.kind, fields, max(len(item.line_items), 1)),
            line_items=item.line_items,
            po_reference=item.po_reference,
            model="seed",
            took_ms=2_400,
        )
        dup = None
        if item.tx_type != "quotation":
            dup = await ledger.find_duplicate(
                session,
                counterparty_name=item.counterparty,
                amount_sen=item.amount_sen,
                reference_no=item.reference_no,
                on_date=item.on,
                window_days=window,
            )
        facts = PolicyFacts(amount_sen=item.amount_sen, confidence=item.confidence, is_duplicate=dup is not None)
        decision = evaluate_policy(facts, rules=specs)
        if item.tx_type == "quotation":
            decision = PolicyDecision(
                tier="green",
                rule_key="reference_document",
                reason="A quotation isn't a payment, so it's filed as proof without needing approval.",
                rule_name="Reference document",
            )
        outcome = await record_capture(
            session,
            source=source,
            extraction=extraction,
            facts=facts,
            decision=decision,
            duplicate=dup,
            specs=specs,
            record_code=item.code,
            at=at,
            publish=False,
        )
        if item.approve:
            await approvals_svc.decide(
                session,
                outcome.approval.id,
                approvals_svc.DecideInput(decision="approve", at=at + timedelta(hours=2)),
            )
    return len(LEDGER_DOCS)


# Bank lines for the Slice 1 items (their dates are relative to "today", so they are not in the CSV).
SLICE1_LINES: tuple[tuple[str, str, int, str, time, int], ...] = (
    # record code, description, amount, direction, time, days after the document date
    ("SA-0395", "IBG payment Syarikat Maju INV-204", 388_000, "out", time(10, 0), 8),
    ("SA-0398", "Cash withdrawal salary advance Ali", 50_000, "out", time(10, 15), 0),
    ("SA-0401", "DuitNow from Kedai Kopi Jaya", 125_000, "in", time(8, 47), 0),
    ("SA-0403", "GrabFood payout week 47", 321_055, "in", time(6, 0), 0),
    ("SA-0409", "Petronas SS15 debit card purchase", 8_640, "out", time(9, 12), 0),
    ("SA-0410", "Lotus's Subang debit card purchase", 4_290, "out", time(19, 30), 0),
)
SLICE1_REFS = {"SA-0395": "INV-204", "SA-0401": "DN20261126-8812", "SA-0403": "GF-PO-55120"}


async def seed_bank(session: AsyncSession, now: datetime) -> dict[str, Any]:
    """Import the seeded statement + Slice 1 bank lines, then let the Auditor (fake mode) match them."""
    from susunai_agents.auditor import AuditorAgent, FakeReasoner  # lazy: backend never imports agents at load

    statement = seeded_statement()
    codes = [c for c, *_ in SLICE1_LINES]
    txns = {
        t.record_code: t
        for t in (await session.execute(select(Transaction).where(Transaction.record_code.in_(codes)))).scalars()
    }
    extra: list[ParsedLine] = []
    for code, desc, amount, direction, at, after in SLICE1_LINES:
        txn = txns[code]
        extra.append(
            ParsedLine(
                row_no=0,
                date=(txn.date or now.date()) + timedelta(days=after),
                time=at,
                description=desc,
                reference=SLICE1_REFS.get(code),
                amount_sen=amount,
                direction=direction,
                balance_sen=None,
            )
        )
    statement.lines.extend(extra)
    import_at = now - timedelta(minutes=90)
    await bank_svc.insert_lines(session, statement, document_id=None)
    summary = await AuditorAgent(reasoner=FakeReasoner()).audit(session, trigger="demo_seed", at=import_at, publish=False, commit=False)
    return {"bank_lines": len(statement.lines), **summary.to_dict()}


def write_sample(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    path = target / "maybank-statement-nov-2026.csv"
    path.write_text(statement_csv(), encoding="utf-8", newline="")
    return path


if __name__ == "__main__":
    print(write_sample(Path(sys.argv[1] if len(sys.argv) > 1 else "samples")))
