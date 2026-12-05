"""Deterministic matching tiers, name similarity, fuzzy and split helpers (pure)."""

from __future__ import annotations

from datetime import date

from backend.services import matcher
from backend.services.matcher import LineView, TxnView


def line(id: int, desc: str, amount: int, day: date = date(2026, 11, 25), ref: str | None = None, direction: str = "out") -> LineView:
    return LineView(id, day, desc, ref, amount, direction)


def txn(
    id: int,
    name: str | None,
    amount: int,
    day: date | None = date(2026, 11, 24),
    ref: str | None = None,
    direction: str = "out",
    type: str = "bill",
    dup: bool = False,
) -> TxnView:
    return TxnView(id, f"SA-{id:04d}", name, ref, day, amount, direction, type, True, "email", dup)


def test_reference_beats_everything_even_with_a_different_amount() -> None:
    txns = [txn(1, "Ayam Segar", 142_000, ref="INV-552"), txn(2, "Someone Else", 140_000)]
    m = matcher.match_line(line(10, "DuitNow to AYAM SEGAR ENTERPRISE", 140_000, ref="INV552"), txns)
    assert (m.txn_id, m.method, m.confidence) == (1, "reference", 0.98)


def test_reference_found_inside_description_when_distinctive() -> None:
    txns = [txn(1, "Syarikat Maju", 98_000, ref="INV-298")]
    m = matcher.match_line(line(10, "IBG payment INV298 SYT MAJU", 98_000), txns)
    assert m and m.method == "reference"


def test_short_numeric_receipt_refs_do_not_match_by_substring() -> None:
    txns = [txn(1, "Petronas", 8_640, ref="22-918")]
    # '22918' would appear inside '1229181', but it has no letters so it must not count as a reference hit
    assert not matcher.reference_hit(line(10, "POS 1229181 shop", 99), txns[0])


def test_duplicate_flagged_candidate_loses_a_reference_tie() -> None:
    txns = [txn(1, "Syarikat Maju", 388_000, ref="INV-204", dup=True), txn(2, "Syarikat Maju", 388_000, ref="INV-204")]
    m = matcher.match_line(line(10, "IBG INV-204", 388_000, ref="INV-204"), txns)
    assert m.txn_id == 2


def test_exact_amount_in_window_unique() -> None:
    txns = [txn(1, "Unifi Business", 24_900, day=date(2026, 11, 20))]
    m = matcher.match_line(line(10, "FPX Unifi Business monthly", 24_900, day=date(2026, 11, 23)), txns)
    assert (m.txn_id, m.method, m.confidence) == (1, "amount_date", 0.9)
    assert "3 days after" in m.reason


def test_exact_amount_outside_window_or_wrong_direction_is_not_matched() -> None:
    old = [txn(1, "Unifi", 24_900, day=date(2026, 8, 1))]
    assert matcher.match_line(line(10, "Unifi", 24_900), old) is None
    inflow = [txn(1, "Unifi", 24_900, direction="in")]
    assert matcher.match_line(line(10, "Unifi", 24_900), inflow) is None


def test_unrelated_exact_amount_far_after_is_a_weak_match_only_when_close_in_time() -> None:
    far = [txn(1, "Totally Different Co", 5_000, day=date(2026, 11, 1))]
    assert matcher.match_line(line(10, "debit card 5521", 5_000, day=date(2026, 11, 25)), far) is None
    near = [txn(1, "Totally Different Co", 5_000, day=date(2026, 11, 24))]
    m = matcher.match_line(line(10, "debit card 5521", 5_000), near)
    assert m and m.confidence == 0.75  # same amount, close in time, but the name says nothing


def test_equal_amounts_resolved_by_name_else_left_ambiguous() -> None:
    both = [txn(1, "Ayam Segar", 50_000), txn(2, "Syarikat Maju", 50_000)]
    assert matcher.match_line(line(10, "DuitNow to Ayam Segar", 50_000), both).txn_id == 1
    assert matcher.match_line(line(10, "DuitNow transfer", 50_000), both) is None  # truly ambiguous → reasoner


def test_name_tier_same_supplier_amount_close() -> None:
    txns = [txn(1, "ChefPro Kitchen Supplies", 265_000)]
    m = matcher.match_line(line(10, "IBG ChefPro Kitchen", 264_000), txns)
    assert m and m.method == "name" and "close" in m.reason
    assert matcher.match_line(line(10, "IBG ChefPro Kitchen", 200_000), txns) is None  # >15% apart


def test_quotations_are_never_bank_match_candidates() -> None:
    txns = [txn(1, "Ayam Segar", 120_000, type="quotation", ref="PO-118")]
    assert matcher.match_line(line(10, "Ayam Segar PO118", 120_000), txns) is None


def test_name_similarity() -> None:
    sim = matcher.name_similarity
    assert sim("Ayam Segar", "DuitNow to AYAM SEGAR ENTERPRISE") == 1.0
    assert sim("Syarikat Maju", "SYT MAJU TRDG SDN BHD") == 1.0  # abbreviations + stop words
    assert sim("Kedai Kopi Jaya", "Kedai Kopi Maju") == 0.5
    assert sim("Ayam Segar", "Lim Chong Hardware") < 0.2  # no shared word: only a faint spelling hint
    assert sim(None, "x") == 0.0 and sim("", "") == 0.0


def test_fuzzy_match_needs_close_amount_and_a_clear_winner() -> None:
    txns = [txn(1, "Kedai Kopi Jaya", 100_000), txn(2, "Kedai Kopi Maju", 100_000)]
    # tied names → not clear enough
    assert matcher.fuzzy_match(line(10, "Kopi payment", 100_000), txns) is None
    only = [txn(1, "Sri Murni Packaging", 110_000)]
    m = matcher.fuzzy_match(line(10, "TRF SRI MURNI PKG", 109_000), only)
    assert m and m.method == "fuzzy" and m.txn_id == 1
    assert matcher.fuzzy_match(line(10, "TRF SRI MURNI PKG", 90_000), only) is None  # amount too far


def test_split_payment_two_and_three_parts() -> None:
    inv = [txn(1, "Sejuk Aircond Services", 238_000)]
    two = [line(10, "DuitNow Sejuk Aircond", 100_000), line(11, "DuitNow Sejuk Aircond balance", 138_000)]
    m = matcher.find_split(two, inv)
    assert len(m) == 1 and m[0].method == "split" and set(m[0].line_ids) == {10, 11}
    three = [line(10, "Sejuk Aircond", 80_000), line(11, "Sejuk Aircond", 80_000), line(12, "Sejuk Aircond", 78_000)]
    assert set(matcher.find_split(three, inv)[0].line_ids) == {10, 11, 12}
    wrong = [line(10, "Sejuk Aircond", 100_000), line(11, "Sejuk Aircond", 100_000)]
    assert matcher.find_split(wrong, inv) == []
    other_supplier = [line(10, "Lim Chong", 100_000), line(11, "Lim Chong", 138_000)]
    assert matcher.find_split(other_supplier, inv) == []
