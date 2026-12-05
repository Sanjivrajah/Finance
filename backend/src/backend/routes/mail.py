"""Email status, manual IMAP check, and fake-mode inbound reply simulator.

Mirrors ``routes/telegram.py``:
* ``GET /api/mail/status`` reports outbound & inbound provider state (never leaks secrets).
* ``POST /api/mail/poll-now`` triggers an immediate IMAP check when ``MAIL_INBOUND_PROVIDER=imap``.
* ``GET /api/mail/outbox`` and ``POST /api/mail/simulate/reply`` only exist in fake mode (404 otherwise).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.channels import mail, mail_inbound, mail_poll
from backend.config import get_settings
from backend.core.clock import Clock, get_clock
from backend.db import get_session, get_session_factory
from backend.demo_docs import demo_documents, ledger_documents, render_pdf
from backend.models import EmailMessage, FollowUp
from backend.services import chaser as chaser_svc
from backend.services import inbox as inbox_svc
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
                    .where(EmailMessage.workspace_id == current_workspace())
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


@router.get("/threads")
async def list_threads(
    tab: Literal["all", "inbox", "sent", "needs_ok"] = "all",
    q: str | None = Query(default=None, max_length=120),
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    """Threaded view of all inbound & outbound emails for the dedicated Finance Inbox."""
    return await inbox_svc.list_threads(session, tab=tab, q=q, now=clk.now())


@router.get("/threads/{thread_id}")
async def get_thread(
    thread_id: str,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    """Full thread detail with chronological messages, HTML previews, attachments, and reply defaults."""
    try:
        return await inbox_svc.get_thread(session, thread_id, now=clk.now())
    except inbox_svc.InboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


class ReplyDraftBody(BaseModel):
    instruction: str | None = Field(default=None, max_length=1000)


@router.post("/threads/{thread_id}/ai-draft")
async def ai_draft_reply(
    thread_id: str,
    body: ReplyDraftBody | None = None,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    """Ask let jer to draft a contextual reply for this thread."""
    from finance_agents import mail_drafter  # lazy: backend never imports agents at load

    try:
        thread = await inbox_svc.get_thread(session, thread_id, now=clk.now())
    except inbox_svc.InboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    company = await chaser_svc._company(session, current_workspace())
    owner = await chaser_svc._owner(session, current_workspace())
    result = await mail_drafter.draft_reply(
        thread=thread,
        instruction=body.instruction if body else None,
        company=company,
        owner=owner,
    )
    return result.to_dict()


class ComposeDraftBody(BaseModel):
    to: str = Field(default="", max_length=255)
    recipient_name: str | None = Field(default=None, max_length=120)
    prompt: str = Field(min_length=2, max_length=1500)
    follow_up_id: int | None = None


@router.post("/ai-draft")
async def ai_draft_new(
    body: ComposeDraftBody,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Ask let jer to draft a new outbound business email from a short prompt."""
    from finance_agents import mail_drafter  # lazy: backend never imports agents at load

    company = await chaser_svc._company(session, current_workspace())
    owner = await chaser_svc._owner(session, current_workspace())
    ctx: dict[str, Any] | None = None
    to_addr = body.to.strip()
    if body.follow_up_id is not None:
        fu = await session.get(FollowUp, body.follow_up_id)
        if fu is not None and fu.workspace_id == current_workspace():
            ctx = {
                "name": fu.counterparty_name,
                "contact_name": fu.recipient_name,
                "invoice_ref": fu.invoice_ref,
                "amount_sen": fu.amount_sen,
            }
            if not to_addr and fu.recipient_contact:
                to_addr = fu.recipient_contact
    elif to_addr:
        bare = mail.extract_email_addr(to_addr)
        fus = list(
            (
                await session.execute(
                    select(FollowUp)
                    .where(FollowUp.workspace_id == current_workspace(), FollowUp.channel == "email")
                    .order_by(FollowUp.updated_at.desc())
                )
            ).scalars()
        )
        matched = next((f for f in fus if mail.extract_email_addr(f.recipient_contact) == bare), None)
        if matched is not None:
            ctx = {
                "name": matched.counterparty_name,
                "contact_name": matched.recipient_name,
                "invoice_ref": matched.invoice_ref,
                "amount_sen": matched.amount_sen,
            }
    result = await mail_drafter.draft_new(
        to=to_addr,
        recipient_name=body.recipient_name,
        prompt=body.prompt,
        company=company,
        owner=owner,
        context=ctx,
    )
    return result.to_dict()


