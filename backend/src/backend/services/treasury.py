"""Treasury domain (Slice 4): the deterministic cash-runway forecast and the commitments it uses.

Everything here is plain integer-sen Python — no model ever produces a number. Every bar and KPI traces to a
source row:

* **Cash today** — the running balance of the imported ``bank_lines`` (per account; the last line with a balance
  anchors it and later lines without one roll it forward).
* **Money in · daily sales** — a trailing average of real inflows in ``bank_lines`` (cash deposits, QR / DuitNow,
  GrabFood payouts), excluding customer-invoice payments. It's a *projection* and always labelled as one.
* **Money in · customer invoices** — open ``follow_ups`` (``ar_overdue``) and invoices not yet due, placed on the
  date the customer usually pays: ``due date + customer_habit.avg_days_late`` (never before tomorrow — today's bar
  is what the bank shows). An overdue invoice that is already *later than the customer usually pays* is not
  counted: let jer doesn't bank on money that has broken its pattern until it's chased.
* **Money out** — supplier bills with no bank line yet (due date, else 7 days after the bill date) and recurring
  ``commitments`` (payroll, rent, EPF/SOCSO; day 29–31 falls on the last day of shorter months).
* **With fixes** — the same forecast if the selected overdue invoices were collected now (tomorrow at the earliest).

The Treasury Sentinel agent (``finance_agents.treasury``) adds the plain-English explanation and raises the
audited "Heads up"; Mission Control reads :func:`heads_up` from here.
"""

from __future__ import annotations

import calendar
import itertools
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core import clock
from backend.models import Approval, AuditEvent, BankLine, Commitment, Document, FollowUp, Transaction
from backend.services import chaser as c
from backend.services import policy_store
from backend.services.audit import queue_event, record_step

ACTOR = "Treasury Sentinel"
HORIZONS = (14, 30, 60)
DEFAULT_DAYS = 30
HISTORY_DAYS = 7  # confirmed bars shown before today
SALES_WINDOW_DAYS = 28  # trailing window for the daily-sales average
SUPPLIER_TERMS_DAYS = 7  # a bill with no due date is assumed payable 7 days after its date
MAX_FIX_CANDIDATES = 10  # 2^10 subsets: exhaustive search stays instant
CATEGORIES = ("payroll", "rent", "statutory", "utilities", "loan", "subscription", "other")
NUMBER_WORDS = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}


class TreasuryError(ValueError):
    """Invalid treasury request (mapped to HTTP 4xx by the routes)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


# --------------------------------------------------------------------------------------
# formatting
# --------------------------------------------------------------------------------------


def rm(sen: int) -> str:
    return c.rm(sen)


def rm_whole(sen: int) -> str:
    """Nearest ringgit, half up: 2,462,857 sen → "RM 24,629" (the hero card style)."""
    sign = "-" if sen < 0 else ""
    return f"{sign}RM {(abs(sen) + 50) // 100:,}"


def day_label(d: date) -> str:
    return f"{d.day} {d:%b}"


def when_label(d: date, today: date) -> str:
    delta = (d - today).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if 1 < delta <= 6:
        return f"on {d:%A}"
    return f"on {day_label(d)}"


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def account_label(name: str) -> str:
    """"Kopi & Co Sdn Bhd · Maybank Business 5123 4567 8901" → "Maybank Business ···8901"."""
    tail = name.split("·")[-1].strip() or name
    digits = re.findall(r"\d", tail)
    words = re.sub(r"[\d\s-]{4,}$", "", tail).strip()
    if len(digits) >= 4:
        return f"{words or 'Account'} ···{''.join(digits[-4:])}"
    return tail


def bank_name(name: str) -> str:
    return account_label(name).split(" ")[0]


# --------------------------------------------------------------------------------------
# calendar
# --------------------------------------------------------------------------------------


def month_day(year: int, month: int, due_day: int) -> date:
    """The commitment's date in a month; day 29–31 falls on the last day of shorter months."""
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(max(due_day, 1), last))


def occurrences(due_day: int, start: date, end: date) -> list[date]:
    """Every date in ``[start, end]`` a monthly commitment on ``due_day`` falls on."""
    out: list[date] = []
    y, m = start.year, start.month
    while date(y, m, 1) <= end:
        d = month_day(y, m, due_day)
        if start <= d <= end:
            out.append(d)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


# --------------------------------------------------------------------------------------
# inputs (loaded from the DB, then everything below is pure)
# --------------------------------------------------------------------------------------


@dataclass
class Flow:
    on: date
    amount_sen: int  # signed: + money in, - money out
    kind: str  # sales | invoice | bill | commitment | fix
    label: str
    ref: str | None = None
    source: dict[str, Any] = field(default_factory=dict)

    def view(self) -> dict[str, Any]:
        return {"date": self.on.isoformat(), "amount_sen": self.amount_sen, "kind": self.kind, "label": self.label,
                "ref": self.ref, "source": self.source}  # fmt: skip


@dataclass
class Account:
    name: str
    label: str
    balance_sen: int
    as_of: date | None
    lines: int


@dataclass
class CashPosition:
    cash_sen: int  # bank balance + payments you marked as received since the statement
    as_of: date | None
    accounts: list[Account]
    eod: dict[date, int]  # end-of-day balance across accounts (days with bank data)
    known: bool  # False until a statement with balances has been imported
    received: list[dict[str, Any]] = field(default_factory=list)  # marked paid, not on the statement yet

    @property
    def bank_sen(self) -> int:
        return sum(a.balance_sen for a in self.accounts)

    @property
    def received_sen(self) -> int:
        return sum(r["amount_sen"] for r in self.received)

    def eod_at(self, d: date) -> int:
        """End-of-day balance on ``d`` (carried forward from the last day with bank lines)."""
        known = [k for k in self.eod if k <= d]
        return self.eod[max(known)] if known else self.cash_sen

    @property
    def label(self) -> str:
        if not self.accounts:
            return "No bank statement yet"
        names = list(dict.fromkeys(bank_name(a.name) for a in self.accounts))
        base = " + ".join(names) if len(names) > 1 else self.accounts[0].label
        if self.received:
            base += f" · incl. {rm_whole(self.received_sen)} marked paid"
        return base


@dataclass
class SalesRate:
    daily_sen: int
    total_sen: int
    days: int
    start: date | None
    end: date | None
    lines: int
    channels: list[str]


@dataclass
class ArItem:
    follow_up_id: int | None
    transaction_id: int | None
    record_code: str | None
    counterparty: str
    ref: str | None
    amount_sen: int
    due_date: date
    avg_days_late: int | None
    habit_label: str
    usual_date: date  # due date + how late they usually pay
    state: str  # not_due | on_track | late
    expected: date | None  # where the base forecast counts it (None = later than usual: not counted)
    disputed: bool
    days_late: int
    follow_up_status: str | None

    @property
    def chaseable(self) -> bool:
        return self.follow_up_id is not None and self.state != "not_due"


@dataclass
class Bill:
    transaction_id: int
    record_code: str
    counterparty: str
    ref: str | None
    amount_sen: int
    expected: date
    assumed_terms: bool
    approval_status: str


@dataclass
class CommitmentSpec:
    id: int
    name: str
    direction: str
    amount_sen: int
    due_day: int
    category: str
    note: str | None

    @property
    def signed(self) -> int:
        return self.amount_sen if self.direction == "in" else -self.amount_sen


@dataclass
class Inputs:
    today: date
    buffer_sen: int
    cash: CashPosition
    sales: SalesRate
    ar: list[ArItem]
    bills: list[Bill]
    commitments: list[CommitmentSpec]


def _signed(line: BankLine) -> int:
    return line.amount_sen if line.direction == "in" else -line.amount_sen


