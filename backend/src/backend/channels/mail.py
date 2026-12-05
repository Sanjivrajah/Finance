"""Outbound email adapters: Fake (in-memory/outbox), SMTP (Hostinger/Gmail/etc.), and Resend API.

Mirrors ``backend.channels.telegram``:
* ``MAIL_PROVIDER=fake`` (default, tests) records emails in an in-memory outbox (status ``recorded``).
* ``MAIL_PROVIDER=smtp`` sends via SMTP_SSL (port 465) or STARTTLS (port 587) in a worker thread.
* ``MAIL_PROVIDER=resend`` sends via ``POST https://api.resend.com/emails`` using ``httpx``.

Secrets (SMTP password, Resend API key) are scrubbed from every error message and never logged.
Demo safety: ``MAIL_REDIRECT_TO`` + ``MAIL_REDIRECT_MODE=demo_only`` redirects fake seeded domains
(e.g. ``ali@kedaimaju.my``) to a real inbox so they never bounce, while letting real edited addresses
(like a judge's inbox) go straight through.
"""

from __future__ import annotations

import asyncio
import base64
import html
import logging
import smtplib
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage as MimeEmailMessage
from email.utils import formatdate, parseaddr
from typing import Any, Protocol

import httpx

from backend.tenancy import current_workspace
from backend.config import Settings, get_settings

log = logging.getLogger("finance.mail")

FOLLOW_UP_HEADER = "X-Let-Jer-FollowUp-ID"

RESEND_API_URL = "https://api.resend.com/emails"

DEMO_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "kedaimaju.my",
        "cafebunga.my",
        "apextrading.my",
        "restoranselera.my",
        "ayamsegar.my",
        "syarikatmaju.my",
        "example.com",
        "example.my",
        "test.local",
        "test",
    }
)


class MailError(RuntimeError):
    """An email send/receive call failed. The message never contains passwords or API keys."""


@dataclass(frozen=True)
class MailAttachment:
    filename: str
    media_type: str
    data: bytes
    content_id: str | None = None

    def summary(self) -> dict[str, Any]:
        return {"filename": self.filename, "media_type": self.media_type, "size": len(self.data)}


@dataclass
class OutboundEmail:
    to: str
    subject: str
    body: str
    html_body: str | None = None
    from_addr: str = ""
    reply_to: str | None = None
    message_id: str | None = None
    in_reply_to: str | None = None
    references: str | None = None
    attachments: list[MailAttachment] = field(default_factory=list)
    original_to: str | None = None
    redirected: bool = False
    follow_up_id: int | None = None
    attempt: int | None = None
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "to": self.to,
            "original_to": self.original_to,
            "redirected": self.redirected,
            "from_addr": self.from_addr,
            "reply_to": self.reply_to,
            "subject": self.subject,
            "body": self.body,
            "html_body": self.html_body,
            "message_id": self.message_id,
            "in_reply_to": self.in_reply_to,
            "references": self.references,
            "attachments": [a.summary() for a in self.attachments],
            "follow_up_id": self.follow_up_id,
            "attempt": self.attempt,
            "at": self.at,
        }


@dataclass
class InboundEmail:
    message_id: str
    from_addr: str
    from_name: str
    to_addr: str
    subject: str
    body_text: str
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list)
    attachments: list[MailAttachment] = field(default_factory=list)
    received_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class MailSendResult:
    status: str  # sent | recorded
    message_id: str
    provider: str
    delivered_to: str
    original_to: str
    redirected: bool = False


class MailClient(Protocol):
    name: str

    async def send(self, email: OutboundEmail) -> MailSendResult: ...


def extract_email_addr(raw: str | None) -> str:
    """Return the bare lowercase email address from ``'Name <a@b.com>'`` or ``'a@b.com'``."""
    _, addr = parseaddr(raw or "")
    return addr.strip().lower()


def is_demo_email(addr: str | None) -> bool:
    """True when ``addr`` belongs to one of the seeded fake demo domains."""
    clean = extract_email_addr(addr)
    if "@" not in clean:
        return True
    domain = clean.rsplit("@", 1)[1].lower()
    return domain in DEMO_EMAIL_DOMAINS or domain.endswith(".example") or domain.endswith(".test")


