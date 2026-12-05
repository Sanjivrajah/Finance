"""Bank statement CSV import → Auditor matching, in one transaction."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db import get_session
from backend.routes.agent_deps import get_auditor
from backend.services import approvals as approvals_svc
from backend.services import bank as bank_svc
from backend.services import ledger, ledger_view
from backend.services.audit import discard_pending
from backend.services.bank_csv import StatementError

router = APIRouter(prefix="/bank", tags=["bank"])

CSV_TYPES = {"text/csv", "application/csv", "text/plain", "application/vnd.ms-excel", "application/octet-stream", ""}


@router.post("/import")
async def import_bank_csv(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
    auditor: Any = Depends(get_auditor),
) -> dict[str, Any]:
    name = (file.filename or "statement.csv").strip()
    declared = (file.content_type or "").split(";")[0].strip().lower()
    if not name.lower().endswith((".csv", ".txt")) or declared not in CSV_TYPES:
        raise HTTPException(status_code=415, detail="Upload a CSV file exported from your online banking.")
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"File is larger than {get_settings().max_upload_mb} MB.")
    try:
        result = await bank_svc.import_statement(session, data=data, filename=ledger.safe_filename(name, "statement.csv"))
    except StatementError as exc:
        discard_pending(session)
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    summary = await auditor.audit(session, trigger="bank_import")  # matches, compares and commits (publishing live events)
    chaser = await _chase_after_import(session)
    month = result.period_end[:7] if result.period_end else None
    listing = await ledger_view.list_ledger(session, month=month)
    return {
        "import": result.to_dict(),
        "audit": summary.to_dict(),
        "chaser": chaser,
        "month": listing["month"],
        "counts": listing["counts"],
        "bank_lines": listing["bank_lines"],
        "approval_counts": await approvals_svc.counts(session),
    }


async def _chase_after_import(session: AsyncSession) -> dict[str, Any] | None:
    """Auditor → Chaser: new missing receipts get a follow-up; customer payments close theirs."""
    try:
        from susunai_agents.orchestrator import Orchestrator  # lazy: backend never imports agents at load

        out = await Orchestrator.from_settings().after_bank_import(session)
    except Exception:  # the import itself already succeeded
        return None
    return out.to_dict() if out is not None else None