def _compute_bank_accounts(lines: list[BankLine]) -> tuple[list[Account], dict[date, int], bool, date | None]:
    """Build per-account EOD balances and combined daily totals from bank_lines."""
    by_account: dict[str, list[BankLine]] = {}
    for line in lines:
        by_account.setdefault(line.account_name, []).append(line)
    anchored = [name for name, ls in by_account.items() if any(x.balance_sen is not None for x in ls)]
    if not anchored:
        return [], {}, False, lines[-1].date if lines else None
    # An export without a balance column is most likely the same business account: roll it into the main one.
    primary = max(anchored, key=lambda n: len(by_account[n]))
    merged: dict[str, list[BankLine]] = {n: list(by_account[n]) for n in anchored}
    for name, ls in by_account.items():
        if name not in anchored:
            merged[primary].extend(ls)
    accounts: list[Account] = []
    eod_by_account: dict[str, dict[date, int]] = {}
    for name, ls in merged.items():
        ls.sort(key=lambda x: (x.date, x.time is not None, x.time or datetime.min.time(), x.id))
        bal: int | None = None
        eod: dict[date, int] = {}
        for line in ls:
            if line.balance_sen is not None:
                bal = line.balance_sen
            elif bal is not None:
                bal += _signed(line)
            if bal is not None:
                eod[line.date] = bal
        eod_by_account[name] = eod
        accounts.append(Account(name=name, label=account_label(name), balance_sen=bal or 0, as_of=max(eod) if eod else None, lines=len(ls)))
    all_days = sorted({d for eod in eod_by_account.values() for d in eod})
    totals: dict[date, int] = {}
    for d in all_days:
        total = 0
        for eod in eod_by_account.values():
            earlier = [k for k in eod if k <= d]
            if earlier:
                total += eod[max(earlier)]
        totals[d] = total
    accounts.sort(key=lambda a: -a.balance_sen)
    as_of = max((a.as_of for a in accounts if a.as_of), default=None)
    return accounts, totals, True, as_of


def _accounts_label(accounts: list[Account]) -> str:
    if not accounts:
        return "No bank statement yet"
    names = list(dict.fromkeys(bank_name(a.name) for a in accounts))
    return " + ".join(names) if len(names) > 1 else accounts[0].label


async def _load_bank_rows(
    session: AsyncSession, today: date, workspace_id: int
) -> list[tuple[BankLine, str | None]]:
    stmt = (
        select(BankLine, Transaction.type)
        .outerjoin(Transaction, BankLine.matched_transaction_id == Transaction.id)
        .where(BankLine.workspace_id == workspace_id, BankLine.date <= today)
        .order_by(BankLine.date, BankLine.time.nulls_first(), BankLine.id)
    )
    return [(line, tx_type) for line, tx_type in (await session.execute(stmt)).all()]


async def load_cash(
    session: AsyncSession,
    today: date,
    workspace_id: int | None = None,
    *,
    bank_rows: list[tuple[BankLine, str | None]] | None = None,
) -> CashPosition:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if bank_rows is None:
        stmt = (
            select(BankLine)
            .where(BankLine.workspace_id == workspace_id, BankLine.date <= today)
            .order_by(BankLine.date, BankLine.time.nulls_first(), BankLine.id)
        )
        lines = list((await session.execute(stmt)).scalars())
    else:
        lines = [line for line, _ in bank_rows]
    accounts, totals, known, as_of = _compute_bank_accounts(lines)
    if not known:
        return CashPosition(cash_sen=0, as_of=as_of, accounts=[], eod={}, known=False)
    received = await load_received(session, as_of, today, workspace_id)
    return CashPosition(
        cash_sen=sum(a.balance_sen for a in accounts) + sum(r["amount_sen"] for r in received),
        as_of=as_of,
        accounts=accounts,
        eod=totals,
        known=True,
        received=received,
    )


async def load_received(
    session: AsyncSession, after: date | None, today: date, workspace_id: int | None = None
) -> list[dict[str, Any]]:
    """Customer invoices you marked as paid after the statement's last line, with no bank line yet: you saw the
    money, the statement doesn't show it yet. Once the bank line is imported the Auditor matches it instead."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    paid_in_bank = exists(
        select(1).where(
            BankLine.workspace_id == workspace_id,
            BankLine.matched_transaction_id == Transaction.id,
        )
    )
    stmt = select(Transaction).where(
        Transaction.workspace_id == workspace_id,
        Transaction.type == "invoice",
        Transaction.direction == "in",
        Transaction.paid_at.is_not(None),
        Transaction.approval_status.notin_(("rejected", "merged")),
        ~paid_in_bank,
    )
    out: list[dict[str, Any]] = []
    for txn in (await session.execute(stmt.order_by(Transaction.paid_at))).scalars():
        paid_on = c.kl_date(txn.paid_at)  # type: ignore[arg-type]
        if paid_on <= today and (after is None or paid_on > after):
            out.append({"record_code": txn.record_code, "counterparty": txn.counterparty_name, "ref": txn.reference_no,
                        "amount_sen": txn.amount_sen, "paid_on": paid_on.isoformat()})  # fmt: skip
    return out


def _channel(description: str) -> str:
    d = description.lower()
    if "grab" in d:
        return "GrabFood"
    if "cash" in d:
        return "Cash"
    if "duitnow" in d or "qr" in d:
        return "QR"
    return "Transfers"


async def load_sales(
    session: AsyncSession,
    today: date,
    workspace_id: int | None = None,
    *,
    bank_rows: list[tuple[BankLine, str | None]] | None = None,
) -> SalesRate:
    """Trailing average of real money in (deposits, QR, GrabFood), excluding customer-invoice payments."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if bank_rows is not None:
        if not bank_rows:
            return SalesRate(0, 0, 0, None, None, 0, [])
        end = bank_rows[-1][0].date
        start = max(bank_rows[0][0].date, end - timedelta(days=SALES_WINDOW_DAYS - 1))
        inflow_rows = [
            (line, tx_type)
            for line, tx_type in bank_rows
            if line.direction == "in" and start <= line.date <= end
        ]
    else:
        bounds = (
            await session.execute(
                select(BankLine.date).where(BankLine.workspace_id == workspace_id, BankLine.date <= today).order_by(BankLine.date)
            )
        ).scalars().all()
        if not bounds:
            return SalesRate(0, 0, 0, None, None, 0, [])
        end = bounds[-1]
        start = max(bounds[0], end - timedelta(days=SALES_WINDOW_DAYS - 1))
        stmt = (
            select(BankLine, Transaction.type)
            .outerjoin(Transaction, BankLine.matched_transaction_id == Transaction.id)
            .where(
                BankLine.workspace_id == workspace_id,
                BankLine.direction == "in",
                BankLine.date >= start,
                BankLine.date <= end,
            )
        )
        inflow_rows = list((await session.execute(stmt)).all())
    total = lines = 0
    channels: list[str] = []
    for line, tx_type in inflow_rows:
        if tx_type == "invoice":  # a customer paying an invoice is counted under customer invoices, not sales
            continue
        total += line.amount_sen
        lines += 1
        channels.append(_channel(line.description))
    days = (end - start).days + 1
    order = ["Cash", "QR", "GrabFood", "Transfers"]
    return SalesRate(
        daily_sen=total // days if days else 0,
        total_sen=total,
        days=days,
        start=start,
        end=end,
        lines=lines,
        channels=[ch for ch in order if ch in channels],
    )


def habit_of(avg: int | None, sample: int | None) -> tuple[int | None, str]:
    if not sample:
        return None, "No payment history yet"
    avg = max(int(avg or 0), 0)
    return avg, ("Usually pays on time" if avg <= 1 else f"Usually pays {avg} days late")


def ar_item(
    *,
    today: date,
    amount_sen: int,
    due: date,
    avg: int | None,
    sample: int | None,
    counterparty: str,
    ref: str | None,
    follow_up: FollowUp | None = None,
    txn: Transaction | None = None,
    disputed: bool = False,
) -> ArItem:
    days, label = habit_of(avg, sample)
    usual = due + timedelta(days=days or 0)
    tomorrow = today + timedelta(days=1)
    if due >= today:
        state, expected = "not_due", max(usual, tomorrow)
    elif usual >= today:
        state, expected = "on_track", max(usual, tomorrow)
    else:
        state, expected = "late", None
    return ArItem(
        follow_up_id=follow_up.id if follow_up else None,
        transaction_id=txn.id if txn else (follow_up.transaction_id if follow_up else None),
        record_code=txn.record_code if txn else None,
        counterparty=counterparty,
        ref=ref,
        amount_sen=amount_sen,
        due_date=due,
        avg_days_late=days,
        habit_label=label,
        usual_date=usual,
        state=state,
        expected=expected,
        disputed=disputed,
        days_late=max((today - due).days, 0),
        follow_up_status=follow_up.status if follow_up else None,
    )


