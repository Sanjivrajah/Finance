"""Voice CFO agent (Slice 5): instructions, tool registry, the offline intent router and the pricing maths.
Pure (no database): the end-to-end voice flow against the seeded workspace lives in backend/tests/test_voice.py."""

from __future__ import annotations

from datetime import date

import pytest

from backend.config import Settings
from finance_agents.voice_cfo import (
    CHANGE_TOOLS,
    CONTROL_TOOLS,
    READ_TOOLS,
    TOOL_NAMES,
    TOOLS,
    FakeVoiceCFO,
    estimate_cost,
    estimate_live_cost,
    instructions,
    live_session_config,
    name_matches,
    session_config,
    supports_realtime_reasoning,
)

NAMES = ["Kedai Maju", "Apex Trading", "Cafe Bunga", "Syarikat Maju"]
TODAY = date(2026, 12, 2)


def plan(text: str, pending: bool = False) -> list[tuple[str, dict]]:
    return FakeVoiceCFO().plan(text, names=NAMES, pending=pending)


def test_every_tool_is_registered_with_a_strict_schema() -> None:
    assert set(READ_TOOLS + CHANGE_TOOLS + CONTROL_TOOLS) == set(TOOL_NAMES) and len(TOOL_NAMES) == len(set(TOOL_NAMES))
    for tool in TOOLS:
        assert tool["type"] == "function" and tool["description"].strip()
        params = tool["parameters"]
        assert params["type"] == "object" and params["additionalProperties"] is False
        assert set(params["required"]) <= set(params["properties"])
    # the tools the roadmap names, plus check_emails, the Slice 6b knowledge tools and the two-step controls
    assert {"get_summary", "list_approvals", "check_emails", "approve_and_send", "log_cash_expense", "stage_chaser_reminder",
            "get_cash_runway", "send_gap_reminders", "undo_last_send", "confirm_action", "cancel_action",
            "search_company_knowledge", "remember_fact", "create_and_send_invoice"} == set(TOOL_NAMES)  # fmt: skip
    for name in CHANGE_TOOLS:  # every change tool says out loud that it only prepares a card
        assert "PREPARE" in next(t for t in TOOLS if t["name"] == name)["description"]


def test_instructions_carry_the_guardrails_and_all_three_languages() -> None:
    text = instructions(company="Kopi & Co Sdn Bhd", owner="Chuan Zhe", today=TODAY)
    assert "Wednesday 2 December 2026" in text and "Kopi & Co Sdn Bhd" in text and "Chuan Zhe" in text
    for must in ("English", "Bahasa Melayu", "Manglish", "never add, subtract, round", "confirmation card", "undo_last_send", "yes", "red rule", "check_emails"):
        assert must.lower() in text.lower(), must


def test_session_config_pins_the_ga_realtime_model_and_stays_server_side() -> None:
    s = Settings(_env_file=None)
    cfg = session_config(s, company="Kopi & Co", owner="Chuan Zhe", today=TODAY, names=["Kedai Maju"])
    assert (cfg["type"], cfg["model"], cfg["output_modalities"]) == ("realtime", "gpt-realtime-2.1", ["audio"])
    assert cfg["audio"]["output"]["voice"] == "marin" and cfg["audio"]["input"]["turn_detection"]["type"] == "server_vad"
    assert "Kedai Maju" in cfg["audio"]["input"]["transcription"]["prompt"] and cfg["reasoning"] == {"effort": "low"}
    assert cfg["tools"] == TOOLS and cfg["tool_choice"] == "auto"
    # the mini model is a one-line switch; non-reasoning snapshots never get a reasoning block
    mini = session_config(Settings(openai_voice_model="gpt-realtime-2.1-mini", _env_file=None), company="x", owner="y", today=TODAY, names=[])
    assert mini["model"] == "gpt-realtime-2.1-mini" and "reasoning" in mini
    old = session_config(Settings(openai_voice_model="gpt-realtime-1.5", _env_file=None), company="x", owner="y", today=TODAY, names=[])
    assert "reasoning" not in old and not supports_realtime_reasoning("gpt-realtime-1.5") and supports_realtime_reasoning("gpt-realtime-2.1-mini")
    assert not hasattr(s, "openai_realtime_model")  # the outdated beta setting is gone