def resolve_recipient(to_addr: str, settings: Settings | None = None) -> tuple[str, bool]:
    """Return ``(delivered_to, redirected)`` respecting ``MAIL_REDIRECT_TO`` and ``MAIL_REDIRECT_MODE``."""
    s = settings or get_settings()
    target = to_addr.strip()
    redirect = s.mail_redirect_to.strip()
    mode = (s.mail_redirect_mode or "demo_only").strip().lower()
    if not redirect or mode == "off":
        return target, False
    if extract_email_addr(target) == extract_email_addr(redirect):
        return target, False
    if mode == "all":
        return redirect, True
    if mode == "demo_only" and is_demo_email(target):
        return redirect, True
    return target, False


def default_from_addr(settings: Settings | None = None) -> str:
    s = settings or get_settings()
    if s.mail_from.strip():
        return s.mail_from.strip()
    if s.smtp_user.strip():
        return s.smtp_user.strip()
    return "let jer <noreply@letjer.local>"


def make_message_id(from_addr: str, tag: str) -> str:
    """Generate a valid RFC-5322 Message-ID on the sender's domain for clean reply threading."""
    bare = extract_email_addr(from_addr)
    domain = bare.rsplit("@", 1)[1] if "@" in bare else "letjer.local"
    return f"<let-jer-{tag}-{uuid.uuid4().hex[:10]}@{domain}>"


def _effective_body(email: OutboundEmail) -> str:
    if email.redirected and email.original_to:
        banner = f"[let jer Demo Redirect — originally addressed to {email.original_to}]\n\n"
        return banner + email.body
    return email.body