async def load_ar(session: AsyncSession, today: date, workspace_id: int | None = None) -> list[ArItem]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    items: list[ArItem] = []
    fus = (
        await session.execute(
            select(FollowUp, Transaction)
            .outerjoin(Transaction, FollowUp.transaction_id == Transaction.id)
            .where(FollowUp.workspace_id == workspace_id, FollowUp.tab == "ar_overdue", FollowUp.status.in_(c.OPEN_STATUSES))
            .order_by(FollowUp.due_date, FollowUp.id)
        )
    ).all()
    for fu, txn in fus:
        if fu.due_date is None:
            continue
        habit = fu.customer_habit or {}
        disputed = any(e.get("direction") == "in" and e.get("kind") == "dispute" for e in fu.conversation_json or [])
        items.append(
            ar_item(today=today, amount_sen=fu.amount_sen, due=fu.due_date, avg=habit.get("avg_days_late"),
                    sample=habit.get("sample"), counterparty=fu.counterparty_name, ref=fu.invoice_ref, follow_up=fu,
                    txn=txn, disputed=disputed)  # fmt: skip
        )
    # Customer invoices with no follow-up (not due yet, or the Chaser hasn't picked them up): same habit rule.
    has_fu = exists(
        select(1).where(
            FollowUp.workspace_id == workspace_id,
            FollowUp.transaction_id == Transaction.id,
            FollowUp.tab == "ar_overdue",
        )
    )
    paid_in_bank = exists(
        select(1).where(
            BankLine.workspace_id == workspace_id,
            BankLine.matched_transaction_id == Transaction.id,
        )
    )
    rows = (
        await session.execute(
            select(Transaction, Document)
            .outerjoin(Document, Transaction.document_id == Document.id)
            .where(
                Transaction.workspace_id == workspace_id,
                Transaction.type == "invoice",
                Transaction.direction == "in",
                Transaction.due_date.is_not(None),
                Transaction.paid_at.is_(None),
                Transaction.approval_status.notin_(("rejected", "merged")),
                ~has_fu,
                ~paid_in_bank,
            )
            .order_by(Transaction.due_date, Transaction.id)
        )
    ).all()
    for txn, doc in rows:
        habit = ((doc.extracted_json or {}).get("customer") or {}).get("habit") or {} if doc else {}
        items.append(
            ar_item(today=today, amount_sen=txn.amount_sen, due=txn.due_date, avg=habit.get("avg_days_late"),  # type: ignore[arg-type]
                    sample=habit.get("sample"), counterparty=txn.counterparty_name or "Customer", ref=txn.reference_no, txn=txn)  # fmt: skip
        )
    return items


async def load_bills(session: AsyncSession, today: date, workspace_id: int | None = None) -> list[Bill]:
    """Supplier bills not yet seen in the bank. Held-back (red) bills aren't counted until you decide."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    paid_in_bank = exists(
        select(1).where(
            BankLine.workspace_id == workspace_id,
            BankLine.matched_transaction_id == Transaction.id,
        )
    )
    stmt = (
        select(Transaction)
        .where(
            Transaction.workspace_id == workspace_id,
            Transaction.type == "bill",
            Transaction.direction == "out",
            Transaction.paid_at.is_(None),
            Transaction.approval_status.notin_(("rejected", "merged", "blocked")),
            ~paid_in_bank,
        )
        .order_by(Transaction.date, Transaction.id)
    )
    tomorrow = today + timedelta(days=1)
    out: list[Bill] = []
    for txn in (await session.execute(stmt)).scalars():
        due = txn.due_date or ((txn.date + timedelta(days=SUPPLIER_TERMS_DAYS)) if txn.date else tomorrow)
        out.append(
            Bill(transaction_id=txn.id, record_code=txn.record_code, counterparty=txn.counterparty_name or "Supplier",
                 ref=txn.reference_no, amount_sen=txn.amount_sen, expected=max(due, tomorrow),
                 assumed_terms=txn.due_date is None, approval_status=txn.approval_status)  # fmt: skip
        )
    return out


def commitment_spec(row: Commitment) -> CommitmentSpec:
    return CommitmentSpec(id=row.id, name=row.name, direction=row.direction, amount_sen=row.amount_sen,
                          due_day=row.due_day, category=row.category, note=row.note)  # fmt: skip


async def list_commitments(session: AsyncSession, workspace_id: int | None = None) -> list[Commitment]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Commitment).where(Commitment.workspace_id == workspace_id).order_by(Commitment.due_day, Commitment.id)
    return list((await session.execute(stmt)).scalars())


async def load_inputs(session: AsyncSession, *, now: datetime | None = None, workspace_id: int | None = None) -> Inputs:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    today = c.kl_date(now)
    ws = await policy_store.get_workspace(session, workspace_id)
    bank_rows = await _load_bank_rows(session, today, workspace_id)
    return Inputs(
        today=today,
        buffer_sen=ws.safety_buffer_sen if ws else 3_000_000,
        cash=await load_cash(session, today, workspace_id, bank_rows=bank_rows),
        sales=await load_sales(session, today, workspace_id, bank_rows=bank_rows),
        ar=await load_ar(session, today, workspace_id),
        bills=await load_bills(session, today, workspace_id),
        commitments=[commitment_spec(r) for r in await list_commitments(session, workspace_id)],
    )


# --------------------------------------------------------------------------------------
# the forecast (pure)
# --------------------------------------------------------------------------------------


@dataclass
class Point:
    on: date
    kind: str  # confirmed | today | projected
    balance_sen: int
    with_fixes_sen: int
    flows: list[Flow] = field(default_factory=list)
    fix_flows: list[Flow] = field(default_factory=list)

    @property
    def in_sen(self) -> int:
        return sum(f.amount_sen for f in self.flows if f.amount_sen > 0)

    @property
    def out_sen(self) -> int:
        return -sum(f.amount_sen for f in self.flows if f.amount_sen < 0)


@dataclass
class Forecast:
    inputs: Inputs
    days: int
    history: list[Point]
    today_point: Point
    projected: list[Point]
    baseline_flows: list[Flow]
    low: Point
    low_with_fixes: Point
    shortfall_sen: int
    shortfall_with_fixes_sen: int
    cause: Flow | None
    candidates: list[ArItem]
    suggested: list[int]  # follow-up ids: the smallest set whose collection lifts the lowest point above the buffer
    suggested_closes_gap: bool
    selected: list[int]

    @property
    def today(self) -> date:
        return self.inputs.today

    @property
    def buffer_sen(self) -> int:
        return self.inputs.buffer_sen

    @property
    def below_buffer(self) -> bool:
        return self.shortfall_sen > 0

    def candidate(self, fu_id: int) -> ArItem | None:
        return next((a for a in self.candidates if a.follow_up_id == fu_id), None)

    @property
    def suggested_items(self) -> list[ArItem]:
        return [a for a in (self.candidate(i) for i in self.suggested) if a is not None]


def baseline_flows(inp: Inputs, end: date) -> list[Flow]:
    start = inp.today + timedelta(days=1)
    flows: list[Flow] = []
    if inp.sales.daily_sen > 0:
        sales_source = {"type": "bank_lines", "from": inp.sales.start.isoformat() if inp.sales.start else None,
                        "to": inp.sales.end.isoformat() if inp.sales.end else None, "days": inp.sales.days}  # fmt: skip
        d = start
        while d <= end:
            flows.append(Flow(d, inp.sales.daily_sen, "sales", "Daily sales (projected)", source=sales_source))
            d += timedelta(days=1)
    for a in inp.ar:
        if a.expected is not None and start <= a.expected <= end:
            flows.append(
                Flow(a.expected, a.amount_sen, "invoice", a.counterparty, a.ref,
                     {"type": "follow_up" if a.follow_up_id else "transaction", "follow_up_id": a.follow_up_id,
                      "record_code": a.record_code, "habit": a.habit_label})  # fmt: skip
            )
    for b in inp.bills:
        if start <= b.expected <= end:
            flows.append(Flow(b.expected, -b.amount_sen, "bill", b.counterparty, b.ref, {"type": "transaction", "record_code": b.record_code}))
    for cm in inp.commitments:
        for d in occurrences(cm.due_day, start, end):
            flows.append(Flow(d, cm.signed, "commitment", cm.name, None, {"type": "commitment", "commitment_id": cm.id, "category": cm.category}))
    flows.sort(key=lambda f: (f.on, -f.amount_sen))
    return flows


def fix_flows(inp: Inputs, items: list[ArItem]) -> tuple[list[Flow], set[int]]:
    """Collect these invoices now: +amount tomorrow, and drop their later habit-weighted inflow."""
    tomorrow = inp.today + timedelta(days=1)
    flows = [
        Flow(tomorrow, a.amount_sen, "fix", a.counterparty, a.ref, {"type": "follow_up", "follow_up_id": a.follow_up_id, "record_code": a.record_code})
        for a in items
    ]
    return flows, {a.follow_up_id for a in items if a.follow_up_id is not None}


def _balances(cash: int, start: date, days: int, flows: list[Flow]) -> list[int]:
    by_day = [0] * days
    for f in flows:
        i = (f.on - start).days
        if 0 <= i < days:
            by_day[i] += f.amount_sen
    out: list[int] = []
    bal = cash
    for delta in by_day:
        bal += delta
        out.append(bal)
    return out


def _lowest(balances: list[int]) -> int:
    """Index of the lowest balance (earliest on ties)."""
    return min(range(len(balances)), key=lambda i: (balances[i], i))


def _cause(projected: list[Point], low_i: int, buffer: int) -> Flow | None:
    """The outflow that took cash below the buffer for the run that holds the lowest point."""
    start = low_i
    if projected[low_i].balance_sen < buffer:
        while start > 0 and projected[start - 1].balance_sen < buffer:
            start -= 1
    for i in dict.fromkeys((start, low_i)):
        outs = [f for f in projected[i].flows if f.amount_sen < 0]
        if outs:
            return min(outs, key=lambda f: (f.kind != "commitment", f.amount_sen))
    return None


def choose_fixes(
    cash: int, start: date, days: int, flows: list[Flow], candidates: list[ArItem], buffer: int
) -> tuple[list[int], bool]:
    """The fewest overdue invoices (then the least money to ask for) whose collection lifts the lowest point
    to the buffer. Disputed invoices aren't suggested — sort the dispute out first. Exhaustive over ≤10."""
    base = _balances(cash, start, days, flows)
    if min(base) >= buffer:
        return [], True
    pool = [a for a in candidates if a.chaseable and not a.disputed][:MAX_FIX_CANDIDATES]
    end = start + timedelta(days=days - 1)
    # contribution of collecting item k now: +amount from tomorrow until its habit-weighted date (or for good)
    contrib: list[list[int]] = []
    for a in pool:
        stop = (a.expected - start).days if a.expected is not None and a.expected <= end else days
        contrib.append([a.amount_sen if i < stop else 0 for i in range(days)])
    best: tuple[int, ...] | None = None
    for size in range(1, len(pool) + 1):
        options = []
        for combo in itertools.combinations(range(len(pool)), size):
            low = min(base[i] + sum(contrib[k][i] for k in combo) for i in range(days))
            if low >= buffer:
                options.append((sum(pool[k].amount_sen for k in combo), [pool[k].follow_up_id for k in combo], combo))
        if options:
            best = min(options)[2]
            break
    if best is None:  # even collecting everything chaseable isn't enough: suggest all of it
        return [a.follow_up_id for a in pool if a.follow_up_id is not None], False
    return [pool[k].follow_up_id for k in best if pool[k].follow_up_id is not None], True  # type: ignore[misc]


