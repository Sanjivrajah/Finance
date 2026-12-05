"""Approvals queue: listing, owner decisions (approve / edit & approve / pick amount / reject / override)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy import func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import Approval, Document, PolicyRule, Transaction
from backend.services.audit import queue_event, record_step

Tab = Literal["all", "needs_approval", "blocked", "auto_posted"]
Decision = Literal["approve", "edit_approve", "pick_amount", "reject", "override"]

TAB_STATUSES: dict[str, tuple[str, ...]] = {
    "all": ("pending", "blocked", "auto_posted", "approved", "rejected"),
    "needs_approval": ("pending",),
    "blocked": ("blocked",),
    "auto_posted": ("auto_posted",),
}

EDITABLE_FIELDS = ("counterparty_name", "description", "category", "date", "amount_sen", "reference_no", "direction")


class DecisionError(ValueError):
    """Raised for invalid owner decisions (mapped to HTTP 400/409 by the route)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def rm(sen: int) -> str:
    return f"RM {sen / 100:,.2f}"


async def counts(session: AsyncSession, workspace_id: int | None = None) -> dict[str, int]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Approval.status, func.count())
        .where(Approval.workspace_id == workspace_id)
        .group_by(Approval.status)
    )
    by_status = {status: n for status, n in (await session.execute(stmt)).all()}
    needs = by_status.get("pending", 0)
    blocked = by_status.get("blocked", 0)
    auto = by_status.get("auto_posted", 0)
    return {
        "all": needs + blocked + auto,
        "needs_approval": needs,
        "blocked": blocked,
        "auto_posted": auto,
        "decided": by_status.get("approved", 0) + by_status.get("rejected", 0),
        "open": needs + blocked,
    }


async def list_approvals(
    session: AsyncSession,
    *,
    tab: Tab = "all",
    search: str | None = None,
    workspace_id: int | None = None,
) -> list[tuple[Approval, Transaction | None, Document | None, PolicyRule | None]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Approval, Transaction, Document, PolicyRule)
        .outerjoin(Transaction, Approval.transaction_id == Transaction.id)
        .outerjoin(Document, Transaction.document_id == Document.id)
        .outerjoin(PolicyRule, Approval.matched_rule_id == PolicyRule.id)
        .where(Approval.workspace_id == workspace_id, Approval.status.in_(TAB_STATUSES[tab]))
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    )
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Approval.title.ilike(like),
                Approval.subtitle.ilike(like),
                Transaction.counterparty_name.ilike(like),
                Transaction.record_code.ilike(like),
                Transaction.reference_no.ilike(like),
                Transaction.category.ilike(like),
            )
        )
    return [tuple(row) for row in (await session.execute(stmt)).all()]  # type: ignore[misc]


class PendingApprovalSummary(BaseModel):
    id: int
    title: str
    subtitle: str | None
    tier: str
    action_type: str
    amount_sen: int
    record_code: str | None
    rule_name: str
    document_id: int | None


class PendingApprovalsPage(BaseModel):
    total: int
    items: list[PendingApprovalSummary]
    next_offset: int | None


async def list_pending_approvals(
    session: AsyncSession, workspace_id: int, *, limit: int = 20, offset: int = 0,
) -> PendingApprovalsPage:
    """Return one page of the web Needs approval queue and its total in the same snapshot."""
    if not 1 <= limit <= 50 or offset < 0:
        raise ValueError("Use a limit between 1 and 50 and a nonnegative offset.")
    pending = select(Approval.id, Approval.created_at).where(
        Approval.workspace_id == workspace_id, Approval.status.in_(TAB_STATUSES["needs_approval"])
    ).cte("pending")
    total = select(func.count().label("total")).select_from(pending).subquery()
    page = select(pending.c.id).order_by(
        pending.c.created_at.desc(), pending.c.id.desc()
    ).offset(offset).limit(limit).subquery()
    # Keep the count even when the offset falls beyond the final approval.
    stmt = (
        select(total.c.total, Approval, Transaction, Document, PolicyRule)
        .select_from(total).outerjoin(page, true()).outerjoin(Approval, Approval.id == page.c.id)
        .outerjoin(Transaction, (Approval.transaction_id == Transaction.id) & (Transaction.workspace_id == workspace_id))
        .outerjoin(Document, (Transaction.document_id == Document.id) & (Document.workspace_id == workspace_id))
        .outerjoin(PolicyRule, (Approval.matched_rule_id == PolicyRule.id) & (PolicyRule.workspace_id == workspace_id))
        .order_by(Approval.created_at.desc(), Approval.id.desc())
    )
    rows = (await session.execute(stmt)).all()
    count = rows[0][0]
    items = []
    for _, approval, txn, doc, rule in rows:
        if approval is not None:
            view = approval_view(approval, txn, doc, rule)
            items.append(PendingApprovalSummary(**view, rule_name=view["rule"]["name"], document_id=doc.id if doc else None))
    end = offset + len(items)
    return PendingApprovalsPage(total=count, items=items, next_offset=end if end < count else None)


