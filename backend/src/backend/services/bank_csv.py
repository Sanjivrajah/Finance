"""Malaysian bank statement CSV parser (Maybank, CIMB, Public Bank, RHB, Hong Leong style exports).

Pure (no DB). Handles:

* preamble rows before the header (account name / number, statement period),
* comma, semicolon or tab delimiters, UTF-8 (with BOM) or Windows-1252 text,
* **day-first** dates only: ``25/11/2026``, ``25-11-26``, ``25-Nov-2026``, ``25 Nov 2026``, ``25.11.2026``,
  ISO ``2026-11-25``, and Malay month names (``25 Dis 2026``),
* separate Debit / Credit columns, a single signed amount, ``1,420.00 DR`` / ``1,420.00-`` suffixes,
  ``(1,420.00)`` parentheses, or a separate DR/CR indicator column,
* ``RM`` / ``MYR`` prefixes and thousands separators,
* DuitNow / IBG / invoice references from a reference column or the description,
* an optional running balance column (may be negative for overdrafts).

Bad files are rejected with a :class:`StatementError` whose message is safe to show to the owner.
Money is always returned as integer sen.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_ROWS = 5000
MAX_ROW_ERRORS_SHOWN = 5


class StatementError(ValueError):
    """The file can't be imported; ``str(exc)`` is a plain-English reason for the owner."""


@dataclass
class ParsedLine:
    row_no: int  # 1-based line number in the file
    date: date
    time: time | None
    description: str
    reference: str | None
    amount_sen: int  # always > 0
    direction: str  # in | out
    balance_sen: int | None


@dataclass
class ParsedStatement:
    account_name: str
    lines: list[ParsedLine]
    warnings: list[str] = field(default_factory=list)
    skipped_rows: int = 0

    @property
    def period_start(self) -> date | None:
        return min((ln.date for ln in self.lines), default=None)

    @property
    def period_end(self) -> date | None:
        return max((ln.date for ln in self.lines), default=None)


# ----------------------------------------------------------------------------- headers

_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": (
        "date", "transaction date", "txn date", "trans date", "posting date", "post date", "entry date",
        "value date", "tarikh", "tarikh transaksi", "date of transaction",
    ),
    "time": ("time", "transaction time", "txn time", "masa"),
    "description": (
        "description", "transaction description", "transaction details", "details", "particulars",
        "narration", "narrative", "keterangan", "butiran", "transaction", "remarks", "memo",
    ),
    "description2": (
        "description 2", "description2", "other details", "beneficiary", "recipient", "payee",
        "beneficiary name", "recipient reference", "payment details", "additional description",
    ),
    "reference": (
        "reference", "ref", "ref no", "reference no", "reference number", "rujukan", "no rujukan",
        "cheque no", "cheque ref no", "cheque reference", "chq ref no", "duitnow ref", "transaction ref",
        "ref 1", "ref1", "reference 1",
    ),
    "debit": (
        "debit", "debits", "withdrawal", "withdrawals", "dr", "debit amount", "money out", "paid out",
        "pengeluaran", "keluar", "amaun debit",
    ),
    "credit": (
        "credit", "credits", "deposit", "deposits", "cr", "credit amount", "money in", "paid in",
        "simpanan", "masuk", "amaun kredit",
    ),
    "amount": ("amount", "transaction amount", "amaun", "txn amount", "amount myr", "nilai"),
    "indicator": ("dr cr", "cr dr", "debit credit", "type", "indicator", "jenis", "d c"),
    "balance": (
        "balance", "running balance", "ledger balance", "available balance", "statement balance", "baki",
        "closing balance",
    ),
}

_ALIAS_LOOKUP = {alias: key for key, aliases in _HEADER_ALIASES.items() for alias in aliases}


def _norm_header(cell: str) -> str:
    text = cell.strip().lower()
    text = re.sub(r"\((?:rm|myr)\)|\b(?:rm|myr)\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _header_map(row: list[str]) -> dict[str, int] | None:
    found: dict[str, int] = {}
    for idx, cell in enumerate(row):
        key = _ALIAS_LOOKUP.get(_norm_header(cell))
        if key and key not in found:
            found[key] = idx
    has_money = "amount" in found or "debit" in found or "credit" in found
    if "date" in found and has_money:
        return found
    return None


# ----------------------------------------------------------------------------- values

_MONTHS = {
    "jan": 1, "january": 1, "januari": 1,
    "feb": 2, "february": 2, "februari": 2,
    "mar": 3, "march": 3, "mac": 3,
    "apr": 4, "april": 4,
    "may": 5, "mei": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7, "julai": 7,
    "aug": 8, "august": 8, "ogo": 8, "ogos": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "okt": 10, "oktober": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12, "dis": 12, "disember": 12,
}

_NUMERIC_DATE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2}|\d{4})$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_NAMED_DATE = re.compile(r"^(\d{1,2})[\s\-/.]*([A-Za-z]{3,9})[\s\-/.,]*(\d{2}|\d{4})$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp][Mm])?$")


