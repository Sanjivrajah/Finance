"""Runtime application settings, live hot-reload, and connection tests."""

from __future__ import annotations

import asyncio
import imaplib
import smtplib
import time
from typing import Any, Literal

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.channels import mail_poll
from backend.channels.mail import MailError, OutboundEmail, get_mail
from backend.channels.telegram import BotApiTelegram, TelegramError, get_telegram
from backend.config import get_settings
from backend.db import get_session
from backend.routes.agent_deps import treasury_check
from backend.services import knowledge, policy_store, settings_store
from backend.services.audit import commit_and_publish, queue_event, record_step

router = APIRouter(tags=["settings"])

OPTIONS: dict[str, list[dict[str, str]]] = {
    "agent_models": [
        {"value": "gpt-6-luna", "label": "gpt-6-luna · Fast & cost-efficient (default)"},
        {"value": "gpt-6-sol", "label": "gpt-6-sol · Deeper reasoning"},
        {"value": "gpt-4.1-mini", "label": "gpt-4.1-mini · Legacy fast non-reasoning"},
        {"value": "gpt-4.1", "label": "gpt-4.1 · Legacy full non-reasoning"},
    ],
    "reasoning_efforts": [
        {"value": "", "label": "Model default"},
        {"value": "none", "label": "None · Fastest"},
        {"value": "minimal", "label": "Minimal"},
        {"value": "low", "label": "Low · Balanced (default)"},
        {"value": "medium", "label": "Medium"},
        {"value": "high", "label": "High · Most thorough"},
    ],
    "voice_models": [
        {"value": "gpt-realtime-2.1", "label": "gpt-realtime-2.1 · Full Realtime"},
        {"value": "gpt-realtime-2.1-mini", "label": "gpt-realtime-2.1-mini · ~3× cheaper"},
    ],
    "live_models": [
        {"value": "gpt-live-1.1", "label": "gpt-live-1.1 · Full-duplex GPT-Live"},
    ],
    "voices": [
        {"value": "marin", "label": "Marin (default)"},
        {"value": "alloy", "label": "Alloy"},
        {"value": "ash", "label": "Ash"},
        {"value": "ballad", "label": "Ballad"},
        {"value": "cedar", "label": "Cedar"},
        {"value": "coral", "label": "Coral"},
        {"value": "echo", "label": "Echo"},
        {"value": "sage", "label": "Sage"},
        {"value": "shimmer", "label": "Shimmer"},
        {"value": "verse", "label": "Verse"},
    ],
    "service_tiers": [
        {"value": "", "label": "Project default"},
        {"value": "priority", "label": "Priority · Fast mode (lower latency, ~2× price)"},
        {"value": "auto", "label": "Auto"},
        {"value": "default", "label": "Default"},
        {"value": "flex", "label": "Flex · Lower cost"},
    ],
    "embedding_models": [
        {"value": "text-embedding-3-small", "label": "text-embedding-3-small (default)"},
        {"value": "text-embedding-3-large", "label": "text-embedding-3-large"},
    ],
}


class StaffMember(BaseModel):
    chat_id: str = Field(min_length=1, max_length=32)
    name: str = Field(default="Staff", max_length=64)


