"""Deterministic bank-line ↔ transaction matching (pure functions, no DB).

Tiers, strongest first (the first tier that yields a single clear winner decides):

1. **reference**  – DuitNow / invoice reference on the bank line equals the transaction's reference.
2. **amount_date** – exact amount within a payment window, name similarity breaks ties.
3. **name**       – the counterparty name looks the same and the amount is within 15%
   (a "paid a bit more/less than billed" case — the variance check flags it afterwards).

What the tiers can't settle (several equally good candidates, odd names, split payments) is left to
the Auditor's *reasoner*: deterministic ``fuzzy`` / ``split`` helpers here in fake mode, the LLM in
openai mode. Money is always integer sen.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from difflib import SequenceMatcher
from itertools import combinations

AMOUNT_TOLERANCE_SEN = 100  # RM 1 — same as the default "3-way totals disagree" limit
WINDOW_BEFORE_DAYS = 5  # a bank line can land a few days before the document date (pay on order)
WINDOW_AFTER_DAYS = 45  # typical 30-day terms plus slack
NAME_AMOUNT_PCT = 0.15
FUZZY_MIN_NAME = 0.5
SPLIT_MAX_PARTS = 3

_STOP_WORDS = frozenset(
    """
    sdn bhd berhad enterprise enterprises ent trading trdg resources resource supplies supply services
    service syarikat syt kedai restoran restaurant store stores shop co company corp the and dan to from
    duitnow transfer trf payment pay payout ibg fpx qr cash dep deposit debit credit instant interbank giro
    online banking purchase pos ref no inv invoice po bill
    """.split()
)


@dataclass(frozen=True)
class LineView:
    id: int
    date: date
    description: str
    reference: str | None
    amount_sen: int
    direction: str  # in | out


@dataclass(frozen=True)
class TxnView:
    id: int
    record_code: str
    counterparty: str | None
    reference_no: str | None
    date: date | None
    amount_sen: int
    direction: str
    type: str
    has_file: bool
    channel: str
    is_duplicate: bool = False  # open "possible duplicate" — never the preferred match


@dataclass(frozen=True)
class Match:
    txn_id: int
    method: str  # reference | amount_date | name | fuzzy | split
    confidence: float
    reason: str
    line_ids: tuple[int, ...] = ()


# ------------------------------------------------------------------------------ helpers


def norm_ref(value: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def _tokens(text: str | None) -> list[str]:
    raw = re.findall(r"[a-z0-9]+", (text or "").lower())
    return [t for t in raw if t not in _STOP_WORDS and not t.isdigit() and len(t) > 1]


def _tok_eq(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) >= 3 and len(b) >= 3 and (a.startswith(b) or b.startswith(a)):
        return True
    return len(a) >= 4 and len(b) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8


def name_similarity(a: str | None, b: str | None) -> float:
    """0.0–1.0 similarity between a supplier name and a bank description."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    hits = sum(1 for t in ta if any(_tok_eq(t, u) for u in tb))
    if hits:
        return round(min(hits / min(len(ta), len(tb)), 1.0), 3)
    # No shared word: only a faint hint from overall spelling (capped well below the fuzzy threshold).
    return round(SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio() * 0.4, 3)


def reference_hit(line: LineView, txn: TxnView) -> bool:
    ref = norm_ref(txn.reference_no)
    if len(ref) < 4:
        return False
    line_ref = norm_ref(line.reference)
    if line_ref and line_ref == ref:
        return True
    # Substring in the free-text description only when the reference is distinctive (has letters).
    if len(ref) >= 5 and re.search(r"[A-Z]", ref) and re.search(r"\d", ref):
        return ref in norm_ref(line.description) or (bool(line_ref) and ref in line_ref)
    return False


def day_gap(line: LineView, txn: TxnView) -> int | None:
    return (line.date - txn.date).days if txn.date else None


def in_window(line: LineView, txn: TxnView) -> bool:
    gap = day_gap(line, txn)
    return gap is None or -WINDOW_BEFORE_DAYS <= gap <= WINDOW_AFTER_DAYS


def rm(sen: int) -> str:
    return f"RM {sen / 100:,.2f}"


def _day_phrase(gap: int | None) -> str:
    if gap is None:
        return ""
    if gap == 0:
        return " on the same day"
    n = abs(gap)
    return f" {n} day{'s' if n != 1 else ''} {'after' if gap > 0 else 'before'} the document"


# ------------------------------------------------------------------------------ tiers