class SendEmailBody(BaseModel):
    to: str = Field(min_length=3, max_length=255)
    subject: str = Field(min_length=1, max_length=250)
    body: str = Field(min_length=2, max_length=6000)
    follow_up_id: int | None = None
    in_reply_to: str | None = Field(default=None, max_length=255)
    references: str | None = Field(default=None, max_length=2000)
    drafted_by: str = Field(default="human", max_length=60)


@router.post("/send")
async def send_email(
    body: SendEmailBody,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    """Queue a direct or AI-drafted Inbox email through Policy Gate Rule #4 (Amber) + 8s Undo."""
    try:
        return await inbox_svc.schedule_email(
            session,
            to=body.to,
            subject=body.subject,
            body=body.body,
            follow_up_id=body.follow_up_id,
            in_reply_to=body.in_reply_to,
            references=body.references,
            drafted_by=body.drafted_by,
            now=clk.now(),
        )
    except inbox_svc.InboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/send/{approval_id}/undo")
async def undo_send_email(
    approval_id: int,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    """Cancel a scheduled Inbox email inside its 8-second Undo window."""
    try:
        return await inbox_svc.undo_email(session, approval_id, now=clk.now())
    except inbox_svc.InboxError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _fake_outbox_only() -> mail.FakeMail:
    if not mail.is_fake_mail():
        raise HTTPException(status_code=404, detail="The email outbox endpoint only exists in MAIL_PROVIDER=fake mode.")
    return mail.fake_mail()


@router.get("/outbox")
async def outbox() -> dict[str, Any]:
    fake = _fake_outbox_only()
    return {"messages": [m.to_dict() for m in fake.outbox][-50:]}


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


@router.post("/simulate/reply")
async def simulate_reply(
    follow_up_id: int = Form(...),
    body: str = Form(..., min_length=1, max_length=4000),
    subject: str | None = Form(default=None, max_length=300),
    from_addr: str | None = Form(default=None, max_length=255),
    from_name: str | None = Form(default=None, max_length=120),
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    """Pretend a customer or supplier replied by email (fake inbound mode only). Runs the exact real handler."""
    if not mail.is_fake_inbound():
        raise HTTPException(status_code=404, detail="The email reply simulator only exists in MAIL_INBOUND_PROVIDER=fake mode.")

    async with get_session_factory()() as session:
        fu = await session.get(FollowUp, follow_up_id)
        if fu is None or fu.workspace_id != current_workspace():
            raise HTTPException(status_code=404, detail="Follow-up not found")
        if fu.status in chaser_svc.CLOSED_STATUSES:
            raise HTTPException(status_code=409, detail=f"Follow-up is already {fu.status}.")
        last_out = (
            await session.execute(
                select(EmailMessage.message_id, EmailMessage.subject)
                .where(EmailMessage.follow_up_id == fu.id, EmailMessage.direction == "out")
                .order_by(EmailMessage.id.desc())
                .limit(1)
            )
        ).first()

    attachments: list[mail.MailAttachment] = []
    if file is not None:
        max_bytes = get_settings().max_upload_mb * 1024 * 1024
        data = await file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise HTTPException(status_code=413, detail="Attachment exceeds MAX_UPLOAD_MB.")
        media = (file.content_type or "application/pdf").split(";")[0].lower()
        if media == "image/jpg":
            media = "image/jpeg"
        if media not in mail_inbound.ALLOWED_ATTACHMENT_TYPES or not ledger.sniff_matches(media, data):
            raise HTTPException(status_code=400, detail="Attachment must be a valid PDF, JPEG, PNG, or WebP file.")
        attachments.append(mail.MailAttachment(filename=ledger.safe_filename(file.filename, fallback="attachment.pdf"), media_type=media, data=data))

    sender_email = (from_addr or fu.recipient_contact or f"accounts@{chaser_svc.slug(fu.counterparty_name)}.my").strip()
    sender_name = (from_name or fu.recipient_name or fu.counterparty_name).strip()
    reply_subject = (subject or (f"Re: {last_out[1]}" if last_out and last_out[1] else f"Re: {fu.invoice_ref or fu.counterparty_name}")).strip()

    inbound = mail.InboundEmail(
        message_id=f"<sim-reply-{fu.id}-{uuid.uuid4().hex[:10]}@sim.local>",
        in_reply_to=last_out[0] if last_out else None,
        references=[last_out[0]] if last_out and last_out[0] else [],
        from_addr=sender_email,
        from_name=sender_name,
        to_addr=mail.extract_email_addr(mail.default_from_addr()) or "finance@kopico.my",
        subject=reply_subject,
        body_text=mail_inbound.strip_quoted_reply(body),
        attachments=attachments,
        received_at=datetime.now(timezone.utc),
    )
    result = await mail_inbound.handle_inbound_email(inbound, provider="fake", follow_up_id=fu.id)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason") or "Could not process simulated reply.")
    return result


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
