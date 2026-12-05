"""Malaysian bank CSV parser: day-first dates, DR/CR styles, RM formatting, refs, balances, bad files."""

from __future__ import annotations

from datetime import date, time

import pytest

from backend.services.bank import fingerprints
from backend.services.bank_csv import (
    StatementError,
    extract_reference,
    parse_day_first_date,
    parse_money,
    parse_statement,
    parse_time,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("25/11/2026", date(2026, 11, 25)),
        ("25-11-2026", date(2026, 11, 25)),
        ("25.11.2026", date(2026, 11, 25)),
        ("25/11/26", date(2026, 11, 25)),
        ("5/1/2026", date(2026, 1, 5)),  # day first: 5 January, not May 1
        ("01/02/2026", date(2026, 2, 1)),  # day first: 1 February
        ("25-Nov-2026", date(2026, 11, 25)),
        ("25 Nov 2026", date(2026, 11, 25)),
        ("25 November 2026", date(2026, 11, 25)),
        ("25-NOV-26", date(2026, 11, 25)),
        ("25 Dis 2026", date(2026, 12, 25)),  # Bahasa Malaysia month
        ("1 Mac 2026", date(2026, 3, 1)),
        ("2026-11-25", date(2026, 11, 25)),
        ("25/11/2026 11:05", date(2026, 11, 25)),
    ],
)
def test_day_first_dates(raw: str, expected: date) -> None:
    assert parse_day_first_date(raw) == expected


@pytest.mark.parametrize("raw", ["", "11/25/2026", "31/02/2026", "tomorrow", "25 Foo 2026", "32/01/2026"])
def test_bad_dates_rejected(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_day_first_date(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,420.00", (142_000, None)),
        ("RM 1,420.00", (142_000, None)),
        ("RM1420", (142_000, None)),
        ("MYR 12.5", (1_250, None)),
        ("-86.40", (-8_640, None)),
        ("(220.50)", (-22_050, None)),
        ("1,250.00-", (-125_000, None)),
        ("1,420.00 DR", (142_000, "out")),
        ("3,210.55CR", (321_055, "in")),
        ("+500.00", (50_000, None)),
        ("0.07", (7, None)),
    ],
)
def test_money_formats_are_exact_integer_sen(raw: str, expected: tuple[int, str | None]) -> None:
    assert parse_money(raw) == expected


def test_money_blank_and_garbage() -> None:
    assert parse_money("") is None and parse_money("  ") is None and parse_money("-") is None
    with pytest.raises(ValueError, match="couldn't read the amount"):
        parse_money("twelve")
    with pytest.raises(ValueError):
        parse_money("1.234.56")


def test_times() -> None:
    assert parse_time("11:05") == time(11, 5)
    assert parse_time("3:41 PM") == time(15, 41)
    assert parse_time("12:10 AM") == time(0, 10)
    assert parse_time("nope") is None and parse_time("") is None


def test_references_from_descriptions() -> None:
    assert extract_reference("DuitNow to Ayam Segar DN20261125-4471") == "DN20261125-4471"
    assert extract_reference("IBG payment Syarikat Maju INV-298") == "INV-298"
    assert extract_reference("TRF CP 7781 ref: ABC123XYZ") is not None
    assert extract_reference("Cash deposit daily sales") is None


DEBIT_CREDIT = (
    "Account Name,Kopi & Co Sdn Bhd\n"
    "Account Number,5123 4567 8901\n"
    "\n"
    "Tarikh,Keterangan,Debit,Credit,Baki\n"
    "25/11/2026,DuitNow to Ayam Segar INV-552,\"1,420.00\",,\"10,000.00\"\n"
    "26/11/2026,GrabFood payout,,\"3,210.55\",\"13,210.55\"\n"
    "Closing Balance,,,,\"13,210.55\"\n"
).encode()


def test_debit_credit_columns_with_preamble_and_footer() -> None:
    st = parse_statement(DEBIT_CREDIT)
    assert st.account_name == "Kopi & Co Sdn Bhd"
    assert [(ln.date, ln.amount_sen, ln.direction, ln.balance_sen) for ln in st.lines] == [
        (date(2026, 11, 25), 142_000, "out", 1_000_000),
        (date(2026, 11, 26), 321_055, "in", 1_321_055),
    ]
    assert st.lines[0].reference == "INV-552"  # pulled from the description
    assert st.skipped_rows == 1  # the Closing Balance footer
    assert (st.period_start, st.period_end) == (date(2026, 11, 25), date(2026, 11, 26))


