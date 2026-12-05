"""Local IMAP4_SSL inbound email poller: runs as an asyncio background task in the API lifespan.

Mirrors ``telegram_poll.py``:
* Started only when ``MAIL_INBOUND_PROVIDER=imap`` and IMAP credentials are configured.
* Works directly with Hostinger Email (``imap.hostinger.com:993``) or Gmail with zero webhooks/ngrok.
* Deduplicates via ``email_messages.message_id`` (not just the IMAP ``\\Seen`` flag), so even if you
  peek at the inbox in webmail, SusunAI still picks up recent replies once and only once.
"""

from __future__ import annotations

import asyncio
import imaplib
import logging
from datetime import datetime, timedelta, timezone

from backend.channels import mail_inbound
from backend.channels.mail import InboundEmail
from backend.config import Settings, get_settings

log = logging.getLogger("susunai.mail")


def imap_credentials(settings: Settings | None = None) -> tuple[str, int, str, str, str]:
    s = settings or get_settings()
    host = s.imap_host.strip()
    port = int(s.imap_port or 993)
    user = (s.imap_user or s.smtp_user).strip()
    password = s.imap_password or s.smtp_password
    folder = (s.imap_folder or "INBOX").strip() or "INBOX"
    return host, port, user, password, folder


def should_poll(settings: Settings | None = None) -> bool:
    s = settings or get_settings()
    if (s.mail_inbound_provider or "fake").strip().lower() != "imap":
        return False
    host, _port, user, password, _folder = imap_credentials(s)
    return bool(host and user and password)


def _fetch_recent_sync(host: str, port: int, user: str, password: str, folder: str, lookback_days: int = 3) -> list[bytes]:
    """Connect over IMAP4_SSL, fetch recent messages using BODY.PEEK[] (non-destructive), return raw RFC-822 bytes."""
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, lookback_days))).strftime("%d-%b-%Y")
    raw_messages: list[bytes] = []
    with imaplib.IMAP4_SSL(host, port, timeout=20) as imap:
        imap.login(user, password)
        status, _ = imap.select(folder, readonly=True)
        if status != "OK":
            return []
        status, data = imap.uid("search", None, f"(SINCE {since})")
        if status != "OK" or not data or not data[0]:
            return []
        uids = data[0].split()[-40:]  # cap per poll cycle so a busy inbox stays fast
        for uid in uids:
            f_status, msg_data = imap.uid("fetch", uid, "(BODY.PEEK[])")
            if f_status != "OK" or not msg_data:
                continue
            for item in msg_data:
                if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                    raw_messages.append(bytes(item[1]))
                    break
    return raw_messages


async def poll_once(settings: Settings | None = None) -> list[dict[str, object]]:
    """Fetch recent IMAP messages and hand each unseen email to ``mail_inbound.handle_inbound_email``."""
    s = settings or get_settings()
    host, port, user, password, folder = imap_credentials(s)
    if not (host and user and password):
        return []
    raw_list = await asyncio.to_thread(_fetch_recent_sync, host, port, user, password, folder)
    results: list[dict[str, object]] = []
    for raw in raw_list:
        try:
            inbound: InboundEmail = mail_inbound.parse_raw_email(raw)
            res = await mail_inbound.handle_inbound_email(inbound, provider="imap")
            results.append(res)
        except Exception:
            log.exception("Failed processing an inbound IMAP message")
    return results


async def poll_forever(stop: asyncio.Event) -> None:
    s = get_settings()
    host, port, user, password, folder = imap_credentials(s)
    if not (host and user and password):
        log.warning("IMAP polling not started: missing IMAP_HOST / IMAP_USER / IMAP_PASSWORD")
        return
    interval = max(5, int(s.mail_poll_seconds or 15))
    log.warning("Inbound email poller started (%s@%s:%s/%s every %ss).", user, host, port, folder, interval)
    backoff = float(interval)
    while not stop.is_set():
        try:
            await poll_once(s)
            backoff = float(interval)
        except Exception as exc:
            err = str(exc).replace(password, "<imap-password>") if password else str(exc)
            log.warning("IMAP poll failed (retrying in %.0fs): %s", backoff, err)
            backoff = min(backoff * 2, 120.0)
        try:
            await asyncio.wait_for(stop.wait(), timeout=backoff)
        except asyncio.TimeoutError:
            pass
