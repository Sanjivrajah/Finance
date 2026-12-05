"""Capture endpoints: file (receipt / invoice / DuitNow slip), text, and voice note.

Every capture goes through the Orchestrator (Finance Controller): Collector → Auditor → Chaser.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db import get_session
from backend.routes.agent_deps import get_orchestrator
from backend.services import approvals as approvals_svc
from backend.services import audit_view, ledger

from backend.services.policy_store import workspace_owner

router = APIRouter(prefix="/capture", tags=["capture"])


async def _read_limited(upload: UploadFile) -> bytes:
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"File is larger than {get_settings().max_upload_mb} MB.")
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty.")
    return data


def _media_type(upload: UploadFile, allowed: dict[str, str]) -> str:
    declared = (upload.content_type or "").split(";")[0].strip().lower()
    if declared in allowed:
        return declared
    name = (upload.filename or "").lower()
    for media, ext in allowed.items():
        if name.endswith(ext) or (ext == ".jpg" and name.endswith(".jpeg")):
            return media
    return declared


async def _capture_response(session: AsyncSession, run: Any) -> dict[str, Any]:
    outcome = run.outcome
    row = await approvals_svc.get_approval_row(session, outcome.approval.id)
    assert row is not None
    records = await audit_view.list_records(session, record_code=outcome.transaction.record_code, days=None)
    return {
        "record_code": outcome.transaction.record_code,
        "tier": outcome.approval.tier,  # may have been upgraded by the Auditor after the Collector's decision
        "status": outcome.approval.status,
        "rule_key": outcome.decision.rule_key,
        "reason": outcome.decision.reason,
        "duplicate_of": outcome.duplicate.transaction.record_code if outcome.duplicate else None,
        "approval": approvals_svc.approval_view(*row),
        "audit": records[0] if records else None,
        "auditor": run.audit.to_dict() if run.audit is not None else None,
        "chaser": run.chaser.to_dict() if run.chaser is not None else None,
        "counts": await approvals_svc.counts(session),
    }


async def _run(coro: Any) -> Any:
    from susunai_agents.extraction import CollectorError, NotAFinancialDocument

    try:
        return await coro
    except NotAFinancialDocument as exc:
        raise HTTPException(
            status_code=422,
            detail=f"This doesn't look like a receipt, invoice or payment slip (it shows {exc.reason}), so nothing was filed.",
        ) from exc
    except CollectorError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/file")
async def capture_file(
    file: UploadFile = File(...),
    note: str | None = Form(default=None, max_length=500),
    channel: str = Form(default="web"),
    session: AsyncSession = Depends(get_session),
    orchestrator: Any = Depends(get_orchestrator),
) -> dict[str, Any]:
    media_type = _media_type(file, ledger.ALLOWED_FILE_TYPES)
    if media_type not in ledger.ALLOWED_FILE_TYPES:
        raise HTTPException(status_code=415, detail="Upload a JPEG, PNG, WebP or PDF.")
    if channel not in ("web", "telegram", "email"):
        raise HTTPException(status_code=400, detail="Unknown channel.")
    data = await _read_limited(file)
    if not ledger.sniff_matches(media_type, data):
        raise HTTPException(status_code=415, detail="That file doesn't look like a real JPEG, PNG, WebP or PDF.")
    filename = ledger.safe_filename(file.filename, fallback=f"upload{ledger.ALLOWED_FILE_TYPES[media_type]}")
    run = await _run(
        orchestrator.capture_file(session, sender=await workspace_owner(session), data=data, filename=filename, media_type=media_type, channel=channel, note=note)
    )
    return await _capture_response(session, run)


class TextCapture(BaseModel):
    text: str = Field(min_length=2, max_length=2000)


@router.post("/text")
async def capture_text(
    body: TextCapture,
    session: AsyncSession = Depends(get_session),
    orchestrator: Any = Depends(get_orchestrator),
) -> dict[str, Any]:
    if len(body.text.strip()) < 2:
        raise HTTPException(status_code=422, detail="Enter a note with at least two characters.")
    run = await _run(orchestrator.capture_text(session, sender=await workspace_owner(session), text=body.text))
    return await _capture_response(session, run)


@router.post("/voice")
async def capture_voice(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    orchestrator: Any = Depends(get_orchestrator),
) -> dict[str, Any]:
    media_type = _media_type(file, ledger.ALLOWED_AUDIO_TYPES)
    if media_type not in ledger.ALLOWED_AUDIO_TYPES:
        raise HTTPException(status_code=415, detail="Upload a voice note (webm, ogg, mp3, m4a or wav).")
    data = await _read_limited(file)
    filename = ledger.safe_filename(file.filename, fallback=f"voice-note{ledger.ALLOWED_AUDIO_TYPES[media_type]}")
    run = await _run(orchestrator.capture_voice(session, sender=await workspace_owner(session), data=data, filename=filename, media_type=media_type))
    return await _capture_response(session, run)
