"""Telegram bot behaviour (shared by the long-poller, the fake-mode simulator and the tests).

Inbound (only the owner chat ``workspace_settings.telegram_chat_id`` and allow-listed staff chats):

* photo / PDF / image document → Orchestrator: Collector (``channel="telegram"``) → Auditor → Chaser.
  If it is the receipt a missing-receipt follow-up asked for, the Auditor merges it and the loop closes.
* voice note → Collector ``capture_voice`` → Auditor → Chaser.
* inline buttons on owner messages → ``approvals.decide(decided_via="telegram")`` (and Undo).
* ``/pending`` (owner) lists drafted messages waiting for approval, with Approve / Not now buttons.

Anything from an unknown chat is refused (audited, nothing is processed). The bot token is never logged.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.tenancy import current_workspace
from backend.channels.telegram import TelegramError, get_telegram
from backend.config import get_settings
from backend.core import clock
from backend.db import get_session_factory
from backend.models import Approval, FollowUp
from backend.services import approvals as approvals_svc
from backend.services import chaser as chaser_svc
from backend.services import ledger, policy_store
from backend.services.audit import commit_and_publish, discard_pending, queue_event, record_step

log = logging.getLogger("finance.telegram")

_treasury_tasks: set[asyncio.Task[None]] = set()

HELP = (
    "Hi! I'm let jer, the finance assistant for {company}.\n\n"
    "• Send a photo or PDF of a receipt or invoice and I'll file it and match it to the bank.\n"
    "• Send a voice note (\"bayar pomen RM 350 semalam\") and I'll log it.\n"
    "{owner_line}"
)
OWNER_LINE = "• Text Ask Jer about cash, approvals, emails or your company. You can ask follow-up questions.\n• /pending shows reminders waiting for your OK (with Approve buttons).\n"
FILE_TYPES = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
AUDIO_TYPES = {"audio/ogg": ".ogg", "audio/mpeg": ".mp3", "audio/mp4": ".m4a", "audio/x-m4a": ".m4a", "audio/wav": ".wav"}


async def owner_chat_id(session: AsyncSession) -> str | None:
    ws = await policy_store.get_workspace(session, current_workspace())
    if ws is not None and ws.telegram_chat_id:
        return str(ws.telegram_chat_id)
    return get_settings().telegram_owner


async def role_of(session: AsyncSession, chat_id: str) -> tuple[str | None, str]:
    """('owner' | 'staff' | None, display name) for an incoming chat."""
    owner = await owner_chat_id(session)
    if owner and chat_id == owner:
        ws = await policy_store.get_workspace(session, current_workspace())
        return "owner", ws.owner_name if ws else "Owner"
    staff = get_settings().telegram_staff
    if chat_id in staff:
        return "staff", staff[chat_id]
    return None, "Unknown"


def caption_filename(caption: str | None, fallback: str, ext: str) -> str:
    """Photos have no filename on Telegram; the caption ("lim chong receipt") names the file instead."""
    words = re.sub(r"[^a-z0-9]+", "-", (caption or "").lower()).strip("-")[:60]
    return ledger.safe_filename(f"telegram-{words}{ext}" if words else fallback)


async def _reply(chat_id: str, text: str, replies: list[str], buttons: list[list[tuple[str, str]]] | None = None) -> None:
    try:
        await get_telegram().send_message(chat_id, text, buttons)
        replies.append(text)
    except TelegramError as exc:
        log.warning("Telegram reply failed: %s", exc)


async def handle_update(
    update: dict[str, Any], *, session_factory: async_sessionmaker[AsyncSession] | None = None
) -> dict[str, Any]:
    factory = session_factory or get_session_factory()
    if update.get("callback_query"):
        return await _handle_callback(update["callback_query"], factory)
    msg = update.get("message") or {}
    chat_id = str((msg.get("chat") or {}).get("id", ""))
    result: dict[str, Any] = {"ok": False, "kind": None, "role": None, "replies": [], "record_code": None, "resolved": []}
    if not chat_id:
        return result
    async with factory() as session:
        role, name = await role_of(session, chat_id)
        result["role"] = role
        if role is None:
            await _reject_unknown(session, chat_id, msg)
            await _reply(
                chat_id,
                "Sorry, this is a private bot. Nothing you send here is processed.\n"
                f"Your chat id is {chat_id} — the owner can allow-list it in let jer.",
                result["replies"],
            )
            result["kind"] = "rejected"
            return result
        company = (await policy_store.get_workspace(session, current_workspace())).company_name  # type: ignore[union-attr]

    text = (msg.get("text") or "").strip()
    caption = (msg.get("caption") or "").strip() or None
    if msg.get("photo"):
        photo = max(msg["photo"], key=lambda p: p.get("file_size") or p.get("width", 0))
        uid = photo.get("file_unique_id") or photo.get("file_id", "photo")[-8:]
        filename = caption_filename(caption, f"telegram-photo-{uid}.jpg", ".jpg")
        return await _capture(factory, result, chat_id, name, role, "file", photo["file_id"], filename, "image/jpeg", caption)
    if msg.get("document"):
        doc = msg["document"]
        media = (doc.get("mime_type") or "").lower()
        if media not in FILE_TYPES:
            await _reply(chat_id, "I can read photos, PDFs, JPEG/PNG/WebP images and voice notes.", result["replies"])
            result["kind"] = "unsupported"
            return result
        filename = ledger.safe_filename(doc.get("file_name"), fallback=caption_filename(caption, "telegram-document" + FILE_TYPES[media], FILE_TYPES[media]))
        return await _capture(factory, result, chat_id, name, role, "file", doc["file_id"], filename, media, caption)
    if msg.get("voice") or msg.get("audio"):
        voice = msg.get("voice") or msg.get("audio")
        media = (voice.get("mime_type") or "audio/ogg").lower()
        ext = AUDIO_TYPES.get(media, ".ogg")
        return await _capture(factory, result, chat_id, name, role, "voice", voice["file_id"], f"telegram-voice-{voice.get('file_unique_id', 'note')}{ext}", media if media in AUDIO_TYPES else "audio/ogg", caption)

    command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
    result["kind"] = "text"
    if command == "/pending" and role == "owner":
        async with factory() as session:
            sent = await send_pending(session, chat_id)
        if not sent:
            await _reply(chat_id, "All clear. Nothing waiting for you. ✅", result["replies"])
        result["kind"], result["ok"] = "pending", True
        return result
    if command == "/whoami":
        await _reply(chat_id, f"You're {name} ({role}). Chat id {chat_id}.", result["replies"])
        result["ok"] = True
        return result
    if (role == "owner" and text and not command and msg["chat"].get("type") == "private"
            and str((msg.get("from") or {}).get("id")) == chat_id):
        from finance_agents.telegram_chat import answer_message
        from backend.routes.agent_deps import treasury_check

        result["kind"] = "conversation"
        try:
            reply, changed = await answer_message(factory, chat_id, str(msg["message_id"]), text)
            for start in range(0, len(reply), 4000):
                await _reply(chat_id, reply[start:start + 4000], result["replies"])
            result["ok"] = "".join(result["replies"]) == reply
            if changed:
                if get_telegram().name == "telegram":
                    # The poller must be ready for Undo during the send window.
                    task = asyncio.create_task(treasury_check())
                    _treasury_tasks.add(task)
                    task.add_done_callback(_treasury_tasks.discard)
                else:
                    await treasury_check()
        except Exception as exc:
            log.warning("Ask Jer Telegram turn failed (%s)", type(exc).__name__)
            await _reply(chat_id, "I couldn't finish that request. Check your recent activity before retrying an action.", result["replies"])
        return result
    await _reply(
        chat_id,
        HELP.format(company=company, owner_line=OWNER_LINE if role == "owner" else ""),
        result["replies"],
    )
    result["ok"] = True
    return result


async def _reject_unknown(session: AsyncSession, chat_id: str, msg: dict[str, Any]) -> None:
    sender = (msg.get("from") or {}).get("username") or (msg.get("from") or {}).get("first_name") or "someone"
    log.warning("Telegram: ignored a message from unknown chat %s", chat_id)
    await record_step(
        session,
        actor_type="channel",
        actor_name="Telegram",
        step_title="Ignored a message from an unknown chat",
        summary=f"Chat {chat_id} ({sender}) isn't the owner or an allow-listed staff chat, so nothing was processed.",
        details={"chat_id": chat_id},
        tier="red",
    )
    queue_event(session, "telegram.rejected", agent="Telegram", summary=f"Ignored a message from unknown chat {chat_id}", tier="red")
    await commit_and_publish(session)


async def _capture(
    factory: async_sessionmaker[AsyncSession],
    result: dict[str, Any],
    chat_id: str,
    name: str,
    role: str | None,
    kind: str,
    file_id: str,
    filename: str,
    media_type: str,
    caption: str | None,
) -> dict[str, Any]:
    from backend.core.events import event_bus

    result["kind"] = "voice" if kind == "voice" else "file"
    client = get_telegram()
    try:
        data = await client.download_file(file_id)
    except TelegramError as exc:
        await _reply(chat_id, f"Sorry, I couldn't download that file ({exc}).", result["replies"])
        return result
    if kind == "file" and not ledger.sniff_matches(media_type, data):
        await _reply(chat_id, "That file doesn't look like a real photo or PDF, so I didn't file it.", result["replies"])
        return result
    event_bus.publish(
        "telegram.received",
        agent="Telegram",
        summary=f"{'Voice note' if kind == 'voice' else 'File'} received from {name} on Telegram",
        data={"chat": role, "filename": filename},
    )
    sender = f"{name} (Telegram)"
    try:
        from finance_agents.orchestrator import Orchestrator  # lazy: backend never imports agents at load

        orchestrator = Orchestrator.from_settings()
    except Exception as exc:
        await _reply(chat_id, f"Sorry, let jer can't read files right now ({exc}).", result["replies"])
        return result
    async with factory() as session:
        try:
            if kind == "voice":
                run = await orchestrator.capture_voice(
                    session, data=data, filename=filename, media_type=media_type, sender=sender, channel="telegram",
                    reply_from={"who": name, "chat_id": chat_id, "channel": "telegram"},
                )  # fmt: skip
            else:
                run = await orchestrator.capture_file(
                    session, data=data, filename=filename, media_type=media_type, channel="telegram", sender=sender,
                    note=caption, reply_from={"who": name, "chat_id": chat_id, "channel": "telegram"},
                )  # fmt: skip
        except Exception as exc:  # CollectorError and friends: tell the sender, keep the bot alive
            discard_pending(session)
            await session.rollback()
            if exc.__class__.__name__ == "NotAFinancialDocument":
                result["kind"] = "not_financial"
                await _reply(
                    chat_id,
                    f"That doesn't look like a receipt or invoice — it shows {getattr(exc, 'reason', 'something else')}. "
                    "I didn't file anything. Send a photo or PDF of the receipt instead. 🙏",
                    result["replies"],
                )
                return result
            log.warning("Telegram capture failed: %s", exc.__class__.__name__)
            await _reply(chat_id, f"Sorry, I couldn't read that one ({exc}). Could you send it again?", result["replies"])
            return result
        out = run.outcome
        txn = out.transaction
        result.update(ok=True, record_code=txn.record_code, resolved=[fu.id for fu in run.resolved])
        if run.resolved:
            fu = run.resolved[0]
            await _reply(
                chat_id,
                f"Terima kasih {name}! ✅ That's the receipt for {chaser_svc.rm(fu.amount_sen)} to {fu.counterparty_name} "
                f"on {chaser_svc.day_label(fu.due_date)}. It's matched to the bank ({txn.record_code}) — nothing else needed.",
                result["replies"],
            )
            owner = await owner_chat_id(session)
            if owner and owner != chat_id:
                await _reply(
                    owner,
                    f"✅ {name} sent the {fu.counterparty_name} receipt ({chaser_svc.rm(fu.amount_sen)}). "
                    f"Reconciled as {txn.record_code}.",
                    [],
                )
        else:
            amount = chaser_svc.rm(txn.amount_sen) if txn.amount_sen else "no amount yet"
            line = f"Got it — filed as {txn.record_code} ({txn.counterparty_name or 'unknown'} · {amount})."
            if out.approval.status in ("pending", "blocked"):
                line += " It's waiting for the owner to check."
            still = await open_asks_for(session, chat_id)
            if still:
                fu = still[0]
                line += (
                    f"\n\nI'm still looking for the receipt for {chaser_svc.rm(fu.amount_sen)} to "
                    f"{fu.counterparty_name} on {chaser_svc.day_label(fu.due_date)}."
                )
            await _reply(chat_id, line, result["replies"])
    return result


async def open_asks_for(session: AsyncSession, chat_id: str) -> list[FollowUp]:
    stmt = select(FollowUp).where(
        FollowUp.tab == "missing_receipt",
        FollowUp.status.in_(chaser_svc.OPEN_STATUSES),
        FollowUp.recipient_contact == chat_id,
    )
    return list((await session.execute(stmt.order_by(FollowUp.id))).scalars())


# --------------------------------------------------------------------------------------
# owner: pending messages with inline Approve / Not now buttons
# --------------------------------------------------------------------------------------


def pending_text(approval: Approval) -> str:
    payload = approval.payload_json or {}
    draft = payload.get("draft") or {}
    amount = int(payload.get("amount_sen") or 0)
    head = f"🔔 Needs your OK · {approval.title}\n{approval.subtitle or ''}" + (f" · {chaser_svc.rm(amount)}" if amount else "")
    to = draft.get("to")
    body = (draft.get("body") or "").strip()
    if len(body) > 700:
        body = body[:700].rstrip() + "…"
    parts = [head]
    if to:
        parts.append(f"To: {to}" + (f"\n“{draft['subject']}”" if draft.get("subject") else ""))
    parts.append(body)
    return "\n\n".join(p for p in parts if p)


def pending_buttons(approval: Approval) -> list[list[tuple[str, str]]]:
    return [[("✅ Approve & send", f"ap:{approval.id}"), ("✖ Not now", f"rj:{approval.id}")]]


async def pending_messages(session: AsyncSession, ids: list[int] | None = None) -> list[Approval]:
    stmt = select(Approval).where(
        Approval.workspace_id == current_workspace(),
        Approval.action_type.in_(chaser_svc.MESSAGE_ACTIONS),
        Approval.status == "pending",
    )
    if ids is not None:
        stmt = stmt.where(Approval.id.in_(ids))
    return list((await session.execute(stmt.order_by(Approval.id))).scalars())


async def send_pending(session: AsyncSession, chat_id: str, ids: list[int] | None = None) -> int:
    sent = 0
    for approval in await pending_messages(session, ids):
        try:
            await get_telegram().send_message(chat_id, pending_text(approval), pending_buttons(approval))
            sent += 1
        except TelegramError as exc:
            log.warning("Telegram: couldn't send a pending reminder to the owner: %s", exc)
            break
    return sent


async def notify_owner_pending(approval_ids: list[int], *, session_factory: async_sessionmaker[AsyncSession] | None = None) -> int:
    """Best effort: push newly drafted messages to the owner's Telegram with Approve / Not now buttons."""
    if not approval_ids:
        return 0
    async with (session_factory or get_session_factory())() as session:
        owner = await owner_chat_id(session)
        if not owner:
            return 0
        return await send_pending(session, owner, approval_ids)