class SettingsPatch(BaseModel):
    # AI & models
    model_provider: Literal["fake", "openai"] | None = None
    openai_api_key: str | None = None
    openai_model_default: str | None = Field(default=None, min_length=1, max_length=120)
    openai_reasoning_effort: Literal["", "none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = None
    openai_transcribe_model: str | None = Field(default=None, min_length=1, max_length=120)

    # Voice CFO
    voice_provider: Literal["", "fake", "openai", "live"] | None = None
    openai_voice_model: str | None = Field(default=None, min_length=1, max_length=120)
    openai_voice: str | None = Field(default=None, min_length=1, max_length=60)
    openai_voice_reasoning_effort: Literal["", "none", "minimal", "low", "medium", "high", "xhigh", "max"] | None = None
    openai_voice_transcribe_model: str | None = Field(default=None, min_length=1, max_length=120)
    openai_live_model: str | None = Field(default=None, min_length=1, max_length=120)
    openai_live_backend_model: str | None = Field(default=None, min_length=1, max_length=120)
    openai_live_backend_reasoning_effort: (
        Literal["", "none", "minimal", "low", "medium", "high", "xhigh", "max"] | None
    ) = None
    openai_live_service_tier: Literal["", "auto", "default", "flex", "priority"] | None = None

    # Company Brain / Embeddings
    embedding_provider: Literal["fake", "openai"] | None = None
    openai_embedding_model: str | None = Field(default=None, min_length=1, max_length=120)
    memory_min_evidence: int | None = Field(default=None, ge=1, le=20)
    learner_enabled: bool | None = None

    # Telegram
    telegram_provider: Literal["fake", "telegram"] | None = None
    telegram_bot_token: str | None = None
    telegram_owner_chat_id: str | None = Field(default=None, max_length=32)
    telegram_staff_chat_ids: str | None = Field(default=None, max_length=1000)
    telegram_staff: list[StaffMember] | None = None

    # Email outbound
    mail_provider: Literal["fake", "smtp", "resend"] | None = None
    mail_from: str | None = Field(default=None, max_length=240)
    mail_reply_to: str | None = Field(default=None, max_length=240)
    mail_redirect_to: str | None = Field(default=None, max_length=240)
    mail_redirect_mode: Literal["demo_only", "all", "off"] | None = None
    smtp_host: str | None = Field(default=None, max_length=240)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_user: str | None = Field(default=None, max_length=240)
    smtp_password: str | None = None
    smtp_use_ssl: bool | None = None
    resend_api_key: str | None = None

    # Email inbound
    mail_inbound_provider: Literal["fake", "imap"] | None = None
    imap_host: str | None = Field(default=None, max_length=240)
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    imap_user: str | None = Field(default=None, max_length=240)
    imap_password: str | None = None
    imap_folder: str | None = Field(default=None, max_length=120)
    mail_poll_seconds: int | None = Field(default=None, ge=5, le=3600)
    mail_intake_enabled: bool | None = None
    mail_intake_text_enabled: bool | None = None

    # Automation / Orchestrator
    chaser_undo_seconds: int | None = Field(default=None, ge=0, le=120)
    chaser_loop_enabled: bool | None = None
    chaser_scan_seconds: int | None = Field(default=None, ge=10, le=3600)
    orchestrator_engine: Literal["langgraph", "python"] | None = None

    # Workspace (stored in workspace_settings table)
    company_name: str | None = Field(default=None, min_length=1, max_length=200)
    owner_name: str | None = Field(default=None, min_length=1, max_length=120)
    safety_buffer_sen: int | None = Field(default=None, ge=0, le=10_000_000_000)

    # Explicit secret removals (e.g. ["openai_api_key"])
    clear_secrets: list[str] = Field(default_factory=list)


async def _workspace_dict(session: AsyncSession) -> dict[str, Any]:
    ws = await policy_store.get_workspace(session)
    if ws is None:
        return {}
    return {
        "company_name": ws.company_name,
        "owner_name": ws.owner_name,
        "safety_buffer_sen": ws.safety_buffer_sen,
        "telegram_chat_id": ws.telegram_chat_id,
    }


@router.get("/settings")
async def get_all_settings(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    payload = settings_store.serialize_settings(workspace=await _workspace_dict(session))
    payload["options"] = OPTIONS
    return payload


@router.put("/settings")
async def update_all_settings(
    body: SettingsPatch,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    raw = body.model_dump(exclude_none=True)
    clear_secrets = raw.pop("clear_secrets", [])

    if "telegram_staff" in raw:
        staff_items = raw.pop("telegram_staff")
        raw["telegram_staff_chat_ids"] = settings_store.format_staff_list(staff_items)

    workspace_updates: dict[str, Any] = {}
    for ws_field in ("company_name", "owner_name", "safety_buffer_sen"):
        if ws_field in raw:
            workspace_updates[ws_field] = raw.pop(ws_field)

    env_diff = await settings_store.apply_env_changes(raw, clear_secrets=clear_secrets)

    ws = await policy_store.get_workspace(session)
    ws_diff: dict[str, dict[str, Any]] = {}
    if ws is not None:
        for key, value in workspace_updates.items():
            old_val = getattr(ws, key)
            if old_val != value:
                setattr(ws, key, value)
                ws_diff[key] = {"before": old_val, "after": value}
        # Keep workspace.telegram_chat_id synced when TELEGRAM_OWNER_CHAT_ID is updated.
        if "telegram_owner_chat_id" in env_diff:
            new_owner = get_settings().telegram_owner
            if ws.telegram_chat_id != new_owner:
                ws_diff["telegram_chat_id"] = {"before": ws.telegram_chat_id, "after": new_owner}
                ws.telegram_chat_id = new_owner

    all_diff = {**env_diff, **ws_diff}
    if all_diff:
        changed_names = sorted(all_diff.keys())
        preview = ", ".join(changed_names[:5])
        if len(changed_names) > 5:
            preview += f" (+{len(changed_names) - 5} more)"
        await record_step(
            session,
            actor_type="human",
            actor_name=ws.owner_name if ws else "Owner",
            step_title="You updated app settings",
            summary=f"Saved {len(changed_names)} setting{'s' if len(changed_names) != 1 else ''}: {preview}.",
            details={"changes": all_diff},
        )
        queue_event(session, "settings.updated", agent="Owner", summary="Updated app settings")
        await commit_and_publish(session)
        if "safety_buffer_sen" in ws_diff:
            background.add_task(treasury_check)

    payload = settings_store.serialize_settings(workspace=await _workspace_dict(session))
    payload["options"] = OPTIONS
    payload["changed_fields"] = sorted(all_diff.keys())
    return payload


class TestEmailRequest(BaseModel):
    send_test: bool = False
    to_email: str | None = None


class TestTelegramRequest(BaseModel):
    send_test: bool = False


@router.post("/settings/test/openai")
async def test_openai_connection() -> dict[str, Any]:
    s = get_settings()
    if s.model_provider != "openai":
        return {
            "ok": True,
            "mode": "fake",
            "message": "Offline fake mode is active — switch AI Provider to OpenAI to test live API access.",
        }
    if not s.openai_api_key.strip():
        return {"ok": False, "mode": "openai", "message": "OPENAI_API_KEY is not set."}

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"https://api.openai.com/v1/models/{s.openai_model_default}",
                headers={"Authorization": f"Bearer {s.openai_api_key.strip()}"},
            )
        ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            return {
                "ok": True,
                "mode": "openai",
                "latency_ms": ms,
                "message": f"Connected to OpenAI · model {s.openai_model_default} reachable ({ms} ms).",
            }
        if resp.status_code == 404:
            # Key may still be valid even if a custom/alias model name isn't on /v1/models/{id}
            async with httpx.AsyncClient(timeout=10.0) as client:
                check = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {s.openai_api_key.strip()}"},
                )
            if check.status_code == 200:
                return {
                    "ok": True,
                    "mode": "openai",
                    "latency_ms": ms,
                    "message": f"API key is valid ({ms} ms), though model '{s.openai_model_default}' was not listed in /v1/models.",
                }
        detail = ""
        try:
            detail = resp.json().get("error", {}).get("message", "")
        except Exception:
            detail = resp.text[:160]
        return {
            "ok": False,
            "mode": "openai",
            "latency_ms": ms,
            "message": f"OpenAI returned HTTP {resp.status_code}: {detail or 'request failed'}",
        }
    except Exception as exc:
        return {"ok": False, "mode": "openai", "message": f"Could not reach OpenAI: {exc}"}


@router.post("/settings/test/telegram")
async def test_telegram_connection(body: TestTelegramRequest | None = None) -> dict[str, Any]:
    s = get_settings()
    if s.telegram_provider != "telegram":
        return {
            "ok": True,
            "mode": "fake",
            "message": "Fake Telegram mode is active — switch provider to Telegram Bot API to test a real bot.",
        }
    client = get_telegram()
    if not isinstance(client, BotApiTelegram):
        reason = getattr(client, "reason", "Telegram bot token is missing or invalid.")
        return {"ok": False, "mode": "telegram", "message": reason}
    try:
        me = await client.get_me()
        username = me.get("username") or me.get("first_name") or "bot"
        if body and body.send_test:
            owner_chat = s.telegram_owner
            if not owner_chat:
                return {
                    "ok": False,
                    "mode": "telegram",
                    "message": f"Bot @{username} connected, but Owner Chat ID is empty so no test message was sent.",
                }
            await client.send_message(
                owner_chat,
                f"let jer test message: @{username} is connected and ready.",
            )
            return {
                "ok": True,
                "mode": "telegram",
                "message": f"Connected as @{username} and sent a test message to chat {owner_chat}.",
            }
        return {"ok": True, "mode": "telegram", "message": f"Connected to Telegram as @{username}."}
    except TelegramError as exc:
        return {"ok": False, "mode": "telegram", "message": str(exc)}


def _test_smtp_sync(host: str, port: int, user: str, password: str, use_ssl: bool) -> None:
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=12) as server:
            server.ehlo()
            if user:
                server.login(user, password)
    else:
        with smtplib.SMTP(host, port, timeout=12) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            if user:
                server.login(user, password)