def parse_day_first_date(raw: str) -> date:
    """Parse a Malaysian (day-first) date. Raises ``ValueError`` with a readable message."""
    text = raw.strip()
    # Drop a trailing time portion ("25/11/2026 11:05") — the time column is parsed separately.
    text = re.split(r"[ T](?=\d{1,2}:\d{2})", text, maxsplit=1)[0].strip()
    if not text:
        raise ValueError("the date is empty")
    m = _ISO_DATE.match(text)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _NUMERIC_DATE.match(text)
        if m:
            day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            m = _NAMED_DATE.match(text)
            if not m:
                raise ValueError(f"couldn't read the date '{raw.strip()}' (use day-first, e.g. 25/11/2026)")
            month_name = m.group(2).lower()
            if month_name not in _MONTHS:
                raise ValueError(f"unknown month '{m.group(2)}' in '{raw.strip()}'")
            day, month, year = int(m.group(1)), _MONTHS[month_name], int(m.group(3))
    if year < 100:
        year += 2000
    try:
        return date(year, month, day)
    except ValueError as exc:
        raise ValueError(f"'{raw.strip()}' is not a real date") from exc


def parse_time(raw: str) -> time | None:
    text = raw.strip()
    if not text:
        return None
    m = _TIME.match(text)
    if not m:
        return None
    hour, minute, second = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    meridiem = (m.group(4) or "").lower()
    if meridiem == "pm" and hour < 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59 or second > 59:
        return None
    return time(hour, minute, second)


