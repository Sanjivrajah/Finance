"""Ledger endpoints: entries, Proof check detail, credit-note request, accept new price, export."""

from __future__ import annotations

from datetime import date as date_type
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.db import get_session
from backend.models import Document, Transaction
from backend.routes.agent_deps import learner_run
from backend.services import approvals as approvals_svc
from backend.services import ledger, ledger_edit, ledger_view, proof_actions
from backend.services.audit import commit_and_publish, discard_pending

router = APIRouter(tags=["ledger"])


def _month(month: str | None) -> str | None:
    try:
        ledger_view.parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return month


@router.get("/transactions")
async def list_transactions(
    filter: Literal["all", "proof_found"] = "all",
    month: str | None = Query(default=None, max_length=7),
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await ledger_view.list_ledger(session, month=_month(month), filter=filter, q=q)


async def _txn(session: AsyncSession, txn_id: int) -> Transaction:
    txn = await session.get(Transaction, txn_id)
    if txn is None or txn.workspace_id != current_workspace() or txn.type == "quotation" or txn.approval_status == "merged":
        raise HTTPException(status_code=404, detail="Ledger entry not found")
    return txn


@router.get("/transactions/{txn_id}")
async def get_transaction(txn_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await ledger_view.detail(session, await _txn(session, txn_id))


class EditTransactionBody(BaseModel):
    counterparty_name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=80)
    date: date_type | None = None
    amount_sen: int | None = None
    direction: Literal["in", "out"] | None = None
    reference_no: str | None = Field(default=None, max_length=80)
    due_date: date_type | None = None
    reason: str | None = Field(default=None, max_length=500)


def _edit_error(exc: ledger_edit.LedgerEditError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc), **exc.extra})


@router.patch("/transactions/{txn_id}")
async def patch_transaction(
    txn_id: int, body: EditTransactionBody, background: BackgroundTasks, session: AsyncSession = Depends(get_session)
) -> Any:
    patch = body.model_dump(exclude_unset=True)
    reason = patch.pop("reason", None)
    try:
        txn, changes = await ledger_edit.apply_transaction_edit(
            session, txn_id, patch, actor="owner", via="ui", actor_type="human", reason=reason
        )
        await commit_and_publish(session)
    except ledger_edit.LedgerEditError as exc:
        discard_pending(session)
        await session.rollback()
        return _edit_error(exc)
    if changes:
        background.add_task(learner_run)  # Slice 6a: a category / payee fix in the Ledger is a lesson too
    return {"detail": await ledger_view.detail(session, txn), "changes": changes}


async def _proof_file(upload: UploadFile, *, kind: str) -> Document:
    declared = (upload.content_type or "").split(";")[0].strip().lower()
    media_type = declared
    if media_type not in ledger.ALLOWED_FILE_TYPES:
        name = (upload.filename or "").lower()
        for media, ext in ledger.ALLOWED_FILE_TYPES.items():
            if name.endswith(ext) or (ext == ".jpg" and name.endswith(".jpeg")):
                media_type = media
                break
    if media_type not in ledger.ALLOWED_FILE_TYPES:
        raise HTTPException(status_code=415, detail="Upload a JPEG, PNG, WebP or PDF.")

    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await upload.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"File is larger than {get_settings().max_upload_mb} MB.")
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty.")
    if not ledger.sniff_matches(media_type, data):
        raise HTTPException(status_code=415, detail="That file doesn't look like a real JPEG, PNG, WebP or PDF.")

    filename = ledger.safe_filename(upload.filename, fallback=f"{kind}{ledger.ALLOWED_FILE_TYPES[media_type]}")
    digest = ledger.sha256_hex(data)
    rel_path = ledger.store_file(data, filename, digest)
    return Document(
        workspace_id=current_workspace(),
        kind=kind,
        channel="web",
        filename=filename,
        media_type=media_type,
        file_path=rel_path,
        sha256=digest,
    )


