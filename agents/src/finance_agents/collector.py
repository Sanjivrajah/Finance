"""Collector agent — Slice 1.

Pipeline for every capture (file, text, or voice note):

1. Store the original in the local vault (SHA-256 dedupe — the same bytes are stored once).
2. Extract fields with the configured provider (``fake`` deterministic / ``openai`` Agents SDK).
3. Company Brain (Slice 6a): apply what the owner taught us — a payee's usual name and category. Descriptive
   fields only; the amount and confidence the Policy Gate sees are never changed by memory. A model extractor
   (Slice 6b) also gets the company profile and those names as a delimited reference block in its prompt.
4. Duplicate check: same supplier + same amount within the rule's window, the same invoice
   reference, or the exact same file uploaded before.
5. Evaluate the workspace's ordered ``policy_rules`` via ``backend.core.policy.evaluate_policy``.
6. Write ``documents`` → ``transactions`` → ``approvals`` (or auto-post when Green), append each
   step to ``audit_events``, commit, then publish live SSE events.
"""

from __future__ import annotations

import time
from dataclasses import field, dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.events import event_bus
from backend.core.policy import PolicyDecision, PolicyFacts, evaluate_policy
from backend.models import Memory, Transaction
from backend.services import ledger
from backend.services import memory as mem_svc
from backend.services.audit import commit_and_publish, discard_pending, record_step
from backend.services.intake import CaptureOutcome, CaptureSource, Extraction, record_capture
from backend.services.ledger import DuplicateMatch
from backend.services.policy_store import load_rule_specs, param_of
from finance_agents.context import ContextBuilder
from finance_agents.extraction import CollectorError, Extractor, NotAFinancialDocument, get_extractor

__all__ = ["CollectorAgent", "CollectorError", "CaptureOutcome", "NotAFinancialDocument"]


def _set_field(extraction: Extraction, key: str, value: str, note: str) -> None:
    for f in extraction.fields:
        if f.key == key:
            f.value, f.clarity, f.note = value, "Clear", note


def _applied(memory: Memory, field: str, before: str | None, after: str) -> dict[str, object]:
    return {"memory_id": memory.id, "kind": memory.kind, "field": field, "from": before, "to": after, "statement": memory.statement}