def build(inp: Inputs, days: int = DEFAULT_DAYS, include_fixes: list[int] | None = None) -> Forecast:
    """The whole forecast. ``include_fixes=None`` selects the suggested fixes; ``[]`` selects none."""
    if days not in HORIZONS:
        raise TreasuryError(f"days must be one of {', '.join(map(str, HORIZONS))}", 422)
    start = inp.today + timedelta(days=1)
    end = inp.today + timedelta(days=days)
    flows = baseline_flows(inp, end)
    candidates = sorted(
        [a for a in inp.ar if a.chaseable],
        key=lambda a: (a.disputed, a.avg_days_late if a.avg_days_late is not None else 99, -a.amount_sen),
    )
    suggested, closes = choose_fixes(inp.cash.cash_sen, start, days, flows, candidates, inp.buffer_sen)
    if include_fixes is None:
        selected = list(suggested)
    else:
        known = {a.follow_up_id for a in candidates}
        unknown = [i for i in include_fixes if i not in known]
        if unknown:
            raise TreasuryError(f"Follow-up {unknown[0]} isn't an open overdue customer invoice.", 422)
        selected = list(dict.fromkeys(include_fixes))
    chosen = [a for a in candidates if a.follow_up_id in selected]
    extra, moved = fix_flows(inp, chosen)
    with_fix = [f for f in flows if not (f.kind == "invoice" and f.source.get("follow_up_id") in moved)] + extra

    base_bal = _balances(inp.cash.cash_sen, start, days, flows)
    fix_bal = _balances(inp.cash.cash_sen, start, days, with_fix)
    by_day: dict[date, list[Flow]] = {}
    for f in flows:
        by_day.setdefault(f.on, []).append(f)
    fix_by_day: dict[date, list[Flow]] = {}
    for f in extra:
        fix_by_day.setdefault(f.on, []).append(f)
    projected = [
        Point(start + timedelta(days=i), "projected", base_bal[i], fix_bal[i], by_day.get(start + timedelta(days=i), []),
              fix_by_day.get(start + timedelta(days=i), []))
        for i in range(days)
    ]  # fmt: skip
    history = [
        Point(d, "confirmed", inp.cash.eod_at(d), inp.cash.eod_at(d))
        for d in (inp.today - timedelta(days=n) for n in range(HISTORY_DAYS, 0, -1))
        if inp.cash.known and inp.cash.eod and min(inp.cash.eod) <= d
    ]
    today_point = Point(inp.today, "today", inp.cash.cash_sen, inp.cash.cash_sen)
    low_i = _lowest(base_bal)
    fix_i = _lowest(fix_bal)
    return Forecast(
        inputs=inp,
        days=days,
        history=history,
        today_point=today_point,
        projected=projected,
        baseline_flows=flows,
        low=projected[low_i],
        low_with_fixes=projected[fix_i],
        shortfall_sen=max(inp.buffer_sen - base_bal[low_i], 0),
        shortfall_with_fixes_sen=max(inp.buffer_sen - fix_bal[fix_i], 0),
        cause=_cause(projected, low_i, inp.buffer_sen),
        candidates=candidates,
        suggested=suggested,
        suggested_closes_gap=closes,
        selected=selected,
    )


