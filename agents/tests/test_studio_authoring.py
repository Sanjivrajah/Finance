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
    assert all(h in definition["skill_file"] for h in ("## Goal", "## Evidence and scope", "## Instructions", "## Expected result"))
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


CATALOG = [
    {"id": key, "label": label, "group": group, "availability": availability, "description": label,
     "keywords": keywords}
    for key, label, group, availability, keywords in [
        ("list_overdue_invoices", "Check overdue invoices", "Studio", "schedulable", ["past due"]),
        ("inspect_invoice", "Inspect invoice balances", "Studio", "schedulable", ["inspect invoice"]),
        ("draft_reminder", "Draft reminder", "Studio", "schedulable", ["draft reminders"]),
        ("customer_payment_habits", "Customer payment habits", "Follow-ups", "app_only", ["payment history"]),
        ("search_company_knowledge", "Search company knowledge", "Company Knowledge", "app_only", ["payment terms"]),
        ("project_cash_runway", "Project cash runway", "Treasury", "app_only", ["cash flow"]),
        ("create_invoice", "Create customer invoices", "Invoicing", "app_only", ["generate invoices"]),
    ]
]
STORY = "Every Monday at 9 AM, analyze customer payment trends and recommend incentives and revised payment terms."


async def test_advisory_story_matches_evidence_and_explains_recommendation_gap():
    result = await interpret(STORY, catalog=CATALOG)
    assert result["planner"] == "fake"
    assert set(result["matched_tool_ids"]) >= {"customer_payment_habits", "search_company_knowledge"}
    assert "definition" not in result
    assert any("incentive" in gap.lower() for gap in result["gaps"])


async def test_related_app_operations_survive_conjunctions_and_explicit_selections():
    result = await interpret("Every Monday at 9 AM, list overdue invoices, forecast cash flow and create invoices.",
                             catalog=CATALOG, selected_tools=["search_company_knowledge"])
    assert set(result["matched_tool_ids"]) >= {"list_overdue_invoices", "project_cash_runway", "create_invoice",
                                              "search_company_knowledge"}
    assert "definition" not in result and result["gaps"]


async def test_selection_only_can_be_refined_without_granting_write_access():
    result = await interpret("", catalog=CATALOG, selected_tools=["create_invoice"])
    assert result["selected_tool_ids"] == ["create_invoice"] and result["matched_tool_ids"] == ["create_invoice"]
    assert "definition" not in result and result["clarification"]
    result = await interpret("Daily at 9 AM, list overdue invoices", catalog=CATALOG,
                             selected_tools=["draft_reminder"])
    assert "definition" not in result or "draft_reminder" not in result["definition"]["allowed_tools"]


async def test_real_model_matches_even_a_common_prompt_and_unknown_tool_cannot_activate(monkeypatch):
    import json
    from types import SimpleNamespace

    from agents import Runner
    from finance_agents import studio_authoring as author

    monkeypatch.setattr(author, "get_settings", lambda: SimpleNamespace(model_provider="openai",
                        openai_api_key="local-stub", openai_reasoning_effort="low", openai_model_default="gpt-4.1-mini"))
    monkeypatch.setattr("agents.set_default_openai_key", lambda *a, **kw: None)
    called = []

    async def respond(agent, message, **kwargs):
        payload = json.loads(message)
        assert set(item["id"] for item in payload["catalog"]) == {item["id"] for item in CATALOG}
        called.append(payload["instruction"])
        proposal = author.Proposal(name="Review overdue invoices", days=0, action="list", cron="0 9 * * *",
                                   timezone="Asia/Kuala_Lumpur", skill=author.SkillContent(goal="List overdue invoices.", evidence="Inspect each invoice.", instructions="Read only.", result="Report findings."),
                                   clarification=None, matched_tool_ids=["list_overdue_invoices", "imagined_tool"], gaps=[])
        return SimpleNamespace(final_output_as=lambda *a, **kw: proposal)

    monkeypatch.setattr(Runner, "run", respond)
    result = await interpret("Daily at 9 AM, list overdue invoices", catalog=CATALOG)
    assert len(called) == 1 and result["planner"] == "openai"
    assert "imagined_tool" not in result["matched_tool_ids"] and "definition" not in result
    assert result["gaps"]