def match_line(line: LineView, txns: Sequence[TxnView]) -> Match | None:
    """Deterministic single-line match. ``None`` means "leave it to the reasoner / create a record"."""
    pool = [t for t in txns if t.direction == line.direction and t.type not in ("quotation", "adjustment")]

    # 1 · reference
    hits = [t for t in pool if reference_hit(line, t)]
    if hits:
        hits.sort(key=lambda t: (t.is_duplicate, abs(t.amount_sen - line.amount_sen), t.id))
        best = hits[0]
        return Match(
            best.id, "reference", 0.98, f"Same reference {best.reference_no} on the bank line", (line.id,)
        )

    # 2 · exact amount within the payment window
    exact = [t for t in pool if t.amount_sen == line.amount_sen and in_window(line, t)]
    if exact:
        scored = sorted(
            ((name_similarity(t.counterparty, line.description), t) for t in exact),
            key=lambda p: (-p[0], p[1].is_duplicate, p[1].id),
        )
        top_sim, top = scored[0]
        runner_sim = scored[1][0] if len(scored) > 1 else -1.0
        gap = day_gap(line, top)
        unique = len(scored) == 1
        clear_winner = len(scored) > 1 and top_sim >= FUZZY_MIN_NAME and top_sim - runner_sim >= 0.25
        weak_ok = gap is None or -2 <= gap <= 7  # no name evidence: only trust a payment right after the document
        if (unique and (top_sim >= 0.4 or weak_ok)) or clear_winner:
            conf = 0.9 if top_sim >= FUZZY_MIN_NAME else 0.75
            who = f" and the name looks right ({top.counterparty})" if top_sim >= FUZZY_MIN_NAME else ""
            return Match(
                top.id,
                "amount_date",
                conf,
                f"Exact amount {rm(line.amount_sen)}{_day_phrase(gap)}{who}",
                (line.id,),
            )
        # several equally plausible candidates → ambiguous, let the reasoner look

    # 3 · same name, amount close
    close: list[tuple[float, TxnView]] = []
    for t in pool:
        if not in_window(line, t) or t.amount_sen <= 0:
            continue
        sim = name_similarity(t.counterparty, line.description)
        if sim >= 0.8 and abs(t.amount_sen - line.amount_sen) <= t.amount_sen * NAME_AMOUNT_PCT:
            close.append((sim, t))
    if close:
        close.sort(key=lambda p: (-p[0], abs(p[1].amount_sen - line.amount_sen), p[1].is_duplicate, p[1].id))
        if len(close) == 1 or close[0][0] - close[1][0] >= 0.15:
            sim, best = close[0]
            return Match(
                best.id,
                "name",
                round(0.55 + 0.25 * sim, 2),
                f"Name looks the same ({best.counterparty}) and the amount is close "
                f"({rm(line.amount_sen)} vs {rm(best.amount_sen)})",
                (line.id,),
            )
    return None


# ------------------------------------------------------------------------------ reasoner helpers


def fuzzy_match(line: LineView, txns: Sequence[TxnView]) -> Match | None:
    """Looser deterministic match used by the fake reasoner (and shown as hints to the LLM)."""
    best: tuple[float, TxnView] | None = None
    runner = 0.0
    for t in txns:
        if t.direction != line.direction or t.type in ("quotation", "adjustment") or t.amount_sen <= 0:
            continue
        sim = name_similarity(t.counterparty, line.description)
        if sim < FUZZY_MIN_NAME:
            continue
        if abs(t.amount_sen - line.amount_sen) > max(t.amount_sen * 0.02, AMOUNT_TOLERANCE_SEN):
            continue
        if best is None or sim > best[0]:
            runner = best[0] if best else 0.0
            best = (sim, t)
        elif sim > runner:
            runner = sim
    if best is None or (runner and best[0] - runner < 0.1):
        return None
    sim, txn = best
    return Match(
        txn.id,
        "fuzzy",
        round(0.5 + 0.3 * sim, 2),
        f"The bank text looks like {txn.counterparty} and {rm(line.amount_sen)} is almost the same as "
        f"{rm(txn.amount_sen)}",
        (line.id,),
    )


def find_split(lines: Sequence[LineView], txns: Sequence[TxnView]) -> list[Match]:
    """Two or three bank lines to the same supplier that add up to one document total."""
    matches: list[Match] = []
    used: set[int] = set()
    for txn in sorted(txns, key=lambda t: (-t.amount_sen, t.id)):
        if txn.type in ("quotation", "adjustment") or txn.amount_sen <= 0:
            continue
        pool = [
            ln
            for ln in lines
            if ln.id not in used
            and ln.direction == txn.direction
            and ln.amount_sen < txn.amount_sen
            and in_window(ln, txn)
            and name_similarity(txn.counterparty, ln.description) >= FUZZY_MIN_NAME
        ]
        for size in range(2, SPLIT_MAX_PARTS + 1):
            hit = next(
                (
                    combo
                    for combo in combinations(pool, size)
                    if abs(sum(c.amount_sen for c in combo) - txn.amount_sen) <= AMOUNT_TOLERANCE_SEN
                ),
                None,
            )
            if hit:
                ids = tuple(c.id for c in hit)
                used.update(ids)
                parts = " + ".join(rm(c.amount_sen) for c in hit)
                matches.append(
                    Match(txn.id, "split", 0.8, f"Paid in {size} parts: {parts} = {rm(txn.amount_sen)}", ids)
                )
                break
    return matches