async def get_approval_row(
    session: AsyncSession, approval_id: int, workspace_id: int | None = None
) -> tuple[Approval, Transaction | None, Document | None, PolicyRule | None] | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Approval, Transaction, Document, PolicyRule)
        .outerjoin(Transaction, Approval.transaction_id == Transaction.id)
        .outerjoin(Document, Transaction.document_id == Document.id)
        .outerjoin(PolicyRule, Approval.matched_rule_id == PolicyRule.id)
        .where(Approval.id == approval_id, Approval.workspace_id == workspace_id)
    )
    row = (await session.execute(stmt)).first()
    return tuple(row) if row else None  # type: ignore[return-value]


def approval_view(
    approval: Approval,
    txn: Transaction | None,
    doc: Document | None,
    rule: PolicyRule | None,
) -> dict[str, Any]:
    payload = dict(approval.payload_json or {})
    return {
        "id": approval.id,
        "record_code": txn.record_code if txn else None,
        "transaction_id": approval.transaction_id,
        "agent_name": approval.agent_name,
        "tier": approval.tier,
        "status": approval.status,
        "title": approval.title,
        "subtitle": approval.subtitle,
        "rationale": approval.rationale,
        "action_type": approval.action_type,
        "confidence": approval.confidence,
        "amount_sen": (
            int(payload.get("amount_sen", 0))
            if approval.action_type in ("send_reminder", "request_credit_note") and payload.get("amount_sen") is not None
            else txn.amount_sen
            if txn
            else int(payload.get("amount_sen", 0))
        ),
        "draft": payload.get("draft"),
        "proof": payload.get("variance"),
        "for_agent": payload.get("for_agent"),
        "follow_up_id": approval.follow_up_id,
        "send_state": payload.get("send_state"),
        "send_after": payload.get("send_after"),
        "channel_out": payload.get("channel") or ((payload.get("draft") or {}).get("channel")),
        "counterparty_name": txn.counterparty_name if txn else None,
        "description": txn.description if txn else None,
        "category": txn.category if txn else None,
        "date": txn.date.isoformat() if txn and txn.date else None,
        "reference_no": txn.reference_no if txn else None,
        "direction": txn.direction if txn else None,
        "type": txn.type if txn else None,
        "channel": txn.channel if txn else None,
        "fields": payload.get("fields", []),
        "alternatives_sen": payload.get("alternatives_sen", []),
        "changes": payload.get("changes"),
        "adjustment": (
            {
                "amount_sen": payload.get("amount_sen"),
                "direction": payload.get("direction"),
                "date": payload.get("date"),
                "reason": payload.get("reason"),
                "parent_record_code": payload.get("parent_record_code"),
                "reference_no": payload.get("reference_no"),
                "via": payload.get("via"),
            }
            if approval.action_type == "post_adjustment"
            else None
        ),
        "edit_via": payload.get("via"),
        # Slice 6a: memories that shaped this item (category / payee name / draft language …)
        "memory_used": payload.get("memory_used") or [],
        # Slice 6b: company knowledge the note / draft cites (credit-note request, Auditor hold, Chaser)
        "knowledge_used": payload.get("knowledge_used") or [],
        "duplicate_of": payload.get("duplicate_of"),
        "document_warning": payload.get("document_warning"),
        "currency": (doc.extracted_json or {}).get("currency") if doc else None,
        "original_text": (doc.extracted_json or {}).get("original_text") if doc else None,
        "transcript": payload.get("transcript"),
        "document": (
            {
                "id": doc.id,
                "kind": doc.kind,
                "filename": doc.filename,
                "media_type": doc.media_type,
                "has_file": bool(doc.file_path),
                "url": f"/api/documents/{doc.id}/file" if doc.file_path else None,
            }
            if doc
            else None
        ),
        "rule": (
            {"id": rule.id, "name": rule.name, "order_index": rule.order_index, "tier": rule.tier}
            if rule
            else {
                "id": None,
                "name": payload.get("rule_name") or (
                    "Reference document" if payload.get("rule_key") == "reference_document" else "Anything else"
                ),
                "order_index": None,
                "tier": approval.tier,
            }
        ),
        "decided_by": approval.decided_by,
        "decided_via": approval.decided_via,
        "decided_at": approval.decided_at.isoformat() if approval.decided_at else None,
        "decision_note": approval.decision_note,
        "created_at": approval.created_at.isoformat() if approval.created_at else None,
    }


