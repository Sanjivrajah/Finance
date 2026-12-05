"""Slice 4 · Treasury Sentinel: forecast maths (integer sen, Kuala Lumpur day boundaries, month-end commitments),
payment-habit weighting, lowest point / shortfall / cause, fix selection, ``include_fixes``, commitments CRUD,
"Send both reminders" staying Amber with the 8s Undo, the Heads up (once per dip) and Mission Control numbers.

The demo day is frozen at Wednesday 2 Dec 2026, 10:00 in Kuala Lumpur — payroll (the 4th) is on Friday.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select

from backend.core.clock import FrozenClock, set_clock
from backend.models import Approval, AuditEvent, FollowUp
from backend.services import chaser as chaser_svc
from backend.services import treasury as t

pytestmark = pytest.mark.usefixtures("engine")  # Slice 6c parity gate: python and langgraph engines

KL = ZoneInfo("Asia/Kuala_Lumpur")
DEMO_NOW = datetime(2026, 12, 2, 10, 0, tzinfo=KL)
TODAY = date(2026, 12, 2)


# --------------------------------------------------------------------------------------- pure maths (no DB)


def _inputs(
    *,
    today: date = TODAY,
    cash: int = 5_000_000,
    daily_sales: int = 0,
    ar: list[t.ArItem] | None = None,
    bills: list[t.Bill] | None = None,
    commitments: list[t.CommitmentSpec] | None = None,
    buffer: int = 3_000_000,
) -> t.Inputs:
    as_of = today - timedelta(days=1)
    account = t.Account("Kopi & Co Sdn Bhd · Maybank Business 5123 4567 8901", "Maybank Business ···8901", cash, as_of, 10)
    return t.Inputs(
        today=today,
        buffer_sen=buffer,
        cash=t.CashPosition(cash_sen=cash, as_of=as_of, accounts=[account], eod={as_of: cash}, known=True),
        sales=t.SalesRate(daily_sales, daily_sales * 14, 14, today - timedelta(days=14), as_of, 5, ["Cash"]),
        ar=ar or [],
        bills=bills or [],
        commitments=commitments or [],
    )


def _payroll(amount: int = 2_800_000, day: int = 4, cid: int = 1, name: str = "Payroll") -> t.CommitmentSpec:
    return t.CommitmentSpec(id=cid, name=name, direction="out", amount_sen=amount, due_day=day, category="payroll", note="9 staff")


def _owed(fid: int, amount: int, *, due_days_ago: int = 10, avg: int | None = 0, sample: int = 5, disputed: bool = False,
          name: str | None = None, today: date = TODAY) -> t.ArItem:  # fmt: skip
    fu = FollowUp(id=fid, transaction_id=None, status="handling")
    return t.ar_item(today=today, amount_sen=amount, due=today - timedelta(days=due_days_ago), avg=avg, sample=sample,
                     counterparty=name or f"Customer {fid}", ref=f"INV-{1000 + fid}", follow_up=fu, disputed=disputed)  # fmt: skip


def test_month_end_commitment_days() -> None:
    assert t.occurrences(31, date(2027, 1, 15), date(2027, 4, 30)) == [date(2027, 1, 31), date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)]
    assert t.occurrences(30, date(2028, 2, 1), date(2028, 2, 29)) == [date(2028, 2, 29)]  # leap year
    assert t.occurrences(1, date(2026, 12, 3), date(2027, 1, 1)) == [date(2027, 1, 1)]  # inclusive end, rolls the year
    assert t.occurrences(4, date(2026, 12, 3), date(2026, 12, 3)) == []
    # payroll on the 31st lands on 28 Feb in the forecast
    fc = t.build(_inputs(today=date(2027, 2, 20), commitments=[_payroll(day=31)]), 14)
    drop = [p for p in fc.projected if any(f.kind == "commitment" for f in p.flows)]
    assert [p.on for p in drop] == [date(2027, 2, 28)] and drop[0].balance_sen == 2_200_000


def test_kuala_lumpur_day_boundary() -> None:
    # 00:30 in KL on 2 Dec is still 1 Dec in UTC — "today" is the KL date
    assert chaser_svc.kl_date(datetime(2026, 12, 1, 16, 30, tzinfo=timezone.utc)) == date(2026, 12, 2)
    assert chaser_svc.kl_date(datetime(2026, 12, 1, 15, 59, tzinfo=timezone.utc)) == date(2026, 12, 1)


def test_forecast_is_integer_sen_and_starts_tomorrow() -> None:
    inp = _inputs(cash=5_000_001, daily_sales=33_333, commitments=[_payroll()])
    fc = t.build(inp, 14)
    assert fc.today_point.on == TODAY and fc.today_point.balance_sen == 5_000_001 and fc.today_point.kind == "today"
    assert [p.on for p in fc.projected][:2] == [date(2026, 12, 3), date(2026, 12, 4)] and len(fc.projected) == 14
    assert all(isinstance(p.balance_sen, int) and isinstance(p.with_fixes_sen, int) for p in fc.projected)
    assert fc.projected[0].balance_sen == 5_000_001 + 33_333
    assert fc.projected[1].balance_sen == 5_000_001 + 2 * 33_333 - 2_800_000  # payroll on Friday 4 Dec
    assert (fc.low.on, fc.low.balance_sen) == (date(2026, 12, 4), 2_266_667)
    assert fc.shortfall_sen == 733_333 and fc.below_buffer
    assert fc.cause is not None and (fc.cause.label, fc.cause.on) == ("Payroll", date(2026, 12, 4))
    assert t.headline(fc) == "Payroll on Friday will leave you RM 7,333 short of your safety buffer."
    assert t.low_label(fc) == "4 Dec · after payroll"
    assert t.rm_whole(2_462_856) == "RM 24,629" and t.rm_whole(537_144) == "RM 5,371" and t.rm_whole(-150) == "-RM 2"


def test_habit_weighting_never_before_tomorrow() -> None:
    on_time_overdue = _owed(1, 420_000, due_days_ago=11, avg=0)
    assert (on_time_overdue.state, on_time_overdue.expected, on_time_overdue.days_late) == ("late", None, 11)  # later than usual
    late_payer = _owed(2, 310_000, due_days_ago=4, avg=9)
    assert (late_payer.state, late_payer.expected) == ("on_track", date(2026, 12, 7))  # due 28 Nov + 9 days
    usual_today = _owed(3, 100_000, due_days_ago=3, avg=3)
    assert (usual_today.state, usual_today.expected) == ("on_track", date(2026, 12, 3))  # never before tomorrow
    not_due = t.ar_item(today=TODAY, amount_sen=50_000, due=TODAY + timedelta(days=5), avg=2, sample=3, counterparty="X", ref="INV-9")
    assert (not_due.state, not_due.expected, not_due.chaseable) == ("not_due", date(2026, 12, 9), False)
    no_history = t.ar_item(today=TODAY, amount_sen=50_000, due=TODAY, avg=None, sample=0, counterparty="Y", ref="INV-8")
    assert (no_history.expected, no_history.habit_label) == (date(2026, 12, 3), "No payment history yet")
    # the forecast counts the on-track invoice on its habit date, and not the one already later than usual
    fc = t.build(_inputs(ar=[on_time_overdue, late_payer]), 14)
    invoices = [(f.on, f.amount_sen) for f in fc.baseline_flows if f.kind == "invoice"]
    assert invoices == [(date(2026, 12, 7), 310_000)]


def test_bills_without_a_due_date_use_seven_day_terms() -> None:
    bill = t.Bill(1, "SA-0407", "ChefPro", "CP-7781", 265_000, expected=date(2026, 12, 4), assumed_terms=True, approval_status="needs_approval")
    fc = t.build(_inputs(bills=[bill]), 14)
    assert [(f.on, f.amount_sen, f.kind) for f in fc.baseline_flows] == [(date(2026, 12, 4), -265_000, "bill")]


def test_smallest_set_of_fixes_closes_the_gap() -> None:
    a, b = _owed(1, 400_000, name="A"), _owed(2, 300_000, name="B")
    disputed = _owed(3, 900_000, name="Disputed", disputed=True)
    inp = _inputs(cash=5_300_000, commitments=[_payroll()], ar=[a, b, disputed])  # low 2,500,000 → 500,000 short
    fc = t.build(inp, 14)
    assert fc.shortfall_sen == 500_000
    assert sorted(fc.suggested) == [1, 2] and fc.suggested_closes_gap  # neither alone is enough; the disputed one isn't suggested
    assert fc.selected == fc.suggested and fc.low_with_fixes.with_fixes_sen == 3_200_000
    # one invoice that closes it beats two; between two singles the smaller amount wins
    big, bigger = _owed(4, 600_000, name="C"), _owed(5, 700_000, name="D")
    fc2 = t.build(_inputs(cash=5_300_000, commitments=[_payroll()], ar=[a, b, big, bigger]), 14)
    assert fc2.suggested == [4]
    # an invoice counted after the dip helps by arriving earlier
    on_track = _owed(6, 600_000, due_days_ago=2, avg=9, name="Late payer")  # usually pays on 9 Dec
    fc3 = t.build(_inputs(cash=5_300_000, commitments=[_payroll()], ar=[on_track]), 14)
    assert fc3.suggested == [6] and fc3.low.balance_sen == 2_500_000 and fc3.low_with_fixes.with_fixes_sen == 3_100_000
    # nothing can close it: suggest everything chaseable, and say so
    fc4 = t.build(_inputs(cash=4_000_000, commitments=[_payroll()], ar=[a, b, disputed]), 14)
    assert sorted(fc4.suggested) == [1, 2] and fc4.suggested_closes_gap is False
    assert "still be RM" in t.fix_line(fc4)


def test_include_fixes_selection() -> None:
    a, b = _owed(1, 400_000), _owed(2, 300_000)
    inp = _inputs(cash=5_300_000, commitments=[_payroll()], ar=[a, b])
    none = t.build(inp, 14, [])
    assert none.selected == [] and none.low_with_fixes.with_fixes_sen == none.low.balance_sen == 2_500_000
    one = t.build(inp, 14, [1])
    assert one.selected == [1] and one.low_with_fixes.with_fixes_sen == 2_900_000 and one.shortfall_with_fixes_sen == 100_000
    assert t.build(inp, 14, [2, 1, 2]).selected == [2, 1]
    with pytest.raises(t.TreasuryError, match="isn't an open overdue"):
        t.build(inp, 14, [99])
    with pytest.raises(t.TreasuryError, match="days must be"):
        t.build(inp, 45)


def test_no_shortfall_reads_as_all_clear() -> None:
    fc = t.build(_inputs(cash=9_000_000, commitments=[_payroll()]), 30)
    assert not fc.below_buffer and fc.suggested == [] and fc.suggested_closes_gap
    assert t.headline(fc) == "You stay above your RM 30,000 safety buffer for the next 30 days."
    assert t.template_explanation(fc).startswith("Your cash stays above your RM 30,000.00 safety buffer")
    assert t.heads_up_signature(fc) == "clear"


# --------------------------------------------------------------------------------------- the seeded demo day (DB)



@pytest.fixture
async def day(migrated_db: None):
    """Seed Kopi & Co as of Wednesday 2 Dec 2026, 10:00 KL (the clock stays frozen for the test)."""
    from backend.db import get_session_factory
    from backend.seed import reset_demo

    clk = FrozenClock(DEMO_NOW.astimezone(timezone.utc))
    set_clock(clk)
    async with get_session_factory()() as s:
        await reset_demo(s)
    yield clk
    set_clock(None)


@pytest.fixture
async def api(day):
    from backend.app import create_app
    from backend.receipt_capture import require_live_provider

    app = create_app()
    app.dependency_overrides[require_live_provider] = lambda: None
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
        yield c


def _session():
    from backend.db import get_session_factory

    return get_session_factory()()


async def _runway(api: httpx.AsyncClient, **params) -> dict:
    res = await api.get("/api/treasury/runway", params=params)
    assert res.status_code == 200, res.text
    return res.json()


def _cands(body: dict) -> dict[str, dict]:
    return {c["counterparty"]: c for c in body["fixes"]["candidates"]}


@pytest.mark.db
async def test_runway_matches_the_treasury_mockup(api: httpx.AsyncClient) -> None:
    r = await _runway(api)
    assert (r["days"], r["today"], r["as_of"], r["buffer_sen"]) == (30, "2026-12-02", "2026-12-01", 3_000_000)
    k = r["kpis"]
    assert (k["cash_today"]["amount_sen"], k["cash_today"]["sub"]) == (5_364_340, "Maybank Business ···8901")
    assert (k["lowest"]["amount_sen"], k["lowest"]["date"], k["lowest"]["sub"]) == (2_462_856, "2026-12-04", "4 Dec · after payroll")
    assert k["lowest"]["below_buffer"] and k["lowest"]["shortfall_sen"] == 537_144
    assert (k["buffer"]["amount_sen"], k["buffer"]["sub"]) == (3_000_000, "Set in Policy rules")
    assert (k["with_fixes"]["amount_sen"], k["with_fixes"]["above_buffer"], k["with_fixes"]["sub"]) == (3_192_856, True, "Above buffer")
    assert r["headline"] == "Payroll on Friday will leave you RM 5,371 short of your safety buffer."
    assert r["cause"]["label"] == "Payroll" and r["cause"]["amount_sen"] == 2_800_000

    # 7 confirmed days + today + 30 projected days; amber where the projection dips below the buffer
    bars = r["bars"]
    assert len(bars) == 38 and [b["kind"] for b in bars[:8]] == ["confirmed"] * 7 + ["today"]
    assert bars[0]["date"] == "2026-11-25" and bars[7]["balance_sen"] == 5_364_340
    assert bars[6]["balance_sen"] == 5_364_340  # 1 Dec: the last bank line's running balance
    below = [b["date"] for b in bars if b["kind"] == "projected" and b["below_buffer"]]
    assert below[0] == "2026-12-04" and all(b["with_fixes_sen"] >= b["balance_sen"] for b in bars)
    assert next(b for b in bars if b["date"] == "2026-12-04")["is_low"]
    assert [(m["date"], m["label"], m["causes_dip"]) for m in r["markers"]] == [
        ("2026-12-04", "Payroll", True), ("2026-12-15", "EPF / SOCSO", False), ("2027-01-01", "Shop rent", False),
    ]  # fmt: skip

    # every projected bar traces to its flows: yesterday's balance + sales + the day's items
    prev = 5_364_340
    for b in bars[8:]:
        assert b["balance_sen"] == prev + b["sales_sen"] + sum(f["amount_sen"] for f in b["flows"])
        prev = b["balance_sen"]
    assert r["sales"] == {"daily_sen": 81_758, "total_sen": 1_144_625, "days": 14, "lines": 5, "channels": ["Cash", "QR", "GrabFood"],
                          "from": "2026-11-18", "to": "2026-12-01"}  # fmt: skip

    ins = {row["key"]: row for row in r["breakdown"]["in"]["rows"]}
    assert ins["sales"]["amount_sen"] == 81_758 * 30 and "projected" in ins["sales"]["sub"]
    assert ins["invoices"]["amount_sen"] == 0 and ins["fixes"]["amount_sen"] == 730_000  # Apex moved into the fix
    outs = [(row["label"], row["amount_sen"], row["sub"]) for row in r["breakdown"]["out"]["rows"]]
    assert outs == [
        ("Payroll", 2_800_000, "9 staff · 4 Dec"),
        ("Shop rent", 650_000, "Unit 12, SS15 Courtyard · 1 Jan"),
        ("EPF / SOCSO", 418_000, "for 9 staff · 15 Dec"),
        ("Suppliers", 265_000, "ChefPro Kitchen Supplies · bills not paid yet"),
    ]
    assert r["breakdown"]["out"]["total_sen"] == 4_133_000
    assert r["explanation"]["by"] == "template" and "RM 5,371.44 below your RM 30,000.00 safety buffer" in r["explanation"]["text"]


@pytest.mark.db
async def test_fix_candidates_are_habit_weighted(api: httpx.AsyncClient) -> None:
    r = await _runway(api)
    c = _cands(r)
    assert list(c) == ["Kedai Maju", "Apex Trading", "Restoran Selera", "Cafe Bunga"]  # suggested first
    kedai, apex, selera, cafe = c["Kedai Maju"], c["Apex Trading"], c["Restoran Selera"], c["Cafe Bunga"]
    assert (kedai["state"], kedai["counted_on"], kedai["habit_label"], kedai["days_late"]) == ("late", None, "Usually pays on time", 11)
    assert kedai["counted_note"] == "Not counted: already later than Kedai Maju usually pays"
    assert (apex["state"], apex["counted_on"], apex["usual_date"]) == ("on_track", "2026-12-07", "2026-12-07")  # due 28 Nov + 9 days
    assert (selera["state"], cafe["disputed"], cafe["suggested"]) == ("late", True, False)
    assert r["fixes"]["suggested_ids"] == [kedai["follow_up_id"], apex["follow_up_id"]]
    assert r["fixes"]["suggested_total_sen"] == 730_000 and r["fixes"]["closes_gap"] and r["fixes"]["send_label"] == "Send both reminders"
    assert kedai["status_title"] == "Reminder ready" and kedai["approval_id"] is not None and apex["approval_id"] is None


@pytest.mark.db
async def test_include_fixes_and_horizons(api: httpx.AsyncClient) -> None:
    c = _cands(await _runway(api))
    kedai, apex = c["Kedai Maju"]["follow_up_id"], c["Apex Trading"]["follow_up_id"]
    none = await _runway(api, include_fixes="")
    assert none["fixes"]["selected_ids"] == [] and none["kpis"]["with_fixes"]["amount_sen"] == 2_462_856
    assert none["kpis"]["with_fixes"]["sub"] == "Pick invoices to collect below"
    only_kedai = await _runway(api, include_fixes=str(kedai))
    w = only_kedai["kpis"]["with_fixes"]
    assert (w["amount_sen"], w["above_buffer"], w["sub"]) == (2_882_856, False, "Still RM 1,171.44 short")
    both = await _runway(api, include_fixes=f"{kedai},{apex}")
    assert both["kpis"]["with_fixes"]["amount_sen"] == 3_192_856 and both["kpis"]["with_fixes"]["above_buffer"]
    assert both["explanation"] == only_kedai["explanation"]  # toggling never changes (or re-asks) the explanation
    assert (await api.get("/api/treasury/runway", params={"include_fixes": "99"})).status_code == 422
    assert (await api.get("/api/treasury/runway", params={"include_fixes": "3,abc"})).status_code == 422
    assert (await api.get("/api/treasury/runway", params={"days": 45})).status_code == 422

    short = await _runway(api, days=14)
    assert len(short["bars"]) == 7 + 1 + 14 and short["kpis"]["lowest"]["amount_sen"] == 2_462_856
    long = await _runway(api, days=60)
    assert long["kpis"]["lowest"]["date"] == "2027-01-04" and long["kpis"]["lowest"]["shortfall_sen"] == 1_560_646
    assert long["fixes"]["closes_gap"] is False and long["kpis"]["with_fixes"]["above_buffer"] is False
    assert [m["label"] for m in long["markers"]].count("Payroll") == 2


@pytest.mark.db
async def test_dashboard_heads_up_numbers(api: httpx.AsyncClient) -> None:
    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["available"] and hu["state"] == "shortfall"
    assert hu["title"] == "Payroll on Friday will leave you RM 5,371 short of your safety buffer."
    assert (hu["cash_today_sen"], hu["lowest_sen"], hu["lowest_label"], hu["safety_buffer_sen"]) == (5_364_340, 2_462_856, "After payroll", 3_000_000)
    assert hu["fix_line"] == "Two customers owe you RM 7,300. Collecting it closes the gap."
    assert [x["counterparty"] for x in hu["fix_customers"]] == ["Kedai Maju", "Apex Trading"] and hu["fix_total_sen"] == 730_000
    assert (hu["send_label"], hu["can_send"], hu["closes_gap"], hu["lowest_with_fixes_sen"]) == ("Send both reminders", True, True, 3_192_856)
    # the seeded morning check raised it once in Agent activity
    feed = (await api.get("/api/dashboard/activity", params={"limit": 200})).json()["items"]
    raised = [i for i in feed if i["actor_name"] == "Treasury Sentinel" and i["step_title"].startswith("Heads up")]
    assert len(raised) == 1 and raised[0]["tier"] == "amber"


@pytest.mark.db
async def test_send_both_reminders_stays_amber_with_undo(api: httpx.AsyncClient, day, tg) -> None:
    c = _cands(await _runway(api))
    kedai, apex = c["Kedai Maju"]["follow_up_id"], c["Apex Trading"]["follow_up_id"]
    res = await api.post("/api/treasury/send-gap-reminders", json={})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["sent"] == [kedai, apex] and body["skipped"] == []
    for fu in body["follow_ups"]:
        assert (fu["status"], fu["undo_ms_left"], fu["approval"]["send_state"]) == ("handling", 8000, "scheduled")
    async with _session() as s:
        msgs = list((await s.execute(select(Approval).where(Approval.follow_up_id.in_([kedai, apex]), Approval.status == "approved",
                                                            Approval.payload_json["send_state"].astext == "scheduled"))).scalars())  # fmt: skip
        assert sorted(a.follow_up_id for a in msgs) == [kedai, apex]
        assert {a.tier for a in msgs} == {"amber"} and {a.decided_via for a in msgs} == {"ui"}
        all_tiers = set((await s.execute(select(Approval.tier).where(Approval.action_type.in_(chaser_svc.MESSAGE_ACTIONS)))).scalars())
        assert all_tiers <= {"amber", "red"}

    steps = [s["step_title"] for s in (await api.get("/api/audit/SA-0391")).json()["steps"]]
    tail = steps[steps.index("Asked Chaser to collect it before payroll"):]
    assert tail == [
        "Asked Chaser to collect it before payroll", "You asked let jer to nudge Mr Tan", "Drafted a firmer second reminder",
        "Waited for your approval", "You approved it in the app",
    ]  # fmt: skip
    kedai_steps = [s["step_title"] for s in (await api.get("/api/audit/SA-0387")).json()["steps"]]
    assert kedai_steps[-2:] == ["Asked Chaser to collect it before payroll", "You approved it in the app"]

    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["can_send"] is False and hu["chasing"] == {str(kedai): "sending", str(apex): "sending"}
    assert hu["fix_line"] == "Reminders are going out to Kedai Maju and Apex Trading. I'll update the forecast when they pay."
    again = (await api.post("/api/treasury/send-gap-reminders", json={})).json()
    assert again["sent"] == [] and {s["follow_up_id"] for s in again["skipped"]} == {kedai, apex}

    day.advance(5)
    assert (await api.post(f"/api/follow-ups/{kedai}/undo-send")).status_code == 200
    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["can_send"] is True and hu["chasing"] == {str(apex): "sending"}

    day.advance(4)
    async with _session() as s:
        assert await chaser_svc.dispatch_due(s) == [apex]
    sent = (await api.get(f"/api/follow-ups/{apex}")).json()
    assert sent["conversation"][-1]["status"] == "recorded" and tg.outbox == []  # email: recorded in the outbox, never sent
    assert (await api.get("/api/dashboard/summary")).json()["heads_up"]["chasing"] == {str(apex): "sent"}

    bad = await api.post("/api/treasury/send-gap-reminders", json={"follow_up_ids": [99999]})
    assert bad.status_code == 422
    assert (await api.post("/api/treasury/send-gap-reminders", json={"nope": 1})).status_code == 422


@pytest.mark.db
async def test_marking_an_invoice_paid_updates_the_forecast(api: httpx.AsyncClient) -> None:
    kedai = _cands(await _runway(api))["Kedai Maju"]["follow_up_id"]
    assert (await api.post(f"/api/follow-ups/{kedai}/mark-paid")).status_code == 200
    r = await _runway(api)
    cash = r["kpis"]["cash_today"]
    assert cash["amount_sen"] == 5_364_340 + 420_000 and cash["bank_sen"] == 5_364_340
    assert cash["sub"] == "Maybank Business ···8901 · incl. RM 4,200 marked paid"
    assert [x["record_code"] for x in cash["received"]] == ["SA-0387"]
    assert r["kpis"]["lowest"]["amount_sen"] == 2_882_856 and "Kedai Maju" not in _cands(r)
    assert [x["counterparty"] for x in r["fixes"]["candidates"] if x["suggested"]] == ["Apex Trading"]
    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["title"] == "Payroll on Friday will leave you RM 1,171 short of your safety buffer."
    assert hu["fix_line"] == "Apex Trading owes you RM 3,100. Collecting it closes the gap." and hu["send_label"] == "Send the reminder"
    # the same dip (payroll on 4 Dec) is not raised again just because the amount moved
    async with _session() as s:
        n = len((await s.execute(select(AuditEvent.id).where(AuditEvent.actor_name == "Treasury Sentinel",
                                                              AuditEvent.details_json["kind"].astext == "heads_up"))).scalars().all())  # fmt: skip
    assert n == 1


@pytest.mark.db
async def test_commitments_crud_is_validated_and_audited(api: httpx.AsyncClient) -> None:
    from backend.core.events import event_bus

    listing = (await api.get("/api/commitments")).json()
    assert [(i["name"], i["amount_sen"], i["due_day"]) for i in listing["items"]] == [
        ("Shop rent", 650_000, 1), ("Payroll", 2_800_000, 4), ("EPF / SOCSO", 418_000, 15),
    ]  # fmt: skip
    assert listing["monthly_out_sen"] == 3_868_000 and listing["items"][1]["next_date"] == "2026-12-04"
    bad = [
        {"name": "x", "amount_sen": 100, "due_day": 0},
        {"name": "x", "amount_sen": 100, "due_day": 32},
        {"name": "x", "amount_sen": 0, "due_day": 5},
        {"name": "x", "amount_sen": 10.5, "due_day": 5},
        {"name": "x", "amount_sen": "100", "due_day": 5},
        {"name": "", "amount_sen": 100, "due_day": 5},
        {"name": "x", "amount_sen": 100, "due_day": 5, "direction": "sideways"},
        {"name": "x", "amount_sen": 100, "due_day": 5, "category": "yacht"},
        {"name": "x", "amount_sen": 100, "due_day": 5, "extra": True},
    ]
    for payload in bad:
        assert (await api.post("/api/commitments", json=payload)).status_code == 422, payload

    before = event_bus.recent(1)[0].id
    made = await api.post("/api/commitments", json={"name": "Loan repayment", "amount_sen": 150_000, "due_day": 31, "category": "loan", "note": "Maybank SME"})
    assert made.status_code == 201, made.text
    loan = made.json()["commitment"]
    assert loan["due_label"] == "Every 31st (or the month's last day)" and loan["next_date"] == "2026-12-31"
    r = await _runway(api)
    assert ("2026-12-31", "Loan repayment") in [(m["date"], m["label"]) for m in r["markers"]]
    assert "treasury.commitments" in [e.type for e in event_bus.recent(50) if e.id > before]

    upd = await api.put(f"/api/commitments/{loan['id']}", json={"amount_sen": 160_000})
    assert upd.status_code == 200 and upd.json()["commitment"]["amount_sen"] == 160_000
    assert (await api.put(f"/api/commitments/{loan['id']}", json={"due_day": 40})).status_code == 422
    assert (await api.put(f"/api/commitments/{loan['id']}", json={})).status_code == 400
    assert (await api.put("/api/commitments/9999", json={"amount_sen": 1})).status_code == 404
    assert (await api.delete(f"/api/commitments/{loan['id']}")).status_code == 200
    assert (await api.delete(f"/api/commitments/{loan['id']}")).status_code == 404
    feed = [i["step_title"] for i in (await api.get("/api/dashboard/activity", params={"limit": 20})).json()["items"]]
    assert {"You added a commitment: Loan repayment", "You changed a commitment: Loan repayment",
            "You removed a commitment: Loan repayment"} <= set(feed)  # fmt: skip


@pytest.mark.db
async def test_heads_up_is_raised_once_per_dip_and_cleared(api: httpx.AsyncClient) -> None:
    from backend.core.events import event_bus

    payroll = next(i for i in (await api.get("/api/commitments")).json()["items"] if i["name"] == "Payroll")
    mark = event_bus.recent(1)[0].id
    assert (await api.delete(f"/api/commitments/{payroll['id']}")).status_code == 200  # background check → all clear
    hu = (await api.get("/api/dashboard/summary")).json()["heads_up"]
    assert hu["state"] == "clear" and hu["can_send"] is False
    assert hu["title"] == "You stay above your RM 30,000 safety buffer for the next 30 days."
    types = [e.type for e in event_bus.recent(100) if e.id > mark]
    assert types.count("treasury.all_clear") == 1 and "treasury.heads_up" not in types

    mark = event_bus.recent(1)[0].id
    back = {k: payroll[k] for k in ("name", "amount_sen", "due_day", "category", "note")}
    assert (await api.post("/api/commitments", json=back)).status_code == 201  # the dip comes back → one new Heads up
    from finance_agents.treasury import FakeExplainer, TreasurySentinel

    async with _session() as s:
        for _ in range(3):  # re-running is idempotent
            assert (await TreasurySentinel(explainer=FakeExplainer()).check(s)).raised is False
    types = [e.type for e in event_bus.recent(100) if e.id > mark]
    assert types.count("treasury.heads_up") == 1
    feed = (await api.get("/api/dashboard/activity", params={"limit": 30})).json()["items"]
    titles = [i["step_title"] for i in feed if i["actor_name"] == "Treasury Sentinel"]
    assert titles[:2] == ["Heads up: Payroll on Friday will leave you RM 5,371 short of your safety buffer.",
                          "All clear: cash stays above your safety buffer"]  # fmt: skip


@pytest.mark.db
async def test_load_inputs_uses_the_kuala_lumpur_date(day) -> None:
    async with _session() as s:
        late_night = await t.load_inputs(s, now=datetime(2026, 12, 2, 15, 59, tzinfo=timezone.utc))  # 23:59 KL
        after_midnight = await t.load_inputs(s, now=datetime(2026, 12, 2, 16, 0, tzinfo=timezone.utc))  # 00:00 KL, 3 Dec
    assert late_night.today == date(2026, 12, 2) and after_midnight.today == date(2026, 12, 3)
    fc = t.build(after_midnight, 14)
    assert t.headline(fc).startswith("Payroll tomorrow will leave you")


@pytest.mark.db
async def test_seed_is_idempotent_with_commitments(day) -> None:
    from backend.seed import reset_demo

    async with _session() as s:
        first, second = await reset_demo(s), await reset_demo(s)
    assert first == second and first["commitments"] == 3 and first["follow_ups"] == 11


@pytest.mark.db
async def test_bank_import_after_mark_paid_does_not_double_count(api: httpx.AsyncClient) -> None:
    kedai = _cands(await _runway(api))["Kedai Maju"]["follow_up_id"]
    await api.post(f"/api/follow-ups/{kedai}/mark-paid")
    marked = (await _runway(api))["kpis"]["cash_today"]["amount_sen"]
    raw = 'Date,Description,Reference,Debit,Credit\n02/12/2026,DuitNow from Kedai Maju,INV-1042,,"4,200.00"\n'
    res = await api.post("/api/bank/import", files={"file": ("kedai.csv", raw.encode(), "text/csv")})
    assert res.status_code == 200, res.text
    r = await _runway(api)
    cash = r["kpis"]["cash_today"]
    assert cash["amount_sen"] == marked == 5_784_340
    assert cash["received"] == [] and cash["bank_sen"] == 5_784_340  # the statement shows it now, so it isn't "marked paid" any more
    assert r["sales"]["total_sen"] == 1_144_625  # a customer paying an invoice isn't daily sales


@pytest.mark.db
async def test_treasury_summary_presets_custom_range_and_validation(api: httpx.AsyncClient) -> None:
    # Presets: 14 / 30 / 60 days anchored to frozen demo today (2026-12-02)
    for days in (14, 30, 60):
        res = await api.get("/api/treasury/summary", params={"days": days})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["range"]["days"] == days
        assert body["range"]["end_date"] == "2026-12-02"
        assert len(body["bars"]) == days
        assert body["kpis"]["as_of_label"] == "As of today"
        assert body["kpis"]["inflow_sen"] == sum(b["inflow_sen"] for b in body["bars"])
        assert body["kpis"]["outflow_sen"] == sum(b["outflow_sen"] for b in body["bars"])
        assert body["kpis"]["net_change_sen"] == body["kpis"]["inflow_sen"] - body["kpis"]["outflow_sen"]
        assert body["kpis"]["closing_balance_sen"] == body["bars"][-1]["closing_balance_sen"]
        assert body["breakdown"]["in"]["total_sen"] == body["kpis"]["inflow_sen"]
        assert body["breakdown"]["out"]["total_sen"] == body["kpis"]["outflow_sen"]

    # Custom historical range checks EOD carry-forward + "As of <date>" label
    hist = await api.get("/api/treasury/summary", params={"start_date": "2026-11-26", "end_date": "2026-11-30"})
    assert hist.status_code == 200, hist.text
    hb = hist.json()
    assert hb["range"] == {"start_date": "2026-11-26", "end_date": "2026-11-30", "days": 5, "today": "2026-12-02"}
    assert hb["kpis"]["as_of_label"] == "As of 30 Nov"
    assert [b["date"] for b in hb["bars"]] == [f"2026-11-{d}" for d in range(26, 31)]
    # 29 Nov has no bank lines in the seed, so closing_balance_sen carries forward from 28 Nov
    nov28, nov29 = hb["bars"][2], hb["bars"][3]
    assert nov29["tx_count"] == 0 and nov29["inflow_sen"] == 0 and nov29["outflow_sen"] == 0
    assert nov29["closing_balance_sen"] == nov28["closing_balance_sen"]

    # Validation errors -> 422
    assert (await api.get("/api/treasury/summary", params={"start_date": "2026-11-20"})).status_code == 422
    assert (await api.get("/api/treasury/summary", params={"end_date": "2026-11-20"})).status_code == 422
    assert (await api.get("/api/treasury/summary", params={"start_date": "2026-12-01", "end_date": "2026-11-20"})).status_code == 422
    assert (await api.get("/api/treasury/summary", params={"start_date": "2025-01-01", "end_date": "2026-12-02"})).status_code == 422
