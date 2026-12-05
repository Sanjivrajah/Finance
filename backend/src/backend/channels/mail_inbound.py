"""Inbound email parsing, loop protection, thread matching, and Orchestrator handoff.

Shared by the real IMAP poller (``mail_poll.py``), the fake-mode simulator (``routes/mail.py``),
and the offline test suite.
"""

from __future__ import annotations

import email
import html
import logging
import re
from datetime import datetime, timezone
from email import policy as email_policy
from email.header import decode_header
from email.utils import parseaddr, parsedate_to_datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.tenancy import current_workspace
from backend.channels.mail import FOLLOW_UP_HEADER, InboundEmail, MailAttachment, extract_email_addr
from backend.config import get_settings
from backend.core import clock
from backend.core.events import event_bus
from backend.db import get_session_factory
from backend.models import EmailMessage, FollowUp, Transaction
from backend.services import chaser as chaser_svc
from backend.services import ledger
from backend.services.audit import commit_and_publish, discard_pending

log = logging.getLogger("finance.mail")

ALLOWED_ATTACHMENT_TYPES: dict[str, str] = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "text/csv": ".csv",
    "application/csv": ".csv",
}
CSV_MIME_ALIASES: frozenset[str] = frozenset({"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain", "application/octet-stream"})
MIN_INLINE_IMAGE_BYTES = 4096

