"""Treasury Sentinel agent — Slice 4.

Watches the cash runway so payroll never surprises the owner:

1. **Forecasts** 14/30/60 days of daily cash from confirmed bank history plus projections
   (``backend.services.treasury`` — deterministic integer-sen Python; the model never produces a number).
2. **Finds the dip**: the lowest point, its date, the shortfall against the safety buffer and the commitment that
   causes it, plus the *smallest set* of overdue invoices whose collection lifts the lowest point above the buffer.
3. **Explains it** in plain English. ``fake`` mode uses a deterministic template; ``openai`` mode lets the model
   write the explanation and rank which invoices to chase first (Agents SDK, structured output). The model's answer
   is verified against the computed numbers — same amounts, same invoice refs — or the template is used instead.
4. **Raises a "Heads up" once** per dip (audited, one live event) and an "All clear" when the gap closes.
5. **Turns the dip into action** through the Chaser: "Send both reminders" drafts (if needed) → Amber approval →
   your click approves it → 8s Undo → sent. No new sending path, and every message still waits for you.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import Settings, get_settings
from finance_agents.models import model_settings
from backend.core import clock
from backend.core.events import event_bus
from backend.models import AuditEvent
from backend.services import chaser as chaser_svc
from backend.services import treasury as svc
from backend.services.audit import PENDING_EVENTS_KEY, commit_and_publish, discard_pending, queue_event, record_step

log = logging.getLogger("finance.treasury")

__all__ = [
    "TreasurySentinel", "TreasuryAgentError", "Explanation", "FakeExplainer", "OpenAIExplainer", "CheckResult",
    "GapSendResult", "_ExplainOut",
]  # fmt: skip

ACTOR = svc.ACTOR


class TreasuryAgentError(RuntimeError):
    """The Treasury Sentinel could not start (bad provider config)."""


# --------------------------------------------------------------------------------------
# Explainers
# --------------------------------------------------------------------------------------


@dataclass
class Explanation:
    text: str
    by: str  # template | openai:<model> | template (model …)
    ranked_ids: list[int]  # suggested follow-ups, most likely to pay first

    def view(self) -> dict[str, Any]:
        return {"text": self.text, "by": self.by, "ranked_ids": self.ranked_ids}


class Explainer(Protocol):
    name: str

    async def explain(self, fc: svc.Forecast, template: str) -> Explanation: ...


class FakeExplainer:
    name = "fake"

    async def explain(self, fc: svc.Forecast, template: str) -> Explanation:
        return Explanation(template, "template", list(fc.suggested))


class _ExplainOut(BaseModel):
    explanation: str = Field(description="2–4 plain-English sentences for the owner, using only the given amounts")
    chase_order: list[str] = Field(description="The invoice refs to chase, most likely to pay quickly first")


EXPLAIN_INSTRUCTIONS = """\
You are Treasury Sentinel, the cash-flow assistant of let jer for a Malaysian SME (a café).
Explain the cash forecast to the owner in 2–4 short, calm, plain-English sentences, using ONLY the JSON facts.

Rules:
- Every amount must be copied exactly as given (e.g. "RM 5,371.43"). Never compute, round or invent a number,
  a date or a customer. Don't mention amounts that aren't in the facts.
- If below_buffer is true: say what causes the dip and when, the lowest point and the shortfall versus the buffer,
  then which customers to chase (customer name + invoice_ref + amount) and what the lowest point becomes if they pay.
  If collecting_closes_gap is false, say plainly that it won't fully close the gap.
- If below_buffer is false: reassure briefly and state the lowest point and its date.
- Rank invoices_to_chase by how likely each customer is to pay quickly after a reminder (payment habit; a disputed
  invoice last) and return their invoice refs in chase_order — the same refs, nothing added or dropped.
