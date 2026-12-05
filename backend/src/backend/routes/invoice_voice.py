"""Expose the fake invoice Voice CFO through Finance's API."""

from importlib.metadata import entry_points
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db import get_session
from backend.services.audit import commit_and_publish
from backend.services.voice import VoiceError, end

router = APIRouter(prefix="/invoices/voice", tags=["invoices"])


class EndSession(BaseModel):
    duration_ms: int = Field(ge=0)


class Transcript(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


class Confirmation(BaseModel):
    decision: Literal["confirm", "decline"]


def invoice_voice():
    tools = entry_points(group="finance.voice", name="invoice")
    if not tools:
        raise HTTPException(503, "The Finance agents package is unavailable.")
    return next(iter(tools)).load().from_settings()


@router.post("/session")
async def open_session(session: AsyncSession = Depends(get_session)):
    return await invoice_voice().start_session(session)


@router.post("/session/{session_id}/end")
async def close_session(session_id: str, body: EndSession, session: AsyncSession = Depends(get_session)):
    try:
        await end(session, session_id, duration_ms=body.duration_ms, usage=None, cost_usd=None)
        await commit_and_publish(session)
    except VoiceError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    return {"session_id": session_id}


@router.post("/session/{session_id}/turn")
async def voice_turn(session_id: str, body: Transcript, session: AsyncSession = Depends(get_session)):
    try:
        return await invoice_voice().turn(session, session_id, body.text)
    except VoiceError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc


@router.post("/session/{session_id}/confirmations/{confirmation_id}")
async def voice_decision(session_id: str, confirmation_id: str, body: Confirmation,
                         session: AsyncSession = Depends(get_session)):
    try:
        result = await invoice_voice().click(session, session_id, confirmation_id, body.decision)
        return result.view()
    except VoiceError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
