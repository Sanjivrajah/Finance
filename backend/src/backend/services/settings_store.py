"""Read, mask, validate, and persist runtime settings to ``backend/.env`` with live in-process reload.

Infra/bootstrap variables (``DATABASE_URL``, ``CORS_ORIGINS``, ``UPLOAD_DIR``, ``MAX_UPLOAD_MB``, ``AUTO_SEED_DEMO``,
``DB_NULL_POOL``) are intentionally excluded so the UI can never break server startup or storage paths.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from backend.channels import mail as mail_channel
from backend.channels import telegram as telegram_channel
from backend.config import Settings, get_env_file, get_settings, set_env_file_override
from backend.services import runtime_workers

# Maps API field name -> (ENV_VAR_NAME, kind)
# kind is one of: "str", "int", "bool", "secret"
ENV_FIELD_MAP: dict[str, tuple[str, str]] = {
    # AI & models
    "model_provider": ("MODEL_PROVIDER", "str"),
    "openai_api_key": ("OPENAI_API_KEY", "secret"),
    "openai_model_default": ("OPENAI_MODEL_DEFAULT", "str"),
    "openai_reasoning_effort": ("OPENAI_REASONING_EFFORT", "str"),
    "openai_transcribe_model": ("OPENAI_TRANSCRIBE_MODEL", "str"),
    # Voice CFO
    "voice_provider": ("VOICE_PROVIDER", "str"),
    "openai_voice_model": ("OPENAI_VOICE_MODEL", "str"),
    "openai_voice": ("OPENAI_VOICE", "str"),
    "openai_voice_reasoning_effort": ("OPENAI_VOICE_REASONING_EFFORT", "str"),
    "openai_voice_transcribe_model": ("OPENAI_VOICE_TRANSCRIBE_MODEL", "str"),
    "openai_live_model": ("OPENAI_LIVE_MODEL", "str"),
    "openai_live_backend_model": ("OPENAI_LIVE_BACKEND_MODEL", "str"),
    "openai_live_backend_reasoning_effort": ("OPENAI_LIVE_BACKEND_REASONING_EFFORT", "str"),
    "openai_live_service_tier": ("OPENAI_LIVE_SERVICE_TIER", "str"),
    # Company Brain / Embeddings
    "embedding_provider": ("EMBEDDING_PROVIDER", "str"),
    "openai_embedding_model": ("OPENAI_EMBEDDING_MODEL", "str"),
    "memory_min_evidence": ("MEMORY_MIN_EVIDENCE", "int"),
    "learner_enabled": ("LEARNER_ENABLED", "bool"),
    # Telegram
    "telegram_provider": ("TELEGRAM_PROVIDER", "str"),
    "telegram_bot_token": ("TELEGRAM_BOT_TOKEN", "secret"),
    "telegram_owner_chat_id": ("TELEGRAM_OWNER_CHAT_ID", "str"),
    "telegram_staff_chat_ids": ("TELEGRAM_STAFF_CHAT_IDS", "str"),
    # Email outbound
    "mail_provider": ("MAIL_PROVIDER", "str"),
    "mail_from": ("MAIL_FROM", "str"),
    "mail_reply_to": ("MAIL_REPLY_TO", "str"),
    "mail_redirect_to": ("MAIL_REDIRECT_TO", "str"),
    "mail_redirect_mode": ("MAIL_REDIRECT_MODE", "str"),
    "smtp_host": ("SMTP_HOST", "str"),
    "smtp_port": ("SMTP_PORT", "int"),
    "smtp_user": ("SMTP_USER", "str"),
    "smtp_password": ("SMTP_PASSWORD", "secret"),
    "smtp_use_ssl": ("SMTP_USE_SSL", "bool"),
    "resend_api_key": ("RESEND_API_KEY", "secret"),
    # Email inbound
    "mail_inbound_provider": ("MAIL_INBOUND_PROVIDER", "str"),
    "imap_host": ("IMAP_HOST", "str"),
    "imap_port": ("IMAP_PORT", "int"),
    "imap_user": ("IMAP_USER", "str"),
    "imap_password": ("IMAP_PASSWORD", "secret"),
    "imap_folder": ("IMAP_FOLDER", "str"),
    "mail_poll_seconds": ("MAIL_POLL_SECONDS", "int"),
    "mail_intake_enabled": ("MAIL_INTAKE_ENABLED", "bool"),
    "mail_intake_text_enabled": ("MAIL_INTAKE_TEXT_ENABLED", "bool"),
    # Automation / Orchestrator
    "chaser_undo_seconds": ("CHASER_UNDO_SECONDS", "int"),
    "chaser_loop_enabled": ("CHASER_LOOP_ENABLED", "bool"),
    "chaser_scan_seconds": ("CHASER_SCAN_SECONDS", "int"),
    "orchestrator_engine": ("ORCHESTRATOR_ENGINE", "str"),
}

SECRET_FIELDS = {field for field, (_env, kind) in ENV_FIELD_MAP.items() if kind == "secret"}

def env_file_path() -> Path:
    return get_env_file()


def mask_secret(value: str) -> dict[str, Any]:
    raw = (value or "").strip()
    if not raw:
        return {"is_set": False, "masked": ""}
    if len(raw) <= 8:
        return {"is_set": True, "masked": "•" * len(raw)}
    return {"is_set": True, "masked": f"{raw[:4]}…{raw[-4:]}"}


def parse_staff_list(raw: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for part in (raw or "").split(","):
        chat, _, name = part.strip().partition(":")
        if chat.strip():
            items.append({"chat_id": chat.strip(), "name": name.strip() or "Staff"})
    return items


def format_staff_list(items: list[dict[str, str]]) -> str:
    parts: list[str] = []
    for item in items:
        chat = str(item.get("chat_id", "")).strip()
        name = str(item.get("name", "")).strip()
        if not chat:
            continue
        parts.append(f"{chat}:{name}" if name else chat)
    return ",".join(parts)


def serialize_settings(
    s: Settings | None = None,
    *,
    workspace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the UI-safe settings payload (all secrets masked, never raw)."""
    cfg = s or get_settings()
    return {
        "ai": {
            "model_provider": cfg.model_provider,
            "openai_api_key": mask_secret(cfg.openai_api_key),
            "openai_model_default": cfg.openai_model_default,
            "openai_reasoning_effort": cfg.openai_reasoning_effort,
            "openai_transcribe_model": cfg.openai_transcribe_model,
        },
        "voice": {
            "voice_provider": cfg.voice_provider,
            "effective_voice_mode": cfg.voice_mode,
            "openai_voice_model": cfg.openai_voice_model,
            "openai_voice": cfg.openai_voice,
            "openai_voice_reasoning_effort": cfg.openai_voice_reasoning_effort,
            "openai_voice_transcribe_model": cfg.openai_voice_transcribe_model,
            "openai_live_model": cfg.openai_live_model,
            "openai_live_backend_model": cfg.openai_live_backend_model,
            "openai_live_backend_reasoning_effort": cfg.openai_live_backend_reasoning_effort,
            "openai_live_service_tier": cfg.openai_live_service_tier,
        },
        "brain": {
            "embedding_provider": cfg.embedding_provider,
            "openai_embedding_model": cfg.openai_embedding_model,
            "memory_min_evidence": cfg.memory_min_evidence,
            "learner_enabled": cfg.learner_enabled,
        },
        "telegram": {
            "telegram_provider": cfg.telegram_provider,
            "telegram_bot_token": mask_secret(cfg.telegram_bot_token),
            "telegram_owner_chat_id": cfg.telegram_owner_chat_id,
            "telegram_staff_chat_ids": cfg.telegram_staff_chat_ids,
            "telegram_staff": parse_staff_list(cfg.telegram_staff_chat_ids),
        },
        "email": {
            "mail_provider": cfg.mail_provider,
            "mail_from": cfg.mail_from,
            "mail_reply_to": cfg.mail_reply_to,
            "mail_redirect_to": cfg.mail_redirect_to,
            "mail_redirect_mode": cfg.mail_redirect_mode,
            "smtp_host": cfg.smtp_host,
            "smtp_port": cfg.smtp_port,
            "smtp_user": cfg.smtp_user,
            "smtp_password": mask_secret(cfg.smtp_password),
            "smtp_use_ssl": cfg.smtp_use_ssl,
            "resend_api_key": mask_secret(cfg.resend_api_key),
            "mail_inbound_provider": cfg.mail_inbound_provider,
            "imap_host": cfg.imap_host,
            "imap_port": cfg.imap_port,
            "imap_user": cfg.imap_user,
            "imap_password": mask_secret(cfg.imap_password),
            "imap_folder": cfg.imap_folder,
            "mail_poll_seconds": cfg.mail_poll_seconds,
            "mail_intake_enabled": cfg.mail_intake_enabled,
            "mail_intake_text_enabled": cfg.mail_intake_text_enabled,
        },
        "automation": {
            "chaser_undo_seconds": cfg.chaser_undo_seconds,
            "chaser_loop_enabled": cfg.chaser_loop_enabled,
            "chaser_scan_seconds": cfg.chaser_scan_seconds,
            "orchestrator_engine": cfg.engine,
        },
        "workspace": workspace or {},
        "workers": runtime_workers.status(),
        "env_file": str(env_file_path()),
    }


