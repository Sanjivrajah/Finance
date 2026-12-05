"""Pinned source tests for inbound email parsing and financial intake."""

from email.message import EmailMessage as MimeEmailMessage

import httpx
import pytest

from backend.channels import mail, mail_inbound
from backend.config import get_settings


def test_parse_raw_email_strips_quotes_and_validates_attachments() -> None:
    msg = MimeEmailMessage()
    msg["From"] = "Encik Ali <ali@kedaimaju.my>"
    msg["To"] = "finance@kopico.com"
    msg["Subject"] = "Re: INV-1042 is now 11 days overdue"
    msg["Message-ID"] = "<reply-001@kedaimaju.my>"
    msg["In-Reply-To"] = "<susunai-fu-1@kopico.com>"
    msg.set_content(
        "Hi team,\n\nWe will pay by Friday, sorry for the delay!\n\n"
        "On Thu, Dec 3, 2026 at 8:00 PM Kopi & Co <finance@kopico.com>\n"
        "wrote:\n"
        "> Hi Encik Ali, INV-1042 is overdue.\n"
    )
    msg.add_attachment(b"%PDF-1.4\nfake-slip", maintype="application", subtype="pdf", filename="duitnow-slip.pdf")
    # Bogus spoofed PDF (wrong magic bytes) must be dropped
    msg.add_attachment(b"not-really-a-pdf", maintype="application", subtype="pdf", filename="evil.pdf")

    parsed = mail_inbound.parse_raw_email(msg.as_bytes())
    assert parsed.from_addr == "ali@kedaimaju.my"
    assert parsed.from_name == "Encik Ali"
    assert parsed.in_reply_to == "<susunai-fu-1@kopico.com>"
    assert "We will pay by Friday" in parsed.body_text
    assert "INV-1042 is overdue" not in parsed.body_text
    assert [a.filename for a in parsed.attachments] == ["duitnow-slip.pdf"]


def test_skip_reason_blocks_auto_responders_and_self_loops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_FROM", "finance@kopico.com")
    get_settings.cache_clear()
    try:
        self_msg = mail.InboundEmail(
            message_id="<m1@kopico.com>", from_addr="finance@kopico.com", from_name="Us",
            to_addr="finance@kopico.com", subject="Loop", body_text="Hello",
        )
        assert mail_inbound.skip_reason(self_msg) == "message from our own mailbox"

        bounce = mail.InboundEmail(
            message_id="<m2@mx.com>", from_addr="mailer-daemon@mx.com", from_name="Mailer",
            to_addr="finance@kopico.com", subject="Undelivered", body_text="550 user unknown",
        )
        assert mail_inbound.skip_reason(bounce) is not None

        auto = mail.InboundEmail(
            message_id="<m3@cust.my>", from_addr="ali@kedaimaju.my", from_name="Ali",
            to_addr="finance@kopico.com", subject="Auto", body_text="Out",
            headers={"auto-submitted": "auto-replied"},
        )
        assert mail_inbound.skip_reason(auto) is not None
    finally:
        get_settings.cache_clear()


# --------------------------------------------------------------------------------------- DB end-to-end tests


pytestmark_db = pytest.mark.db


def test_looks_like_financial_text_and_csv_parsing() -> None:
    good = mail.InboundEmail(
        message_id="<f1@x>", from_addr="staff@kopico.my", from_name="Ravi", to_addr="finance@kopico.com",
        subject="Fuel receipt", body_text="Paid RM 65.20 at Petronas for van delivery today.",
    )
    assert mail_inbound.looks_like_financial_text(good) is True

    newsletter = mail.InboundEmail(
        message_id="<f2@x>", from_addr="promo@hostinger.com", from_name="Hostinger", to_addr="finance@kopico.com",
        subject="Welcome to Hostinger! Save RM 99 on invoice tools", body_text="Click here to unsubscribe anytime.",
    )
    assert mail_inbound.looks_like_financial_text(newsletter) is False

    chatter = mail.InboundEmail(
        message_id="<f3@x>", from_addr="friend@gmail.com", from_name="Friend", to_addr="finance@kopico.com",
        subject="Lunch?", body_text="Hey want to grab coffee later?",
    )
    assert mail_inbound.looks_like_financial_text(chatter) is False

    # CSV attachment in raw MIME email is extracted cleanly
    msg = MimeEmailMessage()
    msg["From"] = "Accountant <acc@kopico.my>"
    msg["To"] = "finance@kopico.com"
    msg["Subject"] = "Maybank Nov statement"
    msg["Message-ID"] = "<csv-1@kopico.my>"
    msg.set_content("Attached is this month's bank statement.")
    msg.add_attachment(
        b"Date,Description,Debit,Credit,Balance\n01/12/2026,DuitNow Transfer,,100.00,5000.00\n",
        maintype="text",
        subtype="csv",
        filename="maybank-dec.csv",
    )
    parsed = mail_inbound.parse_raw_email(msg.as_bytes())
    assert [(a.filename, a.media_type) for a in parsed.attachments] == [("maybank-dec.csv", "text/csv")]