@dataclass
class CollectorAgent:
    extractor: Extractor
    workspace_id: int = field(default_factory=current_workspace)
    use_memory: bool = True  # Slice 6a; tests switch it off to compare tiers with and without memory

    @classmethod
    def from_settings(cls) -> CollectorAgent:
        return cls(extractor=get_extractor())

    # ---------------------------------------------------------------- public entrypoints

    async def capture_file(
        self,
        session: AsyncSession,
        *,
        data: bytes,
        filename: str,
        media_type: str,
        channel: str = "web",
        sender: str = "Chuan Zhe",
        note: str | None = None,
    ) -> CaptureOutcome:
        sha = ledger.sha256_hex(data)
        existing = await ledger.find_document_by_sha(session, sha, self.workspace_id)
        exact_dup = await ledger.transaction_for_document(session, existing.id) if existing else None

        self._announce(f"Reading {filename}")
        started = time.perf_counter()
        try:
            extraction = await self.extractor.extract_file(
                data=data, filename=filename, media_type=media_type, note=note, **await self._hints(session)
            )
        except NotAFinancialDocument as exc:
            await self._refuse(session, exc, filename=filename, channel=channel, sender=sender)
            raise
        extraction.took_ms = int((time.perf_counter() - started) * 1000)
        # stored only once we know it's a real money document
        file_path = existing.file_path if existing and existing.file_path else ledger.store_file(data, filename, sha)

        source = CaptureSource(
            channel=channel,
            kind=extraction.doc_kind,
            sender=sender,
            filename=filename,
            media_type=media_type,
            file_path=file_path,
            sha256=sha,
        )
        return await self._gate_and_record(session, source, extraction, exact_dup=exact_dup)

    async def capture_text(
        self,
        session: AsyncSession,
        *,
        text: str,
        channel: str = "text",
        sender: str = "Chuan Zhe",
    ) -> CaptureOutcome:
        self._announce("Reading your message")
        started = time.perf_counter()
        try:
            extraction = await self.extractor.extract_text(text=text, doc_kind="text_note", **await self._hints(session))
        except NotAFinancialDocument as exc:
            await self._refuse(session, exc, filename=None, channel=channel, sender=sender)
            raise
        extraction.took_ms = int((time.perf_counter() - started) * 1000)
        source = CaptureSource(channel=channel, kind="text_note", sender=sender, original_text=text)
        return await self._gate_and_record(session, source, extraction)

    async def capture_voice(
        self,
        session: AsyncSession,
        *,
        data: bytes,
        filename: str,
        media_type: str,
        sender: str = "Chuan Zhe",
        channel: str = "voice",
    ) -> CaptureOutcome:
        sha = ledger.sha256_hex(data)
        existing = await ledger.find_document_by_sha(session, sha, self.workspace_id)
        file_path = existing.file_path if existing and existing.file_path else ledger.store_file(data, filename, sha)

        self._announce("Transcribing a voice note")
        started = time.perf_counter()
        transcript = await self.extractor.transcribe(data=data, filename=filename, media_type=media_type)
        if not transcript:
            raise CollectorError("The voice note was empty — nothing to transcribe.")
        try:
            extraction = await self.extractor.extract_text(text=transcript, doc_kind="voice_note", **await self._hints(session))
        except NotAFinancialDocument as exc:
            await self._refuse(session, exc, filename=filename, channel=channel, sender=sender, transcript=transcript)
            raise
        extraction.transcript = transcript
        extraction.took_ms = int((time.perf_counter() - started) * 1000)
        source = CaptureSource(
            channel=channel,
            kind="voice_note",
            sender=sender,
            filename=filename,
            media_type=media_type,
            file_path=file_path,
            sha256=sha,
        )
        return await self._gate_and_record(session, source, extraction)

    # ---------------------------------------------------------------- pipeline

    async def _gate_and_record(
        self,
        session: AsyncSession,
        source: CaptureSource,
        extraction: Extraction,
        *,
        exact_dup: Transaction | None = None,
    ) -> CaptureOutcome:
        specs = await load_rule_specs(session, self.workspace_id)
        window = int(param_of(specs, "possible_duplicate", "window_days", 30))
        raw_party = extraction.counterparty_name
        memories_used = await self._apply_memories(session, extraction)

        duplicate: DuplicateMatch | None = None
        if exact_dup is not None and exact_dup.approval_status != "rejected":
            duplicate = DuplicateMatch(
                transaction=exact_dup,
                reason=f"This exact file was already captured as {exact_dup.record_code}.",
            )
        elif extraction.tx_type == "quotation":
            duplicate = None  # quotations are reference documents; only the exact-file check above applies
        else:
            # A learned payee name may only ADD duplicate matches: check the learned name and the name as read.
            for party in dict.fromkeys(p for p in (extraction.counterparty_name, raw_party)):
                duplicate = await ledger.find_duplicate(
                    session,
                    counterparty_name=party,
                    amount_sen=extraction.amount_sen,
                    reference_no=extraction.reference_no,
                    on_date=extraction.date,
                    window_days=window,
                    workspace_id=self.workspace_id,
                )
                if duplicate is not None:
                    break

        # Memories never feed the Policy Gate: amount and confidence are exactly what the extractor read.
        facts = PolicyFacts(
            amount_sen=extraction.amount_sen,
            confidence=extraction.confidence,
            is_duplicate=duplicate is not None,
            requires_owner_input=bool(extraction.alternatives_sen),
        )
        decision = evaluate_policy(facts, rules=specs)
        if extraction.tx_type == "quotation" and duplicate is None:
            # A quotation is a reference document, not a payment: filed as proof, nothing to approve.
            decision = PolicyDecision(
                tier="green",
                rule_key="reference_document",
                reason="A quotation isn't a payment, so it's filed as proof without needing approval.",
                rule_name="Reference document",
            )
        try:
            outcome = await record_capture(
                session,
                source=source,
                extraction=extraction,
                facts=facts,
                decision=decision,
                duplicate=duplicate,
                specs=specs,
                workspace_id=self.workspace_id,
                memories_used=memories_used,
            )
            await commit_and_publish(session)
        except Exception:
            discard_pending(session)
            await session.rollback()
            raise
        return outcome

    async def _hints(self, session: AsyncSession) -> dict[str, str]:
        """Company Brain (Slice 6b): extraction-prompt hints for a model extractor — the company profile summary, the
        names the owner uses for suppliers and reading hints — as a delimited reference block. Names only: amount,
        confidence and the tier still come from the document alone. ``{}`` for extractors that don't take hints."""
        if not (self.use_memory and getattr(self.extractor, "uses_hints", False)):
            return {}
        brain = await ContextBuilder(self.workspace_id).build(session, purpose="collector_extract", profile=True)
        brain.memories = await mem_svc.top(session, ("alias", "extraction_hint", "category"), limit=12, workspace_id=self.workspace_id)
        prompt = brain.to_prompt(max_chars=1200)
        return {"hints": prompt} if prompt else {}

    async def _apply_memories(self, session: AsyncSession, extraction: Extraction) -> list[Memory]:
        """Company Brain (Slice 6a): use what the owner taught us — the payee's usual name and category.

        Only descriptive fields change. Amount, confidence and therefore the Policy Gate tier never do.
        """
        if not self.use_memory or not extraction.counterparty_name:
            return []
        used: list[Memory] = []
        raw = extraction.counterparty_name
        alias = await mem_svc.best(session, mem_svc.subject_key("counterparty", raw), "alias", self.workspace_id)
        canonical = str((alias.value_json or {}).get("canonical") or "") if alias else ""
        if alias and canonical and canonical != raw:
            extraction.counterparty_name = canonical
            _set_field(extraction, "counterparty_name", canonical, f"You call “{raw}” {canonical}")
            extraction.memory_applied.append(_applied(alias, "counterparty_name", raw, canonical))
            used.append(alias)
        if extraction.tx_type != "quotation":
            cat = await mem_svc.best(
                session, mem_svc.subject_key("counterparty", extraction.counterparty_name), "category", self.workspace_id
            )
            value = str((cat.value_json or {}).get("category") or "") if cat else ""
            if cat and value and value != extraction.category:
                before = extraction.category
                extraction.category = value
                _set_field(extraction, "category", value, "Learned from your past decisions")
                extraction.memory_applied.append(_applied(cat, "category", before, value))
                used.append(cat)
        return used

    async def _refuse(
        self,
        session: AsyncSession,
        exc: NotAFinancialDocument,
        *,
        filename: str | None,
        channel: str,
        sender: str,
        transcript: str | None = None,
    ) -> None:
        """Nothing is filed for a non-financial upload — but the decision itself is on the audit trail."""
        try:
            await record_step(
                session,
                actor_type="agent",
                actor_name="Collector",
                step_title="Didn't file it: not a receipt or invoice",
                summary=f"From {sender} via {channel}" + (f" · {filename}" if filename else "") + f". It shows {exc.reason}.",
                details={"filename": filename, "channel": channel, "reason": exc.reason, "transcript": transcript},
                tier="amber",
                workspace_id=self.workspace_id,
            )
            await commit_and_publish(session)
        except Exception:
            discard_pending(session)
            await session.rollback()

    @staticmethod
    def _announce(summary: str) -> None:
        event_bus.publish("agent.step", agent="Collector", summary=summary)
