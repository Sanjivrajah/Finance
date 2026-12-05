async def simulate(client, definition):
    plan = await client.post("/api/studio/preview", json={"definition": definition})
    assert plan.status_code == 200, plan.text
    body = plan.json()
    assert body["plan_token"], body["gaps"]
    return await client.post("/api/studio/dry-run", json={"definition": body["definition"], "plan_token": body["plan_token"]})


async def test_live_studio_owner_flow(client):
    from backend.seed_studio import main as add_demo_invoice

    # The standard workspace already has pending reminders. Include the Studio
    # walkthrough invoice so this run also chooses to draft a fresh reminder.
    await add_demo_invoice()
    base = "/api/studio"
    result = await client.post(f"{base}/interpret", json={"instruction":
        "Every Monday at 9 AM Kuala Lumpur time, list invoices overdue by more than 30 days and draft reminders"})
    assert result.status_code == 200, result.text
    definition = result.json()["definition"]
    preview = await simulate(client, definition)
    assert preview.status_code == 200, preview.text
    token = preview.json()["preview_token"]
    assert preview.json()["occurrences"] and preview.json()["can_activate"]
    assert definition["allowed_tools"] == ["list_overdue_invoices", "inspect_invoice", "draft_reminder"]
    assert definition["overdue_days"] == 30
    refused = await client.post(f"{base}/tasks", json={"preview_token": token, "definition": {**definition, "name": "Changed"}})
    assert refused.status_code == 409
    saved = await client.post(f"{base}/tasks", json={"preview_token": token, "definition": definition})
    assert saved.status_code == 200, saved.text
    task = saved.json()
    url = f"{base}/tasks/{task['id']}"
    active = await client.post(f"{url}/activate", json={"version": task["version"], "preview_token": token})
    assert active.status_code == 200, active.text
    assert active.json()["active_version"] == 1
    headers = {"Idempotency-Key": "try-one"}
    run = await client.post(f"{url}/run", headers=headers)
    assert run.status_code == 200, run.text
    assert run.json()["outcome"] == "completed", run.json()
    assert {trace["op"] for trace in run.json()["result"]["steps"]} == set(definition["allowed_tools"])
    again = await client.post(f"{url}/run", headers=headers)
    assert again.json()["id"] == run.json()["id"]
    assert len((await client.get(f"{url}/runs")).json()["runs"]) == 1
    assert "pending_drafts" in (await client.get(f"{url}/counts")).json()
    attention = (await client.get(f"{base}/attention")).json()["findings"]
    assert attention and all(finding["run_id"] == run.json()["id"] for finding in attention)
    invoice = attention[0]["transaction_id"]
    hold_url = f"{base}/invoices/{invoice}/hold"
    held = await client.post(hold_url, json={"reason": "Review the disputed delivery"})
    assert held.status_code == 200, held.text
    assert (await client.get(f"{url}/runs")).json()["invoice_holds"][str(invoice)] == "Review the disputed delivery"
    attention = (await client.get(f"{base}/attention")).json()["findings"]
    assert next(f for f in attention if f["transaction_id"] == invoice)["reason"] == "Review the disputed delivery"
    released = await client.post(hold_url, json={"reason": None})
    assert released.status_code == 200, released.text
    assert (await client.post(f"{url}/pause")).json()["status"] == "paused"


