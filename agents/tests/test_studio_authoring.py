import pytest

from finance_agents.studio_authoring import interpret


@pytest.mark.parametrize("instruction", [
    "Check my invoices regularly",
    "Every Monday at 9 AM, send overdue invoice reminders",
    "Every Monday at 9 AM, list overdue invoices for Acme only",
    "Every Monday at 9 AM, check supplier prices and draft reminders",
    "Every Monday and Friday at 9 AM, list overdue invoices",
])
async def test_ambiguous_or_unsupported_instruction_needs_clarification(instruction):
    result = await interpret(instruction)
    assert result["clarification"]
    assert "definition" not in result


async def test_monday_kl_proposes_skill_and_drafting_permission():
    result = await interpret("Every Monday at 9 AM Kuala Lumpur time, list invoices overdue by more than 30 days and draft reminders.")
    definition = result["definition"]
    assert definition["cron"] == "0 9 * * 1"
    assert definition["timezone"] == "Asia/Kuala_Lumpur"
    assert definition["overdue_days"] == 30
    assert "30" in definition["skill_file"]
    assert definition["allowed_tools"] == ["list_overdue_invoices", "inspect_invoice", "draft_reminder"]
    assert "steps" not in definition


async def test_read_only_explicit_time_zone():
    result = await interpret("Daily at 18:45 UTC, list overdue invoices")
    assert result["definition"]["cron"] == "45 18 * * *"
    assert result["definition"]["timezone"] == "UTC"
    assert result["definition"]["allowed_tools"] == ["list_overdue_invoices", "inspect_invoice"]


async def test_unsupported_operation_explained_before_timing():
    result = await interpret("Check supplier prices")
    assert "available tools" in result["clarification"]