async def _handle_callback(cb: dict[str, Any], factory: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    client = get_telegram()
    chat_id = str(((cb.get("message") or {}).get("chat") or {}).get("id", ""))
    message_id = str((cb.get("message") or {}).get("message_id", ""))
    data = str(cb.get("data") or "")
    result: dict[str, Any] = {"ok": False, "kind": "callback", "role": None, "replies": [], "action": data}

    async def answer(text: str) -> None:
        try:
            await client.answer_callback(str(cb.get("id", "")), text)
        except TelegramError as exc:
            log.warning("Telegram answerCallbackQuery failed: %s", exc)

    async with factory() as session:
        role, owner_name = await role_of(session, chat_id)
        result["role"] = role
        if role != "owner":  # only the owner approves; staff and strangers can't press these buttons
            if role is None:
                await _reject_unknown(session, chat_id, {"from": cb.get("from") or {}})
            await answer("Only the owner can approve messages.")
            return result
        action, _, raw_id = data.partition(":")
        if not raw_id.isdigit() or action not in ("ap", "rj", "un"):
            await answer("I didn't understand that button.")
            return result
        target = int(raw_id)
        try:
            if action == "un":
                fu = await chaser_svc.undo_send(session, target, via="telegram", now=clock.now())
                await commit_and_publish(session)
                await answer("Undone — nothing was sent.")
                await _reply(chat_id, f"↩️ Undone. The draft to {fu.counterparty_name} is back in Needs your OK.", result["replies"])
                result["ok"] = True
                return result
            approval = await session.get(Approval, target)
            if approval is None or approval.action_type not in chaser_svc.MESSAGE_ACTIONS:
                await answer("That reminder no longer exists.")
                return result
            if approval.status != "pending":
                await answer(f"Already {approval.status.replace('_', ' ')}.")
                await client.clear_buttons(chat_id, message_id)
                return result
            await approvals_svc.decide(
                session,
                approval.id,
                approvals_svc.DecideInput(
                    decision="approve" if action == "ap" else "reject",
                    decided_by=owner_name,
                    decided_via="telegram",
                    reason=None if action == "ap" else "Not now (Telegram)",
                ),
            )
            await commit_and_publish(session)
        except (chaser_svc.ChaserError, approvals_svc.DecisionError) as exc:
            discard_pending(session)
            await session.rollback()
            await answer(str(exc)[:190])
            return result
        await client.clear_buttons(chat_id, message_id)
        result["ok"] = True
        if action == "ap":
            secs = chaser_svc.undo_seconds()
            await answer(f"Approved — sending in {secs}s")
            buttons = [[("↩️ Undo", f"un:{approval.follow_up_id}")]] if approval.follow_up_id else None
            await _reply(chat_id, f"✅ Approved on Telegram. {approval.title} goes out in {secs}s.", result["replies"], buttons)
        else:
            await answer("OK — nothing will be sent.")
            await _reply(chat_id, f"✖ Not now. I won't send {approval.title}. I'll check again in a couple of days.", result["replies"])
    return result