@router.post("/settings/test/email")
async def test_email_connection(body: TestEmailRequest | None = None) -> dict[str, Any]:
    s = get_settings()
    provider = (s.mail_provider or "fake").strip().lower()
    if provider == "fake":
        return {
            "ok": True,
            "mode": "fake",
            "message": "Fake email outbox is active — switch Outbound Provider to SMTP or Resend to test live delivery.",
        }

    send_test = bool(body and body.send_test)
    if send_test:
        target = (body.to_email if body else None) or s.mail_redirect_to or s.smtp_user or s.mail_from
        if not target:
            return {"ok": False, "mode": provider, "message": "Provide a test recipient email (or set Redirect To / SMTP User)."}
        try:
            res = await get_mail().send(OutboundEmail(
                to=target,
                subject="let jer · Email connection test",
                body="Your let jer outbound email configuration is working.",
                html_body="<p>Your <strong>let jer</strong> outbound email configuration is working.</p>",
            ))
            return {
                "ok": True,
                "mode": provider,
                "message": f"Test email sent to {target} via {provider.upper()} (id: {res.message_id}).",
            }
        except MailError as exc:
            return {"ok": False, "mode": provider, "message": str(exc)}

    if provider == "smtp":
        if not (s.smtp_host and s.smtp_user and s.smtp_password):
            return {"ok": False, "mode": "smtp", "message": "SMTP host, user, and password are required."}
        try:
            await asyncio.to_thread(
                _test_smtp_sync,
                s.smtp_host,
                int(s.smtp_port or 465),
                s.smtp_user,
                s.smtp_password,
                bool(s.smtp_use_ssl),
            )
            return {
                "ok": True,
                "mode": "smtp",
                "message": f"SMTP login succeeded on {s.smtp_host}:{s.smtp_port} as {s.smtp_user}.",
            }
        except Exception as exc:
            err = str(exc).replace(s.smtp_password, "<password>") if s.smtp_password else str(exc)
            return {"ok": False, "mode": "smtp", "message": f"SMTP connection failed: {err}"}

    if provider == "resend":
        if not s.resend_api_key.strip():
            return {"ok": False, "mode": "resend", "message": "RESEND_API_KEY is not set."}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    "https://api.resend.com/domains",
                    headers={"Authorization": f"Bearer {s.resend_api_key.strip()}"},
                )
            if resp.status_code == 200:
                domains = resp.json().get("data", [])
                return {
                    "ok": True,
                    "mode": "resend",
                    "message": f"Resend API key verified ({len(domains)} domain{'s' if len(domains) != 1 else ''} found).",
                }
            return {"ok": False, "mode": "resend", "message": f"Resend returned HTTP {resp.status_code}."}
        except Exception as exc:
            return {"ok": False, "mode": "resend", "message": f"Could not reach Resend: {exc}"}

    return {"ok": False, "mode": provider, "message": f"Unknown mail provider '{provider}'."}


