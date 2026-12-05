"""Verify email uses the shared receipt vault and replay protection."""

from email.message import EmailMessage

import httpx
import pytest
from sqlalchemy import func, select

from backend.app import create_app
from backend.channels import mail_poll
from backend.config import Settings, get_settings
from backend.models import Document, EmailMessage as StoredEmail
from backend.testing import sample_pdf


@pytest.mark.db
@pytest.mark.parametrize("channel", ["web", "telegram"])
async def test_email_reuses_proof_from_other_channels(client, session, tg, engine, channel):
    path = "/api/capture/file" if channel == "web" else "/api/telegram/simulate/message"
    upload = sample_pdf("speedmart")
    first = await client.post(path, files={"file": upload})
    assert first.status_code == 200, first.text
    first_result = first.json()
    first_code = first_result["record_code"] if channel == "web" else first_result["result"]["record_code"]

    emailed = await client.post("/api/mail/simulate/inbound", files={"file": upload})
    assert emailed.status_code == 200, emailed.text
    result = emailed.json()
    assert result["classification"] == "intake_document"
    [second_code] = result["captured_records"]
    approval = (await client.get("/api/approvals", params={"q": second_code})).json()["items"][0]
    assert (approval["tier"], approval["status"], approval["duplicate_of"]["record_code"]) == ("red", "blocked", first_code)
    served = await client.get(approval["document"]["url"])
    assert served.status_code == 200 and served.content == upload[1]

    second = await session.get(Document, approval["document"]["id"])
    docs = (await session.scalars(select(Document).where(Document.sha256 == second.sha256))).all()
    assert len(docs) == 2
    assert {doc.channel for doc in docs} == {channel, "email"}
    assert second.file_path and {doc.file_path for doc in docs} == {second.file_path}


@pytest.mark.db
async def test_imap_replay_captures_message_once(session, monkeypatch):
    name, data, _ = sample_pdf("speedmart")
    email = EmailMessage()
    email["From"] = "staff@demo.example"
    email["To"] = "finance@demo.example"
    email["Subject"] = "Receipt attached"
    email["Message-ID"] = "<same-message@demo.example>"
    email.set_content("Here is my receipt.")
    email.add_attachment(data, maintype="application", subtype="pdf", filename=name)
    monkeypatch.setattr(mail_poll, "_fetch_recent_sync", lambda *args: [email.as_bytes()])
    settings = Settings(
        mail_inbound_provider="imap",
        imap_host="imap.demo.example",
        imap_user="finance@demo.example",
        imap_password="test-only",
    )

    [first] = await mail_poll.poll_once(settings)
    [repeat] = await mail_poll.poll_once(settings)
    assert first["classification"] == "intake_document" and len(first["captured_records"]) == 1
    assert repeat["kind"] == "duplicate" and repeat["captured_records"] == []
    count = await session.scalar(select(func.count()).select_from(StoredEmail).where(StoredEmail.message_id == email["Message-ID"]))
    assert count == 1


async def test_email_simulator_requires_local_opt_in(monkeypatch):
    monkeypatch.delenv("MAIL_SIMULATOR_ENABLED", raising=False)
    get_settings.cache_clear()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://localhost") as client:
            result = await client.post("/api/mail/simulate/inbound", data={"sample": "supplier_invoice"})
        assert result.status_code == 404
    finally:
        get_settings.cache_clear()
