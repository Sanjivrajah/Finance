from backend.app import create_app
from backend.services.studio_catalog import build_catalog
from backend.services.studio_skill import DRAFT_TOOL, READ_TOOLS


def test_catalog_accounts_for_registered_operations_and_real_tool_permissions():
    app = create_app()
    spec = app.openapi()
    tools = build_catalog(spec)
    assert len({tool["id"] for tool in tools}) == len(tools)
    assert {tool["id"] for tool in tools if tool["availability"] == "schedulable"} == {*READ_TOOLS, DRAFT_TOOL}
    expected = {(verb.upper(), path) for path, item in spec["paths"].items()
                for verb in item if verb in {"get", "post", "put", "patch", "delete", "head", "options", "trace"}}
    registered = {(op["method"], op["path"]) for tool in tools for op in tool["operations"]}
    assert registered == expected
    assert not [tool["id"] for tool in tools if tool["id"].startswith("api_operation_")]
    by_id = {tool["id"]: tool for tool in tools}
    for name, path in (
        ("customer_payment_habits", "/api/follow-ups/{fu_id}"),
        ("search_company_knowledge", "/api/brain/search"),
        ("project_cash_runway", "/api/treasury/runway"),
    ):
        assert by_id[name]["availability"] == "app_only"
        assert {"method": "GET", "path": path} in by_id[name]["operations"]
    assert by_id["decide_approvals"]["availability"] == "interactive"
    assert by_id["manage_demo_data"]["reason"]


def test_missing_routes_are_omitted_and_new_routes_require_review():
    spec = {"paths": {"/api/treasury/runway": {"get": {"summary": "Forecast cash"}},
                      "/api/demo/example": {"parameters": [], "post": {"summary": "New operation"}}}}
    tools = build_catalog(spec)
    assert "create_invoice" not in {tool["id"] for tool in tools}
    unknown, = [tool for tool in tools if tool["id"].startswith("api_operation_")]
    assert unknown["operations"] == [{"method": "POST", "path": "/api/demo/example"}]
    assert unknown["availability"] == "interactive" and unknown["reason"]


async def test_owner_catalog_is_served_from_this_app(client):
    response = await client.get("/api/studio/tools")
    assert response.status_code == 200, response.text
    live = response.json()["tools"]
    assert {t["id"] for t in live if t["availability"] == "schedulable"} == {
        "list_overdue_invoices", "inspect_invoice", "draft_reminder"
    }
    assert any(t["id"] == "list_ledger_transactions" for t in live)


def test_voice_dispatcher_describes_each_registered_voice_tool_as_an_owner_process():
    from finance_agents.voice_cfo import TOOL_NAMES

    tools = build_catalog(create_app().openapi())
    voice_aliases = {alias: tool["id"] for tool in tools for alias in tool["voice_tools"]}
    assert set(voice_aliases) == set(TOOL_NAMES)
    assert voice_aliases["log_cash_expense"] == "log_cash_expense"
    assert voice_aliases["get_cash_runway"] == "project_cash_runway"
    assert all(t["availability"] != "schedulable" for t in tools if t["voice_tools"])
