"""Ledger editing & linked accounting adjustments (shared by UI, REST API, and Agents)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import Approval, BankLine, Document, Transaction
from backend.services import ledger
from backend.services.audit import queue_event, record_step

PROOF_BACKED_STATUSES = frozenset({"quote_bill_bank", "bill_bank", "bank_only", "receipt_only", "mismatch"})
VERIFIED_PROOF_STATUSES = PROOF_BACKED_STATUSES  # backwards-compatible alias
NON_FINANCIAL_FIELDS = frozenset({"counterparty_name", "description", "category", "due_date"})
FINANCIAL_FIELDS = frozenset({"amount_sen", "date", "direction", "reference_no"})
EDITABLE_FIELDS = NON_FINANCIAL_FIELDS | FINANCIAL_FIELDS
VALID_VIAS = frozenset({"ui", "telegram", "email", "voice"})


class LedgerEditError(ValueError):
    """Domain validation error mapped cleanly to HTTP 404 / 409 / 422."""

    def __init__(self, message: str, status_code: int = 422, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.extra = extra


def _rm(sen: int) -> str:
    return f"RM {sen / 100:,.2f}"


def _serialize(val: Any) -> Any:
    if isinstance(val, (date, datetime)):
        return val.isoformat()
    return val


def _parse_date(val: Any, field: str) -> date | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    try:
        return date.fromisoformat(str(val).strip())
    except ValueError as exc:
        raise LedgerEditError(f"{field} must be YYYY-MM-DD", status_code=422) from exc


async def load_editable_transaction(
    session: AsyncSession, txn_id: int, workspace_id: int | None = None, *, lock: bool = False
) -> Transaction:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    txn = await session.get(Transaction, txn_id, with_for_update=lock, populate_existing=lock)
    if txn is None or txn.workspace_id != workspace_id or txn.type == "quotation" or txn.approval_status == "merged":
        raise LedgerEditError("Ledger entry not found", status_code=404)
    return txn


async def is_financial_locked(session: AsyncSession, txn: Transaction) -> bool:
    """Return True whenever a ledger entry is backed by proof (receipt/document file or bank line)."""
    if txn.proof_status in PROOF_BACKED_STATUSES:
        return True
    has_bank = (
        await session.execute(
            select(BankLine.id).where(BankLine.matched_transaction_id == txn.id).limit(1)
        )
    ).scalar_one_or_none()
    if has_bank is not None:
        return True
    if txn.document_id is not None:
        doc = await session.get(Document, txn.document_id)
        if doc is not None and bool(doc.file_path):
            return True
    return False


def validate_and_prepare_patch(
    txn: Transaction, patch: dict[str, Any], *, financial_locked: bool | None = None
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Normalize ``patch``, check proof-backed lock, and return ``(normalized_values, diff)``."""
    locked = (txn.proof_status in PROOF_BACKED_STATUSES) if financial_locked is None else financial_locked
    unknown = set(patch) - EDITABLE_FIELDS
    if unknown:
        raise LedgerEditError(f"Fields cannot be edited: {', '.join(sorted(unknown))}", status_code=422)

    normalized: dict[str, Any] = {}
    changes: dict[str, dict[str, Any]] = {}
    locked_attempt: list[str] = []

    for field, raw in patch.items():
        if field == "amount_sen":
            if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
                raise LedgerEditError("amount_sen must be a positive integer (sen)", status_code=422)
            value: Any = raw
        elif field == "direction":
            if raw not in ("in", "out"):
                raise LedgerEditError("direction must be 'in' or 'out'", status_code=422)
            value = raw
        elif field in ("date", "due_date"):
            value = _parse_date(raw, field)
        else:
            value = str(raw).strip() or None if raw is not None else None

        old = getattr(txn, field)
        if old != value:
            if field in FINANCIAL_FIELDS and locked:
                locked_attempt.append(field)
            normalized[field] = value
            changes[field] = {"before": _serialize(old), "after": _serialize(value)}

    if locked_attempt:
        raise LedgerEditError(
            "This entry has supporting proof (document or bank statement line). "
            "Financial fields are locked — post a linked adjustment or credit note instead.",
            status_code=409,
            code="verified_record_locked",
            locked_fields=sorted(locked_attempt),
        )
    return normalized, changes