def _format_env_value(value: Any, kind: str) -> str:
    if kind == "bool":
        return "true" if bool(value) else "false"
    if kind == "int":
        return str(int(value))
    text = str(value if value is not None else "")
    if not text:
        return ""
    if any(ch in text for ch in (" ", "#", '"', "'", "\n", "\r", "\t", "=")):
        escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return text


_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def write_env_updates(updates: dict[str, str], path: Path | None = None) -> None:
    """Update ``KEY=value`` entries in ``.env`` in place while preserving comments and order."""
    target = path or env_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []

    remaining = dict(updates)
    out_lines: list[str] = []
    for line in lines:
        match = _ENV_LINE_RE.match(line)
        if match and match.group(1) in remaining:
            key = match.group(1)
            out_lines.append(f"{key}={remaining.pop(key)}")
        else:
            out_lines.append(line)

    if remaining:
        if out_lines and out_lines[-1].strip():
            out_lines.append("")
        for key, value in remaining.items():
            out_lines.append(f"{key}={value}")

    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    tmp.replace(target)


async def apply_env_changes(
    raw_changes: dict[str, Any],
    *,
    clear_secrets: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Persist validated settings changes to ``backend/.env``, reload ``get_settings()``, and restart workers.

    Returns a redacted audit diff: ``{field_name: {"before": ..., "after": ...}}``.
    """
    current = get_settings()
    env_updates: dict[str, str] = {}
    env_raw: dict[str, str] = {}
    audit_diff: dict[str, dict[str, Any]] = {}
    clear_set = set(clear_secrets or [])

    for field in clear_set:
        if field not in SECRET_FIELDS:
            continue
        env_key, _kind = ENV_FIELD_MAP[field]
        had_value = bool(getattr(current, field, ""))
        if had_value:
            env_updates[env_key] = ""
            env_raw[env_key] = ""
            audit_diff[field] = {"before": "<set>", "after": "<cleared>"}

    for field, value in raw_changes.items():
        if field not in ENV_FIELD_MAP:
            continue
        env_key, kind = ENV_FIELD_MAP[field]
        if kind == "secret":
            if field in clear_set:
                continue
            text = str(value or "").strip()
            if not text:
                # Blank secret input means "keep existing secret untouched".
                continue
            env_updates[env_key] = _format_env_value(text, "secret")
            env_raw[env_key] = text
            audit_diff[field] = {
                "before": "<set>" if getattr(current, field, "") else "<unset>",
                "after": "<updated>",
            }
            continue

        old_val = getattr(current, field)
        if kind == "bool":
            new_val: Any = bool(value)
        elif kind == "int":
            new_val = int(value)
        else:
            new_val = str(value if value is not None else "").strip()

        if new_val != old_val:
            env_updates[env_key] = _format_env_value(new_val, kind)
            env_raw[env_key] = "true" if (kind == "bool" and new_val) else ("false" if kind == "bool" else str(new_val))
            audit_diff[field] = {"before": old_val, "after": new_val}

    if not env_updates:
        return {}

    prev_engine = current.engine
    write_env_updates(env_updates)

    # Keep process os.environ in sync when a key was already exported into the process env (e.g. shell / tests),
    # because pydantic-settings gives os.environ precedence over .env files.
    for env_key, raw_str in env_raw.items():
        if env_key in os.environ:
            os.environ[env_key] = raw_str

    # Clear cached settings & channel clients so every subsequent call uses the new values immediately.
    get_settings.cache_clear()
    mail_channel.set_mail(None)
    telegram_channel.set_telegram(None)

    new_settings = get_settings()
    if new_settings.engine != prev_engine:
        from backend.routes.agent_deps import close_graph_store, open_graph_store

        if prev_engine == "langgraph":
            await close_graph_store()
        if new_settings.engine == "langgraph":
            await open_graph_store()

    await runtime_workers.reload_all()
    return audit_diff