def parse_money(raw: str) -> tuple[int, str | None] | None:
    """Parse ``RM 1,420.00`` / ``-1420`` / ``(1,420.00)`` / ``1,420.00 DR`` / ``1,420.00-``.

    Returns ``(signed_sen, explicit_side)`` where ``explicit_side`` is ``'out'``/``'in'`` when the
    value carried a DR/CR suffix, or ``None`` for an empty cell. Raises ``ValueError`` when the
    cell has text that is not a number.
    """
    text = raw.strip().replace("\u00a0", " ")
    if text in ("", "-", "--", "–"):
        return None
    side: str | None = None
    negative = False
    upper = text.upper()
    for suffix, value in ((" DR", "out"), ("DR", "out"), (" CR", "in"), ("CR", "in")):
        if upper.endswith(suffix):
            side = value
            text = text[: -len(suffix)].strip()
            upper = text.upper()
            break
    text = re.sub(r"^(?:RM|MYR)\s*", "", text, flags=re.IGNORECASE)
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    text = re.sub(r"^(?:RM|MYR)\s*", "", text, flags=re.IGNORECASE)
    if text.endswith("-"):
        negative, text = True, text[:-1].strip()
    elif text.endswith("+"):
        text = text[:-1].strip()
    if text.startswith("-"):
        negative, text = not negative, text[1:].strip()
    elif text.startswith("+"):
        text = text[1:].strip()
    text = re.sub(r"^(?:RM|MYR)\s*", "", text, flags=re.IGNORECASE)
    cleaned = text.replace(",", "").replace(" ", "")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        raise ValueError(f"couldn't read the amount '{raw.strip()}'")
    sen = int((Decimal(cleaned) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return (-sen if negative else sen), side


# DuitNow / IBG / invoice references embedded in descriptions.
_REF_PATTERNS = (
    re.compile(r"\b(DN\d{6,}[-]?\d*)\b", re.IGNORECASE),  # DuitNow ref e.g. DN20261125-4471
    re.compile(r"\b((?:INV|PO|QT|CN|BILL|GF-PO|UNF|TNB)[-\s]?[A-Z]?\d{2,}[-\d]*)\b", re.IGNORECASE),
    re.compile(r"\bREF[:#\s]+([A-Z0-9][A-Z0-9\-]{3,})\b", re.IGNORECASE),
)


def extract_reference(description: str) -> str | None:
    for pattern in _REF_PATTERNS:
        m = pattern.search(description)
        if m:
            return m.group(1).upper().replace(" ", "-")
    return None


_SKIP_ROW = re.compile(
    r"^(?:opening|closing|beginning|ending)\s+balance|balance\s+(?:b/?f|c/?f|brought|carried)|"
    r"^baki\s+(?:awal|akhir|dibawa)|^total\b|^jumlah\b",
    re.IGNORECASE,
)

_ACCOUNT_LABEL = re.compile(
    r"^(?:account(?:\s+(?:name|number|no\.?))?|akaun|no\.?\s*akaun|nama\s+akaun)\s*[:\-]?\s*$", re.IGNORECASE
)


# ----------------------------------------------------------------------------- parser


def _decode(data: bytes) -> str:
    if b"\x00" in data[:4096]:
        raise StatementError("That file isn't a text CSV. Export the statement from online banking as CSV.")
    if data[:2] == b"PK":
        raise StatementError("That looks like an Excel file. Save or export the statement as CSV first.")
    if data[:4] == b"%PDF":
        raise StatementError("That's a PDF statement. Download the CSV version from online banking instead.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _sniff_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:30])
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def _cell(row: list[str], cols: dict[str, int], key: str) -> str:
    idx = cols.get(key)
    if idx is None or idx >= len(row):
        return ""
    return row[idx].strip()


def _account_from_preamble(rows: list[list[str]]) -> str | None:
    for row in rows:
        cells = [c.strip() for c in row if c.strip()]
        if not cells:
            continue
        head = cells[0]
        if _ACCOUNT_LABEL.match(head) and len(cells) > 1:
            return cells[1][:120]
        m = re.match(r"^(?:account|akaun)[^:]*:\s*(.+)$", head, re.IGNORECASE)
        if m:
            return m.group(1).strip()[:120]
    return None


def parse_statement(data: bytes, *, default_account: str = "Bank account") -> ParsedStatement:
    """Parse a bank statement CSV into signed lines. Raises :class:`StatementError` on bad files."""
    if not data or not data.strip():
        raise StatementError("The file is empty.")
    text = _decode(data)
    delimiter = _sniff_delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if len(rows) > MAX_ROWS + 50:
        raise StatementError(f"That statement has more than {MAX_ROWS:,} rows. Split it by month and upload each file.")

    header_idx: int | None = None
    cols: dict[str, int] = {}
    for idx, row in enumerate(rows[:40]):
        mapped = _header_map(row)
        if mapped:
            header_idx, cols = idx, mapped
            break
    if header_idx is None:
        raise StatementError(
            "Couldn't find the column headers. The CSV needs a Date column and either an Amount column "
            "or separate Debit and Credit columns."
        )

    account = _account_from_preamble(rows[:header_idx]) or default_account
    lines: list[ParsedLine] = []
    errors: list[str] = []
    skipped = 0
    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not any(c.strip() for c in row):
            continue
        raw_date = _cell(row, cols, "date")
        description = " ".join(
            part for part in (_cell(row, cols, "description"), _cell(row, cols, "description2")) if part
        )
        description = re.sub(r"\s+", " ", description).strip()
        if _SKIP_ROW.search(description) or _SKIP_ROW.search(raw_date):
            skipped += 1
            continue
        try:
            on_date = parse_day_first_date(raw_date)
        except ValueError as exc:
            if not raw_date and not description:
                skipped += 1  # footer / note rows
                continue
            errors.append(f"Row {offset}: {exc}")
            continue

        try:
            debit = parse_money(_cell(row, cols, "debit")) if "debit" in cols else None
            credit = parse_money(_cell(row, cols, "credit")) if "credit" in cols else None
            amount = parse_money(_cell(row, cols, "amount")) if "amount" in cols else None
            balance = parse_money(_cell(row, cols, "balance")) if "balance" in cols else None
        except ValueError as exc:
            errors.append(f"Row {offset}: {exc}")
            continue

        debit_sen = abs(debit[0]) if debit else 0
        credit_sen = abs(credit[0]) if credit else 0
        direction: str | None = None
        amount_sen = 0
        if debit_sen and credit_sen:
            errors.append(f"Row {offset}: has both a debit and a credit amount")
            continue
        if debit_sen or credit_sen:
            direction = "out" if debit_sen else "in"
            amount_sen = debit_sen or credit_sen
        elif amount is not None and amount[0] != 0:
            signed, side = amount
            indicator = _cell(row, cols, "indicator").upper().replace(".", "")
            if indicator in ("D", "DR", "DEBIT", "DB", "WITHDRAWAL"):
                direction = "out"
            elif indicator in ("C", "CR", "CREDIT", "DEPOSIT"):
                direction = "in"
            elif side:
                direction = side
            else:
                direction = "out" if signed < 0 else "in"
            amount_sen = abs(signed)
        else:
            skipped += 1  # balance-only / zero rows
            continue

        balance_sen: int | None = None
        if balance is not None:
            # "1,234.00 DR" on a balance means overdrawn.
            balance_sen = -abs(balance[0]) if balance[1] == "out" else balance[0]
        if not description:
            description = "(no description)"
        reference = _cell(row, cols, "reference") or extract_reference(description)
        lines.append(
            ParsedLine(
                row_no=offset,
                date=on_date,
                time=parse_time(_cell(row, cols, "time")) if "time" in cols else None,
                description=description[:500],
                reference=(reference or None) and reference[:120],
                amount_sen=amount_sen,
                direction=direction,
                balance_sen=balance_sen,
            )
        )

    if errors:
        shown = "; ".join(errors[:MAX_ROW_ERRORS_SHOWN])
        more = f" (and {len(errors) - MAX_ROW_ERRORS_SHOWN} more)" if len(errors) > MAX_ROW_ERRORS_SHOWN else ""
        raise StatementError(f"Nothing was imported — {len(errors)} row(s) couldn't be read. {shown}{more}.")
    if not lines:
        raise StatementError("No transactions found in this file.")
    if len(lines) > MAX_ROWS:
        raise StatementError(f"That statement has more than {MAX_ROWS:,} transactions. Split it by month.")

    warnings: list[str] = []
    today = datetime.now().date()
    future = [ln for ln in lines if ln.date > today]
    if future:
        warnings.append(f"{len(future)} line(s) are dated in the future — check the date format is day-first.")
    return ParsedStatement(account_name=account, lines=lines, warnings=warnings, skipped_rows=skipped)
