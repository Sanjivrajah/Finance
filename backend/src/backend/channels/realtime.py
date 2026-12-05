"""OpenAI Realtime API (GA) — short-lived client secrets for the Voice CFO's browser WebRTC call (Slice 5).

Flow (https://developers.openai.com/api/docs/guides/voice-webrtc, "Connecting using an ephemeral token"):

1. The browser asks ``POST /api/voice/session``.
2. This module calls ``POST /v1/realtime/client_secrets`` with the server's API key and the whole session config
   (model, instructions, tools, voice, transcription). OpenAI returns ``{"value": "ek_…", "expires_at": …}``.
3. The browser posts its SDP offer to ``/v1/realtime/calls`` with ``Authorization: Bearer ek_…`` and talks to the
   model directly. Tool calls arrive on the data channel and are executed by *our* backend (``/api/voice/tools``).

Only the ``ek_`` value ever reaches the browser — never ``OPENAI_API_KEY`` (checked again before returning).
The secret expires after ``VOICE_TOKEN_TTL_SECONDS`` (60 s): it only has to start the call.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

import httpx

from backend.config import Settings, get_settings

API_BASE = "https://api.openai.com/v1"
CLIENT_SECRETS_URL = f"{API_BASE}/realtime/client_secrets"
CALLS_URL = f"{API_BASE}/realtime/calls"

_transport: httpx.AsyncBaseTransport | None = None  # tests inject an httpx.MockTransport (no network)


class RealtimeError(RuntimeError):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ClientSecret:
    value: str
    expires_at: int
    model: str
    realtime_session_id: str | None


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport
    _transport = transport


def safety_identifier(workspace_id: int) -> str:
    """Stable, privacy-preserving end-user id (hashed workspace) for OpenAI's abuse monitoring."""
    # Keep the original hash input so existing workspaces retain their provider safety identifier.
    return hashlib.sha256(f"susunai:workspace:{workspace_id}".encode()).hexdigest()[:32]


_KEYISH = re.compile(r"\b(?:sk|ek|rk)-[A-Za-z0-9_\-*]{4,}")


def scrub(text: str, settings: Settings) -> str:
    """Upstream error text with anything key-like removed (OpenAI echoes a masked key on auth errors)."""
    if settings.openai_api_key:
        text = text.replace(settings.openai_api_key, "[key]")
    return _KEYISH.sub("[key]", text)[:300]


async def mint_client_secret(
    session_config: dict[str, Any], *, workspace_id: int, settings: Settings | None = None
) -> ClientSecret:
    settings = settings or get_settings()
    key = settings.openai_api_key.strip()
    if not key:
        raise RealtimeError("Voice is in openai mode but OPENAI_API_KEY is empty (set it in backend/.env).", 503)
    ttl = max(10, min(int(settings.voice_token_ttl_seconds), 7200))
    body = {"expires_after": {"anchor": "created_at", "seconds": ttl}, "session": session_config}
    headers = {"Authorization": f"Bearer {key}", "OpenAI-Safety-Identifier": safety_identifier(workspace_id)}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0), transport=_transport) as client:
            res = await client.post(CLIENT_SECRETS_URL, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise RealtimeError(f"Couldn't reach OpenAI to start the voice session ({exc.__class__.__name__}).") from exc
    if res.status_code >= 400:
        try:
            message = str((res.json().get("error") or {}).get("message") or res.text)
        except ValueError:
            message = res.text
        raise RealtimeError(f"OpenAI refused the voice session ({res.status_code}): {scrub(message, settings)}")
    try:
        data = res.json()
    except ValueError as exc:
        raise RealtimeError("OpenAI returned an unreadable voice session.") from exc
    value = data.get("value")
    expires_at = data.get("expires_at")
    # Never forward anything that isn't an ephemeral client secret (and never the real key).
    if not isinstance(value, str) or not value.startswith("ek_") or key in value or not isinstance(expires_at, int):
        raise RealtimeError("OpenAI returned an unexpected voice credential, so it wasn't passed to the browser.")
    session = data.get("session") or {}
    return ClientSecret(
        value=value,
        expires_at=expires_at,
        model=str(session.get("model") or session_config.get("model") or ""),
        realtime_session_id=session.get("id"),
    )