async def apply_transaction_edit(
    session: AsyncSession,
    txn_id: int,
    patch: dict[str, Any],
    *,
    actor: str = "owner",
    via: str = "ui",
    actor_type: str = "human",
    reason: str | None = None,
    workspace_id: int | None = None,
) -> tuple[Transaction, dict[str, dict[str, Any]]]:
    """Apply validated edits to a transaction and record an append-only audit diff."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    txn = await load_editable_transaction(session, txn_id, workspace_id, lock=True)
    locked = await is_financial_locked(session, txn)
    normalized, changes = validate_and_prepare_patch(txn, patch, financial_locked=locked)
    if not changes:
        return txn, {}

    party_before = txn.counterparty_name  # Slice 6a: the Learner needs who the edit was about
    for field, value in normalized.items():
        setattr(txn, field, value)
    await session.flush()

    clean_reason = (reason or "").strip() or None
    changed_list = ", ".join(k.replace("_", " ") for k in changes)
    via_label = {"ui": "in the app", "telegram": "via Telegram", "email": "via email", "voice": "by voice"}.get(
        via, f"via {via}"
    )
    summary = f"Updated {changed_list} {via_label}" + (f" · {clean_reason}" if clean_reason else "")
    await record_step(
        session,
        actor_type=actor_type,
        actor_name=actor,
        step_title="Edited ledger entry",
        summary=summary,
        record_code=txn.record_code,
        transaction_id=txn.id,
        details={"via": via, "reason": clean_reason, "changes": changes, "counterparty_name": party_before},
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "proof.updated",
        agent=actor,
        summary=f"Edited {txn.record_code} ({changed_list})",
        data={"transaction_id": txn.id, "record_code": txn.record_code},
    )
    return txn, changes


def _validate_adjustment_inputs(
    parent: Transaction, *, amount_sen: int, direction: str, reason: str | None
) -> str:
    if parent.type == "adjustment":
        raise LedgerEditError("Cannot post an adjustment on another adjustment", status_code=422)
    if isinstance(amount_sen, bool) or not isinstance(amount_sen, int) or amount_sen <= 0:
        raise LedgerEditError("amount_sen must be a positive integer (sen)", status_code=422)
    if direction not in ("in", "out"):
        raise LedgerEditError("direction must be 'in' or 'out'", status_code=422)
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise LedgerEditError("A reason is required when posting an adjustment", status_code=422)
    return clean_reason


async def post_transaction_adjustment(
    session: AsyncSession,
    parent_txn_id: int,
    *,
    amount_sen: int,
    direction: str,
    adj_date: date | str | None = None,
    reason: str,
    actor: str = "owner",
    via: str = "ui",
    actor_type: str = "human",
    document_id: int | None = None,
    reference_no: str | None = None,
    description: str | None = None,
    workspace_id: int | None = None,
) -> Transaction:
    """Create a linked adjustment / credit-note entry referencing ``parent_txn_id``."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    parent = await load_editable_transaction(session, parent_txn_id, workspace_id)
    clean_reason = _validate_adjustment_inputs(parent, amount_sen=amount_sen, direction=direction, reason=reason)
    parsed_date = _parse_date(adj_date, "date") or date.today()
    clean_ref = (reference_no or "").strip() or None
    clean_desc = (description or "").strip() or clean_reason

    code = await ledger.next_record_code(session)
    adj = Transaction(
        workspace_id=workspace_id,
        record_code=code,
        document_id=document_id,
        adjusts_transaction_id=parent.id,
        type="adjustment",
        counterparty_name=parent.counterparty_name,
        description=clean_desc,
        category=parent.category,
        date=parsed_date,
        amount_sen=amount_sen,
        direction=direction,
        channel=via if via in VALID_VIAS else "web",
        reference_no=clean_ref,
        proof_status="receipt_only" if document_id else "missing_receipt",
        approval_status="approved",
    )
    session.add(adj)
    await session.flush()

    await record_step(
        session,
        actor_type=actor_type,
        actor_name=actor,
        step_title="Posted ledger adjustment",
        summary=f"Adjustment for {parent.record_code}: {_rm(amount_sen)} ({direction}) · {clean_reason}",
        record_code=adj.record_code,
        transaction_id=adj.id,
        details={
            "via": via,
            "reason": clean_reason,
            "adjusts_transaction_id": parent.id,
            "adjusts_record_code": parent.record_code,
            "amount_sen": amount_sen,
            "direction": direction,
            "document_id": document_id,
        },
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "proof.updated",
        agent=actor,
        summary=f"Posted adjustment {adj.record_code} for {parent.record_code}",
        data={"transaction_id": parent.id, "adjustment_id": adj.id, "record_code": parent.record_code},
    )
    return adj