- No markdown, no bullet points, no placeholders, no advice about loans or legal action. Under 600 characters.
"""

_MONEY = re.compile(r"RM\s?(-?\d[\d,]*(?:\.\d{1,2})?)", re.IGNORECASE)
_REF = re.compile(r"\b[A-Z]{2,4}-[A-Z]?\d{2,6}\b")


def _to_sen(text: str) -> int | None:
    raw = text.replace(",", "")
    sign = -1 if raw.startswith("-") else 1
    whole, _, frac = raw.lstrip("-").partition(".")
    if not whole.isdigit() or (frac and not frac.isdigit()):
        return None
    return sign * (int(whole) * 100 + (int((frac + "00")[:2]) if frac else 0))


def _ref(a: svc.ArItem) -> str:
    return a.ref or a.record_code or f"follow-up {a.follow_up_id}"


class OpenAIExplainer:
    name = "openai"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.openai_api_key:
            raise TreasuryAgentError("MODEL_PROVIDER=openai but OPENAI_API_KEY is empty (set it in backend/.env).")

    async def _run(self, payload: str) -> _ExplainOut:
        from agents import Agent, RunConfig, Runner, set_default_openai_key

        set_default_openai_key(self.settings.openai_api_key, use_for_tracing=False)
        agent = Agent(
            name="Treasury Sentinel explainer",
            instructions=EXPLAIN_INSTRUCTIONS,
            model=self.settings.openai_model_default,
            model_settings=model_settings(self.settings),
            output_type=_ExplainOut,
        )
        result = await Runner.run(
            agent,
            [{"role": "user", "content": [{"type": "input_text", "text": payload}]}],
            max_turns=2,
            run_config=RunConfig(tracing_disabled=True, workflow_name="let jer Treasury explanation"),
        )
        return result.final_output_as(_ExplainOut, raise_if_incorrect_type=True)

    @staticmethod
    def verify(fc: svc.Forecast, out: _ExplainOut) -> str | None:
        """Why the model's explanation can't be shown (``None`` = it matches the computed numbers)."""
        text = out.explanation.strip()
        if not 40 <= len(text) <= 900:
            return "length"
        if any(tok in text for tok in ("[", "{", "<", "TODO", "**", "\n- ")):
            return "placeholder or markdown"
        allowed = svc.allowed_amounts(fc)
        for raw in _MONEY.findall(text):
            sen = _to_sen(raw)
            if sen is None or sen not in allowed:
                return f"unknown amount RM {raw}"
        if fc.below_buffer and svc.rm(fc.shortfall_sen) not in text and svc.rm_whole(fc.shortfall_sen) not in text:
            return "shortfall missing"
        known_refs = {_ref(a) for a in fc.candidates}
        if any(r not in known_refs for r in _REF.findall(text)):
            return "unknown invoice ref"
        expected = [_ref(a) for a in fc.suggested_items]
        if sorted(out.chase_order) != sorted(expected):
            return "chase order changes the invoices"
        return None

    async def explain(self, fc: svc.Forecast, template: str) -> Explanation:
        try:
            out = await asyncio.wait_for(self._run(json.dumps(svc.explanation_facts(fc), default=str)), timeout=25)
        except Exception as exc:  # the verified template is always a safe fallback
            log.warning("Treasury explanation fell back to the template: %s", exc.__class__.__name__)
            return Explanation(template, "template (model unavailable)", list(fc.suggested))
        problem = self.verify(fc, out)
        if problem:
            log.warning("Treasury explanation fell back to the template: %s", problem)
            return Explanation(template, f"template (model answer rejected: {problem})", list(fc.suggested))
        by_ref = {_ref(a): a.follow_up_id for a in fc.suggested_items}
        ranked = [by_ref[r] for r in out.chase_order if by_ref.get(r) is not None]
        return Explanation(out.explanation.strip(), f"openai:{self.settings.openai_model_default}", ranked)  # type: ignore[arg-type]


def get_explainer(settings: Settings | None = None) -> Explainer:
    s = settings or get_settings()
    if s.model_provider == "openai":
        return OpenAIExplainer(s)
    if s.model_provider == "fake":
        return FakeExplainer()
    raise TreasuryAgentError(f"Unknown MODEL_PROVIDER '{s.model_provider}' (use 'fake' or 'openai').")


# The explanation only depends on the computed facts (not on which fixes you're toggling), so it's cached:
# toggling invoices on Treasury never waits for the model again.
_CACHE: OrderedDict[str, Explanation] = OrderedDict()
_CACHE_SIZE = 64
_INFLIGHT: dict[str, asyncio.Task[None]] = {}


def _cache_key(fc: svc.Forecast, explainer: Explainer) -> str:
    return json.dumps([explainer.name, svc.explanation_facts(fc), fc.suggested], sort_keys=True, default=str)


def clear_cache() -> None:
    _CACHE.clear()


# --------------------------------------------------------------------------------------
# The agent
# --------------------------------------------------------------------------------------


@dataclass
class CheckResult:
    raised: bool = False
    cleared: bool = False
    signature: str = "clear"
    shortfall_sen: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"raised": self.raised, "cleared": self.cleared, "signature": self.signature, "shortfall_sen": self.shortfall_sen}


@dataclass
class GapSendResult:
    sent: list[int] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class TreasurySentinel:
    explainer: Explainer
    workspace_id: int = field(default_factory=current_workspace)
    chaser: Any | None = None  # finance_agents.chaser.ChaserAgent (created on demand)

    @classmethod
    def from_settings(cls) -> TreasurySentinel:
        return cls(explainer=get_explainer())

    # ------------------------------------------------------------------ read side

    async def forecast(
        self, session: AsyncSession, *, days: int = svc.DEFAULT_DAYS, include_fixes: list[int] | None = None, now: datetime | None = None
    ) -> svc.Forecast:
        return await svc.forecast(session, days=days, include_fixes=include_fixes, now=now, workspace_id=self.workspace_id)

    async def explain(self, fc: svc.Forecast, *, wait: bool = True) -> Explanation:
        """The explanation for this forecast (cached by its facts). ``wait=False`` never blocks on the model: it
        returns the verified template now, asks the model in the background and publishes ``treasury.explained``
        when the better note is ready, so the Treasury screen loads instantly."""
        key = f"{self.workspace_id}:{_cache_key(fc, self.explainer)}"
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
        template = svc.template_explanation(fc)
        if not wait and self.explainer.name != "fake":
            if key not in _INFLIGHT:
                _INFLIGHT[key] = asyncio.create_task(self._explain_later(fc, key, template))
            return Explanation(template, "template (pending)", list(fc.suggested))
        return await self._explain_now(fc, key, template)

    async def _explain_now(self, fc: svc.Forecast, key: str, template: str) -> Explanation:
        out = await self.explainer.explain(fc, template)
        if not out.by.startswith("template ("):  # don't pin a fallback caused by a passing model error
            _CACHE[key] = out
            while len(_CACHE) > _CACHE_SIZE:
                _CACHE.popitem(last=False)
        return out

    async def _explain_later(self, fc: svc.Forecast, key: str, template: str) -> None:
        try:
            out = await self._explain_now(fc, key, template)
            event_bus.publish(
                "treasury.explained", agent=ACTOR, summary="Explained the cash forecast",
                data={"by": out.by, "days": fc.days},
            )  # fmt: skip
        except Exception as exc:  # the template is already on screen
            log.warning("Background Treasury explanation failed: %s", exc.__class__.__name__)
        finally:
            _INFLIGHT.pop(key, None)

    async def runway(
        self, session: AsyncSession, *, days: int = svc.DEFAULT_DAYS, include_fixes: list[int] | None = None, now: datetime | None = None
    ) -> dict[str, Any]:
        now = now or clock.now()
        fc = await self.forecast(session, days=days, include_fixes=include_fixes, now=now)
        view = await svc.runway_view(session, fc, now=now)
        explanation = await self.explain(fc, wait=False)
        rank = {fid: i for i, fid in enumerate(explanation.ranked_ids)}
        cands = view["fixes"]["candidates"]
        view["fixes"]["candidates"] = sorted(cands, key=lambda c: (0 if c["follow_up_id"] in rank else 1, rank.get(c["follow_up_id"], 0)))
        view["fixes"]["suggested_ids"] = explanation.ranked_ids or view["fixes"]["suggested_ids"]
        view["fixes"]["chasing"] = {str(k): v for k, v in (await svc.gap_chase_state(session, fc, self.workspace_id)).items()}
        view["explanation"] = explanation.view()
        return view

    # ------------------------------------------------------------------ heads up (audited, once per dip)

    async def _last_call(self, session: AsyncSession) -> AuditEvent | None:
        stmt = (
            select(AuditEvent)
            .where(
                AuditEvent.workspace_id == self.workspace_id,
                AuditEvent.actor_name == ACTOR,
                AuditEvent.details_json["kind"].astext.in_(("heads_up", "all_clear")),
            )
            .order_by(AuditEvent.id.desc())
            .limit(1)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def check(
        self,
        session: AsyncSession,
        *,
        now: datetime | None = None,
        at: datetime | None = None,
        publish: bool = True,
        commit: bool = True,
    ) -> CheckResult:
        """Look at the 30-day runway; raise a Heads up for a new dip, or an All clear when it closes. Idempotent."""
        now = now or clock.now()
        try:
            fc = await self.forecast(session, now=now)
            sig = svc.heads_up_signature(fc)
            result = CheckResult(signature=sig, shortfall_sen=fc.shortfall_sen)
            last = await self._last_call(session)
            last_kind = (last.details_json or {}).get("kind") if last else None
            last_sig = (last.details_json or {}).get("signature") if last else None
            details = {
                "signature": sig, "days": fc.days, "shortfall_sen": fc.shortfall_sen, "lowest_sen": fc.low.balance_sen,
                "lowest_date": fc.low.on.isoformat(), "cash_today_sen": fc.inputs.cash.cash_sen, "buffer_sen": fc.buffer_sen,
                "cause": {"label": fc.cause.label, "date": fc.cause.on.isoformat(), "amount_sen": -fc.cause.amount_sen} if fc.cause else None,
                "suggested_follow_up_ids": fc.suggested,
            }  # fmt: skip
            if fc.below_buffer and not (last_kind == "heads_up" and last_sig == sig):
                explanation = await self.explain(fc)
                await record_step(
                    session, actor_type="agent", actor_name=ACTOR, step_title=f"Heads up: {svc.headline(fc)}",
                    summary=explanation.text, details={"kind": "heads_up", **details, "explained_by": explanation.by},
                    tier="amber", at=at, workspace_id=self.workspace_id, publish=False,
                )  # fmt: skip
                if publish:  # exactly one live event per dip (the audit step itself isn't re-broadcast)
                    queue_event(session, "treasury.heads_up", agent=ACTOR, summary=svc.headline(fc), tier="amber", data=details)
                result.raised = True
            elif not fc.below_buffer and last_kind == "heads_up":
                await record_step(
                    session, actor_type="agent", actor_name=ACTOR, step_title="All clear: cash stays above your safety buffer",
                    summary=svc.template_explanation(fc), details={"kind": "all_clear", **details}, tier="green", at=at,
                    workspace_id=self.workspace_id, publish=False,
                )  # fmt: skip
                if publish:
                    queue_event(session, "treasury.all_clear", agent=ACTOR, summary=svc.headline(fc), tier="green", data=details)
                result.cleared = True
            if commit:
                await commit_and_publish(session)
            else:
                await session.flush()
            return result
        except Exception:
            if commit:
                discard_pending(session)
                await session.rollback()
            raise

    # ------------------------------------------------------------------ "Send both reminders" (the Chaser path)

    def _chaser(self) -> Any:
        if self.chaser is None:
            from finance_agents.chaser import ChaserAgent

            self.chaser = ChaserAgent.from_settings()
        return self.chaser

    async def send_gap_reminders(
        self,
        session: AsyncSession,
        follow_up_ids: list[int] | None = None,
        *,
        now: datetime | None = None,
        days: int = svc.DEFAULT_DAYS,
        decided_via: str = "ui",
    ) -> GapSendResult:
        """For each invoice: draft a reminder if none is waiting (Chaser → Amber approval), then approve it on the
        owner's behalf — they just clicked the button — which starts the usual 8s Undo window. Commits once."""
        now = now or clock.now()
        fc = await self.forecast(session, days=days, now=now)
        ids = list(dict.fromkeys(follow_up_ids or fc.suggested))
        if not ids:
            raise svc.TreasuryError("There's nothing to chase: no overdue customer invoice can close this gap.", 409)
        for fid in ids:
            if fc.candidate(fid) is None:
                raise svc.TreasuryError(f"Follow-up {fid} isn't an open overdue customer invoice.", 422)
        chaser = self._chaser()
        sig = svc.heads_up_signature(fc)
        chosen = [fc.candidate(i) for i in ids]
        total = sum(a.amount_sen for a in chosen if a)
        result = GapSendResult()
        for fid in ids:
            item = fc.candidate(fid)
            assert item is not None
            mark = len(session.info.get(PENDING_EVENTS_KEY, []))
            try:
                async with session.begin_nested():
                    fu = await chaser_svc.get_follow_up(session, fid, self.workspace_id, lock=True)
                    if fu.send_after is not None:
                        raise chaser_svc.ChaserError("It's already going out — it's in its Undo window.", 409)
                    why = (
                        f"{svc.headline(fc)} Collecting {_ref(item)} ({svc.rm(item.amount_sen)})"
                        + (f" with {len(ids) - 1} other invoice{'s' if len(ids) > 2 else ''} ({svc.rm(total)} in all)" if len(ids) > 1 else "")
                        + (" closes the gap." if fc.below_buffer and fc.suggested_closes_gap and set(ids) >= set(fc.suggested) else ".")
                        + " You chose to send the reminder from Treasury."
                    )
                    txn = await chaser_svc.txn_of(session, fu)
                    await record_step(
                        session, actor_type="agent", actor_name=ACTOR,
                        step_title=f"Asked Chaser to collect it before {fc.cause.label.lower()}" if fc.cause and fc.below_buffer
                        else "Asked Chaser to collect it",
                        summary=why, record_code=txn.record_code if txn else None, transaction_id=txn.id if txn else None,
                        details={"kind": "gap_chase", "signature": sig, "follow_up_id": fid, "batch": ids,
                                 "shortfall_sen": fc.shortfall_sen, "amount_sen": item.amount_sen},
                        tier="amber" if fc.below_buffer else None, workspace_id=self.workspace_id,
                    )  # fmt: skip
                    if await chaser_svc.pending_approval(session, fu) is None and await chaser_svc.approval_in_state(session, fu, "failed") is None:
                        await chaser.nudge(session, fid, now=now, commit=False)  # Chaser drafts → Amber approval
                    await chaser_svc.approve_send(session, fid, now=now, decided_via=decided_via)  # → 8s Undo window
                result.sent.append(fid)
            except chaser_svc.ChaserError as exc:
                pending = session.info.get(PENDING_EVENTS_KEY, [])
                del pending[mark:]
                result.skipped.append({"follow_up_id": fid, "counterparty": item.counterparty, "reason": str(exc)})
        if result.sent:
            queue_event(
                session, "treasury.chasing", agent=ACTOR,
                summary=f"Chasing {svc.rm(sum(fc.candidate(i).amount_sen for i in result.sent))} to close the gap"  # type: ignore[union-attr]
                + (f" before {fc.cause.label.lower()}" if fc.cause and fc.below_buffer else ""),
                tier="amber", data={"follow_up_ids": result.sent, "signature": sig},
            )  # fmt: skip
        await commit_and_publish(session)
        return result
