"""Voice CFO endpoints (Slice 5).

* ``POST /api/voice/session`` — start a session. ``openai``: a 60-second Realtime **client secret** (``ek_…``) plus
  the instructions and tool definitions baked into it; the browser connects to OpenAI over WebRTC with it. ``live``:
  no credential — ``connect_url`` points at the next endpoint. ``fake``: a deterministic simulated session (typed
  turns, no audio). The server's API key is never returned.
* ``POST /api/voice/session/{id}/connect`` — GPT-Live only: the browser's SDP offer in, OpenAI's SDP answer out
  (our backend creates the Live session with the key, the voice prompt and the delegated tools; once per session).
* ``POST /api/voice/tools/{tool}`` — the voice model's function calls, run on the backend services.
* ``POST /api/voice/confirmations/{id}`` — a click on the card's Approve & send / Not now.
* ``POST /api/voice/transcript`` — one transcript line (audited; the Voice CFO's amounts are verified).
* ``POST /api/voice/turn`` — one typed turn through the offline Voice CFO (fake mode, tests, headless E2E).
* ``POST /api/voice/session/{id}/end`` and ``GET /api/voice/session/{id}``.

Security: like every v1 endpoint there is **no authentication** here (local, single-owner laptop demo). Anyone who
can reach the API could mint a voice session billed to your OpenAI key and approve messages, so never expose
port 8000 beyond localhost without adding auth (docs/FUTURE-SCALING.md, Phase B).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.channels.live import MAX_SDP_BYTES
from backend.channels.realtime import RealtimeError
from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.routes.agent_deps import get_voice_cfo, treasury_check
from backend.services import voice as vsvc

router = APIRouter(prefix="/voice", tags=["voice"])


def _bad(exc: vsvc.VoiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post("/session")
async def start_session(
    response: Response,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    cfo: Any = Depends(get_voice_cfo),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"  # carries a (short-lived) credential
    try:
        return await cfo.start_session(session, now=clk.now())
    except RealtimeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc


class ConnectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sdp: str = Field(min_length=10, max_length=MAX_SDP_BYTES)


@router.post("/session/{sid}/connect")
async def connect_live(
    sid: str,
    body: ConnectBody,
    response: Response,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    cfo: Any = Depends(get_voice_cfo),
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    try:
        return await cfo.connect_live(session, sid, sdp=body.sdp, now=clk.now())
    except RealtimeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc


class EndBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration_ms: int = Field(default=0, ge=0, le=6 * 3600 * 1000)
    usage: dict[str, int] | None = None


@router.post("/session/{sid}/end")
async def end_session(sid: str, body: EndBody | None = None, session: AsyncSession = Depends(get_session),
                      cfo: Any = Depends(get_voice_cfo)) -> dict[str, Any]:  # fmt: skip
    body = body or EndBody()
    try:
        return await cfo.end_session(session, sid, duration_ms=body.duration_ms, usage=body.usage)
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc


@router.get("/session/{sid}")
async def get_voice_session(sid: str, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    try:
        start = await vsvc.require_session(session, sid, open_=False)
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc
    steps = await vsvc.steps(session, sid)
    return {
        "session_id": sid,
        "started": (start.details_json or {}),
        "ended": next(((s.details_json or {}) for s in steps if (s.details_json or {}).get("kind") == vsvc.SESSION_END), None),
        "transcript": [
            {"id": s.id, "role": (s.details_json or {}).get("role"), "text": s.summary, "source": (s.details_json or {}).get("source"),
             "unverified_amounts": (s.details_json or {}).get("unverified_amounts")}
            for s in steps if (s.details_json or {}).get("kind") == vsvc.LINE
        ],
        "steps": [
            {"id": s.id, "kind": (s.details_json or {}).get("kind"), "actor_name": s.actor_name, "step_title": s.step_title,
             "summary": s.summary, "record_code": s.record_code, "tier": s.tier}
            for s in steps if (s.details_json or {}).get("kind") != vsvc.LINE
        ],
    }  # fmt: skip


class ToolBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    call_id: str | None = Field(default=None, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


_CHANGES = ("confirm_action",)


@router.post("/tools/{tool}")
async def run_tool(
    tool: str,
    body: ToolBody,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    cfo: Any = Depends(get_voice_cfo),
) -> dict[str, Any]:
    try:
        result = await cfo.call(session, body.session_id, tool, body.arguments, now=clk.now(), call_id=body.call_id)
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc
    if tool in _CHANGES and result.status == "done":
        background.add_task(treasury_check)
    return result.view()


class ClickBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    decision: Literal["confirm", "decline"]


@router.post("/confirmations/{cid}")
async def click_card(
    cid: str,
    body: ClickBody,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    cfo: Any = Depends(get_voice_cfo),
) -> dict[str, Any]:
    try:
        result = await cfo.click(session, body.session_id, cid, body.decision, now=clk.now())
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc
    if result.status == "done":
        background.add_task(treasury_check)
    return result.view()


class TranscriptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=2000)
    source: Literal["speech", "typed", "fake"] = "speech"
    item_id: str | None = Field(default=None, max_length=100)


@router.post("/transcript")
async def add_transcript(body: TranscriptBody, session: AsyncSession = Depends(get_session), cfo: Any = Depends(get_voice_cfo)) -> dict[str, Any]:
    try:
        return await cfo.add_transcript(session, body.session_id, role=body.role, text=body.text, source=body.source, item_id=body.item_id)
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc


class TurnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=40)
    text: str = Field(min_length=1, max_length=1000)


@router.post("/turn")
async def turn(
    body: TurnBody,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
    cfo: Any = Depends(get_voice_cfo),
) -> dict[str, Any]:
    try:
        out = await cfo.turn(session, body.session_id, body.text.strip(), now=clk.now())
    except vsvc.VoiceError as exc:
        raise _bad(exc) from exc
    if any(r["status"] == "done" for r in out["results"]):
        background.add_task(treasury_check)
    return out
