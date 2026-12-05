"""Pinned source routes for email status, polling, and simulated intake."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select

from backend.channels import mail, mail_inbound, mail_poll
from backend.config import get_settings
from backend.db import get_session_factory
from backend.demo_docs import demo_documents, ledger_documents, render_pdf
from backend.models import DEFAULT_WORKSPACE_ID, EmailMessage
from backend.services import ledger


router = APIRouter(prefix="/mail", tags=["mail"])


@router.get("/status")
async def status() -> dict[str, Any]:
    s = get_settings()
    client = mail.get_mail()
    return {
        "outbound_provider": s.mail_provider,
        "outbound_connected": client.name in ("fake", "smtp", "resend"),
        "outbound_problem": getattr(client, "reason", None),
        "inbound_provider": s.mail_inbound_provider,
        "inbound_polling": mail_poll.should_poll(s),
        "intake_enabled": s.mail_intake_enabled,
        "mail_from": mail.default_from_addr(s),
        "inbox_address": mail.extract_email_addr(s.imap_user or s.smtp_user or s.mail_from) or None,
        "redirect_to": s.mail_redirect_to.strip() or None,
        "redirect_mode": s.mail_redirect_mode,
        "simulator": mail.is_fake_inbound(),
    }


@router.get("/messages")
async def list_messages(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    """Recent sent & received email records (with classification, follow-up link, and captured records)."""
    async with get_session_factory()() as session:
        rows = list(
            (
                await session.execute(
                    select(EmailMessage)
                    .where(EmailMessage.workspace_id == DEFAULT_WORKSPACE_ID)
                    .order_by(EmailMessage.id.desc())
                    .limit(limit)
                )
            ).scalars()
        )
    return {
        "messages": [
            {
                "id": r.id,
                "direction": r.direction,
                "from_addr": r.from_addr,
                "to_addr": r.to_addr,
                "original_to_addr": r.original_to_addr,
                "subject": r.subject,
                "status": r.status,
                "classification": r.classification,
                "provider": r.provider,
                "follow_up_id": r.follow_up_id,
                "document_id": r.document_id,
                "approval_id": r.approval_id,
                "meta": r.meta_json or {},
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/poll-now")
async def poll_now() -> dict[str, Any]:
    """Run one IMAP poll cycle immediately (real IMAP mode only)."""
    if not mail_poll.should_poll():
        raise HTTPException(status_code=400, detail="Inbound IMAP polling is not enabled (set MAIL_INBOUND_PROVIDER=imap and IMAP credentials).")
    try:
        results = await mail_poll.poll_once()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"IMAP poll failed: {exc.__class__.__name__}") from None
    return {"checked": len(results), "results": results}


INBOUND_SAMPLES: dict[str, tuple[str, str, str, str]] = {
    "supplier_invoice": ("ledger", "sri_inv3307", "accounts@srimurni.my", "Sri Murni Packaging"),
    "duplicate_invoice": ("demo", "inv_204", "accounts@syarikatmaju.my", "Syarikat Maju"),
    "lim_chong_receipt": ("ledger", "lim_chong", "aisyah@kopico.my", "Aisyah"),
    "utility_bill": ("ledger", "tnb", "billing@tnb.com.my", "Tenaga Nasional"),
}


@router.post("/simulate/inbound")
async def simulate_inbound(
    from_addr: str | None = Form(default=None, max_length=255),
    from_name: str | None = Form(default=None, max_length=120),
    subject: str = Form(default="Invoice attached", max_length=300),
    body: str = Form(default="", max_length=4000),
    sample: Literal["supplier_invoice", "duplicate_invoice", "lim_chong_receipt", "utility_bill"] | None = Form(default=None),
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    """Pretend a supplier or staff member emailed a document/CSV/expense note to the finance inbox (fake mode only)."""
    if not mail.is_fake_inbound():
        raise HTTPException(status_code=404, detail="The inbound email simulator only exists in MAIL_INBOUND_PROVIDER=fake mode.")

    attachments: list[mail.MailAttachment] = []
    default_addr, default_name = "supplier@vendor.my", "Supplier"
    if sample:
        bucket, key, default_addr, default_name = INBOUND_SAMPLES[sample]
        spec = (ledger_documents() if bucket == "ledger" else demo_documents())[key]
        attachments.append(mail.MailAttachment(filename=spec.filename, media_type="application/pdf", data=render_pdf(spec)))
    elif file is not None:
        max_bytes = get_settings().max_upload_mb * 1024 * 1024
        data = await file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise HTTPException(status_code=413, detail="Attachment exceeds MAX_UPLOAD_MB.")
        fname = ledger.safe_filename(file.filename, fallback="attachment.pdf")
        media = (file.content_type or "").split(";")[0].lower()
        is_csv = fname.lower().endswith(".csv") and media in mail_inbound.CSV_MIME_ALIASES | {""}
        norm_type = "text/csv" if is_csv else ("image/jpeg" if media == "image/jpg" else media or "application/pdf")
        if norm_type not in mail_inbound.ALLOWED_ATTACHMENT_TYPES:
            raise HTTPException(status_code=400, detail="Attachment must be a PDF, JPEG, PNG, WebP, or bank CSV file.")
        if norm_type != "text/csv" and not ledger.sniff_matches(norm_type, data):
            raise HTTPException(status_code=400, detail="Attachment contents do not match its file type.")
        attachments.append(mail.MailAttachment(filename=fname, media_type=norm_type, data=data))

    inbound = mail.InboundEmail(
        message_id=f"<sim-inbound-{uuid.uuid4().hex[:12]}@sim.local>",
        from_addr=(from_addr or default_addr).strip(),
        from_name=(from_name or default_name).strip(),
        to_addr=mail.extract_email_addr(mail.default_from_addr()) or "finance@kopico.my",
        subject=subject.strip(),
        body_text=mail_inbound.strip_quoted_reply(body),
        attachments=attachments,
        received_at=datetime.now(timezone.utc),
    )
    return await mail_inbound.handle_inbound_email(inbound, provider="fake")