def test_live_session_config_splits_the_voice_prompt_from_the_backend_rules() -> None:
    s = Settings(_env_file=None)
    cfg = live_session_config(s, company="Kopi & Co", owner="Chuan Zhe", today=TODAY, names=["Kedai Maju"], safety_identifier="abc")
    assert cfg["model"] == "gpt-live-1.1" and cfg["audio"] == {"output": {"voice": "marin"}} and cfg["safety_identifier"] == "abc"
    voice = cfg["instructions"]
    for must in ("Backchannel policy:", "Interruption policy:", "Delegation policy:", "Delegate to the backend when:",
                 "Do not delegate when:", "Kedai Maju", "Manglish", "Wednesday 2 December 2026", "undo"):  # fmt: skip
        assert must in voice, must
    assert "confirm_action" not in voice  # tool names and procedures belong to the backend prompt
    backend = cfg["delegation"]["responses"]
    assert cfg["delegation"]["type"] == "responses" and backend["model"] == "gpt-6-luna"
    assert backend["instructions"].startswith(instructions(company="Kopi & Co", owner="Chuan Zhe", today=TODAY))
    assert "voice model" in backend["instructions"] and backend["reasoning"] == {"effort": "low"}
    assert [t["name"] for t in backend["tools"]] == list(TOOL_NAMES) and all(t["strict"] is False for t in backend["tools"])
    assert TOOLS[0].get("strict") is None  # the shared Realtime registry isn't mutated
    assert "service_tier" not in backend and "session.update" not in cfg["client"]["data_channel"]["allowed_client_events"]
    # Fast mode and the model are one-line switches; an unknown effort / tier is never sent
    fast = live_session_config(Settings(openai_live_service_tier="priority", openai_live_backend_model="gpt-6-sol",
                                        openai_live_backend_reasoning_effort="bogus", _env_file=None),
                               company="x", owner="y", today=TODAY, names=[], safety_identifier="abc")  # fmt: skip
    fb = fast["delegation"]["responses"]
    assert fb["service_tier"] == "priority" and fb["model"] == "gpt-6-sol" and "reasoning" not in fb
    assert "service_tier" not in live_session_config(Settings(openai_live_service_tier="warp", _env_file=None), company="x", owner="y",
                                                     today=TODAY, names=[], safety_identifier="a")["delegation"]["responses"]  # fmt: skip


def test_live_cost_is_voice_minutes_plus_backend_tokens() -> None:
    usage = {"live_seconds": 90, "backend_input": 24_000, "backend_cached": 4_000, "backend_output": 1_000}
    # 1.5 min x $0.05 + (20,000 x $0.10 + 4,000 x $0.01 + 1,000 x $0.50) / 1M = 0.075 + 0.00254
    assert estimate_live_cost("gpt-live-1.1", usage, 95_000, backend_model="gpt-6-luna") == 0.0775
    assert estimate_live_cost("gpt-live-1.1", usage, 95_000, backend_model="gpt-6-luna", service_tier="priority") == 0.0801
    assert estimate_live_cost("gpt-live-1.1", None, 60_000, backend_model="gpt-6-luna") == 0.05  # no usage: the call's length
    assert estimate_live_cost("gpt-live-1.1", usage, 1, backend_model="unpriced-model") is None
    assert estimate_live_cost("gpt-realtime-2.1", usage, 1, backend_model="gpt-6-luna") is None


