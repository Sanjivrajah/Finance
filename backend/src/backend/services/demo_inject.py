"""Demo Scenario Injector (Slice 5): one click drops a realistic event into the live workspace.

Each scenario runs through the *real* pipeline (Orchestrator → Collector → Auditor → Chaser → Treasury), so the
Policy Gate, the audit trail and the live SSE feed behave exactly as they do for a genuine capture:

* ``faded_receipt``     — a staff photo of a faded thermal Econsave receipt arrives (the total is ambiguous: Amber).
* ``duplicate_invoice`` — ChefPro's kitchen invoice CP-7781 is sent a second time by email (Red: possible duplicate).
* ``customer_payment``  — Kedai Maju pays INV-1042: a DuitNow credit lands in a one-line bank statement; the Auditor
                          matches it, the Chaser closes the follow-up and the Treasury forecast moves.
* ``bank_statement``    — the new Maybank statement (samples/maybank-statement-nov-2026.csv): new lines are matched,
                          missing receipts get a Chaser nudge, and the cash runway updates.

Idempotent: every injection writes an audit marker (``details.kind = demo_inject``), so pressing it again returns
``already_injected`` and creates nothing (bank re-imports are de-duplicated by line fingerprint as well). Resetting
the demo wipes the markers with the rest of the data. Local-only — there is no authentication in v1.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import clock
from backend.models import DEFAULT_WORKSPACE_ID, AuditEvent, FollowUp
from backend.services import bank as bank_svc
from backend.services import chaser as chaser_svc
from backend.services import ledger, voice
from backend.services.audit import commit_and_publish, discard_pending, queue_event, record_step

ACTOR = "Demo Injector"
KIND = "demo_inject"


class InjectError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Scenario:
    key: str
    label: str
    blurb: str
    effect: str  # where to look afterwards


SCENARIOS: tuple[Scenario, ...] = (
    Scenario("faded_receipt", "Faded receipt", "Aisyah sends a faded Econsave thermal receipt on Telegram.", "Approvals · pick the amount"),
    Scenario("duplicate_invoice", "Duplicate invoice", "ChefPro's invoice CP-7781 arrives a second time by email.", "Approvals · held back"),
    Scenario("customer_payment", "Customer payment", "Kedai Maju pays INV-1042 into the bank.", "Follow-ups · Treasury moves"),
    Scenario("bank_statement", "New bank statement", "Upload the latest Maybank statement.", "Ledger · Treasury · Follow-ups"),
)
BY_KEY = {s.key: s for s in SCENARIOS}


def _marker_stmt(key: str, target: str | None) -> Any:
    stmt = select(AuditEvent).where(
        AuditEvent.workspace_id == DEFAULT_WORKSPACE_ID,
        AuditEvent.details_json["kind"].astext == KIND,
        AuditEvent.details_json["scenario"].astext == key,
    )
    if target is not None:
        stmt = stmt.where(AuditEvent.details_json["target"].astext == target)
    return stmt.order_by(AuditEvent.id).limit(1)


async def injected(session: AsyncSession, key: str, target: str | None = None) -> AuditEvent | None:
    return (await session.execute(_marker_stmt(key, target))).scalar_one_or_none()


async def listing(session: AsyncSession) -> list[dict[str, Any]]:
    out = []
    for s in SCENARIOS:
        marker = await injected(session, s.key)
        out.append({"key": s.key, "label": s.label, "blurb": s.blurb, "effect": s.effect, "injected": marker is not None,
                    "record_code": marker.record_code if marker else None})  # fmt: skip
    return out


async def inject(
    session: AsyncSession,
    key: str,
    *,
    orchestrator: Any,
    customer: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if key not in BY_KEY:
        raise InjectError(f"Unknown scenario '{key}'. Try: {', '.join(BY_KEY)}.", 404)
    now = now or clock.now()
    await voice.lock(session, f"demo-inject:{key}")  # two quick clicks can't inject twice
    try:
        out = await _RUN[key](session, orchestrator=orchestrator, customer=customer, now=now)
        await commit_and_publish(session)
    except Exception:
        discard_pending(session)
        await session.rollback()
        raise
    return {"scenario": key, "label": BY_KEY[key].label, **out}


def _already(key: str, marker: AuditEvent) -> dict[str, Any]:
    return {"status": "already_injected", "summary": f"{BY_KEY[key].label} was already injected — nothing new was added.",
            "record_code": marker.record_code, "open": (marker.details_json or {}).get("open")}  # fmt: skip


async def _mark(
    session: AsyncSession, key: str, *, target: str | None, summary: str, record_code: str | None = None,
    transaction_id: int | None = None, details: dict[str, Any] | None = None, open_: dict[str, Any] | None = None,
) -> dict[str, Any]:
    await record_step(
        session,
        actor_type="system",
        actor_name=ACTOR,
        step_title=f"Injected demo scenario: {BY_KEY[key].label}",
        summary=summary,
        record_code=record_code,
        transaction_id=transaction_id,
        details={"kind": KIND, "scenario": key, "target": target, "open": open_, **(details or {})},
        publish=False,
    )
    queue_event(session, "demo.injected", agent=ACTOR, summary=summary, data={"scenario": key, "record_code": record_code})
    return {"status": "injected", "summary": summary, "record_code": record_code, "open": open_}


# --------------------------------------------------------------------------------------- scenarios


async def _capture_pdf(session: AsyncSession, orchestrator: Any, key: str, doc: str, *, channel: str, sender: str, once: bool) -> dict[str, Any]:
    from backend.demo_docs import demo_documents, render_pdf

    marker = await injected(session, key)
    if marker is not None:
        return _already(key, marker)
    spec = demo_documents()[doc]
    data = render_pdf(spec)
    if once:  # a sample you already uploaded by hand counts as injected
        existing = await ledger.find_document_by_sha(session, ledger.sha256_hex(data), DEFAULT_WORKSPACE_ID)
        txn = await ledger.transaction_for_document(session, existing.id) if existing else None
        if txn is not None:
            return {"status": "already_injected", "summary": f"{spec.filename} is already in your books as {txn.record_code}.",
                    "record_code": txn.record_code, "open": None}  # fmt: skip
    try:
        run = await orchestrator.capture_file(
            session, data=data, filename=spec.filename, media_type="application/pdf", channel=channel, sender=sender
        )
    except Exception as exc:
        raise InjectError(f"The capture didn't go through: {exc}", 502) from exc
    out = run.outcome
    approval = out.approval
    tier = {"red": "held back", "amber": "waiting for your OK", "green": "posted automatically"}.get(approval.tier, approval.tier)
    summary = f"{spec.filename} arrived via {channel} and was filed as {out.transaction.record_code}: {tier}."
    return await _mark(
        session, key, target=spec.filename, summary=summary, record_code=out.transaction.record_code, transaction_id=out.transaction.id,
        details={"approval_id": approval.id, "tier": approval.tier}, open_={"screen": "approvals", "id": approval.id},
    )  # fmt: skip


async def _faded_receipt(session: AsyncSession, *, orchestrator: Any, **_: Any) -> dict[str, Any]:
    return await _capture_pdf(session, orchestrator, "faded_receipt", "econsave_faded", channel="telegram", sender="Aisyah", once=True)


async def _duplicate_invoice(session: AsyncSession, *, orchestrator: Any, **_: Any) -> dict[str, Any]:
    return await _capture_pdf(session, orchestrator, "duplicate_invoice", "kitchen", channel="email", sender="ChefPro (email)", once=False)


def _statement_csv(today: Any, ref: str, who: str, amount_sen: int) -> bytes:
    from backend.seed_ledger import ACCOUNT

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Account Name", ACCOUNT])
    w.writerow([])
    w.writerow(["Date", "Time", "Description", "Reference", "Debit (RM)", "Credit (RM)"])
    w.writerow([today.strftime("%d/%m/%Y"), "09:41", f"DuitNow from {who}", ref, "", f"{amount_sen // 100:,}.{amount_sen % 100:02d}"])
    return out.getvalue().encode()


async def _import_and_match(session: AsyncSession, orchestrator: Any, data: bytes, filename: str) -> bank_svc.ImportResult:
    if orchestrator.auditor is None:
        raise InjectError("The Auditor isn't available, so the statement can't be matched.", 503)
    try:
        result = await bank_svc.import_statement(session, data=data, filename=filename)
    except Exception as exc:
        raise InjectError(f"The bank import didn't go through: {exc}", 422) from exc
    await orchestrator.auditor.audit(session)  # matches and commits (publishing its live events)
    await orchestrator.after_bank_import(session)  # Chaser picks up payments / missing receipts, then Treasury re-checks
    return result


async def _customer_payment(session: AsyncSession, *, orchestrator: Any, customer: str | None, now: datetime, **_: Any) -> dict[str, Any]:
    from susunai_agents.voice_cfo import name_matches  # same tolerant name matching the Voice CFO uses

    want = (customer or "Kedai Maju").strip()
    stmt = select(FollowUp).where(
        FollowUp.workspace_id == DEFAULT_WORKSPACE_ID, FollowUp.tab == "ar_overdue", FollowUp.status.in_(chaser_svc.OPEN_STATUSES)
    )
    open_ = [f for f in (await session.execute(stmt.order_by(FollowUp.id))).scalars() if name_matches(want, f.counterparty_name)]
    if not open_:
        # idempotent: if we already injected this customer's payment there is nothing open any more
        marker = await injected(session, "customer_payment")
        if marker is not None and name_matches(want, (marker.details_json or {}).get("customer")):
            return _already("customer_payment", marker)
        raise InjectError(f"{want} has no open overdue invoice to pay.", 409)
    fu = open_[0]
    ref = fu.invoice_ref or f"FU-{fu.id}"
    marker = await injected(session, "customer_payment", ref)
    if marker is not None:
        return _already("customer_payment", marker)
    today = chaser_svc.kl_date(now)
    data = _statement_csv(today, ref, fu.counterparty_name, fu.amount_sen)
    await _import_and_match(session, orchestrator, data, f"duitnow-{chaser_svc.slug(fu.counterparty_name)}-{ref}.csv")
    await session.refresh(fu)
    paid = fu.status in chaser_svc.CLOSED_STATUSES
    summary = (f"{fu.counterparty_name} paid {ref} ({chaser_svc.rm(fu.amount_sen)}) by DuitNow — "
               f"{'the follow-up closed and the forecast moved' if paid else 'it is in the bank; the Auditor is matching it'}.")  # fmt: skip
    return await _mark(
        session, "customer_payment", target=ref, summary=summary, details={"customer": fu.counterparty_name, "follow_up_id": fu.id},
        open_={"screen": "follow-ups", "id": fu.id},
    )  # fmt: skip


async def _bank_statement(session: AsyncSession, *, orchestrator: Any, **_: Any) -> dict[str, Any]:
    from backend.seed_ledger import statement_csv

    marker = await injected(session, "bank_statement")
    if marker is not None:
        return _already("bank_statement", marker)
    data = statement_csv().encode()
    result = await _import_and_match(session, orchestrator, data, "maybank-statement-nov-2026.csv")
    summary = (f"Imported maybank-statement-nov-2026.csv: {result.new_lines} new line{'s' if result.new_lines != 1 else ''}, "
               f"{result.duplicate_lines} already known. The Auditor matched them and the cash runway updated.")  # fmt: skip
    return await _mark(session, "bank_statement", target="maybank-statement-nov-2026.csv", summary=summary,
                       details={"new_lines": result.new_lines, "duplicate_lines": result.duplicate_lines}, open_={"screen": "ledger", "id": None})  # fmt: skip


_RUN = {
    "faded_receipt": _faded_receipt,
    "duplicate_invoice": _duplicate_invoice,
    "customer_payment": _customer_payment,
    "bank_statement": _bank_statement,
}
