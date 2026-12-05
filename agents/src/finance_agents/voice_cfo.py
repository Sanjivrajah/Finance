"""Invoice-scoped subset of SusunAI2 Voice CFO at 42699f7.

The invoice draft and confirmation methods use the pinned audit-backed
voice service. let jer supplies the fake session and customer entry points.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core import clock
from backend.models import DEFAULT_WORKSPACE_ID, Invoice
from backend.services import chaser as chaser_svc, invoices as invoices_svc, policy_store, voice as vsvc
from backend.services.audit import commit_and_publish, discard_pending
from backend.services.voice import is_affirmative, is_negative, long_day, rm

log = logging.getLogger(__name__)
TOOL_NAMES = {"create_and_send_invoice", "confirm_action", "cancel_action", "undo_last_send"}


@dataclass
class ToolResult:
    tool: str
    status: str  # ok | confirm | done | refused | error | cancelled
    say: str
    data: dict[str, Any] = field(default_factory=dict)
    card: dict[str, Any] | None = None
    ui: dict[str, Any] = field(default_factory=dict)
    title: str = ""
    record_code: str | None = None
    transaction_id: int | None = None
    tier: str | None = None
    audited: bool = False

    def output(self) -> dict[str, Any]:
        """What the voice model gets back (pre-formatted strings only)."""
        out = {"status": self.status, "say": self.say, **self.data}
        if self.card is not None:
            out["confirmation_id"] = self.card.get("id")
        return out

    def view(self) -> dict[str, Any]:
        return {"tool": self.tool, "status": self.status, "say": self.say, "output": self.output(), "card": self.card, "ui": self.ui,
                "record_code": self.record_code}  # fmt: skip

def _norm_name(s: str | None) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower())
    drop = {"sdn", "bhd", "the", "trading", "enterprise", "plt", "co"}
    return " ".join(w for w in s.split() if w not in drop)

def name_matches(query: str | None, name: str | None) -> bool:
    q, n = _norm_name(query), _norm_name(name)
    if not q or not n:
        return False
    return q in n or n in q or all(w in n.split() for w in q.split())

class FakeVoiceCFO:
    """Deterministic EN / BM / Manglish intent router: sentence → tool calls. No numbers of its own — every
    figure in the reply comes from the tools' ``say`` text."""

    HELP = ("I can tell you about cash and payroll, recent emails, what needs your OK, who owes you and what you agreed "
            "with suppliers; approve reminders or email replies; log a cash expense; or remember a fact. Try “What's our "
            "cash situation before payroll?”")  # fmt: skip

    _UNDO = re.compile(r"\b(undo|batal|tarik balik|stop (it|that|the send)|don'?t send|jangan hantar)\b")
    _SUMMARY = re.compile(r"\b(summary|briefing|how are we|how'?s (business|things)|how we doing|apa cerita|ringkasan|update me|anything i need)\b")
    _CASH = re.compile(r"\b(cash|runway|payroll|gaji|duit|tunai|buffer|baki|forecast|aliran tunai|short|money left|cukup)\b")
    _APPROVALS = re.compile(r"\b(what needs (me|my)|needs my (ok|approval)|waiting for me|approvals?|perlu (saya|kelulusan)|tunggu saya|pending)\b")
    _EMAILS = re.compile(r"\b(emails?|e-mails?|emel|inbox|peti masuk|any (new )?repl(y|ies)|did .+ repl(y|ied)|balas(an)?)\b")
    _GAP = re.compile(r"\b((send|hantar) (both|all|the) (reminders?|peringatan)|both reminders|close the gap|tutup (gap|jurang))\b")
    _APPROVE = re.compile(r"\b(approve|lulus|luluskan|send (the )?(reminder|reply|email|it|message) to|hantar (peringatan|reminder|balasan|emel))\b")
    _REMIND = re.compile(r"\b(remind|chase|kejar|ingatkan|nudge|follow up)\b")
    _EXPENSE = re.compile(r"\b(log|record|catat|rekod|i paid|paid|bayar|spent|belanja)\b")
    _INVOICE = re.compile(r"\b(invoice|bill|charge|hantar invois|buat invois)\b")
    _REMEMBER = re.compile(
        r"^\s*(?:(?:ok(?:ay)?|hey|please|tolong|let\s+jer|susun(?:\s+ai)?)[,\s]+)*(?:remember|ingat(?:kan)?|take note|note)\b[,:]?\s*"
        r"(?:that\s+|bahawa\s+)?(?P<fact>.+)$",
        re.IGNORECASE,
    )
    _KNOWLEDGE = re.compile(
        r"\b(company knowledge|(?:my|our) knowledge|terms?|syarat|agreed|agreement|perjanjian|price list|harga|sop|procedure|prosedur|contact|hubungi|"
        r"credit[- ]notes?|outlets?|cawangan|what do we sell|opening hours|waktu buka|receipts? within|48 ?h(ours)?|"
        r"who (do|should) (we|i) (email|call|contact)|when (does|do|will) .+ pay|bila .+ bayar|"
        r"what (do|does) (you|we|let jer|susun ai) know about|what did we agree)\b"
    )

    def plan(self, text: str, *, names: list[str], pending: bool) -> list[tuple[str, dict[str, Any]]]:
        t = " ".join(text.lower().replace("’", "'").split())
        if pending and not self._UNDO.search(t):
            if is_negative(t):
                return [("cancel_action", {})]
            if is_affirmative(t) and not (self._CASH.search(t) or self._SUMMARY.search(t) or self._EMAILS.search(t)):
                return [("confirm_action", {})]
        if self._UNDO.search(t):
            return [("undo_last_send", {})]
        who = self._name(text, names)
        remember = self._REMEMBER.match(text.strip())
        if remember and len(remember.group("fact").strip()) >= 3:
            return [("remember_fact", {"subject": who or "", "statement": remember.group("fact").strip()})]
        calls: list[tuple[str, dict[str, Any]]] = []
        if self._KNOWLEDGE.search(t) and not (self._APPROVE.search(t) or self._REMIND.search(t)):
            calls.append(("search_company_knowledge", {"query": text.strip()}))
        money = re.search(r"(?:rm|myr)\s?(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s?(?:ringgit|rm\b)", t)
        if self._SUMMARY.search(t):
            calls.append(("get_summary", {}))
        if self._CASH.search(t) and not (money and self._EXPENSE.search(t)):
            calls.append(("get_cash_runway", {}))
        if self._APPROVALS.search(t) and not self._APPROVE.search(t):
            calls.append(("list_approvals", {"filter": "all"}))
        is_invoice = bool(money and self._INVOICE.search(t) and not self._EXPENSE.search(t))
        if self._EMAILS.search(t) and not self._APPROVE.search(t) and not is_invoice:
            calls.append(("check_emails", {"counterparty": who} if who else {}))
        if self._GAP.search(t):
            calls.append(("send_gap_reminders", {}))
        elif self._APPROVE.search(t) and who:
            calls.append(("approve_and_send", {"counterparty": who}))
        elif self._REMIND.search(t) and who:
            calls.append(("stage_chaser_reminder", {"counterparty": who}))
        elif is_invoice:
            calls.append(("create_and_send_invoice", self._invoice(text, names, money.group(1) or money.group(2))))
        elif money and self._EXPENSE.search(t):
            calls.append(("log_cash_expense", self._expense(text, money.group(1) or money.group(2))))
        return calls

    @staticmethod
    def _name(text: str, names: list[str]) -> str | None:
        low = f" {_norm_name(text)} "
        for n in sorted(names, key=len, reverse=True):
            if _norm_name(n) and f" {_norm_name(n)} " in low:
                return n
        return None

    @staticmethod
    def _expense(text: str, amount: str) -> dict[str, Any]:
        from susunai_agents.extraction import parse_counterparty

        paid_to = parse_counterparty(text) or ""
        m = re.search(r"\b(?:for|untuk|beli)\s+(.+?)(?:\s+(?:at|kat|dekat|from|dari|to|kepada|yesterday|semalam|today|hari ini)\b|[.,!]|$)", text, re.I)
        what = m.group(1).strip() if m else None
        if what and re.search(r"\d", what):
            what = None
        when = "yesterday" if re.search(r"\b(yesterday|semalam|smlm)\b", text, re.I) else "today"
        return {"amount_rm": amount.replace(",", ""), "paid_to": paid_to or "Cash expense", "what": what, "when": when}

    @staticmethod
    def _invoice(text: str, names: list[str], amount: str) -> dict[str, Any]:
        from decimal import Decimal

        who = FakeVoiceCFO._name(text, names)
        if not who:
            m_who = re.search(r"\b(?:invoice|bill|charge|invois)\s+([A-Z][A-Za-z0-9 &'.-]{1,40}?)\s+(?:rm|myr|\d)", text, re.I)
            who = m_who.group(1).strip(" .,") if m_who else "Customer"
        sen = int((Decimal(amount.replace(",", "")) * Decimal("100")).quantize(Decimal("1")))
        cleaned_for_desc = re.sub(r",?\s*\b(?:email|e-?mail|to)\s+[\w.+-]+@[\w-]+\.[\w.-]+", "", text, flags=re.I)
        m_desc = re.search(r"\b(?:for|untuk)\s+(.+?)(?:\s*,?\s*\b(?:due|net|tempoh)\b|[.!]|$)", cleaned_for_desc, re.I)
        desc = m_desc.group(1).strip(" .,") if m_desc else "Goods / Services"
        m_due = re.search(r"\b(?:due\s+in|net|tempoh)\s+(\d+)\s*(?:days?|hari)?\b", text, re.I)
        out: dict[str, Any] = {
            "customer_name": who,
            "items": [{"description": desc, "qty": 1, "unit_price_sen": sen}],
        }
        if m_due:
            out["due_in_days"] = int(m_due.group(1))
        m_email = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
        if m_email:
            out["customer_email"] = m_email.group(0)
        return out


