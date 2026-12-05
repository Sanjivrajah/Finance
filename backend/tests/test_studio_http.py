async def test_live_studio_owner_flow(client):
    base = "/api/studio"
    result = await client.post(f"{base}/interpret", json={"instruction":
        "Every Monday at 9 AM Kuala Lumpur time, list invoices overdue by more than 30 days and draft reminders"})
    assert result.status_code == 200, result.text
    definition = result.json()["definition"]
    preview = await client.post(f"{base}/preview", json={"definition": definition})
    assert preview.status_code == 200, preview.text
    token = preview.json()["preview_token"]
    assert preview.json()["occurrences"]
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
