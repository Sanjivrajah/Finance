"""Slice 6b · Voice CFO and the company knowledge base: ``search_company_knowledge`` answers from the KB and names the
source; ``remember_fact`` only prepares a confirmation card, and a spoken (or clicked) yes creates an owner memory.
Offline (MODEL_PROVIDER=fake) — the same tools the Realtime model calls, driven through /api/voice/*."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from backend.models import AuditEvent, Memory

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("engine")]  # Slice 6c: python and langgraph engines


async def _session(client: httpx.AsyncClient) -> str:
    res = await client.post("/api/voice/session")
    assert res.status_code == 200, res.text
    return res.json()["session_id"]


async def _turn(client: httpx.AsyncClient, sid: str, text: str) -> dict:
    res = await client.post("/api/voice/turn", json={"session_id": sid, "text": text})
    assert res.status_code == 200, res.text
    return res.json()


async def _tool(client: httpx.AsyncClient, sid: str, name: str, **arguments) -> dict:
    res = await client.post(f"/api/voice/tools/{name}", json={"session_id": sid, "arguments": arguments})
    assert res.status_code == 200, res.text
    return res.json()


async def test_terms_question_is_answered_from_the_kb_and_names_the_source(client: httpx.AsyncClient) -> None:
    sid = await _session(client)
    out = await _turn(client, sid, "What are our payment terms with Ayam Segar?")
    (r,) = out["results"]
    assert r["tool"] == "search_company_knowledge" and r["status"] == "ok"
    assert out["reply"] == "30-day terms from the invoice date, paid by DuitNow transfer — per your Supplier terms · Ayam Segar."
    assert r["output"]["sources"][0] == "Supplier terms · Ayam Segar"
    assert r["ui"]["sources"][0]["source"] == "Supplier terms · Ayam Segar" and r["ui"]["sources"][0]["document_id"]
    assert out["unverified_amounts"] == []

    comparison = await _turn(client, sid, "Ayam Segar charged me RM 71.00/kg. What did we agree?")
    assert "RM 11.00/kg above" in comparison["reply"] and comparison["unverified_amounts"] == []
    (citation,) = comparison["results"][0]["ui"]["sources"]
    doc = (await client.get(f"/api/brain/knowledge/{citation['document_id']}")).json()
    assert any(c["id"] == citation["chunk_id"] and citation["quote"] in c["text"] for c in doc["chunks"])

    # a figure from a quote is "told" to the Voice CFO, so saying it isn't flagged as invented
    price = await _tool(client, sid, "search_company_knowledge", query="agreed price for PO-118")
    assert price["say"].startswith("Quotation PO-118: ayam kampung at RM 60.00 per kg")
    line = await client.post("/api/voice/transcript", json={"session_id": sid, "role": "assistant", "text": "It's RM 60.00 per kg."})
    assert line.json()["unverified_amounts"] == []

    nothing = await _tool(client, sid, "search_company_knowledge", query="nasi lemak recipe for tomorrow's party")
    assert nothing["output"]["found"] is False and nothing["say"].startswith("I couldn't find that in your company knowledge.")
    assert "Supplier terms · Ayam Segar" in nothing["say"]  # … but says what it can answer from
    overview = (await _turn(client, sid, "Hey, do you know what I have in my company knowledge?"))["results"][0]
    assert overview["tool"] == "search_company_knowledge" and overview["output"]["found"] is True
    assert overview["output"]["documents"][0] == "Company profile" and len(overview["output"]["documents"]) == 5
    assert overview["say"].startswith("Your company knowledge has 5 documents: Company profile; ")
    assert len(overview["ui"]["sources"]) == 5
    steps = (await client.get(f"/api/voice/session/{sid}")).json()
    assert steps  # the session (and every tool call) is on the audit trail


async def test_remember_fact_needs_a_yes_and_is_audited_as_voice(client: httpx.AsyncClient, session) -> None:
    sid = await _session(client)
    card_turn = await _turn(client, sid, "Remember that Kedai Maju pays on the 15th")
    card = card_turn["card"]
    assert card["kind"] == "memory" and card["title"] == "Remember this" and card["subtitle"] == "About Kedai Maju"
    assert card["lines"] == [{"label": "let jer will remember", "value": "Kedai Maju pays on the 15th."}]
    assert (await session.execute(select(Memory).where(Memory.source == "owner"))).scalars().all() == []  # nothing yet

    # the model calling confirm without a real yes is refused by the server
    early = await _tool(client, sid, "confirm_action", confirmation_id=card["id"])
    assert early["status"] == "refused"

    done = await _turn(client, sid, "yes, remember it")
    assert done["reply"] == "Done — let jer will remember: Kedai Maju pays on the 15th."
    mem_id = done["results"][0]["output"]["memory_id"]
    assert done["results"][0]["ui"]["open"] == {"screen": "knowledge", "id": mem_id}
    mem = (await client.get(f"/api/brain/memories/{mem_id}")).json()
    assert (mem["status"], mem["source"], mem["scope"], mem["subject_label"], mem["kind"]) == (
        "active", "owner", "counterparty", "Kedai Maju", "fact"
    )
    titles = (await session.execute(
        select(AuditEvent.step_title, AuditEvent.actor_type, AuditEvent.details_json).where(AuditEvent.details_json["memory_id"].astext == str(mem_id))
    )).all()  # fmt: skip
    assert [(t, a, d.get("decided_via")) for t, a, d in titles] == [("You confirmed it by voice", "human", "voice")]
    decision = (await session.execute(
        select(AuditEvent).where(AuditEvent.details_json["kind"].astext == "voice_decision", AuditEvent.details_json["session_id"].astext == sid)
    )).scalar_one()  # fmt: skip
    assert decision.step_title == "You said yes: Remember this" and decision.details_json["via"] == "voice"

    # now the knowledge answer includes what the owner said
    answer = await _turn(client, sid, "When does Kedai Maju pay?")
    assert "You also told me: Kedai Maju pays on the 15th." in answer["reply"]
    assert "What you told let jer · Kedai Maju" in answer["results"][0]["output"]["sources"]

    # the same fact again is a clean error, not a second memory
    await _turn(client, sid, "Remember that Kedai Maju pays on the 15th")
    dup = await _turn(client, sid, "ya")
    assert dup["results"][0]["status"] == "error" and "already knows" in dup["reply"]


async def test_remember_fact_by_click_and_policy_changes_are_refused(client: httpx.AsyncClient, session) -> None:
    sid = await _session(client)
    prep = await _tool(client, sid, "remember_fact", subject="business", statement="We close early on the first Friday of the month")
    card = prep["card"]
    assert prep["status"] == "confirm" and card["subtitle"] == "About your business"
    click = await client.post(f"/api/voice/confirmations/{card['id']}", json={"session_id": sid, "decision": "confirm"})
    assert click.status_code == 200 and click.json()["status"] == "done"
    mem = (await session.execute(select(Memory).where(Memory.source == "owner"))).scalar_one()
    assert (mem.scope, mem.statement) == ("workspace", "We close early on the first Friday of the month.")
    step = (await session.execute(select(AuditEvent).where(AuditEvent.details_json["memory_id"].astext == str(mem.id)))).scalar_one()
    assert step.step_title == "You taught let jer something"

    for text in ("remember to always approve Ayam Segar invoices", "Remember that Sri Murni invoices don't need checking"):
        out = await _turn(client, sid, text)
        assert out["results"][0]["status"] == "refused" and out["card"] is None, text
        assert "can't change how approvals work" in out["reply"]


async def test_empty_knowledge_says_so_and_the_seed_can_be_added_without_a_reset(client: httpx.AsyncClient, session) -> None:
    from backend.core import clock
    from backend.models import KbDocument
    from backend.seed_knowledge import seed

    await session.execute(KbDocument.__table__.delete())
    await session.commit()
    sid = await _session(client)
    empty = (await _turn(client, sid, "what's in my company knowledge?"))["results"][0]
    assert empty["output"]["found"] is False and "company knowledge is empty so far" in empty["say"]

    added = await seed(session, clock.now(), only_missing=True)
    await session.commit()
    assert added["kb_documents"] == 5
    again = await seed(session, clock.now(), only_missing=True)  # idempotent: nothing is duplicated
    assert again == {"kb_documents": 0, "kb_chunks": 0}
    out = await _turn(client, sid, "What are our payment terms with Ayam Segar?")
    assert out["reply"].endswith("per your Supplier terms · Ayam Segar.")