async def request_transaction_edit(
    session: AsyncSession,
    txn_id: int,
    patch: dict[str, Any],
    *,
    actor: str,
    via: str,
    reason: str | None = None,
    workspace_id: int | None = None,
) -> Approval:
    """Queue an Amber Approval for a proposed edit coming from Telegram, Email, or Voice."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    txn = await load_editable_transaction(session, txn_id, workspace_id)
    locked = await is_financial_locked(session, txn)
    normalized, changes = validate_and_prepare_patch(txn, patch, financial_locked=locked)
    if not changes:
        raise LedgerEditError("No fields would change on this entry", status_code=422)

    clean_reason = (reason or "").strip() or None
    serializable_patch = {k: _serialize(v) for k, v in normalized.items()}
    changed_list = ", ".join(k.replace("_", " ") for k in changes)
    subtitle = f"Proposed via {via}: update {changed_list}" + (f" · {clean_reason}" if clean_reason else "")

    approval = Approval(
        workspace_id=workspace_id,
        transaction_id=txn.id,
        agent_name=actor,
        tier="amber",
        status="pending",
        title=f"Edit {txn.record_code} ({txn.counterparty_name or 'entry'})",
        subtitle=subtitle[:300],
        rationale=clean_reason,
        action_type="edit_transaction",
        payload_json={
            "via": via,
            "reason": clean_reason,
            "changes": changes,
            "patch": serializable_patch,
        },
        confidence=0.9,
    )
    session.add(approval)
    await session.flush()

    await record_step(
        session,
        actor_type="agent",
        actor_name=actor,
        step_title="Proposed ledger edit",
        summary=subtitle,
        record_code=txn.record_code,
        transaction_id=txn.id,
        tier="amber",
        details={"via": via, "reason": clean_reason, "changes": changes, "approval_id": approval.id},
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "approval.created",
        agent=actor,
        summary=approval.title,
        tier="amber",
        data={"approval_id": approval.id, "record_code": txn.record_code},
    )
    return approval


async def request_transaction_adjustment(
    session: AsyncSession,
    parent_txn_id: int,
    *,
    amount_sen: int,
    direction: str,
    adj_date: date | str | None = None,
    reason: str,
    actor: str,
    via: str,
    document_id: int | None = None,
    reference_no: str | None = None,
    description: str | None = None,
    workspace_id: int | None = None,
) -> Approval:
    """Queue an Amber Approval for a proposed linked adjustment from Telegram, Email, or Voice."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    parent = await load_editable_transaction(session, parent_txn_id, workspace_id)
    clean_reason = _validate_adjustment_inputs(parent, amount_sen=amount_sen, direction=direction, reason=reason)
    parsed_date = _parse_date(adj_date, "date") or date.today()
    clean_ref = (reference_no or "").strip() or None
    clean_desc = (description or "").strip() or clean_reason

    subtitle = f"Proposed via {via}: {_rm(amount_sen)} ({direction}) · {clean_reason}"
    approval = Approval(
        workspace_id=workspace_id,
        transaction_id=parent.id,
        agent_name=actor,
        tier="amber",
        status="pending",
        title=f"Adjustment for {parent.record_code} ({parent.counterparty_name or 'entry'})",
        subtitle=subtitle[:300],
        rationale=clean_reason,
        action_type="post_adjustment",
        payload_json={
            "via": via,
            "reason": clean_reason,
            "amount_sen": amount_sen,
            "direction": direction,
            "date": parsed_date.isoformat(),
            "document_id": document_id,
            "reference_no": clean_ref,
            "description": clean_desc,
            "parent_record_code": parent.record_code,
        },
        confidence=0.9,
    )
    session.add(approval)
    await session.flush()

    await record_step(
        session,
        actor_type="agent",
        actor_name=actor,
        step_title="Proposed ledger adjustment",
        summary=subtitle,
        record_code=parent.record_code,
        transaction_id=parent.id,
        tier="amber",
        details={
            "via": via,
            "reason": clean_reason,
            "amount_sen": amount_sen,
            "direction": direction,
            "approval_id": approval.id,
        },
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "approval.created",
        agent=actor,
        summary=approval.title,
        tier="amber",
        data={"approval_id": approval.id, "record_code": parent.record_code},
    )
    return approval