async def test_missing_real_model_leaves_catalog_refinement_available(monkeypatch):
    from types import SimpleNamespace
    from finance_agents import studio_authoring as author

    monkeypatch.setattr(author, "get_settings", lambda: SimpleNamespace(model_provider="openai", openai_api_key=""))
    result = await interpret(STORY, catalog=CATALOG)
    assert result["planner"] == "openai" and result["matching_source"] == "catalog"
    assert "customer_payment_habits" in result["matched_tool_ids"]
    assert "definition" not in result and result["clarification"]


@pytest.mark.parametrize(("story", "matches", "missing"), [
    ("Check supplier prices against contracts and flag anomalies",
     {"search_company_knowledge", "resolve_price_discrepancy"}, "contracted prices"),
    ("Forecast cash flow and list upcoming commitments",
     {"project_cash_runway", "view_commitments"}, "scheduled version"),
    ("Each month, calculate prior-period net income and draft a partner invoice for 5% of it.",
     {"list_ledger_transactions", "create_invoice"}, "net-income"),
    ("Recommend revised customer payment terms based on past payment behavior.",
     {"customer_payment_habits", "search_company_knowledge", "create_invoice", "view_invoice_template"}, "incentive"),
])
async def test_recommendations_across_the_registered_catalog(story, matches, missing):
    result = await interpret(story)
    assert set(result["matched_tool_ids"]) >= matches
    assert "definition" not in result and any(missing in gap.lower() for gap in result["gaps"])


async def test_owner_can_lead_with_reminder_drafting():
    result = await interpret("Every Monday at 9 AM, draft reminders for overdue customer invoices.")
    assert result["definition"]["allowed_tools"][-1] == "draft_reminder"
    assert result["gaps"] == []


@pytest.mark.parametrize(("story", "action", "ids", "ready"), [
    ("Daily at 9 AM, list overdue invoices", "list", ["list_overdue_invoices"], True),
    ("Daily at 9 AM, list overdue invoices and check mail", "list", ["list_overdue_invoices"], False),
    ("Daily at 9 AM, summarize which receivables are past due", "list_and_draft",
     ["list_overdue_invoices", "draft_reminder"], False),
    ("List overdue invoices regularly", "list", ["list_overdue_invoices"], False),
])
async def test_model_scope_uses_whole_request_and_keeps_read_dependencies_implicit(monkeypatch, story, action, ids, ready):
    from types import SimpleNamespace
    from finance_agents import studio_authoring as author

    monkeypatch.setattr(author, "get_settings", lambda: SimpleNamespace(model_provider="openai", openai_api_key="stub"))
    async def propose(*args):
        return author.Proposal(matched_tool_ids=ids, gaps=[], clarification=None, skill=author.SkillContent(goal="List overdue invoices.", evidence="Inspect each invoice.", instructions="Read only.", result="Report findings."),
                               name="Review overdue invoices", cron="0 9 * * *", timezone="Asia/Kuala_Lumpur", days=0, action=action)
    monkeypatch.setattr(author, "_model_proposal", propose)
    result = await interpret(story)
    assert ("definition" in result) == ready
    if "check mail" in story:
        assert "check_inbound_mail" in result["matched_tool_ids"]
    if ready:
        assert result["definition"]["allowed_tools"] == ["list_overdue_invoices", "inspect_invoice"]


async def test_fixed_discount_is_an_invoice_input_and_not_an_incentive_model():
    result = await interpret("Add a fixed RM20 discount to an invoice draft")
    assert {"create_invoice", "edit_invoice"} <= set(result["matched_tool_ids"])
    assert all("incentive" not in gap.lower() for gap in result["gaps"])
    assert "definition" not in result


async def test_model_outage_returns_prospective_catalog_matches(monkeypatch):
    from types import SimpleNamespace
    from finance_agents import studio_authoring as author

    monkeypatch.setattr(author, "get_settings", lambda: SimpleNamespace(model_provider="openai", openai_api_key="stub"))
    async def unreachable(*args):
        raise TimeoutError
    monkeypatch.setattr(author, "_model_proposal", unreachable)
    result = await interpret("Every Monday at 9 AM, list overdue invoices and check mail")
    assert result["matching_source"] == "catalog" and result["planner"] == "openai"
    assert {"list_overdue_invoices", "check_inbound_mail"} <= set(result["matched_tool_ids"])
    assert "definition" not in result