def render_email_html(
    *,
    company_name: str = "Kopi & Co Sdn Bhd",
    subject: str = "",
    body: str = "",
    redirected: bool = False,
    original_to: str | None = None,
    invoice_ref: str | None = None,
    amount_rm: str | None = None,
    due_date_label: str | None = None,
    show_bank_details: bool = False,
    bank_details: str = "Maybank 5123 4567 8901",
    qr_cid: str | None = None,
) -> str:
    """Render a clean, light-themed branded HTML email with full ``html.escape`` protection."""
    esc = lambda value: html.escape(str(value), quote=True)  # noqa: E731
    safe_company = esc(company_name or "Kopi & Co Sdn Bhd")
    safe_subject = esc(subject or "")

    redirect_banner = ""
    if redirected and original_to:
        redirect_banner = (
            '<div style="margin:0 0 18px;padding:10px 14px;border-radius:8px;'
            "background:#FFF3DD;border:1px solid #F3D19C;color:#8A5806;"
            'font-size:12.5px;line-height:1.45;">'
            f"<strong>Demo redirect</strong> — originally addressed to {esc(original_to)}"
            "</div>"
        )

    normalized = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    paragraphs = [p.strip() for p in normalized.split("\n\n") if p.strip()]
    body_html = "".join(
        '<p style="margin:0 0 14px;color:#0E1020;font-size:14px;line-height:1.6;">'
        + "<br>".join(esc(line) for line in p.split("\n"))
        + "</p>"
        for p in paragraphs
    )

    rows: list[tuple[str, str, bool]] = []
    if invoice_ref:
        rows.append(("Invoice Ref", esc(invoice_ref), True))
    if amount_rm:
        rows.append(("Amount", esc(amount_rm), False))
    if due_date_label:
        rows.append(("Due Date", esc(due_date_label), False))
    if show_bank_details and bank_details:
        rows.append(("Bank Transfer", esc(bank_details), False))

    summary_card = ""
    if rows or qr_cid:
        tr_html = "".join(
            "<tr>"
            '<td style="padding:6px 12px 6px 0;color:#5B5F73;font-size:12.5px;white-space:nowrap;vertical-align:top;">'
            f"{label}</td>"
            '<td style="padding:6px 0;color:#0E1020;font-size:13.5px;font-weight:600;vertical-align:top;'
            + ("font-family:'JetBrains Mono',ui-monospace,Menlo,monospace;" if is_mono else "font-variant-numeric:tabular-nums;")
            + f'">{val}</td>'
            "</tr>"
            for label, val, is_mono in rows
        )
        qr_block = ""
        if qr_cid:
            safe_cid = esc(qr_cid)
            qr_block = (
                '<div style="margin-top:14px;padding-top:14px;border-top:1px solid #E2E8F2;text-align:center;">'
                f'<img src="cid:{safe_cid}" alt="DuitNow QR" width="152" height="152" '
                'style="display:inline-block;border:1px solid #E2E8F2;border-radius:10px;background:#FFFFFF;padding:6px;">'
                '<div style="margin-top:8px;color:#5B5F73;font-size:12px;">'
                "Scan with DuitNow QR (any Malaysian banking or e-wallet app)"
                "</div></div>"
            )
        summary_card = (
            '<div style="margin:18px 0 6px;padding:16px 18px;border-radius:12px;'
            'background:#F2F8FC;border:1px solid #E2E8F2;">'
            '<div style="margin:0 0 10px;font-size:11px;font-weight:700;letter-spacing:0.06em;'
            'text-transform:uppercase;color:#0A3D91;">Payment summary</div>'
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="width:100%;border-collapse:collapse;">{tr_html}</table>'
            f"{qr_block}"
            "</div>"
        )

    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        f"<title>{safe_subject}</title></head>"
        '<body style="margin:0;padding:24px 12px;background:#F6F7F9;'
        "font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0E1020;\">"
        '<div style="max-width:600px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F2;'
        'border-radius:16px;overflow:hidden;">'
        '<div style="height:4px;background:#1B6FD0;"></div>'
        '<div style="padding:22px 26px 16px;border-bottom:1px solid #ECEFF3;">'
        f'<div style="font-size:18px;font-weight:700;color:#0E1020;letter-spacing:-0.01em;">{safe_company}</div>'
        '<div style="margin-top:2px;font-size:12px;color:#5B5F73;">Accounts &amp; Finance</div>'
        "</div>"
        '<div style="padding:22px 26px 18px;">'
        f"{redirect_banner}"
        f"{body_html}"
        f"{summary_card}"
        "</div>"
        '<div style="padding:14px 26px;background:#F7F9FC;border-top:1px solid #ECEFF3;'
        'font-size:11.5px;color:#5B5F73;line-height:1.5;">'
        f"Sent by {safe_company} via let jer · Reply directly to this email if you have any questions."
        "</div>"
        "</div></body></html>"
    )


def _build_mime(email: OutboundEmail, from_addr: str, reply_to: str | None) -> MimeEmailMessage:
    msg = MimeEmailMessage()
    msg["From"] = from_addr
    msg["To"] = email.to
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"] = email.subject
    msg["Date"] = formatdate(localtime=False)
    if email.message_id:
        msg["Message-ID"] = email.message_id
    if email.in_reply_to:
        msg["In-Reply-To"] = email.in_reply_to
    if email.references:
        msg["References"] = email.references
    if email.follow_up_id is not None:
        msg[FOLLOW_UP_HEADER] = str(email.follow_up_id)
    msg.set_content(_effective_body(email), subtype="plain", charset="utf-8")
    if email.html_body:
        msg.add_alternative(email.html_body, subtype="html", charset="utf-8")
        html_part = msg.get_body(("html",))
        if html_part is not None:
            for att in email.attachments:
                if att.content_id:
                    maintype, _, subtype = (att.media_type or "image/png").partition("/")
                    html_part.add_related(
                        att.data,
                        maintype=maintype or "image",
                        subtype=subtype or "png",
                        cid=f"<{att.content_id}>",
                        filename=att.filename,
                        disposition="inline",
                    )
    for att in email.attachments:
        maintype, _, subtype = (att.media_type or "application/octet-stream").partition("/")
        msg.add_attachment(att.data, maintype=maintype or "application", subtype=subtype or "octet-stream", filename=att.filename)
    return msg