async def forecast(
    session: AsyncSession,
    *,
    days: int = DEFAULT_DAYS,
    include_fixes: list[int] | None = None,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> Forecast:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    return build(await load_inputs(session, now=now, workspace_id=workspace_id), days, include_fixes)


# --------------------------------------------------------------------------------------
# wording shared by Treasury and Mission Control
# --------------------------------------------------------------------------------------


def cause_name(fc: Forecast) -> str:
    return fc.cause.label if fc.cause is not None else "Your spending"


def low_label(fc: Forecast) -> str:
    """"4 Dec · after payroll" when the dip is caused on that very day, else just the date."""
    if fc.cause is not None and fc.cause.on == fc.low.on:
        return f"{day_label(fc.low.on)} · after {fc.cause.label.lower()}"
    return day_label(fc.low.on)


def headline(fc: Forecast) -> str:
    if not fc.below_buffer:
        return f"You stay above your {rm_whole(fc.buffer_sen)} safety buffer for the next {fc.days} days."
    when = when_label(fc.cause.on, fc.today) if fc.cause else when_label(fc.low.on, fc.today)
    return f"{cause_name(fc)} {when} will leave you {rm_whole(fc.shortfall_sen)} short of your safety buffer."


def customers_phrase(items: list[ArItem]) -> str:
    total = sum(a.amount_sen for a in items)
    if len(items) == 1:
        return f"{items[0].counterparty} owes you {rm_whole(total)}"
    return f"{NUMBER_WORDS.get(len(items), str(len(items)))} customers owe you {rm_whole(total)}"


def send_label(n: int) -> str:
    return "Send both reminders" if n == 2 else "Send the reminder" if n == 1 else f"Send {n} reminders"


def fix_line(fc: Forecast) -> str:
    items = fc.suggested_items
    if not fc.below_buffer:
        return ""
    if not items:
        return "Nobody who owes you can close this gap — consider moving a payment or topping up the account."
    if fc.suggested_closes_gap:
        return f"{customers_phrase(items)}. Collecting it closes the gap."
    after = min(_fixed_low(fc, items), fc.buffer_sen)
    return (
        f"{customers_phrase(items)}. Even if they all pay now you'd still be "
        f"{rm_whole(fc.buffer_sen - after)} short — consider moving a payment."
    )


def _fixed_low(fc: Forecast, items: list[ArItem]) -> int:
    """Lowest point if exactly these invoices were collected now."""
    return build(fc.inputs, fc.days, [a.follow_up_id for a in items if a.follow_up_id is not None]).low_with_fixes.with_fixes_sen


def heads_up_signature(fc: Forecast) -> str:
    """Identity of a cash dip (what + when), so the same dip is raised once — not every time a cent moves."""
    if not fc.below_buffer:
        return "clear"
    if fc.cause is not None:
        return f"{fc.cause.label}|{fc.cause.on.isoformat()}"
    return f"low|{fc.low.on.isoformat()}"


def explanation_facts(fc: Forecast) -> dict[str, Any]:
    """The computed numbers the explanation may use (and is verified against)."""
    items = fc.suggested_items
    fixed = build(fc.inputs, fc.days, fc.suggested) if items else fc
    return {
        "horizon_days": fc.days,
        "today": day_label(fc.today),
        "cash_today": rm(fc.inputs.cash.cash_sen),
        "safety_buffer": rm(fc.buffer_sen),
        "lowest_point": rm(fc.low.balance_sen),
        "lowest_point_date": f"{fc.low.on:%A} {day_label(fc.low.on)}",
        "below_buffer": fc.below_buffer,
        "shortfall": rm(fc.shortfall_sen) if fc.below_buffer else None,
        "cause": {"name": fc.cause.label, "date": f"{fc.cause.on:%A} {day_label(fc.cause.on)}", "amount": rm(-fc.cause.amount_sen)}
        if fc.cause and fc.below_buffer
        else None,
        "invoices_to_chase": [
            {"customer": a.counterparty, "invoice_ref": a.ref, "amount": rm(a.amount_sen), "days_late": a.days_late,
             "payment_habit": a.habit_label.lower(), "disputed": a.disputed}  # fmt: skip
            for a in items
        ],
        "total_to_chase": rm(sum(a.amount_sen for a in items)) if items else None,
        "lowest_point_if_collected": rm(fixed.low_with_fixes.with_fixes_sen) if items else None,
        "collecting_closes_gap": fc.suggested_closes_gap if items else None,
        "daily_sales_projection": rm(fc.inputs.sales.daily_sen),
    }


def allowed_amounts(fc: Forecast) -> set[int]:
    """Every sen value the explanation may quote (exact or rounded to the ringgit)."""
    items = fc.suggested_items
    values = {fc.inputs.cash.cash_sen, fc.inputs.cash.bank_sen, fc.buffer_sen, fc.low.balance_sen, fc.shortfall_sen, fc.inputs.sales.daily_sen}
    values |= {r["amount_sen"] for r in fc.inputs.cash.received}
    values |= {a.amount_sen for a in fc.candidates}
    if items:
        values.add(sum(a.amount_sen for a in items))
        fixed = build(fc.inputs, fc.days, fc.suggested)
        values.add(fixed.low_with_fixes.with_fixes_sen)
        values.add(max(fc.buffer_sen - fixed.low_with_fixes.with_fixes_sen, 0))
        values.add(max(fixed.low_with_fixes.with_fixes_sen - fc.buffer_sen, 0))
    if fc.cause is not None:
        values.add(-fc.cause.amount_sen)
    values |= {cm.amount_sen for cm in fc.inputs.commitments}
    return values | {((v + 50) // 100) * 100 for v in values} | {(v // 100) * 100 for v in values}


def template_explanation(fc: Forecast) -> str:
    """Deterministic plain-English explanation (fake mode, and the fallback for the model)."""
    items = fc.suggested_items
    if not fc.below_buffer:
        after = f", after {fc.cause.label.lower()}" if fc.cause and fc.cause.on == fc.low.on else ""
        return (
            f"Your cash stays above your {rm(fc.buffer_sen)} safety buffer for the next {fc.days} days. "
            f"The lowest point is {rm(fc.low.balance_sen)} on {day_label(fc.low.on)}{after}."
        )
    cause = fc.cause
    if cause and cause.on == fc.low.on:
        lead = (
            f"{cause.label} on {cause.on:%A} {day_label(cause.on)} takes {rm(-cause.amount_sen)} out and leaves you with "
            f"{rm(fc.low.balance_sen)}"
        )
    elif cause:
        lead = (
            f"{cause.label} on {cause.on:%A} {day_label(cause.on)} takes {rm(-cause.amount_sen)} out, and cash bottoms out at "
            f"{rm(fc.low.balance_sen)} on {day_label(fc.low.on)}"
        )
    else:
        lead = f"Steady spending brings cash down to {rm(fc.low.balance_sen)} by {day_label(fc.low.on)}"
    text = f"{lead} — {rm(fc.shortfall_sen)} below your {rm(fc.buffer_sen)} safety buffer."
    if not items:
        return text + " Nobody who owes you can close this gap, so consider moving a payment."
    owed = " and ".join(f"{a.counterparty} ({a.ref or a.record_code}, {rm(a.amount_sen)})" for a in items)
    fixed = build(fc.inputs, fc.days, fc.suggested).low_with_fixes.with_fixes_sen
    verb = "owe" if len(items) > 1 else "owes"
    text += f" {owed} {verb} you {rm(sum(a.amount_sen for a in items))}."
    if fc.suggested_closes_gap:
        text += f" If {'they pay' if len(items) > 1 else 'it comes in'} now, your lowest point becomes {rm(fixed)}, above the buffer."
    else:
        text += f" Even if {'they all pay' if len(items) > 1 else 'it comes in'} now, the lowest point is only {rm(fixed)}."
    habits = [f"{a.counterparty} {a.habit_label[0].lower()}{a.habit_label[1:]}" for a in items if a.avg_days_late is not None]
    if habits:
        text += " " + "; ".join(habits) + "."
    return text


# --------------------------------------------------------------------------------------
# API views
# --------------------------------------------------------------------------------------


def _point_view(p: Point, fc: Forecast, markers: dict[date, list[dict[str, Any]]]) -> dict[str, Any]:
    return {
        "date": p.on.isoformat(),
        "kind": p.kind,
        "balance_sen": p.balance_sen,
        "with_fixes_sen": p.with_fixes_sen,
        "below_buffer": p.balance_sen < fc.buffer_sen,
        "with_fixes_below_buffer": p.with_fixes_sen < fc.buffer_sen,
        "in_sen": p.in_sen,
        "out_sen": p.out_sen,
        "fixes_in_sen": sum(f.amount_sen for f in p.fix_flows),
        "flows": [f.view() for f in p.flows if f.kind != "sales"],
        "sales_sen": sum(f.amount_sen for f in p.flows if f.kind == "sales"),
        "markers": markers.get(p.on, []),
        "is_low": p is fc.low,
    }


def _going_out(fc: Forecast) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    by_commitment: dict[int, list[Flow]] = {}
    for f in fc.baseline_flows:
        if f.kind == "commitment" and f.amount_sen < 0:
            by_commitment.setdefault(f.source["commitment_id"], []).append(f)
    for cm in fc.inputs.commitments:
        fl = by_commitment.get(cm.id)
        if not fl:
            continue
        dates = ", ".join(day_label(f.on) for f in fl)
        rows.append({"key": f"commitment-{cm.id}", "label": cm.name, "sub": " · ".join(x for x in (cm.note, dates) if x),
                     "amount_sen": -sum(f.amount_sen for f in fl), "kind": "commitment", "category": cm.category})  # fmt: skip
    bills = [f for f in fc.baseline_flows if f.kind == "bill"]
    if bills:
        names = list(dict.fromkeys(f.label for f in bills))
        sub = ", ".join(names[:3]) + ("…" if len(names) > 3 else "")
        rows.append({"key": "suppliers", "label": "Suppliers", "sub": f"{sub} · bills not paid yet", "amount_sen": -sum(f.amount_sen for f in bills),
                     "kind": "bill", "category": "suppliers"})  # fmt: skip
    return sorted(rows, key=lambda r: -r["amount_sen"])


def _coming_in(fc: Forecast, selected: list[ArItem]) -> list[dict[str, Any]]:
    s = fc.inputs.sales
    moved = {a.follow_up_id for a in selected}
    sales = sum(f.amount_sen for f in fc.baseline_flows if f.kind == "sales")
    invoices = [f for f in fc.baseline_flows if f.kind == "invoice" and f.source.get("follow_up_id") not in moved]
    commitments_in = [f for f in fc.baseline_flows if f.kind == "commitment" and f.amount_sen > 0]
    rows = [
        {"key": "sales", "label": "Daily sales", "kind": "projected", "amount_sen": sales,
         "sub": f"{', '.join(s.channels) or 'Bank deposits'} · projected from {s.days} days of deposits" if s.days else "No deposits yet"},
        {"key": "invoices", "label": "Customer invoices", "kind": "invoice", "amount_sen": sum(f.amount_sen for f in invoices),
         "sub": "Weighted by payment habits"},
    ]  # fmt: skip
    if selected:
        rows.append({"key": "fixes", "label": "Selected fixes", "kind": "fix", "amount_sen": sum(a.amount_sen for a in selected),
                     "sub": f"If {', '.join(a.counterparty for a in selected)} pay{'s' if len(selected) == 1 else ''} now"})  # fmt: skip
    if commitments_in:
        rows.append({"key": "recurring-in", "label": "Recurring income", "kind": "commitment", "amount_sen": sum(f.amount_sen for f in commitments_in),
                     "sub": ", ".join(dict.fromkeys(f.label for f in commitments_in))})  # fmt: skip
    return rows


def _candidate_view(a: ArItem, fc: Forecast, rows: dict[int, dict[str, Any]]) -> dict[str, Any]:
    row = rows.get(a.follow_up_id or 0, {})
    if a.state == "late":
        counted = f"Not counted: already later than {a.counterparty} usually pays"
    else:
        counted = f"Counted on {day_label(a.expected)} ({a.habit_label.lower()})" if a.expected else ""
    return {
        "follow_up_id": a.follow_up_id,
        "transaction_id": a.transaction_id,
        "record_code": a.record_code,
        "counterparty": a.counterparty,
        "invoice_ref": a.ref,
        "amount_sen": a.amount_sen,
        "due_date": a.due_date.isoformat(),
        "days_late": a.days_late,
        "habit_label": a.habit_label,
        "avg_days_late": a.avg_days_late,
        "usual_date": a.usual_date.isoformat(),
        "state": a.state,
        "counted_on": a.expected.isoformat() if a.expected else None,
        "counted_note": counted,
        "disputed": a.disputed,
        "suggested": a.follow_up_id in fc.suggested,
        "selected": a.follow_up_id in fc.selected,
        "status_title": row.get("status_title"),
        "status_detail": row.get("status_detail"),
        "status_tone": row.get("status_tone"),
        "approval_id": row.get("approval_id"),
        "undo_ms_left": row.get("undo_ms_left", 0),
        "can_send": a.follow_up_id is not None and not row.get("send_after"),
    }


async def _follow_up_rows(session: AsyncSession, ids: list[int], now: datetime) -> dict[int, dict[str, Any]]:
    from backend.services import followups_view  # local: followups_view is a read-side helper

    out: dict[int, dict[str, Any]] = {}
    for fu_id in ids:
        fu = await session.get(FollowUp, fu_id)
        if fu is not None:
            out[fu_id] = followups_view.row_view(fu, await followups_view._context(session, fu), now)
    return out


async def runway_view(session: AsyncSession, fc: Forecast, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or clock.now()
    inp = fc.inputs
    markers: dict[date, list[dict[str, Any]]] = {}
    for f in fc.baseline_flows:
        if f.kind == "commitment":
            markers.setdefault(f.on, []).append(
                {"label": f.label, "amount_sen": -f.amount_sen, "commitment_id": f.source["commitment_id"],
                 "category": f.source.get("category"), "causes_dip": fc.cause is f and fc.below_buffer}  # fmt: skip
            )
    selected = [a for a in fc.candidates if a.follow_up_id in fc.selected]
    rows = await _follow_up_rows(session, [a.follow_up_id for a in fc.candidates if a.follow_up_id], now)
    coming_in = _coming_in(fc, selected)
    going_out = _going_out(fc)
    fix_low = fc.low_with_fixes
    above = fix_low.with_fixes_sen >= fc.buffer_sen
    s = inp.sales
    cash = inp.cash
    assumptions = [
        f"Cash today is the running balance of {cash.accounts[0].label if len(cash.accounts) == 1 else cash.label}"
        + (f" as of {day_label(cash.as_of)}" if cash.as_of else "")
        + (f", plus {rm(cash.received_sen)} from invoices you marked as paid since then." if cash.received else "."),
        f"Daily sales are projected at {rm(s.daily_sen)} a day — the average of {s.days} days of deposits "
        f"({day_label(s.start)} – {day_label(s.end)}), not money you've received yet." if s.days and s.start and s.end
        else "No deposits imported yet, so no daily sales are projected.",
        "Customer invoices are counted on the day each customer usually pays (due date + their average lateness). "
        "Invoices already later than that aren't counted until they're chased.",
        f"Supplier bills with no due date are assumed payable {SUPPLIER_TERMS_DAYS} days after the bill date. Bills held back by a red rule aren't counted.",
        "Projected days start tomorrow; today's bar is what the bank shows.",
    ]  # fmt: skip
    return {
        "days": fc.days,
        "horizons": list(HORIZONS),
        "today": fc.today.isoformat(),
        "as_of": cash.as_of.isoformat() if cash.as_of else None,
        "cash_known": cash.known,
        "buffer_sen": fc.buffer_sen,
        "kpis": {
            "cash_today": {"amount_sen": cash.cash_sen, "sub": cash.label, "bank_sen": cash.bank_sen, "received": cash.received,
                           "accounts": [{"name": a.name, "label": a.label, "balance_sen": a.balance_sen,
                                         "as_of": a.as_of.isoformat() if a.as_of else None} for a in cash.accounts]},  # fmt: skip
            "lowest": {"amount_sen": fc.low.balance_sen, "date": fc.low.on.isoformat(), "sub": low_label(fc),
                       "below_buffer": fc.below_buffer, "shortfall_sen": fc.shortfall_sen},  # fmt: skip
            "buffer": {"amount_sen": fc.buffer_sen, "sub": "Set in Policy rules"},
            "with_fixes": {
                "amount_sen": fix_low.with_fixes_sen,
                "date": fix_low.on.isoformat(),
                "above_buffer": above,
                "selected_count": len(selected),
                "selected_sen": sum(a.amount_sen for a in selected),
                "sub": ("Above buffer" if above else f"Still {rm(fc.buffer_sen - fix_low.with_fixes_sen)} short")
                if selected or not fc.below_buffer
                else "Pick invoices to collect below",
            },
        },
        "shortfall_sen": fc.shortfall_sen,
        "cause": {"label": fc.cause.label, "date": fc.cause.on.isoformat(), "amount_sen": -fc.cause.amount_sen,
                  "kind": fc.cause.kind, "source": fc.cause.source} if fc.cause else None,  # fmt: skip
        "headline": headline(fc),
        "bars": [_point_view(p, fc, markers) for p in [*fc.history, fc.today_point, *fc.projected]],
        "markers": [{"date": d.isoformat(), **m} for d, ms in sorted(markers.items()) for m in ms],
        "breakdown": {
            "in": {"total_sen": sum(r["amount_sen"] for r in coming_in), "rows": coming_in},
            "out": {"total_sen": sum(r["amount_sen"] for r in going_out), "rows": going_out},
        },
        "fixes": {
            "candidates": [_candidate_view(a, fc, rows) for a in fc.candidates],
            "suggested_ids": fc.suggested,
            "selected_ids": fc.selected,
            "suggested_total_sen": sum(a.amount_sen for a in fc.suggested_items),
            "selected_total_sen": sum(a.amount_sen for a in selected),
            "closes_gap": fc.suggested_closes_gap,
            "send_label": send_label(len(fc.selected)) if selected else send_label(len(fc.suggested)),
        },
        "sales": {"daily_sen": s.daily_sen, "total_sen": s.total_sen, "days": s.days, "lines": s.lines, "channels": s.channels,
                  "from": s.start.isoformat() if s.start else None, "to": s.end.isoformat() if s.end else None},  # fmt: skip
        "assumptions": assumptions,
    }


# --------------------------------------------------------------------------------------
# Heads up (Mission Control) + the "reminders sent" state
# --------------------------------------------------------------------------------------


async def gap_chase_state(session: AsyncSession, fc: Forecast, workspace_id: int | None = None) -> dict[int, str]:
    """Suggested follow-ups already chased for *this* dip from Treasury: ``{id: "sending" | "sent"}``.
    An undo puts the draft back in Needs your OK, so it drops out of here."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if not fc.suggested:
        return {}
    sig = heads_up_signature(fc)
    stmt = (
        select(AuditEvent)
        .where(
            AuditEvent.workspace_id == workspace_id,
            AuditEvent.actor_name == ACTOR,
            AuditEvent.details_json["kind"].astext == "gap_chase",
            AuditEvent.details_json["signature"].astext == sig,
        )
        .order_by(AuditEvent.id.desc())
        .limit(50)
    )
    chased = {int((ev.details_json or {}).get("follow_up_id") or 0) for ev in (await session.execute(stmt)).scalars()}
    candidate_ids = [fu_id for fu_id in fc.suggested if fu_id in chased]
    if not candidate_ids:
        return {}
    open_fus = list(
        (
            await session.execute(
                select(FollowUp).where(
                    FollowUp.workspace_id == workspace_id,
                    FollowUp.id.in_(candidate_ids),
                    FollowUp.status.notin_(c.CLOSED_STATUSES),
                )
            )
        ).scalars()
    )
    if not open_fus:
        return {}
    open_ids = [fu.id for fu in open_fus]
    pending_ids = set(
        (
            await session.execute(
                select(Approval.follow_up_id).where(
                    Approval.workspace_id == workspace_id,
                    Approval.follow_up_id.in_(open_ids),
                    Approval.action_type.in_(c.MESSAGE_ACTIONS),
                    Approval.status.in_(("pending", "blocked")),
                )
            )
        ).scalars()
    )
    return {fu.id: ("sending" if fu.send_after is not None else "sent") for fu in open_fus if fu.id not in pending_ids}


async def heads_up(session: AsyncSession, *, now: datetime | None = None, workspace_id: int | None = None) -> dict[str, Any]:
    """The Mission Control hero card, from the default 30-day forecast."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    fc = await forecast(session, now=now, workspace_id=workspace_id)
    items = fc.suggested_items
    chase = await gap_chase_state(session, fc, workspace_id)
    fixed = build(fc.inputs, fc.days, fc.suggested) if items else fc
    all_chased = bool(items) and all(a.follow_up_id in chase for a in items)
    if fc.below_buffer and all_chased:
        names = " and ".join(a.counterparty for a in items)
        line = f"Reminders {'are going out' if 'sending' in chase.values() else 'went'} to {names}. I'll update the forecast when they pay."
    else:
        line = fix_line(fc)
    return {
        "available": fc.inputs.cash.known,
        "state": "shortfall" if fc.below_buffer else "clear",
        "days": fc.days,
        "title": headline(fc),
        "cash_today_sen": fc.inputs.cash.cash_sen,
        "cash_label": fc.inputs.cash.label,
        "lowest_sen": fc.low.balance_sen,
        "lowest_date": fc.low.on.isoformat(),
        "lowest_label": f"After {fc.cause.label.lower()}" if fc.cause and fc.below_buffer else "Lowest point",
        "safety_buffer_sen": fc.buffer_sen,
        "shortfall_sen": fc.shortfall_sen,
        "cause": {"label": fc.cause.label, "date": fc.cause.on.isoformat(), "amount_sen": -fc.cause.amount_sen} if fc.cause else None,
        "fix_line": line,
        "fix_ids": fc.suggested,
        "fix_total_sen": sum(a.amount_sen for a in items),
        "fix_customers": [{"follow_up_id": a.follow_up_id, "counterparty": a.counterparty, "invoice_ref": a.ref, "amount_sen": a.amount_sen}
                          for a in items],  # fmt: skip
        "closes_gap": fc.suggested_closes_gap,
        "lowest_with_fixes_sen": fixed.low_with_fixes.with_fixes_sen,
        "send_label": send_label(len(items)) if items else None,
        "can_send": fc.below_buffer and bool(items) and not all_chased,
        "chasing": {str(k): v for k, v in chase.items()},
        "signature": heads_up_signature(fc),
    }


# --------------------------------------------------------------------------------------
# commitments CRUD (validated + audited)
# --------------------------------------------------------------------------------------


def commitment_view(row: Commitment, today: date | None = None) -> dict[str, Any]:
    today = today or c.kl_date(clock.now())
    nxt = occurrences(row.due_day, today + timedelta(days=1), today + timedelta(days=62))
    return {
        "id": row.id,
        "name": row.name,
        "direction": row.direction,
        "amount_sen": row.amount_sen,
        "due_day": row.due_day,
        "due_label": f"Every {ordinal(row.due_day)}" + (" (or the month's last day)" if row.due_day > 28 else ""),
        "category": row.category,
        "note": row.note,
        "next_date": nxt[0].isoformat() if nxt else None,
    }


def validate_commitment(data: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    if "name" in data or not partial:
        name = str(data.get("name") or "").strip()
        if not 1 <= len(name) <= 80:
            raise TreasuryError("Give the commitment a name (up to 80 characters).", 422)
        clean["name"] = name
    if "amount_sen" in data or not partial:
        amount = data.get("amount_sen")
        if isinstance(amount, bool) or not isinstance(amount, int) or not 0 < amount <= 10_000_000_000:
            raise TreasuryError("amount_sen must be a whole number of sen above zero.", 422)
        clean["amount_sen"] = amount
    if "due_day" in data or not partial:
        day = data.get("due_day")
        if isinstance(day, bool) or not isinstance(day, int) or not 1 <= day <= 31:
            raise TreasuryError("due_day must be a day of the month from 1 to 31.", 422)
        clean["due_day"] = day
    if "direction" in data or not partial:
        direction = data.get("direction") or "out"
        if direction not in ("in", "out"):
            raise TreasuryError("direction must be 'in' or 'out'.", 422)
        clean["direction"] = direction
    if "category" in data or not partial:
        category = (data.get("category") or "other").strip().lower()
        if category not in CATEGORIES:
            raise TreasuryError(f"category must be one of: {', '.join(CATEGORIES)}.", 422)
        clean["category"] = category
    if "note" in data:
        note = (data.get("note") or "").strip() or None
        if note and len(note) > 120:
            raise TreasuryError("Keep the note under 120 characters.", 422)
        clean["note"] = note
    return clean


def _describe(row: Commitment) -> str:
    way = "in" if row.direction == "in" else "out"
    return f"{row.name} · {rm(row.amount_sen)} {way} on the {ordinal(row.due_day)} of every month" + (f" ({row.note})" if row.note else "")


async def _owner(session: AsyncSession, workspace_id: int) -> str:
    ws = await policy_store.get_workspace(session, workspace_id)
    return ws.owner_name if ws else "Chuan Zhe"


async def get_commitment(session: AsyncSession, cid: int, workspace_id: int | None = None) -> Commitment:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    row = await session.get(Commitment, cid)
    if row is None or row.workspace_id != workspace_id:
        raise TreasuryError("Commitment not found", 404)
    return row


async def create_commitment(
    session: AsyncSession, data: dict[str, Any], *, workspace_id: int | None = None, publish: bool = True, actor: str | None = None
) -> Commitment:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    clean = validate_commitment(data)
    row = Commitment(workspace_id=workspace_id, **clean)
    session.add(row)
    await session.flush()
    await record_step(
        session, actor_type="human" if actor is None else "system", actor_name=actor or await _owner(session, workspace_id),
        step_title=f"{'You added' if actor is None else 'Added'} a commitment: {row.name}", summary=_describe(row),
        details={"commitment_id": row.id, "after": commitment_view(row)}, workspace_id=workspace_id, publish=publish,
    )  # fmt: skip
    if publish:
        queue_event(session, "treasury.commitments", agent=ACTOR, summary=f"Commitment added · {row.name}", data={"commitment_id": row.id})
    return row


async def update_commitment(
    session: AsyncSession, cid: int, data: dict[str, Any], *, workspace_id: int | None = None
) -> Commitment:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    row = await get_commitment(session, cid, workspace_id)
    clean = validate_commitment(data, partial=True)
    if not clean:
        raise TreasuryError("Nothing to update", 400)
    before = commitment_view(row)
    for key, value in clean.items():
        setattr(row, key, value)
    row.updated_at = clock.now()
    await session.flush()
    after = commitment_view(row)
    changed = [k for k in clean if before.get(k) != after.get(k)]
    await record_step(
        session, actor_type="human", actor_name=await _owner(session, workspace_id), step_title=f"You changed a commitment: {row.name}",
        summary=_describe(row) + (f" — changed {', '.join(k.replace('_sen', '').replace('_', ' ') for k in changed)}." if changed else "."),
        details={"commitment_id": row.id, "before": before, "after": after}, workspace_id=workspace_id,
    )  # fmt: skip
    queue_event(session, "treasury.commitments", agent=ACTOR, summary=f"Commitment changed · {row.name}", data={"commitment_id": row.id})
    return row


async def delete_commitment(session: AsyncSession, cid: int, *, workspace_id: int | None = None) -> None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    row = await get_commitment(session, cid, workspace_id)
    before = commitment_view(row)
    await session.delete(row)
    await session.flush()
    await record_step(
        session, actor_type="human", actor_name=await _owner(session, workspace_id), step_title=f"You removed a commitment: {before['name']}",
        summary=f"{before['name']} ({rm(before['amount_sen'])} on the {ordinal(before['due_day'])}) no longer counts in the cash forecast.",
        details={"commitment_id": cid, "before": before}, workspace_id=workspace_id,
    )  # fmt: skip
    queue_event(session, "treasury.commitments", agent=ACTOR, summary=f"Commitment removed · {before['name']}", data={"commitment_id": cid})


def _outflow_label(description: str) -> str:
    head = re.split(r"\s+[·/|—–-]\s+", description.strip(), maxsplit=1)[0].strip()
    if len(head) <= 36:
        return head or "Other"
    return head[:35].rstrip() + "…"


def _actual_breakdown(groups: dict[str, tuple[int, int]], *, noun_singular: str, noun_plural: str) -> dict[str, Any]:
    ordered = sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[0]))
    if len(ordered) > 6:
        kept = ordered[:6]
        other_amt = sum(v[0] for _, v in ordered[6:])
        other_cnt = sum(v[1] for _, v in ordered[6:])
        merged: dict[str, tuple[int, int]] = dict(kept)
        prev_amt, prev_cnt = merged.get("Other", (0, 0))
        merged["Other"] = (prev_amt + other_amt, prev_cnt + other_cnt)
        ordered = sorted(merged.items(), key=lambda kv: (kv[0] == "Other", -kv[1][0], kv[0]))
    rows = [
        {
            "key": re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "other",
            "label": label,
            "sub": f"{cnt} {noun_singular if cnt == 1 else noun_plural}",
            "amount_sen": amt,
            "count": cnt,
        }
        for label, (amt, cnt) in ordered
    ]
    return {"total_sen": sum(r["amount_sen"] for r in rows), "rows": rows}


async def actuals_summary(
    session: AsyncSession,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    """Actual inflows, outflows, and daily EOD closing balances derived strictly from ``bank_lines``."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    today = c.kl_date(now or clock.now())
    if (start_date is None) != (end_date is None):
        raise TreasuryError("Provide both start_date and end_date.", 422)
    if start_date is not None and end_date is not None:
        if start_date > end_date:
            raise TreasuryError("start_date must be on or before end_date.", 422)
        if (end_date - start_date).days > 365:
            raise TreasuryError("Date range cannot exceed 365 days.", 422)
    else:
        if not 1 <= days <= 365:
            raise TreasuryError("days must be between 1 and 365.", 422)
        end_date = today
        start_date = end_date - timedelta(days=days - 1)

    stmt = (
        select(BankLine, Transaction.category)
        .outerjoin(Transaction, BankLine.matched_transaction_id == Transaction.id)
        .where(BankLine.workspace_id == workspace_id, BankLine.date <= end_date)
        .order_by(BankLine.date, BankLine.time.nulls_first(), BankLine.id)
    )
    rows = (await session.execute(stmt)).all()
    lines = [line for line, _ in rows]
    accounts, eod_totals, cash_known, cash_as_of = _compute_bank_accounts(lines)

    by_day_in: dict[date, int] = {}
    by_day_out: dict[date, int] = {}
    by_day_count: dict[date, int] = {}
    in_groups: dict[str, tuple[int, int]] = {}
    out_groups: dict[str, tuple[int, int]] = {}
    for line, tx_category in rows:
        if not (start_date <= line.date <= end_date):
            continue
        by_day_count[line.date] = by_day_count.get(line.date, 0) + 1
        cat = (tx_category or "").strip()
        if line.direction == "in":
            by_day_in[line.date] = by_day_in.get(line.date, 0) + line.amount_sen
            label = cat or _channel(line.description)
            prev_amt, prev_cnt = in_groups.get(label, (0, 0))
            in_groups[label] = (prev_amt + line.amount_sen, prev_cnt + 1)
        else:
            by_day_out[line.date] = by_day_out.get(line.date, 0) + line.amount_sen
            label = cat or _outflow_label(line.description)
            prev_amt, prev_cnt = out_groups.get(label, (0, 0))
            out_groups[label] = (prev_amt + line.amount_sen, prev_cnt + 1)

    eod_dates = sorted(eod_totals)
    eod_idx = 0
    running_closing = 0
    bars: list[dict[str, Any]] = []
    span_days = (end_date - start_date).days + 1
    for i in range(span_days):
        d = start_date + timedelta(days=i)
        while eod_idx < len(eod_dates) and eod_dates[eod_idx] <= d:
            running_closing = eod_totals[eod_dates[eod_idx]]
            eod_idx += 1
        inflow = by_day_in.get(d, 0)
        outflow = by_day_out.get(d, 0)
        bars.append(
            {
                "date": d.isoformat(),
                "inflow_sen": inflow,
                "outflow_sen": outflow,
                "net_flow_sen": inflow - outflow,
                "closing_balance_sen": running_closing if cash_known else 0,
                "tx_count": by_day_count.get(d, 0),
            }
        )

    inflow_total = sum(b["inflow_sen"] for b in bars)
    outflow_total = sum(b["outflow_sen"] for b in bars)
    closing_balance = bars[-1]["closing_balance_sen"] if bars else 0
    as_of_label = "As of today" if end_date == today else f"As of {day_label(end_date)}"
    return {
        "range": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "days": span_days,
            "today": today.isoformat(),
        },
        "as_of": cash_as_of.isoformat() if cash_as_of else None,
        "cash_known": cash_known,
        "account_label": _accounts_label(accounts),
        "kpis": {
            "inflow_sen": inflow_total,
            "outflow_sen": outflow_total,
            "net_change_sen": inflow_total - outflow_total,
            "closing_balance_sen": closing_balance,
            "as_of_label": as_of_label,
        },
        "bars": bars,
        "breakdown": {
            "in": _actual_breakdown(in_groups, noun_singular="deposit", noun_plural="deposits"),
            "out": _actual_breakdown(out_groups, noun_singular="payment", noun_plural="payments"),
        },
    }


__all__ = [
    "ACTOR", "HORIZONS", "DEFAULT_DAYS", "TreasuryError", "Forecast", "Inputs", "ArItem", "Flow", "Bill", "CommitmentSpec",
    "CashPosition", "SalesRate", "actuals_summary", "build", "forecast", "load_inputs", "runway_view", "heads_up",
    "heads_up_signature", "occurrences", "month_day", "template_explanation", "explanation_facts", "allowed_amounts",
]  # fmt: skip
