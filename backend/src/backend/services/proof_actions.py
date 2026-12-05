"""Owner actions on a Proof check: ask for a credit note (queues an Amber approval) and accept the new price.

Neither action sends anything. The credit-note draft waits in Approvals (rule #4 "Talking to outsiders");
actually sending it is the Chaser's job in Slice 3. Both actions are audited on the record's timeline.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.policy import PolicyFacts, evaluate_policy
from backend.models import Approval, ProofLink, Transaction
from backend.services import knowledge, ledger_view, policy_store, reconcile
from backend.services.audit import queue_event, record_step
from backend.services.proof import derive_proof_status, qty_text, rm, rm_short

OWNER = "Chuan Zhe"


class ProofActionError(ValueError):
    def __init__(self, message: str, status_code: int = 400, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.extra = extra


def _slug(name: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "supplier").lower()) or "supplier"


def build_draft(
    state: ledger_view.ProofState, amount_sen: int, company: str, terms: dict[str, Any] | None = None
) -> dict[str, str]:
    """Polite, specific credit-note request. Editable in the Approvals drawer before it is approved. ``terms`` is the
    agreed price quoted from the company knowledge base (Slice 6b), when there is one."""
    t = state.txn
    who = t.counterparty_name or "Supplier"
    inv, quote, v = state.invoice, state.quote, state.variance
    ref = inv.ref if inv and inv.ref else t.record_code
    reasons: list[str] = []
    if inv and quote and inv.unit_price_sen and quote.unit_price_sen and inv.unit_price_sen != quote.unit_price_sen:
        per = f"/{inv.unit}" if inv.unit else ""
        qty = f"{qty_text(inv.quantity, inv.unit)} at " if inv.quantity is not None else ""
        reasons.append(
            f"It bills {qty}{rm(inv.unit_price_sen)}{per}, but quotation {quote.ref or ''} was "
            f"{rm(quote.unit_price_sen)}{per}.".replace("  ", " ")
        )
    elif inv and quote and v and v.quote_vs_invoice_sen:
        reasons.append(
            f"The total is {rm(inv.total_sen or 0)}, but quotation {quote.ref or ''} was {rm(quote.total_sen or 0)}.".replace("  ", " ")
        )
    elif inv and state.bank_total is not None and v and v.bank_vs_invoice_sen > 0:
        reasons.append(f"The invoice total is {rm(inv.total_sen or 0)}, but our payment was {rm(state.bank_total)}.")
    if terms:
        reasons.append(f"Our agreed terms say: “{terms['quote']}”")
    paid = f" We have already paid {rm(state.bank_total)}." if state.bank_total else ""
    body = (
        f"Hi {who} team,\n\n"
        f"Thanks for invoice {ref}. {' '.join(reasons)}{paid}\n\n"
        f"Could you please send a credit note for {rm(amount_sen)}? "
        "If we've misunderstood something, let us know and we'll check it together.\n\n"
        f"Terima kasih,\n{company}"
    )
    return {
        "channel": "email",
        "to": f"accounts@{_slug(who)}.my",
        "subject": f"Credit note request for {ref} ({rm(amount_sen)})",
        "body": re.sub(r"[ \t]+\n", "\n", body),
    }


async def agreed_terms(
    session: AsyncSession, txn: Transaction, state: ledger_view.ProofState, *, workspace_id: int | None = None
) -> dict[str, Any] | None:
    """Slice 6b: the agreed price for this supplier from the company knowledge base, to quote (and cite)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if not txn.counterparty_name:
        return None
    ref = state.quote.ref if state.quote and state.quote.ref else None
    item = (state.invoice.label if state.invoice else None) or ""
    query = f"agreed price quotation {ref or ''} {item}"
    return await knowledge.cite(
        session, query, counterparty=txn.counterparty_name, kinds=("supplier_terms", "price_list"),
        prefer=(ref,) if ref else (), workspace_id=workspace_id,
    )  # fmt: skip


async def _load(session: AsyncSession, txn_id: int, workspace_id: int) -> Transaction:
    txn = await session.get(Transaction, txn_id)
    if txn is None or txn.workspace_id != workspace_id or txn.type == "quotation":
        raise ProofActionError("Ledger entry not found", 404)
    return txn