@router.put("/transactions/{txn_id}/proof/{role}")
async def save_transaction_proof(
    txn_id: int,
    role: Literal["quotation", "invoice"],
    total_sen: int = Form(gt=0, le=9_007_199_254_740_991),
    reference_no: str | None = Form(default=None, max_length=80),
    date: date_type | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    session: AsyncSession = Depends(get_session),
) -> Any:
    await _txn(session, txn_id)
    attachment = await _proof_file(file, kind=role) if file is not None else None
    try:
        txn = await proof_actions.save_evidence(
            session, txn_id, role=role, reference_no=reference_no, doc_date=date, total_sen=total_sen, attachment=attachment
        )
        await commit_and_publish(session)
    except proof_actions.ProofActionError as exc:
        discard_pending(session)
        await session.rollback()
        return _error(exc)
    return {"detail": await ledger_view.detail(session, txn)}


@router.post("/transactions/{txn_id}/adjustments")
async def create_transaction_adjustment(
    txn_id: int,
    amount_sen: int = Form(...),
    direction: Literal["in", "out"] = Form(...),
    date: str | None = Form(default=None),
    reason: str = Form(..., max_length=500),
    reference_no: str | None = Form(default=None, max_length=80),
    description: str | None = Form(default=None, max_length=2000),
    file: UploadFile | None = File(default=None),
    session: AsyncSession = Depends(get_session),
) -> Any:
    parent = await _txn(session, txn_id)
    doc: Document | None = None
    if file is not None and (file.filename or file.content_type):
        doc = await _proof_file(file, kind="credit_note")
        session.add(doc)
        await session.flush()
    try:
        adj = await ledger_edit.post_transaction_adjustment(
            session,
            parent.id,
            amount_sen=amount_sen,
            direction=direction,
            adj_date=date,
            reason=reason,
            actor="owner",
            via="ui",
            actor_type="human",
            document_id=doc.id if doc else None,
            reference_no=reference_no,
            description=description,
        )
        await commit_and_publish(session)
    except ledger_edit.LedgerEditError as exc:
        discard_pending(session)
        await session.rollback()
        return _edit_error(exc)
    return {
        "detail": await ledger_view.detail(session, parent),
        "adjustment": await ledger_view.detail(session, adj),
    }


def _error(exc: proof_actions.ProofActionError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc), **exc.extra})


@router.post("/transactions/{txn_id}/request-credit-note")
async def request_credit_note(txn_id: int, session: AsyncSession = Depends(get_session)) -> Any:
    txn = await _txn(session, txn_id)
    try:
        approval = await proof_actions.request_credit_note(session, txn.id)
        await commit_and_publish(session)
    except proof_actions.ProofActionError as exc:
        discard_pending(session)
        await session.rollback()
        return _error(exc)
    row = await approvals_svc.get_approval_row(session, approval.id)
    assert row is not None
    return {
        "approval": approvals_svc.approval_view(*row),
        "detail": await ledger_view.detail(session, txn),
        "counts": await approvals_svc.counts(session),
    }


class AcceptBody(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("/transactions/{txn_id}/accept-price")
async def accept_price(txn_id: int, body: AcceptBody | None = None, session: AsyncSession = Depends(get_session)) -> Any:
    txn = await _txn(session, txn_id)
    try:
        await proof_actions.accept_price(session, txn.id, reason=body.reason if body else None)
        await commit_and_publish(session)
    except proof_actions.ProofActionError as exc:
        discard_pending(session)
        await session.rollback()
        return _error(exc)
    return {"detail": await ledger_view.detail(session, txn), "counts": await approvals_svc.counts(session)}


@router.get("/export/ledger")
async def export_ledger(
    month: str | None = Query(default=None, max_length=7),
    format: Literal["csv", "zip"] = "csv",
    session: AsyncSession = Depends(get_session),
) -> Response:
    data, media_type, filename = await ledger_view.export_ledger(session, month=_month(month), as_zip=format == "zip")
    return Response(
        content=data,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Content-Type-Options": "nosniff"},
    )
