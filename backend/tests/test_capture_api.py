"""Capture → Collector (fake mode) → Policy Gate → approvals/audit, through the HTTP API."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import func, select

from backend.core.events import event_bus
from backend.models import Document
from backend.testing import sample_pdf

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("engine")]  # Slice 6c: python and langgraph engines


async def _upload(client: httpx.AsyncClient, key: str) -> dict:
    name, data, media = sample_pdf(key)
    res = await client.post("/api/capture/file", files={"file": (name, data, media)})
    assert res.status_code == 200, res.text
    return res.json()


async def test_clean_small_receipt_auto_posts_green(client: httpx.AsyncClient) -> None:
    before = event_bus.recent(100)[-1].id if event_bus.recent(1) else 0
    body = await _upload(client, "speedmart")
    assert body["tier"] == "green"
    assert body["status"] == "auto_posted"
    assert body["rule_key"] == "confident_and_small"
    assert body["record_code"] == "SA-0430"  # seed ends at SA-0429 (Slice 2 adds SA-0413..SA-0429)
    appr = body["approval"]
    assert appr["amount_sen"] == 2_340 and isinstance(appr["amount_sen"], int)
    assert appr["counterparty_name"] == "99 Speed Mart"
    assert appr["document"]["media_type"] == "application/pdf"
    titles = [s["step_title"] for s in body["audit"]["steps"]]
    assert titles == [
        "PDF received from Chuan Zhe",
        "Read the receipt",
        "Checked for duplicates",
        "Posted automatically",
        "Added to your books",
        "Original saved",
    ]
    read = body["audit"]["steps"][1]["details"]
    assert {f["label"]: f["clarity"] for f in read["fields"]}["Total"] == "Clear"

    # Live SSE events were published after commit
    new_events = [e for e in event_bus.recent(100) if e.id > before]
    assert any(e.type == "capture.processed" and e.tier == "green" for e in new_events)
    assert any(e.type == "audit.step" for e in new_events)


async def test_faded_receipt_needs_approval_with_amount_choices(client: httpx.AsyncClient) -> None:
    body = await _upload(client, "econsave_faded")
    assert body["tier"] == "amber" and body["status"] == "pending"
    appr = body["approval"]
    assert appr["action_type"] == "pick_amount"
    assert appr["alternatives_sen"] == [6_320, 6_820]
    assert appr["subtitle"] == "RM 63.20 or RM 68.20?"
    assert appr["title"] == "Econsave · faded receipt"
    amount_field = next(f for f in appr["fields"] if f["key"] == "amount_sen")
    assert amount_field["clarity"] == "Ambiguous"
    assert body["counts"]["needs_approval"] == 6  # 5 seeded (incl. 2 Chaser reminders) + this faded receipt


async def test_big_bill_waits_for_owner(client: httpx.AsyncClient) -> None:
    body = await _upload(client, "aircond")
    assert (body["tier"], body["rule_key"]) == ("amber", "big_amounts")
    assert body["approval"]["subtitle"] == "Over RM 2,000 cap"
    assert body["approval"]["agent_name"] == "Policy"
    assert body["approval"]["rule"]["order_index"] == 3


async def test_duplicate_invoice_is_blocked_and_file_stored_once(client: httpx.AsyncClient, session) -> None:
    body = await _upload(client, "inv_204")
    assert (body["tier"], body["status"], body["rule_key"]) == ("red", "blocked", "possible_duplicate")
    assert body["duplicate_of"] == "SA-0395"
    assert body["approval"]["action_type"] == "confirm_duplicate"
    assert "SA-0395" in body["approval"]["rationale"]
    assert body["approval"]["title"] == "Syarikat Maju · same invoice twice"

    # SHA-256 dedupe: three documents share the same bytes but point at one stored file
    sha = body["audit"]["steps"][0]["details"]["sha256"]
    paths = (await session.execute(select(Document.file_path).where(Document.sha256 == sha))).scalars().all()
    assert len(paths) == 3 and len(set(paths)) == 1


async def test_same_supplier_same_amount_within_window_is_duplicate(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/capture/text", json={"text": "Isi minyak Petronas RM 86.40 tadi"})
    body = res.json()
    assert body["tier"] == "red"
    assert body["duplicate_of"] == "SA-0409"


async def test_text_capture_manglish(client: httpx.AsyncClient) -> None:
    res = await client.post("/api/capture/text", json={"text": "  tadi isi minyak Shell RM 65.20 untuk van\n"})
    assert res.status_code == 200
    body = res.json()
    appr = body["approval"]
    assert (appr["counterparty_name"], appr["amount_sen"], appr["category"]) == ("Shell", 6_520, "Fuel")
    assert body["tier"] == "green"
    assert appr["original_text"] == "  tadi isi minyak Shell RM 65.20 untuk van\n"
    assert appr["currency"] == "MYR"
    assert appr["document"]["has_file"] is False
    assert body["audit"]["steps"][0]["step_title"] == "Message received from Chuan Zhe"


async def test_text_without_amount_waits_for_owner(client: httpx.AsyncClient) -> None:
    body = (await client.post("/api/capture/text", json={"text": "bayar Ah Seng untuk ais"})).json()
    assert body["tier"] == "amber"
    assert body["approval"]["subtitle"] == "No amount found"


async def test_voice_note_is_transcribed_then_extracted(client: httpx.AsyncClient) -> None:
    res = await client.post(
        "/api/capture/voice", files={"file": ("note.webm", b"\x1aE\xdf\xa3voice-bytes", "audio/webm;codecs=opus")}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["approval"]["transcript"]
    titles = [s["step_title"] for s in body["audit"]["steps"]]
    assert titles[:2] == ["Voice note received from Chuan Zhe", "Transcribed the voice note"]
    doc = body["approval"]["document"]
    served = await client.get(doc["url"])
    assert served.status_code == 200 and served.headers["content-type"].startswith("audio/webm")


async def test_rejects_bad_uploads(client: httpx.AsyncClient) -> None:
    r = await client.post("/api/capture/file", files={"file": ("x.png", b"not really a png", "image/png")})
    assert r.status_code == 415
    r = await client.post("/api/capture/file", files={"file": ("x.gif", b"GIF89a....", "image/gif")})
    assert r.status_code == 415
    r = await client.post("/api/capture/file", files={"file": ("empty.pdf", b"", "application/pdf")})
    assert r.status_code == 400
    r = await client.post("/api/capture/voice", files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415
    r = await client.post("/api/capture/text", json={"text": ""})
    assert r.status_code == 422


async def test_png_upload_accepted_with_real_magic_bytes(client: httpx.AsyncClient, session) -> None:
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    before = (await session.execute(select(func.count()).select_from(Document))).scalar_one()
    r = await client.post("/api/capture/file", files={"file": ("IMG_2041.png", png, "image/png")})
    assert r.status_code == 200
    body = r.json()
    assert body["approval"]["counterparty_name"] == "Kedai Runcit Ah Seng"  # fake generic reading
    assert "Fake mode" in body["approval"]["rationale"]
    after = (await session.execute(select(func.count()).select_from(Document))).scalar_one()
    assert after == before + 1


async def test_document_file_served_and_missing_404(client: httpx.AsyncClient) -> None:
    items = (await client.get("/api/approvals", params={"tab": "blocked"})).json()["items"]
    url = items[0]["document"]["url"]
    r = await client.get(url)
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert (await client.get("/api/documents/99999/file")).status_code == 404
