"""Company Brain (Slice 6a): embeddings, the memory service and /api/brain/* — learned from owner decisions."""

from __future__ import annotations

import math

import httpx
import pytest
from sqlalchemy import select

from backend.core.embeddings import FakeEmbedder, fake_vector
from backend.models import AuditEvent
from backend.testing import sample_pdf

pytestmark = pytest.mark.db


def _cos(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_fake_embedder_is_deterministic_unit_length_and_ranks_by_meaning() -> None:
    a = fake_vector("Econsave receipts go under Kopi ingredients")
    assert a == fake_vector("Econsave receipts go under Kopi ingredients")
    assert len(a) == 1536 and math.isclose(math.sqrt(sum(v * v for v in a)), 1.0, rel_tol=1e-9)
    near = fake_vector("Which category for Econsave ingredients?")
    far = fake_vector("Payroll is paid on the 4th to nine staff")
    assert _cos(a, near) > _cos(a, far)
    assert FakeEmbedder.model == "fake-hash-v1"


async def _upload(client: httpx.AsyncClient, key: str) -> dict:
    name, data, media = sample_pdf(key)
    res = await client.post("/api/capture/file", files={"file": (name, data, media)})
    assert res.status_code == 200, res.text
    return res.json()


async def _memories(client: httpx.AsyncClient, **params: str) -> list[dict]:
    return (await client.get("/api/brain/memories", params=params)).json()["items"]


async def test_seed_starts_learning_from_the_owners_econsave_correction(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/brain/memories")).json()
    assert body["counts"] == {"active": 0, "proposed": 1, "archived": 0}
    (mem,) = body["items"]
    assert (mem["subject_label"], mem["kind"], mem["value"]) == ("Econsave", "category", {"category": "Kopi ingredients"})
    assert mem["statement"] == "File Econsave under “Kopi ingredients”."
    assert mem["progress"] == {"required": 2, "net": 1, "label": "Learning · 1 of 2"}
    assert mem["evidence_codes"] == ["SA-0396"]
    detail = (await client.get(f"/api/brain/memories/{mem['id']}")).json()
    assert [(e["record_code"], e["signal"], e["step_title"]) for e in detail["evidence"]] == [
        ("SA-0396", "supports", "You edited and approved it")
    ]
    steps = (await client.get("/api/audit/SA-0396")).json()["steps"]
    assert [s["step_title"] for s in steps][-2:] == ["Added to your books", "Started learning"]


async def test_second_correction_activates_and_the_next_receipt_uses_it(client: httpx.AsyncClient) -> None:
    faded = await _upload(client, "econsave_faded")
    assert faded["approval"]["category"] == "Ingredients"  # still only 1 of 2: not used yet
    assert faded["approval"]["memory_used"] == []
    r = await client.post(
        f"/api/approvals/{faded['approval']['id']}/decide",
        json={"decision": "edit_approve", "edits": {"category": "Kopi ingredients"}},
    )
    assert r.status_code == 200, r.text
    (mem,) = await _memories(client, status="active")
    assert mem["evidence_codes"] == ["SA-0396", faded["record_code"]]
    assert mem["progress"]["label"] == "Active"
    titles = [s["step_title"] for s in (await client.get(f"/api/audit/{faded['record_code']}")).json()["steps"]]
    assert titles[-1] == "Learned something new"

    clean = await _upload(client, "econsave_dec")
    assert clean["tier"] == "green" and clean["status"] == "auto_posted"  # same tier it would get without memory
    appr = clean["approval"]
    assert appr["category"] == "Kopi ingredients"
    assert [(u["field"], u["from"], u["to"]) for u in appr["memory_used"]] == [("category", "Ingredients", "Kopi ingredients")]
    cat = next(f for f in appr["fields"] if f["key"] == "category")
    assert (cat["value"], cat["note"]) == ("Kopi ingredients", "Learned from your past decisions")
    steps = clean["audit"]["steps"]
    assert [s["step_title"] for s in steps][:3] == ["PDF received from Chuan Zhe", "Read the receipt", "Used what Susun AI knows"]
    assert steps[2]["details"]["memory_ids"] == [mem["id"]]
    used = (await client.get(f"/api/brain/memories/{mem['id']}")).json()
    assert used["use_count"] == 1 and used["last_used_at"]


async def test_forgetting_a_memory_stops_it_being_used(client: httpx.AsyncClient, session) -> None:
    (mem,) = await _memories(client)
    assert (await client.post(f"/api/brain/memories/{mem['id']}/confirm")).json()["memory"]["status"] == "active"
    r = await client.post(f"/api/brain/memories/{mem['id']}/forget")
    assert r.status_code == 200 and r.json()["memory"]["status"] == "archived"
    assert (await client.post(f"/api/brain/memories/{mem['id']}/forget")).status_code == 409
    clean = await _upload(client, "econsave_dec")
    assert clean["approval"]["category"] == "Ingredients" and clean["approval"]["memory_used"] == []
    titles = (
        await session.execute(
            select(AuditEvent.step_title).where(AuditEvent.actor_type == "human", AuditEvent.record_code.is_(None))
        )
    ).scalars().all()
    assert {"You confirmed what Susun AI learned", "You told Susun AI to forget"} <= set(titles)


async def test_owner_facts_edit_search_and_validation(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/brain/memories", json={"statement": "We are closed on Mondays, so no deliveries come in."})
    assert r.status_code == 201, r.text
    fact = r.json()["memory"]
    assert (fact["status"], fact["source"], fact["scope"], fact["progress"]["label"]) == (
        "active", "owner", "workspace", "You told Susun AI"
    )
    assert (await client.post("/api/brain/memories", json={"statement": "We are closed on Mondays, so no deliveries come in."})).status_code == 409
    assert (await client.post("/api/brain/memories", json={"statement": "Pays late", "scope": "counterparty"})).status_code == 400
    assert (await client.post("/api/brain/memories", json={"statement": "x"})).status_code == 422

    edited = await client.put(f"/api/brain/memories/{fact['id']}", json={"statement": "We are closed on Mondays and public holidays."})
    assert edited.json()["memory"]["statement"] == "We are closed on Mondays and public holidays."
    found = (await client.get("/api/brain/search", params={"q": "Are we closed on public holidays?"})).json()["memories"]
    assert found[0]["id"] == fact["id"] and found[0]["score"] > found[-1]["score"]
    assert (await client.get("/api/brain/memories/9999")).status_code == 404


async def test_relearn_rebuilds_the_same_memories(client: httpx.AsyncClient) -> None:
    before = await _memories(client)
    r = await client.post("/api/brain/relearn")
    assert r.status_code == 200 and r.json()["counts"] == {"active": 0, "proposed": 1, "archived": 0}
    after = await _memories(client)
    assert [(m["subject_key"], m["kind"], m["value"], m["evidence_codes"]) for m in after] == [
        (m["subject_key"], m["kind"], m["value"], m["evidence_codes"]) for m in before
    ]