@dataclass
class VoiceCFO:
    workspace_id: int = DEFAULT_WORKSPACE_ID
    brain: FakeVoiceCFO = field(default_factory=FakeVoiceCFO)

    async def known_names(self, session: AsyncSession) -> list[str]:
        customers = await invoices_svc.suggest_customers(session, workspace_id=self.workspace_id)
        return [customer["name"] for customer in customers]

    async def start_session(self, session: AsyncSession, *, now: datetime | None = None) -> dict[str, Any]:
        sid = vsvc.new_session_id()
        provider, model = "fake", "fake-voice-cfo"
        await vsvc.start(session, sid=sid, provider=provider, model=model, voice=None,
                         workspace_id=self.workspace_id)
        await commit_and_publish(session)
        return {"session_id": sid, "provider": provider, "model": model}

    @classmethod
    def from_settings(cls) -> VoiceCFO:
        return cls()

    async def _owner(self, session: AsyncSession) -> str:
        ws = await policy_store.get_workspace(session, self.workspace_id)
        return ws.owner_name if ws else "Chuan Zhe"

    async def _t_create_and_send_invoice(self, session: AsyncSession, sid: str, args: dict[str, Any], *, now: datetime, call_id: str | None = None) -> ToolResult:
        customer_name = re.sub(r"\s+", " ", str(args.get("customer_name") or "")).strip(" .,")[:200]
        customer_email = str(args.get("customer_email") or "").strip()
        raw_items = list(args.get("items") or [])
        due_in_days = args.get("due_in_days")
        if not customer_name:
            return ToolResult("create_and_send_invoice", "error", "Who should I invoice? Tell me the customer name.", title="Asked who to invoice")
        if not raw_items:
            return ToolResult("create_and_send_invoice", "error", f"What is this invoice for {customer_name} for, and how much?", title="Asked for invoice items")
        if not customer_email:
            matches = await invoices_svc.suggest_customers(session, q=customer_name, workspace_id=self.workspace_id)
            exact = next((m for m in matches if m["name"].lower() == customer_name.lower() and m["email"]), None)
            if exact is None:
                exact = next((m for m in matches if name_matches(customer_name, m["name"]) and m["email"]), None)
            if exact:
                customer_name = exact["name"]
                customer_email = exact["email"]
        if not customer_email or "@" not in customer_email:
            return ToolResult(
                "create_and_send_invoice",
                "error",
                f"I don't have an email address for {customer_name} yet. Tell me their email, or create it in Inbox → + New invoice.",
                title=f"Missing email for {customer_name}",
            )

        payload: dict[str, Any] = {
            "customer_name": customer_name,
            "customer_email": customer_email,
            "line_items": raw_items,
        }
        if due_in_days is not None:
            payload["terms_days"] = max(0, int(due_in_days))

        inv = await invoices_svc.create_invoice(
            session, payload, created_via="voice", workspace_id=self.workspace_id, now=now, commit=False
        )
        items_summary = ", ".join(str(i.get("description") or "") for i in (inv.line_items_json or [])[:3])
        if len(inv.line_items_json or []) > 3:
            items_summary += f" (+{len(inv.line_items_json) - 3} more)"
        card = {
            "kind": "invoice",
            "badge": "Waits for your yes",
            "tone": "amber",
            "title": f"Send invoice {inv.invoice_number}",
            "subtitle": f"To {inv.customer_name} · {inv.customer_email}",
            "amount_sen": int(inv.total_sen),
            "amount": rm(int(inv.total_sen)),
            "lines": [
                {"label": "Items", "value": items_summary or "—"},
                {"label": "Due", "value": f"{inv.due_date.day} {inv.due_date:%b %Y}"},
                {"label": "To", "value": inv.customer_email},
            ],
            "note": f"Sends {inv.invoice_number}.pdf with DuitNow QR after an {chaser_svc.undo_seconds()}-second Undo window, and posts to your Ledger.",
            "confirm_label": "Approve & send",
            "decline_label": "Not now",
            "say_hint": "or just say “yes, send it”",
            "approval_id": None,
            "follow_up_ids": [],
        }
        say = (
            f"Prepared invoice {inv.invoice_number} for {inv.customer_name}, {rm(int(inv.total_sen))}, "
            f"due {long_day(inv.due_date)}, to {inv.customer_email}. Say “yes, send it” or tap Approve & send."
        )
        conf = await vsvc.add_confirmation(
            session,
            sid,
            tool="create_and_send_invoice",
            title=f"Prepared invoice {inv.invoice_number} for {inv.customer_name} ({rm(int(inv.total_sen))})",
            say=say,
            arguments=args,
            action={"type": "send_invoice", "invoice_id": inv.id, "invoice_number": inv.invoice_number},
            card=card,
            call_id=call_id,
            workspace_id=self.workspace_id,
        )
        return ToolResult(
            "create_and_send_invoice",
            "confirm",
            say,
            {"invoice_id": inv.id, "invoice_number": inv.invoice_number, "total": rm(int(inv.total_sen)), "to": inv.customer_email},
            card=conf.card_view(),
            audited=True,
        )

    async def _t_confirm_action(self, session: AsyncSession, sid: str, args: dict[str, Any], *, now: datetime, **_: Any) -> ToolResult:
        return await self._confirm(session, sid, (args.get("confirmation_id") or None), now=now, via="voice")

    async def _t_cancel_action(self, session: AsyncSession, sid: str, args: dict[str, Any], *, now: datetime, **_: Any) -> ToolResult:
        return await self._cancel(session, sid, (args.get("confirmation_id") or None), now=now, via="voice")

    async def _card(self, session: AsyncSession, sid: str, cid: str | None, now: datetime, via: str) -> vsvc.Confirmation | None:
        conf = await vsvc.get_confirmation(session, sid, cid, now=now)
        if conf is None and cid is not None and via == "voice":  # the model may garble the id: use the open card
            conf = await vsvc.get_confirmation(session, sid, None, now=now)
        return conf

    async def _confirm(self, session: AsyncSession, sid: str, cid: str | None, *, now: datetime, via: str) -> ToolResult:
        conf = await self._card(session, sid, cid, now, via)
        if conf is None:
            return ToolResult("confirm_action", "error", "There's nothing waiting for a yes right now.", title="Nothing to confirm")
        await vsvc.lock(session, conf.id)
        conf = await vsvc.get_confirmation(session, sid, conf.id, now=now)
        assert conf is not None
        if conf.state != "pending":
            return ToolResult("confirm_action", "error", self._STATE_SAY.get(conf.state, "That card isn't open."), {"card_state": conf.state},
                              card=conf.card_view(), title=f"Didn't confirm: card {conf.state}", record_code=conf.record_code)  # fmt: skip
        utterance = None
        if via == "voice":
            line = await vsvc.latest_user_line(session, sid)
            if line is None or line.id < conf.event.id or not is_affirmative(line.summary or ""):
                heard = f" I heard “{(line.summary or '')[:80]}”." if line is not None and line.id > conf.event.id else ""
                return ToolResult(
                    "confirm_action", "refused",
                    f"I need a clear yes from you first.{heard} Say “{conf.card.get('say_hint', 'yes').split('“')[-1].rstrip('”')}” or tap "
                    f"{conf.card.get('confirm_label', 'Approve')}.",
                    {"card_state": "pending"}, card=conf.card_view(), title="Didn't confirm: no clear yes from you",
                    record_code=conf.record_code, transaction_id=conf.transaction_id, tier="amber",
                )  # fmt: skip
            utterance = line.summary
        owner = await self._owner(session)
        await vsvc.add_decision(session, conf, outcome="confirmed", via=via, utterance=utterance, owner=owner, workspace_id=self.workspace_id)
        await commit_and_publish(session)  # the card is closed before anything runs: a second "yes" can't run it twice
        return await self._execute(session, sid, conf, now=now, via=via)

    async def _cancel(self, session: AsyncSession, sid: str, cid: str | None, *, now: datetime, via: str) -> ToolResult:
        conf = await self._card(session, sid, cid, now, via)
        if conf is None or conf.state != "pending":
            return ToolResult("cancel_action", "ok", "OK — nothing is waiting, so nothing changed.", title="Nothing to cancel")
        await vsvc.lock(session, conf.id)
        fresh = await vsvc.get_confirmation(session, sid, conf.id, now=now)
        if fresh is None or fresh.state != "pending":
            state = fresh.state if fresh else "missing"
            return ToolResult("cancel_action", "error", self._STATE_SAY.get(state, "That card isn't open."), title=f"Didn't cancel: card {state}")
        line = await vsvc.latest_user_line(session, sid) if via == "voice" else None
        owner = await self._owner(session)
        await vsvc.add_decision(session, conf, outcome="declined", via=via, utterance=line.summary if line else None, owner=owner,
                                workspace_id=self.workspace_id)  # fmt: skip
        closed = await vsvc.get_confirmation(session, sid, conf.id, now=now)
        what = "It stays in Needs your OK." if conf.action.get("type") == "approve" else ""
        return ToolResult("cancel_action", "cancelled", f"OK, not now — nothing was changed. {what}".strip(), card=closed.card_view() if closed else None,
                          title="Closed the card: not now", record_code=conf.record_code, transaction_id=conf.transaction_id,
                          audited=True)  # fmt: skip

    async def turn(self, session: AsyncSession, sid: str, text: str, *, now: datetime | None = None) -> dict[str, Any]:
        """One typed (or transcribed) turn handled by :class:`FakeVoiceCFO`: same tools, same audit, no model."""
        now = now or clock.now()
        await vsvc.require_session(session, sid)
        await vsvc.add_line(session, sid, role="user", text_=text, source="typed", workspace_id=self.workspace_id)
        await commit_and_publish(session)
        open_card = await vsvc.get_confirmation(session, sid, None, now=now)
        calls = self.brain.plan(text, names=await self.known_names(session), pending=bool(open_card and open_card.state == "pending"))
        results = [await self.call(session, sid, name, args, now=now) for name, args in calls]
        reply = " ".join(r.say for r in results) or FakeVoiceCFO.HELP
        _ev, unknown = await vsvc.add_line(session, sid, role="assistant", text_=reply, source="fake", workspace_id=self.workspace_id)
        await commit_and_publish(session)
        cards = [r.card for r in results if r.card]
        return {"reply": reply, "results": [r.view() for r in results], "card": cards[-1] if cards else None,
                "unverified_amounts": [rm(s) for s in unknown]}  # fmt: skip

    _STATE_SAY = {
        "confirmed": "That's already done.",
        "declined": "You said not now to that one — ask me again if you've changed your mind.",
        "expired": "That card expired before you answered, so nothing changed. Ask me again.",
        "superseded": "That card was replaced by a newer one.",
        "failed": "That one couldn't be finished — ask me again.",
    }

    async def call(
        self,
        session: AsyncSession,
        sid: str,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        now: datetime | None = None,
        call_id: str | None = None,
    ) -> ToolResult:
        """Run one tool for the voice model, audit it, commit and return the pre-formatted result."""
        now = now or clock.now()
        await vsvc.require_session(session, sid)
        args = dict(arguments or {})
        handler = getattr(self, f"_t_{name}", None) if name in TOOL_NAMES else None
        if handler is None:
            result = ToolResult(name, "error", f"I don't have a tool called {name}.", title=f"Unknown tool {name}")
        else:
            try:
                result = await handler(session, sid, args, now=now, call_id=call_id)
            except (vsvc.VoiceError, invoices_svc.InvoiceError) as exc:  # fmt: skip
                discard_pending(session)
                await session.rollback()
                result = ToolResult(name, "error", str(exc), title=f"Couldn't run {name.replace('_', ' ')}", tier="amber")
            except Exception as exc:  # never let one tool take the call down
                log.exception("Voice tool %s failed", name)
                discard_pending(session)
                await session.rollback()
                result = ToolResult(name, "error", f"Something went wrong ({exc.__class__.__name__}). Nothing was changed.",
                                    title=f"Couldn't run {name.replace('_', ' ')}", tier="amber")  # fmt: skip
        if not result.audited:
            await vsvc.add_tool_step(
                session, sid, tool=name, title=result.title or name, say=result.say, status=result.status, arguments=args,
                output=result.output(), call_id=call_id, record_code=result.record_code, transaction_id=result.transaction_id,
                tier=result.tier, workspace_id=self.workspace_id,
            )  # fmt: skip
        await commit_and_publish(session)
        return result

    async def click(self, session: AsyncSession, sid: str, cid: str, decision: str, *, now: datetime | None = None) -> ToolResult:
        """The owner clicked Approve & send / Not now on the card (an explicit decision — no spoken yes needed)."""
        now = now or clock.now()
        await vsvc.require_session(session, sid)
        if not vsvc.valid_confirmation_id(cid):
            raise vsvc.VoiceError("Unknown confirmation card", 404)
        tool = "confirm_action" if decision == "confirm" else "cancel_action"
        try:
            if decision == "confirm":
                result = await self._confirm(session, sid, cid, now=now, via="click")
            else:
                result = await self._cancel(session, sid, cid, now=now, via="click")
        except (vsvc.VoiceError, invoices_svc.InvoiceError) as exc:
            discard_pending(session)
            await session.rollback()
            result = ToolResult(tool, "error", str(exc), title="Couldn't finish it", tier="amber")
        if not result.audited:
            await vsvc.add_tool_step(
                session, sid, tool=tool, title=result.title or tool, say=result.say, status=result.status,
                arguments={"confirmation_id": cid, "via": "click"}, output=result.output(), tier=result.tier,
                workspace_id=self.workspace_id,
            )  # fmt: skip
        await commit_and_publish(session)
        return result

    async def _t_undo_last_send(self, session: AsyncSession, sid: str, args: dict[str, Any], *, now: datetime, **_: Any) -> ToolResult:
        inv_stmt = select(Invoice).where(Invoice.workspace_id == self.workspace_id, Invoice.status == "scheduled", Invoice.send_after.is_not(None)).order_by(Invoice.id)
        waiting_inv = [inv for inv in (await session.execute(inv_stmt)).scalars() if invoices_svc._aware(inv.send_after) > now]  # type: ignore[operator]
        if not waiting_inv:
            return ToolResult("undo_last_send", "error", "Nothing is in its undo window right now — it may have gone out already.",
                              title="Nothing to undo")  # fmt: skip
        undone_inv: list[Invoice] = []
        for inv in waiting_inv:
            try:
                async with session.begin_nested():
                    await invoices_svc.undo_send_invoice(session, inv.id, now=now, workspace_id=self.workspace_id)
                undone_inv.append(inv)
            except invoices_svc.InvoiceError:
                continue
        if not undone_inv:
            return ToolResult("undo_last_send", "error", "Too late — it's already being sent.", title="Too late to undo")
        labels = " and ".join(f"{inv.invoice_number} to {inv.customer_name}" for inv in undone_inv)
        return ToolResult(
            "undo_last_send",
            "done",
            f"Undone — invoice {labels} didn't go out. It stays as a draft.",
            {"undone_invoices": [inv.invoice_number for inv in undone_inv]},
            ui={"undone_invoices": [inv.id for inv in undone_inv]},
            title=f"Undid invoice send by voice: {labels}",
            tier="amber",
        )

    async def _execute(self, session: AsyncSession, sid: str, conf: vsvc.Confirmation, *, now: datetime, via: str) -> ToolResult:
        decided_via = "voice" if via == "voice" else "ui"
        a = conf.action
        kind = a.get("type")
        ui: dict[str, Any] = {}
        data: dict[str, Any] = {}
        code, txn_id = conf.record_code, conf.transaction_id
        try:
            if kind == "send_invoice":
                res = await invoices_svc.schedule_send_invoice(
                    session, int(a["invoice_id"]), decided_via=decided_via, now=now, workspace_id=self.workspace_id
                )
                inv_view = res["invoice"]
                say = (
                    f"Done — invoice {inv_view['invoice_number']} to {inv_view['customer_name']} goes out in "
                    f"{res['undo_seconds']} seconds. Say “undo” if you change your mind."
                )
                title = f"Scheduled invoice by {'voice' if via == 'voice' else 'click'}: {inv_view['invoice_number']}"
                data["invoice"] = inv_view
                ui["pending_invoice_send"] = inv_view
                ui["open"] = {"screen": "inbox", "id": None}
            else:
                raise invoices_svc.InvoiceError("I don't know how to do that one.")
        except invoices_svc.InvoiceError as exc:
            discard_pending(session)
            await session.rollback()
            return ToolResult("confirm_action", "error", f"I couldn't finish it: {exc}", {"action": conf.tool}, title="Couldn't finish it", record_code=code,
                              transaction_id=txn_id, tier="amber", card={**conf.card_view(), "state": "failed"})  # fmt: skip
        data["record_code"] = code
        data["action"] = conf.tool
        done_card = {**conf.card_view(), "state": "confirmed"}
        return ToolResult("confirm_action", "done", say, data, card=done_card, ui=ui, title=title, record_code=code, transaction_id=txn_id, tier="green")
