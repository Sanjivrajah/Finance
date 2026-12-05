"""OpenAI GPT-Live — the server side of the Voice CFO's browser WebRTC call (``VOICE_PROVIDER=live``).

Flow (https://developers.openai.com/api/docs/guides/voice-webrtc?api=live):

1. The browser asks ``POST /api/voice/session`` (our session id; nothing is created at OpenAI yet).
2. It builds its SDP offer and posts it to ``POST /api/voice/session/{id}/connect``.
3. This module sends ``POST /v1/live/sessions`` with the server's API key, the whole session config (voice prompt,
   Responses delegation: backend model, instructions and the Voice CFO tools) and ``transport: {webrtc, sdp}``.
   OpenAI answers ``201 {"session": {"id": "live_…"}, "transport": {"type": "webrtc", "sdp": "<answer>"}}``.
4. The browser applies the SDP answer. Audio flows browser ⇄ OpenAI; the backend model's function calls arrive on
   the data channel (nested in ``response.event``) and are executed by *our* backend (``/api/voice/tools``).

Unlike Realtime there is no browser credential at all: only the SDP answer and the opaque Live session id leave
the server. The session config also limits which commands the browser's data channel may send, so a page script
can't swap the instructions or tools (``client.data_channel.allowed_client_events``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from backend.channels.realtime import API_BASE, RealtimeError, scrub
from backend.config import Settings, get_settings

SESSIONS_URL = f"{API_BASE}/live/sessions"
MAX_SDP_BYTES = 64 * 1024

_transport: httpx.AsyncBaseTransport | None = None  # tests inject an httpx.MockTransport (no network)


class LiveError(RealtimeError):
    """A GPT-Live session couldn't be created (the routes treat it like any other upstream voice error)."""


@dataclass(frozen=True)
class LiveSession:
    id: str
    sdp: str


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    global _transport
    _transport = transport


_LIVE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,128}$")


async def create_session(session_config: dict[str, Any], *, sdp: str, settings: Settings | None = None) -> LiveSession:
    """Exchange the browser's SDP offer for an answer by creating the Live session server-side."""
    settings = settings or get_settings()
    key = settings.openai_api_key.strip()
    if not key:
        raise LiveError("Voice is in live mode but OPENAI_API_KEY is empty (set it in backend/.env).", 503)
    offer = (sdp or "").strip()
    if not offer.startswith("v=0") or len(offer.encode()) > MAX_SDP_BYTES:
        raise LiveError("The browser sent an invalid call offer.", 400)
    body = {"session": session_config, "transport": {"type": "webrtc", "sdp": sdp}}
    headers = {"Authorization": f"Bearer {key}"}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0), transport=_transport) as client:
            res = await client.post(SESSIONS_URL, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise LiveError(f"Couldn't reach OpenAI to start the voice call ({exc.__class__.__name__}).") from exc
    if res.status_code >= 400:
        try:
            message = str((res.json().get("error") or {}).get("message") or res.text)
        except ValueError:
            message = res.text
        raise LiveError(f"OpenAI refused the voice call ({res.status_code}): {scrub(message, settings)}")
    try:
        data = res.json()
    except ValueError as exc:
        raise LiveError("OpenAI returned an unreadable voice call.") from exc
    sid = str(((data.get("session") or {}).get("id")) or "")
    answer = (data.get("transport") or {}).get("sdp")
    # Only an SDP answer and an opaque session id go back to the browser — never anything key-like.
    if not _LIVE_ID.match(sid) or not isinstance(answer, str) or not answer.lstrip().startswith("v=0") or key in answer:
        raise LiveError("OpenAI returned an unexpected voice call answer, so it wasn't passed to the browser.")
    return LiveSession(id=sid, sdp=answer)