def _test_imap_sync(host: str, port: int, user: str, password: str, folder: str) -> int:
    with imaplib.IMAP4_SSL(host, port, timeout=15) as imap:
        imap.login(user, password)
        status, data = imap.select(folder, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Could not open folder '{folder}'.")
        return int(data[0]) if data and data[0] else 0


@router.post("/settings/test/imap")
async def test_imap_connection() -> dict[str, Any]:
    s = get_settings()
    if (s.mail_inbound_provider or "fake").strip().lower() != "imap":
        return {
            "ok": True,
            "mode": "fake",
            "message": "Fake inbound inbox is active — switch Inbound Provider to IMAP to test your mailbox.",
        }
    host, port, user, password, folder = mail_poll.imap_credentials(s)
    if not (host and user and password):
        return {"ok": False, "mode": "imap", "message": "IMAP host, user (or SMTP user), and password are required."}
    try:
        count = await asyncio.to_thread(_test_imap_sync, host, port, user, password, folder)
        return {
            "ok": True,
            "mode": "imap",
            "message": f"IMAP login succeeded on {host}:{port}/{folder} ({count} messages in folder).",
        }
    except Exception as exc:
        err = str(exc).replace(password, "<password>") if password else str(exc)
        return {"ok": False, "mode": "imap", "message": f"IMAP connection failed: {err}"}


@router.post("/settings/brain/reindex")
async def reindex_knowledge_base(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    try:
        result = await knowledge.reindex(session, everything=True)
        await commit_and_publish(session)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Re-index failed: {exc}") from exc
    return {
        "ok": True,
        "checked": result["checked"],
        "rebuilt_documents": len(result["documents"]),
        "chunks": result["chunks"],
        "memories": len(result["memories"]),
        "model": result["model"],
        "message": (
            f"Re-embedded {len(result['documents'])} document(s) ({result['chunks']} sections) and "
            f"{len(result['memories'])} memories using {result['model']}."
        ),
    }
