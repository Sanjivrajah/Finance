"""Telegram status + fake-mode simulator (send a pretend Telegram message/button press without a phone).

The simulator only exists when ``TELEGRAM_PROVIDER=fake``; with a real bot it returns 404.
Local-only like the rest of v1 (no auth) — never expose this API publicly.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.channels import telegram, telegram_bot
from backend.config import get_settings
from backend.db import get_session
from backend.demo_docs import ledger_documents, render_pdf

router = APIRouter(prefix="/telegram", tags=["telegram"])

SAMPLES = {"lim_chong_receipt": "lim_chong"}


@router.get("/status")
async def status(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    s = get_settings()
    owner = await telegram_bot.owner_chat_id(session)
    client = telegram.get_telegram()
    return {
        "provider": s.telegram_provider,
        "connected": client.name in ("fake", "telegram"),
        "problem": getattr(client, "reason", None),
        "owner_chat_set": bool(owner),
        "staff": [{"name": name} for name in s.telegram_staff.values()],
        "simulator": telegram.is_fake(),
    }


def _fake_only() -> telegram.FakeTelegram:
    if not telegram.is_fake():
        raise HTTPException(status_code=404, detail="The Telegram simulator only exists in TELEGRAM_PROVIDER=fake mode.")
    return telegram.fake_telegram()


def _chat_for(role: str) -> tuple[str, str]:
    s = get_settings()
    if role == "owner":
        return s.telegram_owner or "100001", "Chuan Zhe"
    if role == "staff":
        chat, name = next(iter(s.telegram_staff.items()), ("200002", "Aisyah"))
        return chat, name
    return "999999", "Stranger"


@router.get("/outbox")
async def outbox() -> dict[str, Any]:
    fake = _fake_only()
    return {"messages": [m.to_dict() for m in fake.outbox][-50:]}


@router.post("/simulate/message")
async def simulate_message(
    role: Literal["staff", "owner", "unknown"] = Form(default="staff"),
    caption: str | None = Form(default=None, max_length=300),
    text: str | None = Form(default=None, max_length=1000),
    sample: Literal["lim_chong_receipt"] | None = Form(default=None),
    file: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    """Pretend someone messaged the bot on Telegram: same code path as the real long-poller."""
    fake = _fake_only()
    chat_id, name = _chat_for(role)
    message: dict[str, Any] = {
        "message_id": uuid4().int >> 80,
        "chat": {"id": int(chat_id), "type": "private"},
        "from": {"id": int(chat_id), "first_name": name},
    }
    if caption:
        message["caption"] = caption
    if sample:
        spec = ledger_documents()[SAMPLES[sample]]
        fid = fake.add_file(render_pdf(spec))
        message["document"] = {"file_id": fid, "file_unique_id": fid, "file_name": spec.filename, "mime_type": "application/pdf"}
    elif file is not None:
        data = await file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
        fid = fake.add_file(data)
        media = (file.content_type or "").split(";")[0].lower()
        if media.startswith("audio/"):
            message["voice"] = {"file_id": fid, "file_unique_id": fid, "mime_type": media}
        elif media.startswith("image/") and media != "image/webp":
            message["photo"] = [{"file_id": fid, "file_unique_id": fid, "width": 1280, "height": 960, "file_size": len(data)}]
        else:
            message["document"] = {"file_id": fid, "file_unique_id": fid, "file_name": file.filename, "mime_type": media}
    else:
        message["text"] = text or "/help"
    before = len(fake.outbox)
    result = await telegram_bot.handle_update({"update_id": fake.next_update_id(), "message": message})
    return {"result": result, "bot_replies": [m.to_dict() for m in fake.outbox[before:]]}


class CallbackBody(BaseModel):
    data: str
    role: Literal["owner", "staff", "unknown"] = "owner"


@router.post("/simulate/callback")
async def simulate_callback(body: CallbackBody) -> dict[str, Any]:
    """Pretend the owner pressed an inline button (``ap:<approval>`` / ``rj:<approval>`` / ``un:<follow-up>``)."""
    fake = _fake_only()
    chat_id, name = _chat_for(body.role)
    before = len(fake.outbox)
    update = {
        "update_id": fake.next_update_id(),
        "callback_query": {
            "id": f"cb-{fake.next_update_id()}",
            "from": {"id": int(chat_id), "first_name": name},
            "message": {"message_id": 1, "chat": {"id": int(chat_id)}},
            "data": body.data,
        },
    }
    result = await telegram_bot.handle_update(update)
    return {"result": result, "bot_replies": [m.to_dict() for m in fake.outbox[before:]], "answers": fake.callback_answers[-1:]}