@dataclass
class DecideInput:
    decision: Decision
    reason: str | None = None
    edits: dict[str, Any] | None = None
    amount_sen: int | None = None
    draft: dict[str, Any] | None = None  # edited message for request_credit_note / send_reminder
    decided_by: str = "Chuan Zhe"
    decided_via: str = "ui"
    at: datetime | None = None  # only set by the demo seed (live decisions use DB now())


def _apply_edits(txn: Transaction, edits: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Apply owner edits to the transaction and return a ``{field: {from, to}}`` diff."""
    diff: dict[str, dict[str, Any]] = {}
    for key, value in edits.items():
        if key not in EDITABLE_FIELDS:
            raise DecisionError(f"'{key}' can't be edited")
        if key == "amount_sen":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise DecisionError("amount_sen must be a positive integer (sen)")
        if key == "direction" and value not in ("in", "out"):
            raise DecisionError("direction must be 'in' or 'out'")
        if key == "date" and value is not None:
            try:
                value = date.fromisoformat(str(value))
            except ValueError as exc:
                raise DecisionError("date must be YYYY-MM-DD") from exc
        if isinstance(value, str):
            value = value.strip() or None
        old = getattr(txn, key)
        if old != value:
            diff[key] = {
                "from": old.isoformat() if isinstance(old, date) else old,
                "to": value.isoformat() if isinstance(value, date) else value,
            }
            setattr(txn, key, value)
    return diff


async def decide(
    session: AsyncSession,
    approval_id: int,
    data: DecideInput,
    workspace_id: int | None = None,
) -> Approval:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    row = await get_approval_row(session, approval_id, workspace_id)
    if row is None:
        raise DecisionError("Approval not found", 404)
    approval, txn, _doc, _rule = row
    is_message = approval.action_type in ("request_credit_note", "send_reminder")
    if is_message and approval.follow_up_id is not None:
        from backend.services import chaser as chaser_svc

        # Follow-ups and Approvals take the same lock before either updates the decision.
        fu = await chaser_svc.get_follow_up(session, approval.follow_up_id, workspace_id, lock=True)
        await session.refresh(approval)
        if data.decision != "reject":
            if fu.status in chaser_svc.CLOSED_STATUSES:
                raise DecisionError(f"This follow-up is already {fu.status}.", 409)
            if fu.send_after is not None or await chaser_svc.approval_in_state(session, fu, "sending") is not None:
                raise DecisionError("A message is already scheduled or sending.", 409)

    if not is_message or approval.follow_up_id is None:
        # Two owner sessions can decide the same queue item from web and ChatGPT.
        await session.refresh(approval, with_for_update=True)
    if approval.status not in ("pending", "blocked"):
        raise DecisionError(f"Already {approval.status.replace('_', ' ')} — nothing to decide", 409)

    is_blocked = approval.status == "blocked"
    reason = (data.reason or "").strip() or None
    actor = data.decided_by
    via_label = {"ui": "in the app", "voice": "by voice", "telegram": "on Telegram"}.get(data.decided_via, "")
    code = txn.record_code if txn else None
    txn_id = txn.id if txn else None
    details: dict[str, Any] = {"decision": data.decision, "via": data.decided_via}
    # Slice 6a: the Learner reads owner decisions back from the audit trail, so say exactly what was decided.
    details.update(approval_id=approval.id, action_type=approval.action_type, follow_up_id=approval.follow_up_id)
    if txn is not None:
        details["counterparty_name"] = txn.counterparty_name
    # A drafted message to a supplier/customer never changes the books: only the message is decided.
    is_ledger_change = approval.action_type in ("edit_transaction", "post_adjustment")

    if data.decision == "reject":
        approval.status = "rejected"
        if txn and not is_message and not is_ledger_change:
            txn.approval_status = "rejected"
        title = "You rejected it"
        summary = reason or (
            f"Rejected {via_label}. The message won't be sent."
            if is_message
            else f"Rejected {via_label}. No changes were made to the entry."
            if is_ledger_change
            else f"Rejected {via_label}. It stays out of your books."
        )
        tier = "red"
    else:
        if is_blocked and data.decision != "override":
            raise DecisionError("This item is held back by a red rule. Use override with a reason.", 409)
        if data.decision == "override" and not reason:
            raise DecisionError("Overriding a held-back item needs a reason.")
        if data.decision == "override" and not is_blocked:
            raise DecisionError("Override is only for held-back (blocked) items.")
        if txn is None and data.decision in ("edit_approve", "pick_amount"):
            raise DecisionError("Nothing to edit on this item.")

        if data.draft is not None and approval.action_type not in ("request_credit_note", "send_reminder"):
            raise DecisionError("Only a drafted message can be edited this way.")
        if data.draft is not None and data.decision not in ("approve", "edit_approve"):
            raise DecisionError("Edit the draft only when approving it.")

        if data.draft is not None:
            current = dict((approval.payload_json or {}).get("draft") or {})
            cleaned = {k: str(v).strip() for k, v in data.draft.items() if k in ("to", "subject", "body")}
            if not cleaned.get("body", current.get("body", "")):
                raise DecisionError("The message can't be empty.")
            changed = [k for k, v in cleaned.items() if current.get(k) != v]
            approval.payload_json = {**(approval.payload_json or {}), "draft": {**current, **cleaned}}
            details["changes"] = {k: {"from": current.get(k), "to": cleaned[k]} for k in changed}
            title = "You edited the draft and approved it" if changed else f"You approved it {via_label}".strip()
            summary = (
                f"Changed the {', '.join(changed)} {via_label}. Nothing has been sent yet{_send_hint(approval)}."
                if changed
                else f"Approved the drafted message. Nothing has been sent yet{_send_hint(approval)}."
            )
        elif data.decision == "edit_approve":
            if not data.edits:
                raise DecisionError("edit_approve needs at least one edited field.")
            diff = _apply_edits(txn, data.edits)  # type: ignore[arg-type]
            details["changes"] = diff
            title = "You edited and approved it"
            changed = ", ".join(k.replace("_", " ") for k in diff) or "no fields"
            summary = f"Changed {changed} {via_label}."
        elif data.decision == "pick_amount":
            options = list((approval.payload_json or {}).get("alternatives_sen", []))
            if data.amount_sen is None:
                raise DecisionError("pick_amount needs amount_sen.")
            if options and data.amount_sen not in options:
                raise DecisionError(f"amount_sen must be one of {options}")
            assert txn is not None
            details["changes"] = {"amount_sen": {"from": txn.amount_sen, "to": data.amount_sen}}
            txn.amount_sen = data.amount_sen
            title = "You picked the amount"
            summary = f"Confirmed {rm(data.amount_sen)} {via_label}."
        elif data.decision == "override":
            title = "You overrode the hold"
            summary = f"Reason: {reason}"
        else:
            if approval.action_type == "edit_transaction":
                from backend.services import ledger_edit

                payload = dict(approval.payload_json or {})
                if txn is None:
                    raise DecisionError("Target transaction not found", 404)
                try:
                    _, applied = await ledger_edit.apply_transaction_edit(
                        session,
                        txn.id,
                        dict(payload.get("patch") or {}),
                        actor=actor,
                        via=str(payload.get("via") or data.decided_via),
                        actor_type="human",
                        reason=reason or payload.get("reason"),
                        workspace_id=workspace_id,
                    )
                except ledger_edit.LedgerEditError as exc:
                    raise DecisionError(str(exc), exc.status_code) from exc
                details["changes"] = applied
                details["requested_via"] = payload.get("via")
                title = f"You approved the edit {via_label}".strip()
                summary = reason or f"Applied proposed changes to {code}."
            elif approval.action_type == "post_adjustment":
                from backend.services import ledger_edit

                payload = dict(approval.payload_json or {})
                if txn is None:
                    raise DecisionError("Target transaction not found", 404)
                try:
                    adj = await ledger_edit.post_transaction_adjustment(
                        session,
                        txn.id,
                        amount_sen=int(payload["amount_sen"]),
                        direction=str(payload["direction"]),
                        adj_date=payload.get("date"),
                        reason=str(payload.get("reason") or reason or "Approved adjustment"),
                        actor=actor,
                        via=str(payload.get("via") or data.decided_via),
                        actor_type="human",
                        document_id=payload.get("document_id"),
                        reference_no=payload.get("reference_no"),
                        description=payload.get("description"),
                        workspace_id=workspace_id,
                    )
                except ledger_edit.LedgerEditError as exc:
                    raise DecisionError(str(exc), exc.status_code) from exc
                details["adjustment_record_code"] = adj.record_code
                details["adjustment_id"] = adj.id
                details["requested_via"] = payload.get("via")
                title = f"You approved the adjustment {via_label}".strip()
                summary = f"Posted {adj.record_code} ({rm(adj.amount_sen)}) adjusting {code}."
            else:
                title = f"You approved it {via_label}".strip()
                summary = reason or (
                    f"Approved the drafted message. Nothing has been sent yet{_send_hint(approval)}."
                    if is_message
                    else "Approved for your books."
                )
        approval.status = "approved"
        if txn and not is_message and not is_ledger_change:
            txn.approval_status = "approved"
        tier = "green"

    now = data.at or datetime.now(timezone.utc)
    approval.decided_by = actor
    approval.decided_via = data.decided_via
    approval.decided_at = now
    approval.decision_note = reason

    await record_step(
        session,
        actor_type="human",
        actor_name=actor,
        step_title=title,
        summary=summary,
        record_code=code,
        transaction_id=txn_id,
        details=details,
        tier=tier,
        at=data.at,
        workspace_id=workspace_id,
    )
    if approval.status == "approved" and txn is not None and not is_message and not is_ledger_change:
        await record_step(
            session,
            actor_type="system",
            actor_name="Books",
            step_title="Added to your books",
            summary=f"{txn.category or 'Uncategorised'} · {rm(txn.amount_sen)} {'in' if txn.direction == 'in' else 'out'}",
            record_code=code,
            transaction_id=txn_id,
            at=data.at + timedelta(seconds=1) if data.at else None,
            workspace_id=workspace_id,
        )
    queue_event(
        session,
        "approval.decided",
        agent=actor,
        summary=f"{title} · {approval.title}",
        tier=tier,
        data={"approval_id": approval.id, "status": approval.status, "record_code": code},
    )
    await session.flush()
    if is_message and data.at is None:
        # Slice 3: an approved message waits out the Undo window, then the Chaser sends it. Slice 6c: with the graph
        # engine this decision resumes the follow-up thread paused at wait_for_owner.
        from backend.services import chaser as chaser_svc  # local: chaser imports this module

        await chaser_svc.on_message_decided(session, approval, decided_via=data.decided_via)
    return approval


def _send_hint(approval: Approval) -> str:
    from backend.services.chaser import undo_seconds

    return f" — it goes out in {undo_seconds()} seconds unless you undo it"


async def batch_approve(
    session: AsyncSession,
    approval_ids: list[int],
    *,
    decided_by: str = "Chuan Zhe",
    workspace_id: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    approved: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for approval_id in dict.fromkeys(approval_ids):
        row = await get_approval_row(session, approval_id, workspace_id)
        if row is None:
            skipped.append({"id": approval_id, "reason": "not found"})
            continue
        approval = row[0]
        if approval.status == "blocked":
            skipped.append({"id": approval_id, "reason": "held back — needs an override with a reason"})
            continue
        if approval.status != "pending":
            skipped.append({"id": approval_id, "reason": f"already {approval.status.replace('_', ' ')}"})
            continue
        if approval.action_type == "pick_amount":
            skipped.append({"id": approval_id, "reason": "pick the right amount first"})
            continue
        await decide(session, approval_id, DecideInput(decision="approve", decided_by=decided_by), workspace_id)
        approved.append({"id": approval_id, "title": approval.title})
    return {"approved": approved, "skipped": skipped}