async def test_skill_file_revision_download_preserves_exact_markdown(client, monkeypatch):
    from backend.services import studio

    async def successful_preview(session, workspace_id, definition, *, dry_run, now):
        return {"outcome": "completed", "steps": [
            {"op": "list_overdue_invoices", "status": "completed", "reason": "Checked invoices."}
        ], "findings": [], "approval_ids": []}

    monkeypatch.setattr(studio, "run_skill", successful_preview)
    api = "/api/studio"
    first = {"name": "Owner's invoice review", "cron": "30 7 * * 1", "timezone": "Asia/Kuala_Lumpur",
             "catch_up": "latest", "overdue_days": 30, "allowed_tools": ["list_overdue_invoices", "inspect_invoice"],
             "skill_file": "# Weekly review\r\n\r\n  Show overdue café invoices.  \r\n"}
    revised = {**first, "skill_file": "# Weekly review\n\nCheck balances.\n"}
    preview = await client.post(f"{api}/preview", json={"definition": first})
    assert preview.status_code == 200, preview.text
    token = preview.json()["draft_token"]
    altered = await client.post(f"{api}/tasks", json={"definition": revised, "preview_token": token})
    assert altered.status_code == 409
    saved = await client.post(f"{api}/tasks", json={"definition": first, "preview_token": token})
    assert saved.status_code == 200, saved.text
    task_id = saved.json()["id"]
    newer = await client.post(f"{api}/preview", json={"task_id": task_id, "definition": revised})
    assert newer.status_code == 200, newer.text
    saved = await client.post(f"{api}/tasks", json={"task_id": task_id, "definition": revised,
                                                    "preview_token": newer.json()["draft_token"]})
    assert saved.json()["version"] == 2

    for number, definition in enumerate((first, revised), 1):
        file = await client.get(f"{api}/tasks/{task_id}/versions/{number}/skill")
        assert file.status_code == 200
        assert file.headers["content-type"].startswith("text/markdown")
        assert file.headers["content-disposition"] == 'attachment; filename="SKILL.md"'
        assert file.content == definition["skill_file"].encode("utf-8")
    assert (await client.get(f"{api}/tasks/{task_id}/versions/3/skill")).status_code == 404


async def test_tool_envelope_requires_prerequisites_and_only_supported_tools(client):
    definition = {"name": "Invoice review", "cron": "30 7 * * 1", "timezone": "Asia/Kuala_Lumpur",
                  "catch_up": "latest", "overdue_days": 30, "skill_file": "Review balances."}
    for tools in (["inspect_invoice"], ["list_overdue_invoices", "draft_reminder"], ["draft_reminder", "draft_reminder"],
                  ["list_overdue_invoices", "inspect_invoice", "send_email"]):
        rejected = await client.post("/api/studio/preview", json={"definition": {**definition, "allowed_tools": tools}})
        assert rejected.status_code == 422


async def test_unsupported_skill_can_be_previewed_but_cannot_be_activated(client):
    proposal = {"name": "Unsupported offline skill", "cron": "0 9 * * 1", "timezone": "Asia/Kuala_Lumpur",
                "catch_up": "latest", "overdue_days": 30, "allowed_tools": ["list_overdue_invoices", "inspect_invoice"],
                "skill_file": "Design and manufacture porcelain cups."}
    seen = await client.post("/api/studio/preview", json={"definition": proposal})
    assert seen.status_code == 200, seen.text
    assert seen.json()["gaps"] and seen.json()["plan_token"] is None
    assert "result" not in seen.json()
    token = seen.json()["draft_token"]
    draft = await client.post("/api/studio/tasks", json={"definition": proposal, "preview_token": token})
    assert draft.status_code == 200, draft.text
    saved = draft.json()
    denied = await client.post(f"/api/studio/tasks/{saved['id']}/activate", json={
        "version": saved["version"], "preview_token": token,
    })
    assert denied.status_code == 409
    assert "successful tool preview" in denied.json()["detail"]
    denied = await client.post("/api/studio/tasks", json={"definition": proposal, "preview_token": "unsigned"})
    assert denied.status_code == 409


async def test_unreachable_planner_preserves_skill_draft(client, monkeypatch):
    from httpx import Request
    from openai import APIConnectionError
    from backend.services import studio

    async def unavailable(session, workspace_id, definition, *, dry_run, now):
        raise APIConnectionError(request=Request("POST", "https://example.invalid/responses"))

    monkeypatch.setattr(studio, "run_skill", unavailable)
    definition = {"name": "Invoice review", "cron": "30 7 * * 1", "timezone": "Asia/Kuala_Lumpur",
                  "catch_up": "latest", "overdue_days": 30, "allowed_tools": ["list_overdue_invoices", "inspect_invoice"],
                  "skill_file": "List overdue invoices.\nInspect each invoice."}
    response = await simulate(client, definition)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["result"]["outcome"] == "incomplete"
    assert "model provider" in body["result"]["summary"]
    assert body["can_activate"] is False
    saved = await client.post("/api/studio/tasks", json={"definition": definition, "preview_token": body["preview_token"]})
    assert saved.status_code == 200 and saved.json()["status"] == "draft"


