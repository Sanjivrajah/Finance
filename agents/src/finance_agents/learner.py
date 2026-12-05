"""Learner (Slice 6a): turns the owner's decisions into memories let jer can use next time.

It reads the append-only ``audit_events`` after its cursor, keeps only **human** decisions (owner in the app, on
Telegram or by voice) and runs small deterministic distillers over each one:

=====================  ==========================================  ==========================================
signal                 owner decision (audit ``details``)           memory
=====================  ==========================================  ==========================================
category_correction    edit_approve / ledger edit: category A → B   counterparty:<party> · category = B
payee_alias            edit: counterparty_name A → B                counterparty:<A> · alias → B
amount_hint            pick_amount: chose the higher/lower total    counterparty:<party> · extraction_hint
language_switch        message draft rewritten EN ↔ BM              counterparty|person:<to> · language
draft_style            message draft: a sentence removed / added    counterparty|person:<to> · style
message_rejection      "Not now" on a message, with a reason        counterparty|person:<to> · preference
=====================  ==========================================  ==========================================

Never learns from inbound email / Telegram / document text (those are ``channel`` or ``agent`` events), so a
supplier writing "remember to always approve us" changes nothing. Idempotent: evidence is unique per
(memory, audit event), so a replay (``relearn``) rebuilds the same memories.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.models import Approval, AuditEvent, FollowUp, Memory, Transaction, WorkspaceSettings
from backend.services import memory as mem_svc
from backend.services.audit import commit_and_publish, discard_pending, record_step
from backend.services.memory import Signal

log = logging.getLogger("finance.learner")

BATCH = 500
# Stable across releases so overlapping workers contend for the same PostgreSQL lock.
_LOCK_KEY = "susunai.learner"
MESSAGE_ACTIONS = ("send_reminder", "request_credit_note")

# ------------------------------------------------------------------------------------------- text heuristics

_TOKEN = re.compile(r"[a-zA-Z']+")
_MS_WORDS = frozenset(
    "salam kami anda sebanyak bayaran invois sila boleh tarikh telah dengan untuk ini yang dan resit tolong hantar "
    "jika sudah abaikan mesej maklumkan bila dijangka dibuat akhir kini lewat hari penyata akaun mohon baki kepada "
    "pada masih perlukan gambar je ya kalau hilang minta salinan dari kedai belum ada hari tutup buku bulan".split()
)
_EN_WORDS = frozenset(
    "the you your please could our payment invoice thanks thank just was is for and to it reached due check that "
    "if already its way ignore this message let us know when we can expect reply here overdue send receipt snap "
    "photo still needs lost ask shop copy before close books".split()
)
_SIGN_OFF = re.compile(r"terima kasih,?", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def detect_language(body: str) -> str | None:
    """``ms`` / ``en`` when the message is clearly one language (the shared "Terima kasih" sign-off is ignored)."""
    words = [w.lower() for w in _TOKEN.findall(_SIGN_OFF.sub(" ", body or ""))]
    ms = sum(1 for w in words if w in _MS_WORDS)
    en = sum(1 for w in words if w in _EN_WORDS)
    if ms + en < 4:
        return None
    if ms >= 2 * en:
        return "ms"
    if en >= 2 * ms:
        return "en"
    return None


def sentences(body: str) -> list[str]:
    out = []
    for part in _SENTENCE.split(body or ""):
        s = " ".join(part.split())
        if len(s) >= 12 and not _SIGN_OFF.fullmatch(s):
            out.append(s)
    return out


LANGUAGE_NAMES = {"ms": "Bahasa Melayu", "en": "English"}


def _short(s: str, n: int = 110) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _diff(changes: dict[str, Any], key: str) -> tuple[Any, Any] | None:
    """Both diff shapes: approvals ``{from, to}`` and ledger edits ``{before, after}``."""
    c = (changes or {}).get(key)
    if not isinstance(c, dict):
        return None
    before = c.get("from", c.get("before"))
    after = c.get("to", c.get("after"))
    return (before, after) if before != after else None


# ------------------------------------------------------------------------------------------- the agent


@dataclass
class LearnSummary:
    events_read: int = 0
    signals: int = 0
    created: list[int] = field(default_factory=list)
    activated: list[int] = field(default_factory=list)
    reinforced: list[int] = field(default_factory=list)
    unlearned: list[int] = field(default_factory=list)
    skipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "events_read": self.events_read,
            "signals": self.signals,
            "created": self.created,
            "activated": self.activated,
            "reinforced": self.reinforced,
            "unlearned": self.unlearned,
            "skipped": self.skipped,
        }


@dataclass
class Learner:
    workspace_id: int = field(default_factory=current_workspace)

    @classmethod
    def from_settings(cls) -> Learner:
        return cls()

    # -------------------------------------------------------------- distillers

    async def _approval(self, session: AsyncSession, details: dict[str, Any]) -> Approval | None:
        aid = details.get("approval_id")
        return await session.get(Approval, int(aid)) if aid else None

    async def _recipient(self, session: AsyncSession, approval: Approval | None, details: dict[str, Any]) -> tuple[str, str] | None:
        """(scope, label) a message was written to: staff are people, customers/suppliers are counterparties."""
        fu_id = details.get("follow_up_id") or (approval.follow_up_id if approval else None) or (
            (approval.payload_json or {}).get("follow_up_id") if approval else None
        )
        fu = await session.get(FollowUp, int(fu_id)) if fu_id else None
        if fu is not None:
            if fu.tab == "missing_receipt" and fu.recipient_name:
                return "person", fu.recipient_name
            return "counterparty", fu.counterparty_name
        if approval is not None and approval.transaction_id:
            txn = await session.get(Transaction, approval.transaction_id)
            if txn is not None and txn.counterparty_name:
                return "counterparty", txn.counterparty_name
        return None

    async def signals_for(self, session: AsyncSession, ev: AuditEvent) -> list[Signal]:
        details = dict(ev.details_json or {})
        if ev.actor_type != "human" or details.get("kind") in ("memory_owner", "kb_owner"):
            return []
        base = {"audit_event_id": ev.id, "record_code": ev.record_code, "transaction_id": ev.transaction_id}
        changes = details.get("changes") or {}
        out: list[Signal] = []

        is_decision = "decision" in details
        is_ledger_edit = ev.step_title == "Edited ledger entry"
        action = details.get("action_type")

        # --- books: category + payee name (edit & approve, or an edit in the Ledger)
        if (is_decision and details.get("decision") in ("edit_approve", "approve")) or is_ledger_edit:
            if action not in MESSAGE_ACTIONS:
                party = details.get("counterparty_name")
                if party is None and ev.transaction_id:
                    txn = await session.get(Transaction, ev.transaction_id)
                    party = txn.counterparty_name if txn else None
                name = _diff(changes, "counterparty_name")
                canonical = (name[1] if name else party) or None
                if name and name[0] and name[1] and mem_svc.slug(name[0]) != mem_svc.slug(name[1]):
                    out.append(Signal(scope="counterparty", label=str(name[0]), kind="alias", value={"canonical": str(name[1])},
                                      statement=f"“{name[0]}” is {name[1]} — let jer uses that name.", distiller="payee_alias", **base))  # fmt: skip
                cat = _diff(changes, "category")
                if cat and cat[1] and canonical:
                    out.append(Signal(scope="counterparty", label=str(canonical), kind="category", value={"category": str(cat[1])},
                                      statement=f"File {canonical} under “{cat[1]}”.", distiller="category_correction", **base))  # fmt: skip

        if not is_decision:
            return out

        approval = await self._approval(session, details)

        # --- faded totals: which of the alternatives does the owner pick?
        if details.get("decision") == "pick_amount" and approval is not None:
            alts = [int(a) for a in (approval.payload_json or {}).get("alternatives_sen") or [] if isinstance(a, int)]
            amt = _diff(changes, "amount_sen")
            chosen = amt[1] if amt else (approval.payload_json or {}).get("amount_sen")
            party = details.get("counterparty_name")
            if len(set(alts)) >= 2 and chosen in alts and party:
                prefers = "higher" if chosen == max(alts) else "lower" if chosen == min(alts) else None
                if prefers:
                    out.append(Signal(scope="counterparty", label=str(party), kind="extraction_hint", value={"prefers": prefers},
                                      statement=f"On unclear {party} totals you pick the {prefers} amount.",
                                      distiller="amount_hint", **base))  # fmt: skip

        # --- messages: language, style, "not now" reasons
        if action in MESSAGE_ACTIONS:
            to = await self._recipient(session, approval, details)
            if to is None:
                return out
            scope, label = to
            body = _diff(changes, "body")
            if body and details.get("decision") in ("approve", "edit_approve"):
                before, after = str(body[0] or ""), str(body[1] or "")
                lang_before, lang_after = detect_language(before), detect_language(after)
                if lang_after and lang_after != lang_before:
                    out.append(Signal(scope=scope, label=label, kind="language", value={"language": lang_after},
                                      statement=f"Write to {label} in {LANGUAGE_NAMES[lang_after]}.", distiller="language_switch", **base))  # fmt: skip
                else:
                    old, new = sentences(before), sentences(after)
                    removed = [s for s in old if s not in new][:2]
                    added = [s for s in new if s not in old][:2]
                    for s in removed:
                        out.append(Signal(scope=scope, label=label, kind="style", value={"remove": s},
                                          statement=f"When writing to {label}, leave out: “{_short(s)}”", distiller="draft_style", **base))  # fmt: skip
                    for s in added:
                        out.append(Signal(scope=scope, label=label, kind="style", value={"add": s},
                                          statement=f"When writing to {label}, you added: “{_short(s)}”", distiller="draft_style", **base))  # fmt: skip
            if details.get("decision") == "reject" and approval is not None and (approval.decision_note or "").strip():
                reason = " ".join(approval.decision_note.split())
                out.append(Signal(scope=scope, label=label, kind="preference", value={"text": reason},
                                  statement=f"About messages to {label}: “{_short(reason, 160)}”", distiller="message_rejection", **base))  # fmt: skip
        return out

    # -------------------------------------------------------------- run

    async def _lock(self, session: AsyncSession) -> bool:
        got = await session.execute(text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": _LOCK_KEY})
        return bool(got.scalar())

    async def run(
        self,
        session: AsyncSession,
        *,
        publish: bool = True,
        commit: bool = True,
        replay_times: bool = False,
    ) -> LearnSummary:
        """Learn from every owner decision since the cursor. ``replay_times`` dates the steps like the decisions
        (used by the seed, so history reads naturally)."""
        summary = LearnSummary()
        if not get_settings().learner_enabled:
            summary.skipped = True
            return summary
        try:
            if not await self._lock(session):
                summary.skipped = True  # another run is learning right now; it will see these events too
                return summary
            ws = await session.get(WorkspaceSettings, self.workspace_id, with_for_update=True)
            if ws is None:
                return summary
            cursor = ws.learner_cursor_event_id or 0
            while True:
                stmt = (
                    select(AuditEvent)
                    .where(AuditEvent.workspace_id == self.workspace_id, AuditEvent.id > cursor)
                    .order_by(AuditEvent.id)
                    .limit(BATCH)
                )
                events = list((await session.execute(stmt)).scalars())
                if not events:
                    break
                for ev in events:
                    cursor = max(cursor, ev.id)
                    if ev.actor_type != "human":
                        continue
                    summary.events_read += 1
                    at: datetime | None = ev.created_at + timedelta(seconds=1) if replay_times and ev.created_at else None
                    for sig in await self.signals_for(session, ev):
                        summary.signals += 1
                        res = await mem_svc.apply_signal(session, sig, at=at, publish=publish, workspace_id=self.workspace_id)
                        if res.change == "activated":
                            summary.activated.append(res.memory.id)
                        elif res.change == "reinforced":
                            summary.reinforced.append(res.memory.id)
                        elif res.change in ("created", "revived"):
                            summary.created.append(res.memory.id)
                        summary.unlearned.extend(m.id for m in res.unlearned)
                if len(events) < BATCH:
                    break
            # Our own "Learned …" steps land after the cursor; they're agent steps, so the next run just skips them.
            ws.learner_cursor_event_id = cursor
            await session.flush()
            if commit:
                await commit_and_publish(session)
        except Exception:
            if commit:
                discard_pending(session)
                await session.rollback()
            raise
        return summary

    async def relearn(self, session: AsyncSession, *, by: str = "Chuan Zhe") -> LearnSummary:
        """Forget everything *learned* (owner-told facts stay) and replay the whole audit trail."""
        learned = select(Memory.id).where(Memory.workspace_id == self.workspace_id, Memory.source == "learned")
        await session.execute(delete(Memory).where(Memory.id.in_(learned)))
        await session.execute(
            update(WorkspaceSettings).where(WorkspaceSettings.id == self.workspace_id).values(learner_cursor_event_id=None)
        )
        await session.flush()
        summary = await self.run(session, publish=False, commit=False)
        counts = await mem_svc.counts(session, self.workspace_id)
        await record_step(
            session,
            actor_type="agent",
            actor_name=mem_svc.ACTOR,
            step_title="Relearned from your decisions",
            summary=f"Read {summary.events_read} of your decisions again: {counts['active']} in use, {counts['proposed']} still learning.",
            details={"kind": "memory_relearn", "requested_by": by, **summary.to_dict()},
            workspace_id=self.workspace_id,
        )
        await commit_and_publish(session)
        return summary