@pytest.mark.db
async def test_unsolicited_supplier_invoice_and_missing_receipt_close_via_email(
    client: httpx.AsyncClient, mail_fake
) -> None:
    # 1. Supplier emails a PDF invoice directly to the finance inbox
    res = await client.post(
        "/api/mail/simulate/inbound",
        data={"sample": "supplier_invoice", "subject": "Invoice INV-3307 attached"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True and body["kind"] == "intake" and body["classification"] == "intake_document"
    assert len(body["captured_records"]) == 1

    # 2. Staff emails the missing Lim Chong Hardware receipt → closes the missing_receipt follow-up!
    rcpt = await client.post(
        "/api/mail/simulate/inbound",
        data={"sample": "lim_chong_receipt", "subject": "Lim Chong receipt", "body": "Here is the receipt!"},
    )
    assert rcpt.status_code == 200, rcpt.text
    rbody = rcpt.json()
    assert rbody["ok"] is True and rbody["kind"] == "intake" and len(rbody["resolved"]) == 1

    # Missing receipts tab now has 0 open loops
    mr = (await client.get("/api/follow-ups", params={"tab": "missing_receipt"})).json()
    assert mr["summary"]["open_count"] == 0

    # 3. Email messages log records both inbound emails cleanly
    msgs = (await client.get("/api/mail/messages")).json()["messages"]
    assert len(msgs) >= 2 and msgs[0]["classification"] == "intake_document"


@pytest.mark.db
async def test_unsolicited_bank_csv_text_expense_and_newsletter_ignored(
    client: httpx.AsyncClient, mail_fake
) -> None:
    # 1. Bank statement CSV emailed to the inbox is imported & audited
    csv_bytes = (
        b"Date,Description,Reference,Debit,Credit,Balance\n"
        b"02/12/2026,DUITNOW TRANSFER KEDAI MAJU,DN-998811,,4200.00,57843.40\n"
    )
    csv_res = await client.post(
        "/api/mail/simulate/inbound",
        data={"from_addr": "owner@kopico.my", "from_name": "Chuan Zhe", "subject": "Bank CSV"},
        files={"file": ("maybank-dec-2026.csv", csv_bytes, "text/csv")},
    )
    assert csv_res.status_code == 200, csv_res.text
    assert csv_res.json()["kind"] == "intake" and csv_res.json()["classification"] == "intake_bank_csv"
    assert csv_res.json()["bank_imports"][0]["new_lines"] == 1

    # 2. Plain-text financial email creates an expense transaction
    txt_res = await client.post(
        "/api/mail/simulate/inbound",
        data={
            "from_addr": "ravi@kopico.my",
            "from_name": "Ravi",
            "subject": "Petty cash receipt",
            "body": "Paid RM 48.50 receipt for Grab delivery supplies today.",
        },
    )
    assert txt_res.status_code == 200, txt_res.text
    assert txt_res.json()["kind"] == "intake" and txt_res.json()["classification"] == "intake_text"
    assert len(txt_res.json()["captured_records"]) == 1

    # 3. Newsletter / spam email is cleanly ignored without creating any transaction
    spam_res = await client.post(
        "/api/mail/simulate/inbound",
        data={
            "from_addr": "marketing@hostinger.com",
            "from_name": "Hostinger",
            "subject": "Welcome to Hostinger! Save RM 120 on invoice hosting",
            "body": "Upgrade today or click unsubscribe.",
        },
    )
    assert spam_res.status_code == 200, spam_res.text
    assert spam_res.json()["kind"] == "ignored" and spam_res.json()["classification"] == "non_financial"
    assert spam_res.json()["captured_records"] == []
