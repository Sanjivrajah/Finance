"""Finance Controller (Orchestrator): agent roster + the one pipeline that runs Collector → Auditor → Chaser → Treasury.

Agents call ``backend`` services and ``backend.core.policy.evaluate_policy`` directly
without a plugin-loader indirection layer. Backend entrypoints (capture routes, the Telegram bot,
the dispatcher loop) import this module lazily and hand every capture to :class:`Orchestrator`.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.events import event_bus
from backend.core.policy import PolicyDecision, PolicyFacts, RuleSpec, evaluate_policy

log = logging.getLogger("finance.orchestrator")


@dataclass(frozen=True)
class AgentProfile:
    key: str
    display_name: str
    slice_number: int
    role: str


AGENT_ROSTER: tuple[AgentProfile, ...] = (
    AgentProfile(
        key="collector",
        display_name="Collector",
        slice_number=1,
        role="Extracts structured fields from receipts, invoices, DuitNow slips, text, and voice notes.",
    ),
    AgentProfile(
        key="auditor",
        display_name="Auditor",
        slice_number=2,
        role="Performs 3-way matching (Quotation <-> Invoice <-> Bank), catches duplicates and price creep.",
    ),
    AgentProfile(
        key="chaser",
        display_name="Chaser",
        slice_number=3,
        role="Chases missing receipts on Telegram and drafts overdue customer reminders and credit note disputes.",
    ),
    AgentProfile(
        key="treasury",
        display_name="Treasury Sentinel",
        slice_number=4,
        role="Projects 14/30/60-day cash runway against commitments and recommends overdue AR to collect.",
    ),
    AgentProfile(
        key="voice_cfo",
        display_name="Voice CFO",
        slice_number=5,
        role="Hands-free live English/BM/Manglish voice advisor and verbal approval interface.",
    ),
    AgentProfile(
        key="learner",
        display_name="Learner",
        slice_number=6,
        role="Turns the owner's corrections, edits and 'not now' reasons into memories the other agents use next time.",
    ),
)


def propose_with_policy(
    *,
    agent_name: str,
    summary: str,
    facts: PolicyFacts,
    rules: Sequence[RuleSpec] | None = None,
) -> PolicyDecision:
    """Evaluate a proposed agent action against the Policy Gate and emit a live SSE event."""
    decision = evaluate_policy(facts, rules=rules)
    event_bus.publish(
        "policy.evaluated",
        agent=agent_name,
        summary=f"{summary} ({decision.tier})",
        tier=decision.tier,
        data={"rule_key": decision.rule_key, "reason": decision.reason},
    )
    return decision


# --------------------------------------------------------------------------------------
# Finance Controller: the one place that runs Collector → Auditor → Chaser (Slice 3) → Treasury Sentinel (Slice 4)
# --------------------------------------------------------------------------------------


@dataclass
class PipelineResult:
    outcome: Any  # backend.services.intake.CaptureOutcome
    audit: Any | None = None  # finance_agents.auditor.AuditSummary
    chaser: Any | None = None  # finance_agents.chaser.ChaserSummary
    treasury: Any | None = None  # finance_agents.treasury.CheckResult

    @property
    def resolved(self) -> list[Any]:
        """Missing-receipt follow-ups this capture closed (the receipt someone was asked for)."""
        return list(self.chaser.resolved) if self.chaser is not None else []


@dataclass
class Orchestrator:
    """Runs a capture through every specialist in order. Auditor and Chaser are optional: if one can't
    start (e.g. ``MODEL_PROVIDER=openai`` without a key) the capture is still saved and the rest waits.

    Slice 6c: with ``ORCHESTRATOR_ENGINE=langgraph`` (or ``engine="langgraph"``) captures run through the capture
    graph (:mod:`finance_agents.graphs.capture`) — same steps, same failure handling, as an inspectable graph."""

    collector: Any
    auditor: Any | None = None
    chaser: Any | None = None
    treasury: Any | None = None
    _errors: list[str] = field(default_factory=list)
    engine: str | None = None  # None = follow ORCHESTRATOR_ENGINE

    @property
    def uses_graph(self) -> bool:
        from finance_agents import graphs

        return (self.engine or graphs.engine()) == "langgraph"

    @classmethod
    def from_settings(cls) -> Orchestrator:
        from finance_agents.auditor import AuditorAgent, AuditorError
        from finance_agents.chaser import ChaserAgent, ChaserAgentError
        from finance_agents.collector import CollectorAgent
        from finance_agents.treasury import TreasuryAgentError, TreasurySentinel

        collector = CollectorAgent.from_settings()  # CollectorError propagates: nothing can be captured
        auditor = chaser = treasury = None
        errors: list[str] = []
        try:
            auditor = AuditorAgent.from_settings()
        except AuditorError as exc:
            errors.append(str(exc))
        try:
            chaser = ChaserAgent.from_settings()
        except ChaserAgentError as exc:
            errors.append(str(exc))
        try:
            treasury = TreasurySentinel.from_settings()
            treasury.chaser = chaser
        except TreasuryAgentError as exc:
            errors.append(str(exc))
        for e in errors:
            log.warning("Orchestrator: %s", e)
        return cls(collector=collector, auditor=auditor, chaser=chaser, treasury=treasury, _errors=errors)

    async def capture_file(self, session: AsyncSession, *, reply_from: dict[str, Any] | None = None, **kwargs: Any) -> PipelineResult:
        if self.uses_graph:
            return await self._run_graph(session, "file", kwargs=kwargs, reply_from=reply_from)
        outcome = await self.collector.capture_file(session, **kwargs)
        return await self._after_capture_chain(session, outcome, reply_from=reply_from)

    async def capture_text(self, session: AsyncSession, *, reply_from: dict[str, Any] | None = None, **kwargs: Any) -> PipelineResult:
        if self.uses_graph:
            return await self._run_graph(session, "text", kwargs=kwargs, reply_from=reply_from)
        outcome = await self.collector.capture_text(session, **kwargs)
        return await self._after_capture_chain(session, outcome, reply_from=reply_from)

    async def capture_voice(self, session: AsyncSession, *, reply_from: dict[str, Any] | None = None, **kwargs: Any) -> PipelineResult:
        if self.uses_graph:
            return await self._run_graph(session, "voice", kwargs=kwargs, reply_from=reply_from)
        outcome = await self.collector.capture_voice(session, **kwargs)
        return await self._after_capture_chain(session, outcome, reply_from=reply_from)

    async def after_capture(self, session: AsyncSession, outcome: Any, *, reply_from: dict[str, Any] | None = None) -> PipelineResult:
        """Auditor → Chaser → Treasury for something the Collector already filed."""
        if self.uses_graph:
            return await self._run_graph(session, "outcome", outcome=outcome, reply_from=reply_from)
        return await self._after_capture_chain(session, outcome, reply_from=reply_from)

    async def _run_graph(self, session: AsyncSession, source: str, **kwargs: Any) -> PipelineResult:
        from finance_agents.graphs.capture import run_capture

        return await run_capture(self, session, source=source, **kwargs)  # type: ignore[arg-type]

    async def _after_capture_chain(
        self, session: AsyncSession, outcome: Any, *, reply_from: dict[str, Any] | None = None
    ) -> PipelineResult:
        """The Python engine: the original hard-coded chain (``ORCHESTRATOR_ENGINE=python``)."""
        result = PipelineResult(outcome=outcome)
        code = outcome.transaction.record_code
        if self.auditor is not None:
            try:  # the capture itself is already saved — never fail it because matching failed
                result.audit = await self.auditor.after_capture(session, outcome)
            except Exception as exc:
                log.warning("Auditor failed after capture %s: %s", code, exc)
        if self.chaser is not None:
            try:
                result.chaser = await self.chaser.after_capture(session, outcome, reply_from=reply_from)
            except Exception as exc:
                log.warning("Chaser failed after capture %s: %s", code, exc)
        result.treasury = await self.run_treasury(session)
        return result

    async def after_bank_import(self, session: AsyncSession) -> Any | None:
        """Auditor already matched the statement; the Chaser picks up new missing receipts / payments, then the
        Treasury Sentinel re-checks the runway (new balances and payments move the dip)."""
        out = await self.run_chaser(session)
        await self.run_treasury(session)
        return out

    async def run_treasury(self, session: AsyncSession) -> Any | None:
        """Raise / clear the cash Heads up (idempotent: once per dip). Never fails the step that triggered it."""
        if self.treasury is None:
            return None
        try:
            return await self.treasury.check(session)
        except Exception as exc:
            log.warning("Treasury check failed: %s", exc)
            return None

    async def run_chaser(self, session: AsyncSession) -> Any | None:
        if self.chaser is None:
            return None
        try:
            return await self.chaser.run(session)
        except Exception as exc:
            log.warning("Chaser run failed: %s", exc)
            return None

    async def handle_inbound_email_reply(
        self, session: AsyncSession, *, fu: Any, inbound: Any, email_row: Any
    ) -> dict[str, Any]:
        """Process an inbound email reply matched to an open follow-up:
        capture any financial attachments (Collector → Auditor), then triage & draft an Amber reply (Chaser)
        and refresh Treasury if needed."""
        captured_records: list[dict[str, Any]] = []
        sender = f"{inbound.from_name} <{inbound.from_addr}>" if inbound.from_name else inbound.from_addr
        for att in getattr(inbound, "attachments", None) or []:
            try:
                outcome = await self.collector.capture_file(
                    session,
                    data=att.data,
                    filename=att.filename,
                    media_type=att.media_type,
                    channel="email",
                    sender=sender,
                    note=f"Email reply on {fu.invoice_ref or fu.counterparty_name}",
                )
            except Exception as exc:
                if exc.__class__.__name__ == "NotAFinancialDocument":
                    log.info("Skipped non-financial email attachment %s: %s", att.filename, exc)
                    continue
                log.warning("Failed capturing email attachment %s: %s", att.filename, exc)
                continue
            if email_row.document_id is None and outcome.document is not None:
                email_row.document_id = outcome.document.id
            if self.auditor is not None:
                try:
                    await self.auditor.after_capture(session, outcome)
                except Exception as exc:
                    log.warning("Auditor failed on email attachment %s: %s", outcome.transaction.record_code, exc)
            captured_records.append(
                {
                    "record_code": outcome.transaction.record_code,
                    "filename": att.filename,
                    "amount_sen": outcome.transaction.amount_sen,
                    "counterparty": outcome.transaction.counterparty_name,
                }
            )

        if self.chaser is None:
            return {"classification": "other", "approval_id": None, "captured_records": [c["record_code"] for c in captured_records]}

        handled = await self.chaser.on_inbound_email_reply(
            session, fu, inbound, email_row, captured_records=captured_records
        )
        await self.run_treasury(session)
        return handled

    async def handle_inbound_email_intake(
        self,
        session: AsyncSession,
        *,
        inbound: Any,
        email_row: Any,
        allow_text: bool = False,
    ) -> dict[str, Any]:
        """Process an unsolicited inbound email (supplier invoice/quotation/bill, staff receipt, bank CSV, or
        financial text email) through the full Collector → Auditor → Chaser → Treasury pipeline."""
        from backend.models import EmailMessage
        from backend.services import bank as bank_svc
        from backend.services.bank_csv import StatementError

        sender = f"{inbound.from_name} <{inbound.from_addr}>" if inbound.from_name else inbound.from_addr
        note_parts = [p for p in ((inbound.subject or "").strip(), (inbound.body_text or "").strip()[:240]) if p]
        note = " · ".join(note_parts) or None
        reply_from = {"who": inbound.from_name or inbound.from_addr, "channel": "email"}

        captured_records: list[str] = []
        bank_imports: list[dict[str, Any]] = []
        resolved_fus: list[int] = []
        first_doc_id: int | None = None

        for att in getattr(inbound, "attachments", None) or []:
            is_csv = att.media_type == "text/csv" or att.filename.lower().endswith(".csv")
            if is_csv:
                try:
                    imp = await bank_svc.import_statement(session, data=att.data, filename=att.filename)
                except StatementError as exc:
                    log.info("Skipped non-bank CSV email attachment %s: %s", att.filename, exc)
                    continue
                except Exception as exc:
                    log.warning("Bank CSV import failed for email attachment %s: %s", att.filename, exc)
                    continue
                if first_doc_id is None and imp.document_id is not None:
                    first_doc_id = imp.document_id
                if self.auditor is not None:
                    try:
                        await self.auditor.audit(session, trigger="email_import")
                    except Exception as exc:
                        log.warning("Auditor failed after emailed bank CSV %s: %s", att.filename, exc)
                await self.after_bank_import(session)
                bank_imports.append(
                    {"filename": imp.filename, "new_lines": imp.new_lines, "duplicate_lines": imp.duplicate_lines}
                )
                continue

            try:
                run = await self.capture_file(
                    session,
                    data=att.data,
                    filename=att.filename,
                    media_type=att.media_type,
                    channel="email",
                    sender=sender,
                    note=note,
                    reply_from=reply_from,
                )
            except Exception as exc:
                if exc.__class__.__name__ == "NotAFinancialDocument":
                    log.info("Skipped non-financial email attachment %s: %s", att.filename, exc)
                    continue
                log.warning("Collector failed on emailed attachment %s: %s", att.filename, exc)
                continue
            if first_doc_id is None and run.outcome.document is not None:
                first_doc_id = run.outcome.document.id
            captured_records.append(run.outcome.transaction.record_code)
            resolved_fus.extend(fu.id for fu in run.resolved)

        # Plain-text financial email (e.g., e-receipt or staff expense note) when no attachments were captured
        if not captured_records and not bank_imports and allow_text:
            text_payload = "\n".join(p for p in ((inbound.subject or "").strip(), (inbound.body_text or "").strip()) if p).strip()
            if text_payload:
                try:
                    run = await self.capture_text(
                        session,
                        text=text_payload[:2000],
                        channel="email",
                        sender=sender,
                        reply_from=reply_from,
                    )
                    if first_doc_id is None and run.outcome.document is not None:
                        first_doc_id = run.outcome.document.id
                    captured_records.append(run.outcome.transaction.record_code)
                    resolved_fus.extend(fu.id for fu in run.resolved)
                except Exception as exc:
                    if exc.__class__.__name__ != "NotAFinancialDocument":
                        log.warning("Collector text intake failed for email %s: %s", inbound.message_id, exc)

        # Re-load email_row in case sub-pipelines committed on this session
        row = await session.get(EmailMessage, email_row.id)
        if row is not None:
            if first_doc_id is not None:
                row.document_id = first_doc_id
            if captured_records and bank_imports:
                classification = "intake_mixed"
            elif bank_imports:
                classification = "intake_bank_csv"
            elif captured_records and getattr(inbound, "attachments", None):
                classification = "intake_document"
            elif captured_records:
                classification = "intake_text"
            else:
                classification = "non_financial"
            row.classification = classification
            row.status = "received" if (captured_records or bank_imports) else "ignored"
            row.meta_json = {
                **(row.meta_json or {}),
                "captured_records": captured_records,
                "bank_imports": bank_imports,
                "resolved": resolved_fus,
            }
            await session.flush()
        else:
            classification = "non_financial"

        return {
            "classification": classification,
            "captured_records": captured_records,
            "bank_imports": bank_imports,
            "resolved": resolved_fus,
        }
