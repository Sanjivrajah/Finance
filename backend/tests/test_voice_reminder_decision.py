"""A card must approve only the reminder the owner actually reviewed."""
import pytest
from sqlalchemy import select

from backend.models import Approval, FollowUp


@pytest.mark.db
@pytest.mark.parametrize("decision", ["approve", "reject", "undo"])
async def test_voice_card_after_web_decision(client, session, decision):
    follow_up = (await session.scalars(select(FollowUp).where(FollowUp.counterparty_name == "Kedai Maju"))).one()
    approval = (await session.scalars(select(Approval).where(
        Approval.follow_up_id == follow_up.id, Approval.status == "pending",
    ))).one()
    sid = (await client.post("/api/voice/session")).json()["session_id"]
    result = await client.post("/api/voice/tools/approve_and_send", json={
        "session_id": sid, "arguments": {"approval_id": approval.id},
    })
    cid = result.json()["card"]["id"]
    response = await client.post(f"/api/approvals/{approval.id}/decide", json={
        "decision": "approve" if decision == "undo" else decision, "reason": "Reviewed in the app",
    })
    assert response.status_code == 200, response.text
    if decision == "undo":
        response = await client.post(f"/api/follow-ups/{follow_up.id}/undo-send")
        assert response.status_code == 200, response.text
    if decision == "reject":
        # Another channel drafts a replacement before the owner answers the old card.
        response = await client.post(f"/api/follow-ups/{follow_up.id}/nudge")
        assert response.status_code == 200, response.text
    await session.refresh(follow_up)
    deadline = follow_up.send_after

    response = await client.post(f"/api/voice/confirmations/{cid}", json={"session_id": sid, "decision": "confirm"})
    result = response.json()
    assert result["status"] in ("error", "refused"), result
    expected = {"approve": "approved", "reject": "rejected", "undo": "pending"}[decision]
    assert expected in result["say"]
    await session.refresh(follow_up)
    assert follow_up.send_after == deadline
    await session.refresh(approval)
    assert approval.status == expected
    assert approval.decided_via == (None if decision == "undo" else "ui")
