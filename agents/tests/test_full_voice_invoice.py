"""Offline Voice CFO invoice intent planning tests (pure, no DB)."""

from __future__ import annotations

from susunai_agents.voice_cfo import FakeVoiceCFO


def test_fake_voice_cfo_plans_invoice() -> None:
    calls = FakeVoiceCFO().plan(
        "Invoice Kedai Maju RM 2,400 for 40kg Arabica, due in 14 days",
        names=["Kedai Maju", "Apex Trading"],
        pending=False,
    )
    assert len(calls) == 1
    tool, args = calls[0]
    assert tool == "create_and_send_invoice"
    assert args["customer_name"] == "Kedai Maju"
    assert args["due_in_days"] == 14
    assert args["items"][0]["unit_price_sen"] == 240_000
    assert "40kg Arabica" in args["items"][0]["description"]


def test_fake_voice_cfo_plans_invoice_with_inline_email() -> None:
    calls = FakeVoiceCFO().plan(
        "Bill Syarikat Baru RM 850.50 for espresso beans, email boss@baru.my",
        names=["Kedai Maju"],
        pending=False,
    )
    assert len(calls) == 1
    tool, args = calls[0]
    assert tool == "create_and_send_invoice"
    assert args["customer_name"] == "Syarikat Baru"
    assert args["customer_email"] == "boss@baru.my"
    assert args["items"][0]["unit_price_sen"] == 85_050