async def test_blocked_planner_action_after_a_read_disallows_activation(client, monkeypatch):
    from backend.services import studio

    async def blocked(session, workspace_id, definition, *, dry_run, now):
        return {"outcome": "incomplete", "activation_blocked": True, "summary": "The skill requested a disabled tool.",
                "findings": [], "approval_ids": [], "steps": [
                    {"op": "list_overdue_invoices", "status": "completed"},
                    {"op": "draft_reminder", "status": "blocked"},
                ]}

    monkeypatch.setattr(studio, "run_skill", blocked)
    definition = {"name": "Invoice review", "cron": "30 7 * * 1", "timezone": "Asia/Kuala_Lumpur",
                  "catch_up": "latest", "overdue_days": 30, "allowed_tools": ["list_overdue_invoices", "inspect_invoice"],
                  "skill_file": "List overdue invoices.\nInspect each invoice."}
    response = await simulate(client, definition)
    assert response.status_code == 200
    assert response.json()["can_activate"] is False


async def test_proposal_searches_backend_and_preserves_selected_processes(client):
    # Owners can paste a full skill, even when only a portion of that story exists.
    description = "# Payment terms and early-payment incentives\n" + (
        "Review customer payment habits, then estimate the impact of early-payment discounts.\n" * 28
    )
    response = await client.post("/api/studio/interpret", json={
        "instruction": description,
        "selected_tools": ["customer_payment_habits", "create_invoice"],
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["planner"] == "fake"
    assert set(result["selected_tool_ids"]) == {"customer_payment_habits", "create_invoice"}
    assert "customer_payment_habits" in result["matched_tool_ids"]
    assert result["gaps"] and "definition" not in result

    draft = result["draft"]
    assert description.strip() in draft["skill_file"]
    assert "## Open requirements" in draft["skill_file"]
    assert "Create an invoice draft" in draft["skill_file"]
    preview = await client.post("/api/studio/preview", json={"definition": {
        **draft, "cron": "0 9 * * 1", "timezone": "Asia/Kuala_Lumpur", "catch_up": "latest",
        "overdue_days": 0, "allowed_tools": ["list_overdue_invoices"],
    }})
    assert preview.status_code == 200
    assert preview.json()["plan_token"] is None and preview.json()["draft_token"]

    selection = await client.post("/api/studio/interpret", json={
        "instruction": "", "selected_tools": ["project_cash_runway"],
    })
    assert selection.status_code == 200
    assert "project_cash_runway" in selection.json()["matched_tool_ids"]
    assert "definition" not in selection.json()


async def test_proposal_rejects_unknown_process_or_empty_request(client):
    for body in (
        {"instruction": " ", "selected_tools": []},
        {"instruction": "Every Monday at 9 AM, list overdue invoices.", "selected_tools": ["made_up_job"]},
    ):
        response = await client.post("/api/studio/interpret", json=body)
        assert response.status_code == 422


async def test_dry_run_pins_exact_skill_and_stops_at_owner_decision(client):
    from backend.services.studio_skill import make_overdue_skill

    d = {"name": "Weekly reminders", "cron": "0 9 * * 1", "timezone": "Asia/Kuala_Lumpur",
         "catch_up": "latest", "overdue_days": 0, "skill_file": make_overdue_skill(0, True),
         "allowed_tools": ["list_overdue_invoices", "inspect_invoice", "draft_reminder"]}
    plan = (await client.post("/api/studio/preview", json={"definition": d})).json()
    assert "result" not in plan and not plan["gaps"]
    for edit in ({"cron": "0 10 * * 1"}, {"skill_file": "Inspect company terms."}):
        stale = await client.post("/api/studio/dry-run", json={"definition": {**d, **edit}, "plan_token": plan["plan_token"]})
        assert stale.status_code == 409
    result = (await simulate(client, d)).json()["result"]
    assert result["outcome"] == "awaiting_approval"