async def request_credit_note(
    session: AsyncSession, txn_id: int, *, workspace_id: int | None = None, at: datetime | None = None
) -> Approval:
    """Queue an Amber approval holding an editable credit-note draft. Sends nothing."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    txn = await _load(session, txn_id, workspace_id)
    state = await ledger_view.load_proof(session, txn)
    amount = ledger_view.credit_amount_sen(state)
    if amount <= 0 or txn.proof_status != "mismatch":
        raise ProofActionError("There's no overcharge on this entry, so there's nothing to ask a credit note for.", 409)

    existing = (
        await session.execute(
            select(Approval).where(
                Approval.transaction_id == txn.id,
                Approval.action_type == "request_credit_note",
                Approval.status == "pending",
            )
        )
    ).scalars().first()
    if existing is not None:
        raise ProofActionError("A credit note request is already waiting for your approval.", 409, approval_id=existing.id)

    ws = await policy_store.get_workspace(session, workspace_id)
    terms = await agreed_terms(session, txn, state, workspace_id=workspace_id)
    draft = build_draft(state, amount, ws.company_name if ws else "Kopi & Co Sdn Bhd", terms)
    facts = PolicyFacts(amount_sen=amount, confidence=1.0, is_external_message=True)
    decision = evaluate_policy(facts, rules=state.specs)
    # A message to someone outside the business is never automatic, even if rule #4 was switched off.
    tier = "red" if decision.tier == "red" else "amber"
    who = txn.counterparty_name or "Supplier"
    ref = (state.invoice.ref if state.invoice else None) or txn.record_code
    approval = Approval(
        workspace_id=workspace_id,
        transaction_id=txn.id,
        agent_name="Auditor",
        tier=tier,
        status="blocked" if tier == "red" else "pending",
        title=f"{who} · credit note request",
        subtitle=f"{ref} · ask for {rm(amount)} back",
        rationale=(
            f"I drafted a message asking {who} for a {rm_short(amount)} credit note. "
            f"{decision.reason if decision.rule_key == 'talking_to_outsiders' else 'Messages to suppliers always wait for you.'} "
            "Nothing is sent until you approve it."
            + (f" Per {terms['source']}: “{terms['quote']}”" if terms else "")
        ),
        action_type="request_credit_note",
        payload_json={
            "facts": facts.to_dict(),
            "rule_key": decision.rule_key,
            "fields": [],
            "amount_sen": amount,
            "draft": draft,
            "for_agent": "Chaser",
            "credit_note_for": txn.record_code,
            "variance": state.variance.to_dict() if state.variance else None,
            **({"knowledge_used": [{**terms, "used_for": "draft"}]} if terms else {}),
        },
        confidence=1.0,
        matched_rule_id=decision.rule_id,
    )
    if at is not None:
        approval.created_at = at
    session.add(approval)
    await session.flush()

    common = {"record_code": txn.record_code, "transaction_id": txn.id, "workspace_id": workspace_id}
    await record_step(
        session,
        actor_type="human",
        actor_name=OWNER,
        step_title=f"You asked for a {rm_short(amount)} credit note",
        summary=f"From the Proof check for {ref}.",
        details={"amount_sen": amount},
        tier="green",
        at=at,
        **common,
    )
    await record_step(
        session,
        actor_type="agent",
        actor_name="Auditor",
        step_title="Drafted a credit note request",
        summary=f"To {who} · “{draft['subject']}”. Editable before you approve."
        + (f" Cites {terms['source']}." if terms else ""),
        details={"draft": draft, "amount_sen": amount, **({"knowledge_used": [terms]} if terms else {})},
        at=at,
        **common,
    )
    rule_label = f"Rule #{decision.order_index} {decision.rule_name}" if decision.rule_key == "talking_to_outsiders" else "Messages to outsiders"
    await record_step(
        session,
        actor_type="policy",
        actor_name="Your rules",
        step_title="Waited for your approval",
        summary=f"{rule_label}: {decision.reason if decision.rule_key == 'talking_to_outsiders' else 'let jer wants to message a supplier.'}",
        details={"rule_key": decision.rule_key, "rule_id": decision.rule_id, "facts": facts.to_dict()},
        tier=tier,
        at=at,
        **common,
    )
    queue_event(
        session,
        "approval.created",
        agent="Auditor",
        summary=f"{approval.title} → needs your approval",
        tier=tier,
        data={"approval_id": approval.id, "record_code": txn.record_code},
    )
    if at is None:
        # Slice 3: the request belongs to the supplier dispute the Chaser sends once you approve it.
        from backend.services import chaser as chaser_svc

        await chaser_svc.link_credit_note(session, approval)
    return approval


async def accept_price(
    session: AsyncSession,
    txn_id: int,
    *,
    reason: str | None = None,
    workspace_id: int | None = None,
    at: datetime | None = None,
) -> Transaction:
    """The owner accepts the new price: the mismatch is resolved, the held approval is approved."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    txn = await _load(session, txn_id, workspace_id)
    state = await ledger_view.load_proof(session, txn)
    v = state.variance
    if v is None or state.invoice is None or not v.mismatch or state.accepted:
        raise ProofActionError("There's no price difference waiting for you on this entry.", 409)
    reason = (reason or "").strip() or None

    await session.execute(
        update(ProofLink)
        .where(ProofLink.transaction_id == txn.id, ProofLink.role == "invoice")
        .values(status="accepted")
    )
    txn.proof_status = derive_proof_status(
        has_file=bool(state.doc and state.doc.file_path),
        doc_kind=state.doc.kind if state.doc else None,
        is_bank_derived=False,
        direction=txn.direction,
        has_bank=bool(state.lines),
        has_quote=state.quote is not None,
        mismatch=False,
    )
    now = at or datetime.now(timezone.utc)
    resolved: list[str] = []
    approvals = list(
        (
            await session.execute(
                select(Approval).where(Approval.transaction_id == txn.id, Approval.status.in_(("pending", "blocked")))
            )
        ).scalars()
    )
    for a in approvals:
        if a.action_type == "request_credit_note":
            a.status = "rejected"
            a.decided_by, a.decided_via, a.decided_at = OWNER, "ui", now
            a.decision_note = "Not needed — you accepted the new price."
            resolved.append("withdrew the credit note request")
        else:
            a.status = "approved"
            a.decided_by, a.decided_via, a.decided_at = OWNER, "ui", now
            a.decision_note = reason or "Accepted the new price."
            resolved.append("approved the held item")
    txn.approval_status = "approved"
    await session.flush()

    inv, quote = state.invoice, state.quote
    per = f"/{inv.unit}" if inv.unit else ""
    detail_bits = []
    if quote and inv.unit_price_sen and quote.unit_price_sen:
        detail_bits.append(f"{rm_short(inv.unit_price_sen)}{per} instead of the quoted {rm_short(quote.unit_price_sen)}{per}")
    if v.quote_vs_invoice_sen:
        detail_bits.append(f"{rm_short(abs(v.quote_vs_invoice_sen))} {'more' if v.quote_vs_invoice_sen > 0 else 'less'} than quoted")
    common = {"record_code": txn.record_code, "transaction_id": txn.id, "workspace_id": workspace_id}
    await record_step(
        session,
        actor_type="human",
        actor_name=OWNER,
        step_title="You accepted the new price",
        summary=("; ".join(detail_bits) or "Accepted the invoice as billed") + (f". Reason: {reason}" if reason else "."),
        details={
            "reason": reason,
            "invoice_total_sen": inv.total_sen,
            "quote_total_sen": quote.total_sen if quote else None,
            "unit_price_variance_pct": round(v.unit_price_variance_pct, 1),
            "also": resolved,
        },
        tier="green",
        at=at,
        **common,
    )
    if at is None:
        from backend.services import chaser as chaser_svc

        await chaser_svc.close_dispute_for(session, txn, reason="You accepted the new price, so there's nothing to dispute.")
    await record_step(
        session,
        actor_type="system",
        actor_name="Books",
        step_title="Added to your books",
        summary=f"{txn.category or 'Uncategorised'} · {rm(txn.amount_sen)} {'in' if txn.direction == 'in' else 'out'}",
        at=at,
        **common,
    )
    queue_event(
        session,
        "proof.updated",
        agent=OWNER,
        summary=f"Accepted the new price · {txn.record_code}",
        tier="green",
        data={"record_code": txn.record_code},
    )
    return txn