@pytest.mark.parametrize(
    ("text", "tools"),
    [
        ("What's our cash situation before payroll?", ["get_cash_runway"]),
        ("Berapa baki duit sebelum gaji?", ["get_cash_runway"]),
        ("cukup ke duit untuk gaji lah", ["get_cash_runway"]),
        ("How are we doing today?", ["get_summary"]),
        ("What needs my approval?", ["list_approvals"]),
        ("Check my emails", ["check_emails"]),
        ("Any new email replies?", ["check_emails"]),
        ("Did Kedai Maju reply?", ["check_emails"]),
        ("Ada emel baru dalam inbox?", ["check_emails"]),
        ("Approve the reply to Kedai Maju", ["approve_and_send"]),
        ("What's our cash situation before payroll, and approve the reminder to Kedai Maju", ["get_cash_runway", "approve_and_send"]),
        ("Luluskan peringatan untuk Kedai Maju", ["approve_and_send"]),
        ("send both reminders", ["send_gap_reminders"]),
        ("Chase Apex Trading please", ["stage_chaser_reminder"]),
        ("Log RM 45 cash for ice at Pasar Borong", ["log_cash_expense"]),
        ("Saya bayar RM 120 kat Mydin semalam", ["log_cash_expense"]),
        ("undo", ["undo_last_send"]),
        ("batal", ["undo_last_send"]),
        ("hello there", []),
    ],
)
def test_the_offline_brain_routes_english_bm_and_manglish(text: str, tools: list[str]) -> None:
    assert [name for name, _ in plan(text)] == tools


def test_the_offline_brain_picks_the_right_customer_and_expense_fields() -> None:
    assert plan("approve the reminder to Kedai Maju")[0] == ("approve_and_send", {"counterparty": "Kedai Maju"})
    assert plan("did Kedai Maju reply?")[0] == ("check_emails", {"counterparty": "Kedai Maju"})
    assert plan("check my emails")[0] == ("check_emails", {})
    assert plan("Chase Apex Trading")[0] == ("stage_chaser_reminder", {"counterparty": "Apex Trading"})
    assert plan("approve Maju") == []  # a half-name never silently picks a customer (the model would ask which one)
    name, args = plan("Log RM 45.50 cash for ice at Pasar Borong yesterday")[0]
    assert name == "log_cash_expense" and args == {"amount_rm": "45.50", "paid_to": "Pasar Borong", "what": "ice", "when": "yesterday"}


def test_yes_and_no_only_act_when_a_card_is_open() -> None:
    assert plan("yes, send it", pending=True) == [("confirm_action", {})]
    assert plan("boleh lah", pending=True) == [("confirm_action", {})]
    assert plan("tak nak", pending=True) == [("cancel_action", {})]
    assert plan("not now", pending=True) == [("cancel_action", {})]
    assert plan("yes, send it", pending=False) == []  # no card: nothing to confirm
    assert [n for n, _ in plan("undo", pending=True)] == ["undo_last_send"]  # undo always wins
    # a new question while a card is open is a question, not a yes
    assert [n for n, _ in plan("ok, what's the cash before payroll?", pending=True)] == ["get_cash_runway"]


def test_customer_name_matching_is_tolerant_but_not_loose() -> None:
    assert name_matches("kedai maju", "Kedai Maju") and name_matches("Kedai Maju Sdn Bhd", "Kedai Maju")
    assert name_matches("Apex", "Apex Trading")
    assert not name_matches("Kedai Maju", "Syarikat Maju") and not name_matches("", "Kedai Maju") and not name_matches("Kedai", None)


def test_cost_estimate_uses_list_prices_and_returns_none_when_unpriced() -> None:
    usage = {"input_audio": 100_000, "output_audio": 50_000, "input_text": 20_000, "output_text": 2_000, "cached_audio": 0}
    full = estimate_cost("gpt-realtime-2.1", usage, 120_000)
    mini = estimate_cost("gpt-realtime-2.1-mini", usage, 120_000)
    assert full == pytest.approx((100_000 * 32 + 50_000 * 64 + 20_000 * 4 + 2_000 * 24) / 1e6 + 0.006, abs=1e-4)
    assert mini is not None and full is not None and mini < full / 2
    assert estimate_cost("gpt-realtime-2.1", None, 1000) is None and estimate_cost("gpt-9-future", usage, 1000) is None
