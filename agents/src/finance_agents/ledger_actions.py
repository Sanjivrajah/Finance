"""Channel-agnostic agent wrappers for proposing ledger edits and linked adjustments.

Telegram, Email, and Voice CFO agents call these helpers rather than mutating ``transactions``
directly: every change queues an Amber ``Approval`` (via ``backend.services.ledger_edit``) so
the owner signs off before the ledger is updated.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import Approval, Transaction
from backend.services import ledger_edit


async def resolve_transaction_id(
    session: AsyncSession,
    *,
    txn_id: int | None = None,
    record_code: str | None = None,
    workspace_id: int | None = None,
) -> int:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if txn_id is not None:
        return txn_id
    code = (record_code or "").strip().upper()
    if not code:
        raise ledger_edit.LedgerEditError("Provide txn_id or record_code", status_code=422)
    stmt = select(Transaction.id).where(
        Transaction.workspace_id == workspace_id,
        Transaction.record_code == code,
        Transaction.type != "quotation",
        Transaction.approval_status != "merged",
    )
    found = (await session.execute(stmt)).scalar_one_or_none()
    if found is None:
        raise ledger_edit.LedgerEditError(f"Ledger entry {code} not found", status_code=404)
    return int(found)


async def propose_ledger_edit(
    session: AsyncSession,
    *,
    txn_id: int | None = None,
    record_code: str | None = None,
    patch: dict[str, Any],
    reason: str | None = None,
    via: str = "telegram",
    actor: str = "Agent",
    workspace_id: int | None = None,
) -> Approval:
    """Queue an Amber Approval to edit an existing ledger record."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    target_id = await resolve_transaction_id(
        session, txn_id=txn_id, record_code=record_code, workspace_id=workspace_id
    )
    return await ledger_edit.request_transaction_edit(
        session,
        target_id,
        patch,
        actor=actor,
        via=via,
        reason=reason,
        workspace_id=workspace_id,
    )


async def propose_ledger_adjustment(
    session: AsyncSession,
    *,
    parent_txn_id: int | None = None,
    record_code: str | None = None,
    amount_sen: int,
    direction: str,
    adj_date: date | str | None = None,
    reason: str,
    via: str = "telegram",
    actor: str = "Agent",
    document_id: int | None = None,
    reference_no: str | None = None,
    description: str | None = None,
    workspace_id: int | None = None,
) -> Approval:
    """Queue an Amber Approval to post a linked adjustment / credit note."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    target_id = await resolve_transaction_id(
        session, txn_id=parent_txn_id, record_code=record_code, workspace_id=workspace_id
    )
    return await ledger_edit.request_transaction_adjustment(
        session,
        target_id,
        amount_sen=amount_sen,
        direction=direction,
        adj_date=adj_date,
        reason=reason,
        actor=actor,
        via=via,
        document_id=document_id,
        reference_no=reference_no,
        description=description,
        workspace_id=workspace_id,
    )
