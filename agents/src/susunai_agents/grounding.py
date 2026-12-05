"""Grounding checks for model-written text (Slice 6b).

A model may only state an RM amount or a calendar date that it was *given*: either a computed fact (the invoice
amount, the due date …) or a company-knowledge snippet that is cited with the result. :func:`ungrounded` lists the
figures in a draft that come from neither, and the verifiers fall back to their deterministic template when it
isn't empty. Days-of-month on their own ("on the 15th") and percentages are not checked.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_RM = re.compile(r"(?:\bRM|\bMYR)\s?(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s?(?:ringgit\b)", re.IGNORECASE)
_MONTHS = {
    **dict.fromkeys(("jan", "january", "januari"), 1),
    **dict.fromkeys(("feb", "february", "februari"), 2),
    **dict.fromkeys(("mar", "march", "mac"), 3),
    **dict.fromkeys(("apr", "april"), 4),
    **dict.fromkeys(("may", "mei"), 5),
    **dict.fromkeys(("jun", "june"), 6),
    **dict.fromkeys(("jul", "july", "julai"), 7),
    **dict.fromkeys(("aug", "august", "ogo", "ogos"), 8),
    **dict.fromkeys(("sep", "sept", "september"), 9),
    **dict.fromkeys(("oct", "october", "okt", "oktober"), 10),
    **dict.fromkeys(("nov", "november"), 11),
    **dict.fromkeys(("dec", "december", "dis", "disember"), 12),
}
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]{3,9})\b")
_MONTH_DAY = re.compile(r"\b([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?\b")
_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(?:\d{4}|\d{2}))?\b")
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def amounts(text: str) -> set[int]:
    """Every RM amount in ``text``, in sen ("RM 1,250" → 125000)."""
    out: set[int] = set()
    for a, b in _RM.findall(text or ""):
        raw = (a or b).replace(",", "")
        whole, _, frac = raw.partition(".")
        if whole.isdigit():
            out.add(int(whole) * 100 + (int((frac + "00")[:2]) if frac else 0))
    return out


def _valid(day: int, month: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= 31


def dates(text: str) -> set[tuple[int, int]]:
    """Every calendar date in ``text`` as (day, month): "26 Nov", "Nov 26", "26/11/2026", "2026-11-26", "26 Dis"."""
    t = text or ""
    out: set[tuple[int, int]] = set()
    for d, m in _DAY_MONTH.findall(t):
        month = _MONTHS.get(m.lower())
        if month and _valid(int(d), month):
            out.add((int(d), month))
    for m, d in _MONTH_DAY.findall(t):
        month = _MONTHS.get(m.lower())
        if month and _valid(int(d), month):
            out.add((int(d), month))
    for d, m in _SLASH.findall(t):
        if _valid(int(d), int(m)):
            out.add((int(d), int(m)))
    for _y, m, d in _ISO.findall(t):
        if _valid(int(d), int(m)):
            out.add((int(d), int(m)))
    return out


def _variants(sen: int) -> set[int]:
    return {sen, ((sen + 50) // 100) * 100, (sen // 100) * 100}


def ungrounded(text: str, sources: Iterable[str], *, allowed_sen: Iterable[int] = ()) -> list[str]:
    """Figures in ``text`` that no source states. ``allowed_sen`` adds computed amounts given as integers."""
    src = "\n".join(s for s in sources if s)
    ok_sen: set[int] = set()
    for sen in [*amounts(src), *allowed_sen]:
        ok_sen |= _variants(int(sen))
    ok_dates = dates(src)
    bad: list[str] = []
    for sen in sorted(amounts(text)):
        if not (_variants(sen) & ok_sen):
            bad.append(f"RM {sen / 100:,.2f}")
    for d, m in sorted(dates(text)):
        if (d, m) not in ok_dates:
            bad.append(f"{d}/{m}")
    return bad