class FakeMail:
    """In-memory email adapter for offline tests & fake-mode demos."""

    name = "fake"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.outbox: list[OutboundEmail] = []
        self.inbox: deque[InboundEmail] = deque()
        self.fail_next: str | None = None

    async def send(self, email: OutboundEmail) -> MailSendResult:
        if self.fail_next:
            err, self.fail_next = self.fail_next, None
            raise MailError(err)
        self.outbox.append(email)
        return MailSendResult(
            status="recorded",
            message_id=email.message_id or f"outbox-{email.follow_up_id or 0}-{email.attempt or len(self.outbox)}",
            provider="fake",
            delivered_to=email.to,
            original_to=email.original_to or email.to,
            redirected=email.redirected,
        )


class SmtpMail:
    """Real SMTP sender (works with Hostinger smtp.hostinger.com:465 SSL or :587 STARTTLS, Gmail, etc.)."""

    name = "smtp"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        from_addr: str,
        reply_to: str | None = None,
        use_ssl: bool = True,
    ) -> None:
        if not host.strip():
            raise MailError("MAIL_PROVIDER=smtp but SMTP_HOST is empty (set it in backend/.env).")
        if not user.strip() or not password:
            raise MailError("MAIL_PROVIDER=smtp but SMTP_USER / SMTP_PASSWORD is empty (set it in backend/.env).")
        self._host = host.strip()
        self._port = int(port)
        self._user = user.strip()
        self._password = password
        self._from = from_addr.strip() or self._user
        self._reply_to = (reply_to or "").strip() or None
        self._use_ssl = bool(use_ssl)

    def _scrub(self, text: str) -> str:
        return text.replace(self._password, "<smtp-password>") if self._password else text

    def _send_sync(self, msg: MimeEmailMessage, rcpt: str) -> None:
        if self._use_ssl:
            with smtplib.SMTP_SSL(self._host, self._port, timeout=20) as smtp:
                smtp.login(self._user, self._password)
                smtp.send_message(msg, from_addr=extract_email_addr(self._from) or self._user, to_addrs=[rcpt])
        else:
            with smtplib.SMTP(self._host, self._port, timeout=20) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(self._user, self._password)
                smtp.send_message(msg, from_addr=extract_email_addr(self._from) or self._user, to_addrs=[rcpt])

    async def send(self, email: OutboundEmail) -> MailSendResult:
        from_addr = email.from_addr or self._from
        reply_to = email.reply_to or self._reply_to
        rcpt = extract_email_addr(email.to)
        if not rcpt or "@" not in rcpt:
            raise MailError(f"Invalid recipient email address: {email.to!r}")
        if not email.message_id:
            email.message_id = make_message_id(from_addr, f"fu-{email.follow_up_id or 0}")
        mime = _build_mime(email, from_addr, reply_to)
        try:
            await asyncio.to_thread(self._send_sync, mime, rcpt)
        except Exception as exc:
            raise MailError(self._scrub(f"SMTP send failed: {exc.__class__.__name__}: {exc}")) from None
        return MailSendResult(
            status="sent",
            message_id=email.message_id,
            provider="smtp",
            delivered_to=email.to,
            original_to=email.original_to or email.to,
            redirected=email.redirected,
        )