_NEWSLETTER_RE = re.compile(
    r"(?:unsubscribe|manage preferences|view in browser|email preferences|welcome to hostinger|"
    r"verify your email|confirm your email|password reset|one-time passcode|verification code)",
    re.IGNORECASE,
)
_RM_AMOUNT_RE = re.compile(r"(?:\b(?:rm|myr)\s*\d[\d,]*(?:\.\d{1,2})?|\b\d[\d,]*\.\d{2}\s*(?:rm|myr)\b)", re.IGNORECASE)
_FINANCE_KEYWORD_RE = re.compile(
    r"\b(?:invoice|receipt|resit|duitnow|payment|paid|bayar|bil|bill|quotation|sebut harga|claim|transfer|credit note|statement)\b",
    re.IGNORECASE,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_BLOCK_RE = re.compile(r"</?(?:p|div|br|li|tr|h[1-6])[^>]*>", re.IGNORECASE)
_HTML_STYLE_RE = re.compile(r"<(?:script|style)[^>]*>.*?</(?:script|style)>", re.IGNORECASE | re.DOTALL)
_QUOTE_HEADER_RE = re.compile(
    r"^(?:"
    r"On\s+.{5,140}\s+wrote:\s*$"
    r"|On\s+.{5,140}\s*$"  # wrapped Gmail/Apple quote header checked with next line
    r"|-{2,}\s*Original Message\s*-{2,}"
    r"|-{2,}\s*Forwarded message\s*-{2,}"
    r"|From:\s+.+"
    r"|Sent from my (?:iPhone|iPad|Android|Galaxy)"
    r")",
    re.IGNORECASE,
)
_AUTO_SENDER_RE = re.compile(r"^(?:mailer-daemon|postmaster|noreply|no-reply|bounce|donotreply)@", re.IGNORECASE)
_MSG_ID_RE = re.compile(r"<[^<>\s]+>")


def _decode_hdr(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _html_to_text(raw_html: str) -> str:
    cleaned = _HTML_STYLE_RE.sub("", raw_html)
    cleaned = _HTML_BLOCK_RE.sub("\n", cleaned)
    cleaned = _HTML_TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [line.strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)


def strip_quoted_reply(text: str) -> str:
    """Remove quoted history (``On ... wrote:``, ``> `` lines, Outlook headers) from an email reply."""
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return ""
    lines = raw.split("\n")
    kept: list[str] = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(">"):
            if kept:
                break
            continue
        if stripped == "--":  # standard RFC signature delimiter
            if kept:
                break
            continue
        if re.match(r"^On\s+.{5,160}\s+wrote:\s*$", stripped, re.IGNORECASE):
            break
        # Gmail often wraps "On Thu, Dec 3, 2026 at 8:00 PM Name <a@b.com>\nwrote:" across two lines
        if (
            re.match(r"^On\s+.{5,160}$", stripped, re.IGNORECASE)
            and i + 1 < len(lines)
            and re.search(r"wrote:\s*$", lines[i + 1].strip(), re.IGNORECASE)
        ):
            break
        if re.match(r"^-{2,}\s*(?:Original Message|Forwarded message)\s*-{2,}", stripped, re.IGNORECASE):
            break
        if re.match(r"^From:\s+.+@.+", stripped, re.IGNORECASE) and i + 1 < len(lines) and re.match(
            r"^(?:Sent|Date|To):\s+", lines[i + 1].strip(), re.IGNORECASE
        ):
            break
        kept.append(line)
    result = "\n".join(kept).strip()
    # Collapse excess blank lines
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result or raw[:1000]


def parse_raw_email(raw_bytes: bytes, *, max_attachment_bytes: int | None = None) -> InboundEmail:
    """Parse raw RFC-822 bytes into an :class:`InboundEmail` with clean reply text and validated attachments."""
    max_bytes = max_attachment_bytes or (get_settings().max_upload_mb * 1024 * 1024)
    msg = email.message_from_bytes(raw_bytes, policy=email_policy.default)

    from_raw = _decode_hdr(msg.get("From"))
    from_name_raw, from_addr = parseaddr(from_raw)
    from_addr = from_addr.strip().lower()
    from_name = _decode_hdr(from_name_raw) or (from_addr.split("@", 1)[0] if "@" in from_addr else "Sender")

    to_addr = extract_email_addr(_decode_hdr(msg.get("To")))
    subject = _decode_hdr(msg.get("Subject"))
    message_id = (_decode_hdr(msg.get("Message-ID")) or "").strip()
    if not message_id:
        message_id = f"<sha-{ledger.sha256_hex(raw_bytes)[:24]}@inbound.local>"

    in_reply_to = (_decode_hdr(msg.get("In-Reply-To")) or "").strip() or None
    refs_raw = _decode_hdr(msg.get("References"))
    references = _MSG_ID_RE.findall(refs_raw) if refs_raw else []
    if in_reply_to and in_reply_to not in references:
        references.append(in_reply_to)

    received_at = datetime.now(timezone.utc)
    if msg.get("Date"):
        try:
            dt = parsedate_to_datetime(msg.get("Date"))
            if dt is not None:
                received_at = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass

    headers = {
        "auto-submitted": (_decode_hdr(msg.get("Auto-Submitted")) or "").lower(),
        "precedence": (_decode_hdr(msg.get("Precedence")) or "").lower(),
        "x-auto-response-suppress": (_decode_hdr(msg.get("X-Auto-Response-Suppress")) or "").lower(),
        FOLLOW_UP_HEADER.lower(): _decode_hdr(msg.get(FOLLOW_UP_HEADER) or msg.get("X-SusunAI-FollowUp-ID")).strip(),
    }

    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[MailAttachment] = []

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            ctype = (part.get_content_type() or "").lower()
            disp = (part.get_content_disposition() or "").lower()
            filename = _decode_hdr(part.get_filename())
            is_csv = bool(filename and filename.lower().endswith(".csv") and ctype in CSV_MIME_ALIASES) or ctype in ("text/csv", "application/csv")
            if disp == "attachment" or is_csv or (filename and ctype in ALLOWED_ATTACHMENT_TYPES) or ctype == "application/pdf":
                norm_type = "text/csv" if is_csv else ("image/jpeg" if ctype == "image/jpg" else ctype)
                if norm_type not in ALLOWED_ATTACHMENT_TYPES:
                    continue
                payload = part.get_payload(decode=True) or b""
                if not payload or len(payload) > max_bytes:
                    continue
                if disp == "inline" and norm_type.startswith("image/") and len(payload) < MIN_INLINE_IMAGE_BYTES:
                    continue  # ignore tiny signature icons / tracking pixels
                if norm_type != "text/csv" and not ledger.sniff_matches(norm_type, payload):
                    continue
                ext = ALLOWED_ATTACHMENT_TYPES[norm_type]
                safe_name = ledger.safe_filename(filename or f"email-attachment{ext}", fallback=f"attachment{ext}")
                attachments.append(MailAttachment(filename=safe_name, media_type=norm_type, data=payload))
            elif ctype == "text/plain" and disp != "attachment":
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    plain_parts.append(payload.decode(charset, errors="replace"))
            elif ctype == "text/html" and disp != "attachment":
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    html_parts.append(payload.decode(charset, errors="replace"))
    else:
        ctype = (msg.get_content_type() or "text/plain").lower()
        payload = msg.get_payload(decode=True) or b""
        charset = msg.get_content_charset() or "utf-8"
        text = payload.decode(charset, errors="replace")
        if ctype == "text/html":
            html_parts.append(text)
        else:
            plain_parts.append(text)

    body = "\n".join(plain_parts).strip() if plain_parts else _html_to_text("\n".join(html_parts))
    return InboundEmail(
        message_id=message_id,
        from_addr=from_addr,
        from_name=from_name,
        to_addr=to_addr,
        subject=subject,
        body_text=strip_quoted_reply(body),
        in_reply_to=in_reply_to,
        references=references,
        attachments=attachments,
        received_at=received_at,
        headers=headers,
    )


def looks_like_financial_text(inbound: InboundEmail) -> bool:
    """Guard for attachment-less unsolicited emails: require an RM/MYR amount + financial signal and reject newsletters."""
    combined = f"{inbound.subject or ''}\n{inbound.body_text or ''}".strip()
    if len(combined) < 8:
        return False
    if _NEWSLETTER_RE.search(combined):
        return False
    return bool(_RM_AMOUNT_RE.search(combined) and _FINANCE_KEYWORD_RE.search(combined))


def _own_addresses() -> set[str]:
    s = get_settings()
    addrs = {
        extract_email_addr(s.mail_from),
        extract_email_addr(s.smtp_user),
        extract_email_addr(s.imap_user),
    }
    return {a for a in addrs if a}


def skip_reason(inbound: InboundEmail) -> str | None:
    """Return a reason to ignore an inbound message (auto-responder, bounce, or self-loop), else ``None``."""
    sender = extract_email_addr(inbound.from_addr)
    if not sender or "@" not in sender:
        return "missing sender address"
    if sender in _own_addresses():
        return "message from our own mailbox"
    if _AUTO_SENDER_RE.match(sender):
        return "automated bounce / no-reply sender"
    auto = (inbound.headers.get("auto-submitted") or "").lower()
    if auto and auto != "no":
        return f"auto-submitted ({auto})"
    prec = (inbound.headers.get("precedence") or "").lower()
    if prec in ("bulk", "list", "junk", "auto_reply"):
        return f"precedence ({prec})"
    return None


async def match_follow_up(
    session: AsyncSession, inbound: InboundEmail, workspace_id: int | None = None
) -> FollowUp | None:
    """Match an inbound email to an open follow-up via threading headers, invoice/record ref, or sender address."""
    # Bank statement CSVs are always bank-statement intake, never a customer/supplier reply.
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    has_csv = any(a.media_type == "text/csv" or a.filename.lower().endswith(".csv") for a in inbound.attachments)
    if has_csv:
        return None

    # 1. RFC-5322 In-Reply-To / References against our email_messages table
    thread_ids = [mid for mid in [inbound.in_reply_to, *inbound.references] if mid]
    if thread_ids:
        fu_id = (
            await session.execute(
                select(EmailMessage.follow_up_id)
                .where(
                    EmailMessage.workspace_id == workspace_id,
                    EmailMessage.message_id.in_(thread_ids),
                    EmailMessage.follow_up_id.is_not(None),
                )
                .order_by(EmailMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if fu_id is not None:
            fu = await session.get(FollowUp, fu_id)
            if fu is not None and fu.status in chaser_svc.OPEN_STATUSES:
                return fu

    # 2. Explicit follow-up header
    hdr_id = inbound.headers.get(FOLLOW_UP_HEADER.lower())
    if hdr_id and hdr_id.isdigit():
        fu = await session.get(FollowUp, int(hdr_id))
        if fu is not None and fu.workspace_id == workspace_id and fu.status in chaser_svc.OPEN_STATUSES:
            return fu

    open_fus = list(
        (
            await session.execute(
                select(FollowUp)
                .where(
                    FollowUp.workspace_id == workspace_id,
                    FollowUp.channel == "email",
                    FollowUp.status.in_(chaser_svc.OPEN_STATUSES),
                )
                .order_by(FollowUp.updated_at.desc(), FollowUp.id.desc())
            )
        ).scalars()
    )
    if not open_fus:
        return None

    # 3. Invoice reference (INV-1042) or record code (SA-0387) in Subject or Body
    haystack = f"{inbound.subject}\n{inbound.body_text}".upper()
    for fu in open_fus:
        if fu.invoice_ref and fu.invoice_ref.upper() in haystack:
            return fu
    txn_ids = [fu.transaction_id for fu in open_fus if fu.transaction_id]
    if txn_ids:
        txns = {
            t.id: t.record_code
            for t in (await session.execute(select(Transaction).where(Transaction.id.in_(txn_ids)))).scalars()
        }
        for fu in open_fus:
            code = txns.get(fu.transaction_id) if fu.transaction_id else None
            if code and code.upper() in haystack:
                return fu

    # 4. Sender-only fallback (no In-Reply-To / References / invoice ref).
    # Never hijack a brand-new email with attachments (e.g. a fresh invoice/receipt from your personal
    # MAIL_REDIRECT_TO inbox or an existing supplier) into an unrelated open follow-up.
    sender = extract_email_addr(inbound.from_addr)
    is_reply_subject = bool(re.match(r"^(?:re|aw|sv|balas)\s*:", (inbound.subject or "").strip(), re.IGNORECASE))
    redirect_addr = extract_email_addr(get_settings().mail_redirect_to)
    if not is_reply_subject and (inbound.attachments or (redirect_addr and sender == redirect_addr)):
        return None

    for fu in open_fus:
        if extract_email_addr(fu.recipient_contact) == sender:
            return fu

    if is_reply_subject:
        fu_ids = [fu.id for fu in open_fus]
        out_rows = list(
            (
                await session.execute(
                    select(EmailMessage)
                    .where(
                        EmailMessage.workspace_id == workspace_id,
                        EmailMessage.direction == "out",
                        EmailMessage.follow_up_id.in_(fu_ids),
                    )
                    .order_by(EmailMessage.id.desc())
                )
            ).scalars()
        )
        by_id = {fu.id: fu for fu in open_fus}
        for row in out_rows:
            if (extract_email_addr(row.to_addr) == sender or extract_email_addr(row.original_to_addr) == sender) and row.follow_up_id in by_id:
                return by_id[row.follow_up_id]
    return None


async def handle_inbound_email(
    inbound: InboundEmail,
    *,
    provider: str = "imap",
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    follow_up_id: int | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    """Process one incoming email: dedupe, match to an open follow-up, and invoke Orchestrator."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    factory = session_factory or get_session_factory()
    result: dict[str, Any] = {
        "ok": False,
        "kind": "ignored",
        "message_id": inbound.message_id,
        "follow_up_id": None,
        "classification": None,
        "approval_id": None,
        "captured_records": [],
    }
    reason = skip_reason(inbound)
    if reason:
        result["reason"] = reason
        return result

    async with factory() as session:
        existing = (
            await session.execute(
                select(EmailMessage.id).where(
                    EmailMessage.workspace_id == workspace_id,
                    EmailMessage.message_id == inbound.message_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            result.update(ok=True, kind="duplicate")
            return result

        fu: FollowUp | None = None
        if follow_up_id is not None:
            candidate = await session.get(FollowUp, follow_up_id)
            if candidate is not None and candidate.workspace_id == workspace_id and candidate.status in chaser_svc.OPEN_STATUSES:
                fu = candidate
        if fu is None:
            fu = await match_follow_up(session, inbound, workspace_id)

        email_row = EmailMessage(
            workspace_id=workspace_id,
            message_id=inbound.message_id,
            in_reply_to=inbound.in_reply_to,
            references=" ".join(inbound.references) if inbound.references else None,
            direction="in",
            from_addr=inbound.from_addr,
            to_addr=inbound.to_addr,
            subject=(inbound.subject or "")[:300],
            body_text=inbound.body_text,
            follow_up_id=fu.id if fu else None,
            provider=provider,
            status="received" if fu else "ignored",
            meta_json={
                "from_name": inbound.from_name,
                "attachments": [a.summary() for a in inbound.attachments],
            },
            created_at=clock.now(),
        )
        session.add(email_row)
        await session.flush()

        if fu is None:
            s = get_settings()
            has_atts = bool(inbound.attachments)
            can_text = s.mail_intake_text_enabled and looks_like_financial_text(inbound)
            if not s.mail_intake_enabled or (not has_atts and not can_text):
                email_row.classification = "non_financial"
                await session.commit()
                result.update(
                    ok=True,
                    kind="ignored",
                    classification="non_financial",
                    reason="No open follow-up matched and no financial document/content detected.",
                )
                return result

            # Unsolicited financial email → route through Orchestrator intake (PDF/image/CSV/text)
            email_row.status = "received"
            await session.commit()  # persist dedupe row before Collector/Bank commits run
            try:
                from finance_agents.orchestrator import Orchestrator  # lazy: backend never imports agents at load

                orch = Orchestrator.from_settings()
                intake = await orch.handle_inbound_email_intake(
                    session, inbound=inbound, email_row=email_row, allow_text=can_text
                )
            except Exception as exc:
                discard_pending(session)
                await session.rollback()
                log.exception("Inbound email intake failed for %s: %s", inbound.message_id, exc)
                result["reason"] = str(exc)
                return result

            await commit_and_publish(session)
            captured = intake.get("captured_records", [])
            bank_imports = intake.get("bank_imports", [])
            if captured or bank_imports:
                summary_bits = []
                if captured:
                    summary_bits.append(f"{len(captured)} document{'s' if len(captured) != 1 else ''} ({', '.join(captured)})")
                if bank_imports:
                    summary_bits.append(f"{len(bank_imports)} bank CSV")
                event_bus.publish(
                    "mail.intake",
                    agent="Email",
                    summary=f"Email from {inbound.from_name} → filed {' + '.join(summary_bits)}",
                    data={
                        "from": inbound.from_addr,
                        "subject": inbound.subject,
                        "captured_records": captured,
                        "bank_imports": bank_imports,
                    },
                )
                result.update(
                    ok=True,
                    kind="intake",
                    classification=intake.get("classification"),
                    captured_records=captured,
                    bank_imports=bank_imports,
                    resolved=intake.get("resolved", []),
                )
            else:
                result.update(
                    ok=True,
                    kind="ignored",
                    classification=intake.get("classification", "non_financial"),
                    reason="Attachments/body did not contain a financial document.",
                )
            return result

        result["follow_up_id"] = fu.id
        event_bus.publish(
            "mail.received",
            agent="Email",
            summary=f"Email reply from {inbound.from_name} · {fu.counterparty_name}",
            data={"follow_up_id": fu.id, "from": inbound.from_addr, "subject": inbound.subject},
        )

        try:
            from finance_agents.orchestrator import Orchestrator  # lazy: backend never imports agents at load

            orch = Orchestrator.from_settings()
            handled = await orch.handle_inbound_email_reply(session, fu=fu, inbound=inbound, email_row=email_row)
        except Exception as exc:
            discard_pending(session)
            await session.rollback()
            log.exception("Inbound email handling failed for %s: %s", inbound.message_id, exc)
            result["reason"] = str(exc)
            return result

        await commit_and_publish(session)
        if handled.get("approval_id") and orch.chaser is not None:
            await orch.chaser.notify_owner([handled["approval_id"]])
        result.update(
            ok=True,
            kind="reply",
            classification=handled.get("classification"),
            approval_id=handled.get("approval_id"),
            captured_records=handled.get("captured_records", []),
            next_nudge_at=handled.get("next_nudge_at"),
        )
        return result
