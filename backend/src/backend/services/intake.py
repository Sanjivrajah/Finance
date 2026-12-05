"""Intake service: persist one captured item (document → transaction → approval → audit steps).

Used by the Collector agent for live captures and by ``backend.seed`` for the demo workspace, so
seeded rows and live rows always have the same shape and the same step-by-step audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.policy import PolicyDecision, PolicyFacts, RuleSpec, rm_short
from backend.models import Approval, Document, Transaction
from backend.services import ledger
from backend.services.audit import queue_event, record_step
from backend.services.ledger import DuplicateMatch
from backend.services.policy_store import param_of

CHANNEL_LABELS = {"web": "Web upload", "telegram": "Telegram", "email": "Email", "voice": "Voice note", "text": "Text"}
KIND_NOUNS = {
    "receipt": "receipt",
    "invoice": "invoice",
    "quotation": "quotation",
    "bank_slip": "DuitNow slip",
    "voice_note": "voice note",
    "text_note": "message",
}


def rm(sen: int) -> str:
    return f"RM {sen / 100:,.2f}"


@dataclass
class FieldReading:
    key: str
    label: str
    value: str | None
    clarity: str  # Clear | Missing | Ambiguous
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"key": self.key, "label": self.label, "value": self.value, "clarity": self.clarity, "note": self.note}


@dataclass
class Extraction:
    """Neutral Collector output (independent of fake/openai provider)."""

    doc_kind: str  # receipt | invoice | quotation | bank_slip | voice_note | text_note
    tx_type: str  # expense | bill | invoice | income | claim | quotation
    counterparty_name: str | None
    date: date | None
    amount_sen: int
    direction: str  # in | out
    category: str | None
    reference_no: str | None
    description: str | None
    confidence: float
    fields: list[FieldReading]
    rationale: str
    summary_line: str
    alternatives_sen: list[int] = field(default_factory=list)
    title_hint: str | None = None
    document_warning: str | None = None
    currency: str | None = None
    transcript: str | None = None
    # Slice 2: [{description, quantity, unit, unit_price_sen, total_sen}] and the PO / quotation number
    line_items: list[dict[str, Any]] = field(default_factory=list)
    po_reference: str | None = None
    model: str = "fake"
    took_ms: int = 0
    # Slice 6a: what the Collector changed from memory, e.g. [{"memory_id": 3, "kind": "category", "from": .., "to": ..}]
    memory_applied: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {
            "doc_kind": self.doc_kind,
            "tx_type": self.tx_type,
            "counterparty_name": self.counterparty_name,
            "date": self.date.isoformat() if self.date else None,
            "amount_sen": self.amount_sen,
            "alternatives_sen": self.alternatives_sen,
            "direction": self.direction,
            "category": self.category,
            "reference_no": self.reference_no,
            "description": self.description,
            "confidence": self.confidence,
            "fields": [f.to_dict() for f in self.fields],
            "rationale": self.rationale,
            "summary_line": self.summary_line,
            "title_hint": self.title_hint,
            "document_warning": self.document_warning,
            "currency": self.currency,
            "transcript": self.transcript,
            "line_items": self.line_items,
            "po_reference": self.po_reference,
            "model": self.model,
            "took_ms": self.took_ms,
            "memory_applied": self.memory_applied,
        }


def build_fields(
    *,
    doc_kind: str,
    counterparty_name: str | None,
    reference_no: str | None,
    on_date: date | None,
    amount_sen: int,
    category: str | None,
    alternatives_sen: list[int] | None = None,
    amount_note: str | None = None,
) -> list[FieldReading]:
    """Standard field-level clarity table shown in the Approvals drawer and Audit trail."""
    party_label = {"invoice": "Supplier", "quotation": "Supplier", "bank_slip": "From / to"}.get(doc_kind, "Merchant")
    ref_label = {"invoice": "Invoice no.", "quotation": "Quotation no.", "bank_slip": "Transfer ref"}.get(
        doc_kind, "Receipt no."
    )
    alts = alternatives_sen or []

    def clear_or_missing(value: str | None) -> str:
        return "Clear" if value else "Missing"

    rows = [
        FieldReading("counterparty_name", party_label, counterparty_name, clear_or_missing(counterparty_name)),
        FieldReading("date", "Date", on_date.isoformat() if on_date else None, clear_or_missing(on_date and "x")),
        FieldReading(
            "amount_sen",
            "Total",
            " or ".join(rm(a) for a in alts) if alts else (rm(amount_sen) if amount_sen > 0 else None),
            "Ambiguous" if alts else ("Clear" if amount_sen > 0 else "Missing"),
            amount_note,
        ),
    ]
    if doc_kind not in ("text_note", "voice_note") or reference_no:
        rows.append(FieldReading("reference_no", ref_label, reference_no, clear_or_missing(reference_no)))
    rows.append(FieldReading("category", "Category", category, clear_or_missing(category), "Suggested by let jer"))
    return rows


def summary_line(doc_kind: str, fields: list[FieldReading], items: int | None = None) -> str:
    clear = sum(1 for f in fields if f.clarity == "Clear")
    head = {
        "text_note": "From your message.",
        "voice_note": "From your voice note.",
    }.get(doc_kind, "One page" + (f", {items} item{'s' if items != 1 else ''}." if items else "."))
    return f"{head} {clear} of {len(fields)} fields were clear."


@dataclass
class CaptureSource:
    channel: str  # web | telegram | email | voice | text
    kind: str
    sender: str = "Chuan Zhe"
    filename: str | None = None
    media_type: str | None = None
    file_path: str | None = None
    sha256: str | None = None
    original_text: str | None = None


@dataclass
class CaptureOutcome:
    document: Document
    transaction: Transaction
    approval: Approval
    duplicate: DuplicateMatch | None

    @property
    def decision(self) -> PolicyDecision:
        """The current capture approval, including any subsequent proof check."""
        payload = self.approval.payload_json
        return PolicyDecision(
            tier=self.approval.tier,
            rule_id=self.approval.matched_rule_id,
            rule_key=payload["rule_key"],
            reason=payload["rule_reason"],
            rule_name=payload["rule_name"],
            order_index=payload["order_index"],
        )


def _title_and_subtitle(
    ex: Extraction, decision: PolicyDecision, dup: DuplicateMatch | None, specs: list[RuleSpec], channel: str
) -> tuple[str, str]:
    who = ex.counterparty_name or "Unknown payee"
    what = (ex.category or KIND_NOUNS.get(ex.doc_kind, "item")).lower()
    if decision.rule_key == "possible_duplicate" and dup is not None:
        logged = dup.transaction.date.strftime("%-d %b") if dup.transaction.date else "earlier"
        ref = ex.reference_no or dup.transaction.record_code
        title = f"{who} · same invoice twice" if ex.reference_no else f"{who} · possible duplicate"
        return title, f"{ref} · already logged {logged}"
    if ex.alternatives_sen:
        options = " or ".join(rm(a) for a in ex.alternatives_sen)
        return f"{who} · {ex.title_hint or 'unclear amount'}", f"{options}?"
    if decision.rule_key == "big_amounts":
        cap = int(param_of(specs, "big_amounts", "over_sen", 200_000))
        return f"{who} · {what}", f"Over {rm_short(cap)} cap"
    if ex.tx_type == "quotation":
        return f"{who} · quotation", f"{ex.reference_no or 'Quotation'} · filed as proof"
    if decision.tier == "green":
        return f"{who} · {what}", f"{ex.reference_no or CHANNEL_LABELS.get(channel, channel)} · auto-posted"
    min_conf = float(param_of(specs, "confident_and_small", "min_confidence", 0.92))
    max_amt = int(param_of(specs, "confident_and_small", "max_amount_sen", 20_000))
    if ex.amount_sen <= 0:
        sub = "No amount found"
    elif ex.confidence < min_conf:
        sub = f"Read with {ex.confidence:.0%} confidence"
    elif ex.amount_sen >= max_amt:
        sub = f"Over {rm_short(max_amt)} auto-post limit"
    else:
        sub = decision.reason
    return f"{who} · {ex.title_hint or what}", sub


def _note(ex: Extraction, decision: PolicyDecision, dup: DuplicateMatch | None) -> str:
    base = ex.rationale.strip()
    if decision.rule_key == "possible_duplicate" and dup is not None:
        tail = f"{dup.reason} I held it back so you don't pay twice."
    elif decision.tier == "green":
        tail = decision.reason
    elif ex.alternatives_sen:
        tail = "Pick the right amount and I'll post it."
    elif decision.rule_key == "fallback":
        tail = "It didn't match an automatic rule, so it waits for you."
    else:
        tail = f"{decision.reason} So it waits for you."
    return f"{base} {tail}".strip()


def _policy_step_title(decision: PolicyDecision) -> str:
    return {"red": "Held it back", "amber": "Waited for your approval", "green": "Posted automatically"}[decision.tier]


async def record_capture(
    session: AsyncSession,
    *,
    source: CaptureSource,
    extraction: Extraction,
    facts: PolicyFacts,
    decision: PolicyDecision,
    duplicate: DuplicateMatch | None,
    specs: list[RuleSpec],
    record_code: str | None = None,
    at: datetime | None = None,
    workspace_id: int | None = None,
    publish: bool = True,
    memories_used: list[Any] | None = None,
) -> CaptureOutcome:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    t0 = at or datetime.now(timezone.utc)
    live = at is None

    def ts(seconds: float) -> datetime | None:
        # Live captures use DB now(); seeded captures get deterministic offsets.
        return None if live else t0 + timedelta(seconds=seconds)

    doc = Document(
        workspace_id=workspace_id,
        kind=extraction.doc_kind,
        channel=source.channel,
        filename=source.filename,
        media_type=source.media_type,
        file_path=source.file_path,
        sha256=source.sha256,
        extracted_json={**extraction.to_json(), "original_text": source.original_text},
        confidence=extraction.confidence,
    )
    if not live:
        doc.created_at = t0
    session.add(doc)
    await session.flush()

    code = record_code or await ledger.next_record_code(session)
    status = decision.approval_status
    txn = Transaction(
        workspace_id=workspace_id,
        record_code=code,
        document_id=doc.id,
        type=extraction.tx_type,
        counterparty_name=extraction.counterparty_name,
        description=extraction.description,
        category=extraction.category,
        date=extraction.date,
        amount_sen=max(extraction.amount_sen, 0),
        direction=extraction.direction,
        channel=source.channel,
        reference_no=extraction.reference_no,
        proof_status="receipt_only" if source.file_path else "missing_receipt",
        approval_status=status,
    )
    if not live:
        txn.created_at = t0
    session.add(txn)
    await session.flush()

    title, subtitle = _title_and_subtitle(extraction, decision, duplicate, specs, source.channel)
    if decision.rule_key == "possible_duplicate":
        action_type = "confirm_duplicate"
    elif extraction.alternatives_sen:
        action_type = "pick_amount"
    else:
        action_type = "post_transaction"
    agent_name = "Policy" if decision.rule_key == "big_amounts" else "Collector"

    approval = Approval(
        workspace_id=workspace_id,
        transaction_id=txn.id,
        agent_name=agent_name,
        tier=decision.tier,
        status={"red": "blocked", "amber": "pending", "green": "auto_posted"}[decision.tier],
        title=title[:200],
        subtitle=subtitle[:300],
        rationale=_note(extraction, decision, duplicate),
        action_type=action_type,
        payload_json={
            "facts": facts.to_dict(),
            "fields": [f.to_dict() for f in extraction.fields],
            "alternatives_sen": extraction.alternatives_sen,
            "document_warning": extraction.document_warning,
            "transcript": extraction.transcript,
            "duplicate_of": (
                {
                    "record_code": duplicate.transaction.record_code,
                    "transaction_id": duplicate.transaction.id,
                    "reason": duplicate.reason,
                }
                if duplicate
                else None
            ),
            **decision.approval_metadata(),
            "memory_used": extraction.memory_applied,
        },
        confidence=extraction.confidence,
        matched_rule_id=decision.rule_id,
    )
    if not live:
        approval.created_at = t0
    if decision.tier == "green":
        approval.decided_by = "let jer"
        approval.decided_via = "policy"
        approval.decided_at = t0 + timedelta(seconds=4)
    session.add(approval)
    await session.flush()

    common = {"record_code": code, "transaction_id": txn.id, "workspace_id": workspace_id, "publish": publish}
    noun = KIND_NOUNS.get(extraction.doc_kind, "item")
    channel_label = CHANNEL_LABELS.get(source.channel, source.channel.title())

    # 1 · Channel
    if source.channel == "voice" or source.kind == "voice_note":
        received = f"Voice note received from {source.sender}"
    elif source.channel == "text":
        received = f"Message received from {source.sender}"
    elif source.media_type == "application/pdf":
        received = f"PDF received from {source.sender}"
    else:
        received = f"Photo received from {source.sender}"
    await record_step(
        session,
        actor_type="channel",
        actor_name=channel_label,
        step_title=received,
        summary=f"On {channel_label.lower() if source.channel == 'web' else channel_label}"
        + (f" · {source.filename}" if source.filename else ""),
        details={"filename": source.filename, "media_type": source.media_type, "sha256": source.sha256},
        at=ts(0),
        **common,
    )

    # 2 · Collector extraction (with field table)
    if extraction.transcript:
        await record_step(
            session,
            actor_type="agent",
            actor_name="Collector",
            step_title="Transcribed the voice note",
            summary=f"“{extraction.transcript}”",
            details={"transcript": extraction.transcript, "model": extraction.model},
            at=ts(1),
            **common,
        )
    await record_step(
        session,
        actor_type="agent",
        actor_name="Collector",
        step_title=f"Read the {noun}",
        summary=extraction.summary_line,
        details={
            "fields": [f.to_dict() for f in extraction.fields],
            "confidence": extraction.confidence,
            "took_ms": extraction.took_ms,
            "model": extraction.model,
            "document_id": doc.id,
            "has_file": bool(source.file_path),
        },
        tier=None,
        at=ts(2),
        **common,
    )

    # 2b · Company Brain (Slice 6a): which memories changed what the Collector read
    if memories_used:
        from backend.services import memory as mem_svc  # local: keeps intake importable without the brain

        await mem_svc.mark_used(
            session, memories_used, purpose="capture", actor="Collector", record_code=code, transaction_id=txn.id,
            at=ts(2.5), publish=publish,
        )  # fmt: skip

    # 3 · Duplicate check
    window = int(param_of(specs, "possible_duplicate", "window_days", 30))
    if duplicate is not None:
        await record_step(
            session,
            actor_type="agent",
            actor_name="Collector",
            step_title="Found a possible duplicate",
            summary=duplicate.reason,
            details={"duplicate_of": duplicate.transaction.record_code, "window_days": window},
            tier="red",
            at=ts(3),
            **common,
        )
    else:
        await record_step(
            session,
            actor_type="agent",
            actor_name="Collector",
            step_title="Checked for duplicates",
            summary=f"No same supplier + amount or invoice number in the last {window} days",
            details={"window_days": window},
            at=ts(3),
            **common,
        )

    # 4 · Policy gate
    rule_label = f"Rule #{decision.order_index} {decision.rule_name}" if decision.order_index else decision.rule_name
    await record_step(
        session,
        actor_type="policy",
        actor_name="Your rules",
        step_title=_policy_step_title(decision),
        summary=f"{rule_label}: {decision.reason}",
        details={"rule_key": decision.rule_key, "rule_id": decision.rule_id, "facts": facts.to_dict()},
        tier=decision.tier,
        at=ts(4),
        **common,
    )

    # 5 · Books (auto-post only)
    if decision.tier == "green" and extraction.tx_type == "quotation":
        await record_step(
            session,
            actor_type="system",
            actor_name="Books",
            step_title="Filed as proof",
            summary="A quotation is not a payment. It is kept to check the invoice price later.",
            at=ts(5),
            **common,
        )
    elif decision.tier == "green":
        await record_step(
            session,
            actor_type="system",
            actor_name="Books",
            step_title="Added to your books",
            summary=f"{extraction.category or 'Uncategorised'} · posted automatically",
            at=ts(5),
            **common,
        )

    # 6 · Storage
    if source.file_path:
        await record_step(
            session,
            actor_type="system",
            actor_name="Storage",
            step_title="Original saved",
            summary=f"Uploads › {t0:%B} · a locked copy is kept",
            details={"file_path": source.file_path, "sha256": source.sha256},
            at=ts(5),
            **common,
        )

    if publish:
        queue_event(
            session,
            "capture.processed",
            agent="Collector",
            summary=f"{title} → {_policy_step_title(decision).lower()}",
            tier=decision.tier,
            data={"record_code": code, "approval_id": approval.id, "status": approval.status},
        )
    return CaptureOutcome(document=doc, transaction=txn, approval=approval, duplicate=duplicate)