class ResendMail:
    """Real Resend HTTPS API sender (``POST https://api.resend.com/emails``)."""

    name = "resend"

    def __init__(self, *, api_key: str, from_addr: str, reply_to: str | None = None) -> None:
        if not api_key.strip():
            raise MailError("MAIL_PROVIDER=resend but RESEND_API_KEY is empty (set it in backend/.env).")
        if not from_addr.strip():
            raise MailError("MAIL_PROVIDER=resend but MAIL_FROM is empty (set a verified domain sender in backend/.env).")
        self._key = api_key.strip()
        self._from = from_addr.strip()
        self._reply_to = (reply_to or "").strip() or None
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(20.0))

    def _scrub(self, text: str) -> str:
        return text.replace(self._key, "<resend-key>") if self._key else text

    async def send(self, email: OutboundEmail) -> MailSendResult:
        rcpt = extract_email_addr(email.to)
        if not rcpt or "@" not in rcpt:
            raise MailError(f"Invalid recipient email address: {email.to!r}")
        from_addr = email.from_addr or self._from
        reply_to = email.reply_to or self._reply_to
        if not email.message_id:
            email.message_id = make_message_id(from_addr, f"fu-{email.follow_up_id or 0}")
        headers: dict[str, str] = {"Message-ID": email.message_id}
        if email.in_reply_to:
            headers["In-Reply-To"] = email.in_reply_to
        if email.references:
            headers["References"] = email.references
        if email.follow_up_id is not None:
            headers[FOLLOW_UP_HEADER] = str(email.follow_up_id)
        payload: dict[str, Any] = {
            "from": from_addr,
            "to": [rcpt],
            "subject": email.subject,
            "text": _effective_body(email),
            "headers": headers,
        }
        if email.html_body:
            payload["html"] = email.html_body
        if reply_to:
            payload["reply_to"] = reply_to
        if email.attachments:
            payload["attachments"] = [
                {
                    "filename": a.filename,
                    "content": base64.b64encode(a.data).decode("ascii"),
                    **({"content_id": a.content_id} if a.content_id else {}),
                }
                for a in email.attachments
            ]
        try:
            res = await self._http.post(
                RESEND_API_URL,
                headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
                json=payload,
            )
            data = res.json() if res.content else {}
        except Exception as exc:
            raise MailError(self._scrub(f"Resend send failed: {exc.__class__.__name__}: {exc}")) from None
        if res.status_code >= 400:
            detail = data.get("message") or data.get("error") or f"HTTP {res.status_code}"
            raise MailError(self._scrub(f"Resend send failed: {detail}"))
        return MailSendResult(
            status="sent",
            message_id=email.message_id,
            provider="resend",
            delivered_to=email.to,
            original_to=email.original_to or email.to,
            redirected=email.redirected,
        )

    async def aclose(self) -> None:
        await self._http.aclose()


class DisabledMail:
    """Real provider selected but misconfigured: every send fails with a clear reason."""

    name = "disabled"

    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def send(self, email: OutboundEmail) -> MailSendResult:
        raise MailError(self.reason)


_fake = FakeMail()
_client: MailClient | None = None


def fake_mail() -> FakeMail:
    return _fake


def get_mail() -> MailClient:
    global _client
    if _client is not None:
        return _client
    s = get_settings()
    provider = (s.mail_provider or "disabled").strip().lower()
    if provider == "fake":
        _client = _fake
    elif provider == "disabled":
        _client = DisabledMail("Email delivery is not configured.")
    elif provider == "smtp":
        try:
            _client = SmtpMail(
                host=s.smtp_host,
                port=s.smtp_port,
                user=s.smtp_user,
                password=s.smtp_password,
                from_addr=s.mail_from or s.smtp_user,
                reply_to=s.mail_reply_to or s.mail_from or s.smtp_user,
                use_ssl=s.smtp_use_ssl,
            )
        except MailError as exc:
            _client = DisabledMail(str(exc))
    elif provider == "resend":
        try:
            _client = ResendMail(
                api_key=s.resend_api_key,
                from_addr=s.mail_from,
                reply_to=s.mail_reply_to or s.mail_from,
            )
        except MailError as exc:
            _client = DisabledMail(str(exc))
    else:
        _client = DisabledMail(f"Unknown MAIL_PROVIDER '{s.mail_provider}' (use 'fake', 'smtp', or 'resend').")
    return _client


def set_mail(client: MailClient | None) -> None:
    """Tests / shutdown: swap or reset the active mail client."""
    global _client
    _client = client


def is_fake_mail() -> bool:
    return (get_settings().mail_provider or "disabled").strip().lower() == "fake"


def is_fake_inbound() -> bool:
    settings = get_settings()
    return current_workspace() == 1 and settings.mail_simulator_enabled and (settings.mail_inbound_provider or "disabled").strip().lower() == "fake"