def test_signed_amount_column_and_reference_column() -> None:
    raw = b"Date,Description,Reference,Amount\n25-Nov-2026,Petronas,22-918,-86.40\n26-Nov-2026,Customer,DN20261126-8812,\"+1,250.00\"\n"
    lines = parse_statement(raw).lines
    assert [(ln.amount_sen, ln.direction, ln.reference) for ln in lines] == [
        (8_640, "out", "22-918"),
        (125_000, "in", "DN20261126-8812"),
    ]


def test_dr_cr_suffix_and_indicator_column() -> None:
    suffix = b"Date,Description,Amount\n25/11/2026,Rent,\"2,500.00 DR\"\n26/11/2026,Sales,\"900.00 CR\"\n"
    assert [(ln.amount_sen, ln.direction) for ln in parse_statement(suffix).lines] == [(250_000, "out"), (90_000, "in")]
    indicator = b"Date,Description,Amount,DR/CR\n25/11/2026,Rent,2500.00,DR\n26/11/2026,Sales,900.00,CR\n"
    assert [(ln.amount_sen, ln.direction) for ln in parse_statement(indicator).lines] == [(250_000, "out"), (90_000, "in")]


def test_parentheses_and_trailing_minus_are_money_out() -> None:
    raw = b"Date,Description,Amount\n25/11/2026,A,(220.50)\n26/11/2026,B,300.00-\n27/11/2026,C,45.10\n"
    assert [ln.direction for ln in parse_statement(raw).lines] == ["out", "out", "in"]


def test_semicolon_delimiter_bom_and_negative_balance() -> None:
    raw = "\ufeffDate;Description;Debit;Credit;Balance\n25/11/2026;Rent;2.500,00;;100.00 DR\n".encode("utf-8")
    # European-looking numbers aren't Malaysian format → rejected with a clear message rather than misread
    with pytest.raises(StatementError, match="couldn't read the amount"):
        parse_statement(raw)
    ok = "\ufeffDate;Description;Debit;Credit;Balance\n25/11/2026;Rent;2500.00;;100.00 DR\n".encode("utf-8")
    line = parse_statement(ok).lines[0]
    assert (line.amount_sen, line.balance_sen) == (250_000, -10_000)  # overdrawn


def test_windows_1252_text_is_decoded() -> None:
    raw = "Date,Description,Debit,Credit\n25/11/2026,Café Kopi – Ali,12.00,\n".encode("cp1252")
    assert "Café" in parse_statement(raw).lines[0].description


def test_time_column_is_parsed() -> None:
    raw = b"Date,Time,Description,Debit,Credit\n25/11/2026,11:05,Ayam Segar,1420.00,\n"
    assert parse_statement(raw).lines[0].time == time(11, 5)


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"", "empty"),
        (b"   \n", "empty"),
        (b"%PDF-1.4 binary", "PDF"),
        (b"PK\x03\x04excel", "Excel"),
        (b"\x00\x01\x02binary", "isn't a text CSV"),
        (b"Name,Colour\nAli,Red\n", "column headers"),
        (b"Date,Description,Debit,Credit\n", "No transactions"),
    ],
)
def test_bad_files_give_clear_errors(raw: bytes, message: str) -> None:
    with pytest.raises(StatementError, match=message):
        parse_statement(raw)


def test_row_errors_name_the_row_and_import_nothing() -> None:
    raw = b"Date,Description,Debit,Credit\n25/11/2026,OK,1.00,\n31/02/2026,Bad date,1.00,\n26/11/2026,Bad amount,abc,\n27/11/2026,Both,5.00,5.00\n"
    with pytest.raises(StatementError) as exc:
        parse_statement(raw)
    msg = str(exc.value)
    assert "3 row(s)" in msg and "Row 3" in msg and "Row 4" in msg and "Row 5" in msg and "Nothing was imported" in msg


def test_future_dates_warn_about_day_first() -> None:
    raw = b"Date,Description,Debit,Credit\n01/01/2099,Odd,1.00,\n"
    assert "day-first" in parse_statement(raw).warnings[0]


def test_fingerprints_distinguish_identical_lines_but_are_stable() -> None:
    raw = b"Date,Description,Debit,Credit\n25/11/2026,Toll,5.00,\n25/11/2026,Toll,5.00,\n25/11/2026,Toll,6.00,\n"
    a = fingerprints(parse_statement(raw).lines)
    b = fingerprints(parse_statement(raw).lines)
    assert a == b and len(set(a)) == 3
