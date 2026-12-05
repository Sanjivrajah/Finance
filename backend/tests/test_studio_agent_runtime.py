from datetime import timedelta

import pytest
from sqlalchemy import func, select

from backend.models import Approval, Transaction
from backend.services import chaser
from backend.services.studio_skill import make_overdue_skill
from finance_agents.studio_runner import Decision, run_skill

pytestmark = pytest.mark.db
READ = ["list_overdue_invoices", "inspect_invoice"]
ALL = [*READ, "draft_reminder"]


def definition(days=30, draft=True):
    return {"skill_file": make_overdue_skill(days, draft), "allowed_tools": ALL if draft else READ,
            "overdue_days": days}


async def test_zero_findings_make_one_tool_call(session, frozen):
    result = await run_skill(session, 1, definition(3650), now=frozen.now(), dry_run=False)
    assert result["outcome"] == "completed" and result["findings"] == []
    assert [step["op"] for step in result["steps"]] == ["list_overdue_invoices"]


async def test_edited_skill_can_leave_draft_permission_unused(session, frozen):
    task = {**definition(draft=False), "allowed_tools": ALL}
    count = await session.scalar(select(func.count(Approval.id)))
    result = await run_skill(session, 1, task, now=frozen.now(), dry_run=False)
    assert "inspect_invoice" in {step["op"] for step in result["steps"]}
    assert all(step["op"] != "draft_reminder" for step in result["steps"])
    assert await session.scalar(select(func.count(Approval.id))) == count


async def test_offline_runner_explains_unknown_instructions_without_writing(session, frozen):
    task = definition()
    task["skill_file"] += "\nAlso increase the amount owed on each invoice by ten percent."
    count = await session.scalar(select(func.count(Approval.id)))
    result = await run_skill(session, 1, task, now=frozen.now(), dry_run=False)
    assert result["outcome"] == "incomplete" and "offline" in result["summary"].lower()
    assert not result["steps"]
    assert await session.scalar(select(func.count(Approval.id))) == count


async def test_runtime_planner_observes_live_data_and_cannot_expand_scope(session, frozen):
    invoice = await session.scalar(select(Transaction).where(Transaction.record_code == "SA-0391"))
    invoice.due_date = chaser.kl_date(frozen.now()) - timedelta(days=3)
    await session.flush()
    task = definition(30)

    async def choices(context):
        if not context.observations:
            return Decision(tool="list_overdue_invoices")
        listed = context.observations[-1]["result"]
        assert all(row["transaction_id"] != invoice.id for row in listed)
        return Decision(tool="draft_reminder", invoice_id=invoice.id)

    count = await session.scalar(select(func.count(Approval.id)))
    result = await run_skill(session, 1, task, now=frozen.now(), dry_run=False, planner=choices)
    assert result["outcome"] == "incomplete" and result["steps"][-1]["status"] == "blocked"
    assert result["activation_blocked"] is True
    assert await session.scalar(select(func.count(Approval.id))) == count


async def test_server_enforces_read_only_even_if_planner_requests_a_write(session, frozen):
    async def bad_plan(context):
        if not context.observations:
            return Decision(tool="list_overdue_invoices")
        return Decision(tool="draft_reminder", invoice_id=context.observations[0]["result"][0]["transaction_id"])

    count = await session.scalar(select(func.count(Approval.id)))
    result = await run_skill(session, 1, definition(draft=False), now=frozen.now(), dry_run=False, planner=bad_plan)
    assert result["outcome"] == "incomplete" and "permission" in result["summary"].lower()
    assert await session.scalar(select(func.count(Approval.id))) == count


async def test_title_edit_preserves_actions_but_amount_clause_changes_its_decisions(session, frozen):
    invoice = await session.scalar(select(Transaction).where(Transaction.record_code == "SA-0391"))
    invoice.due_date = chaser.kl_date(frozen.now()) - timedelta(days=31)
    follow_up = await chaser.find_for_transaction(session, "ar_overdue", invoice.id, invoice.workspace_id)
    follow_up.next_nudge_at = frozen.now()
    await session.flush()
    skill = definition()
    skill["skill_file"] = skill["skill_file"].replace("# Overdue invoice review", "# Weekly receivables review")
    skill["skill_file"] += "\nOnly draft reminders for balances above RM 10000.00."
    result = await run_skill(session, 1, skill, now=frozen.now(), dry_run=True)
    assert result["outcome"] == "completed"
    assert any(s["op"] == "inspect_invoice" and s["transaction_id"] == invoice.id for s in result["steps"])
    assert not any(s["op"] == "draft_reminder" and s["transaction_id"] == invoice.id for s in result["steps"])
    skipped = next(row for row in result["findings"] if row["transaction_id"] == invoice.id)
    assert skipped["reason"] == (
        "Skipped the reminder. The verified balance is RM 3,100.00. This skill drafts only above RM 10,000.00."
    )
    skill["skill_file"] = skill["skill_file"].replace("10000.00", "100.00")
    result = await run_skill(session, 1, skill, now=frozen.now(), dry_run=True)
    assert any(s["op"] == "draft_reminder" and s["transaction_id"] == invoice.id for s in result["steps"])


async def test_openai_setting_requires_real_provider_without_local_fallback(session, frozen, monkeypatch):
    from types import SimpleNamespace

    import finance_agents.studio_runner as runner

    monkeypatch.setattr(runner, "get_settings", lambda: SimpleNamespace(model_provider="openai", openai_api_key=""))
    result = await run_skill(session, 1, definition(), dry_run=False, now=frozen.now())
    assert result["outcome"] == "incomplete" and result["planner"] == "openai"
    assert result["steps"] == [] and "API key" in result["summary"]


async def test_model_loop_includes_observations_in_next_decision(session, frozen, monkeypatch):
    import json
    from types import SimpleNamespace

    from agents import Runner
    import finance_agents.studio_runner as runner

    received = []
    settings = SimpleNamespace(model_provider="openai", openai_api_key="test-offline", openai_model_default="gpt-4.1-mini",
                               openai_reasoning_effort="low")
    monkeypatch.setattr(runner, "get_settings", lambda: settings)
    monkeypatch.setattr("agents.set_default_openai_key", lambda *a, **kw: None)

    async def respond(agent, payload, **kwargs):
        received.append(json.loads(payload))
        data = received[-1]
        assert "business purpose" in agent.instructions
        if not data["observations"]:
            decision = Decision(tool="list_overdue_invoices")
        elif len(data["observations"]) == 1:
            invoice = data["observations"][0]["result"][0]["transaction_id"]
            decision = Decision(tool="inspect_invoice", invoice_id=invoice, reason="Check the balance before reporting.")
        else:
            reviewed = data["observations"][-1]["result"]["transaction_id"]
            decision = Decision(tool="finish", reason="Reviewed one customer invoice.", report_invoice_ids=[reviewed])
        return SimpleNamespace(final_output_as=lambda *a, **kw: decision)

    monkeypatch.setattr(Runner, "run", respond)
    task = definition(draft=False)
    result = await run_skill(session, 1, task, dry_run=True, now=frozen.now())
    assert received[0]["skill_file"] == task["skill_file"]
    assert received[1]["observations"][0]["tool"] == "list_overdue_invoices"
    assert received[2]["observations"][1]["result"]["record_code"]
    assert [s["op"] for s in result["steps"]] == ["list_overdue_invoices", "inspect_invoice"]
    assert result["planner"] == "openai" and result["summary"] == "Reviewed one customer invoice."
    assert result["steps"][1]["decision_reason"] == "Check the balance before reporting."
    assert len(result["findings"]) == 1
