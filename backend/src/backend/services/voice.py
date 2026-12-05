"""Voice CFO bookkeeping (Slice 5): sessions, transcripts, tool calls, confirmation cards and decisions.

No new table: a voice session is the run of ``audit_events`` that share its ``session_id`` (``details.kind`` tells
the steps apart). The append-only trail stays the single source of truth for what was said and decided:

* ``voice_session`` / ``voice_session_end`` — the call itself (provider, model, duration, token usage, cost).
* ``voice_line`` — one transcript line (the owner's words or the Voice CFO's), kept out of Agent activity.
* ``voice_tool`` — a tool call and the exact, pre-formatted result the voice model was given.
* ``voice_confirmation`` — a confirmation card for a change (nothing has changed yet).
* ``voice_decision`` — the owner's yes / not now on that card (by voice or with a click).

A card is *pending* until a ``voice_decision`` with its id exists, a newer card in the same session replaces it,
or it expires (``VOICE_CONFIRM_TTL_SECONDS``). Ordering uses the audit row ids, which only ever grow.

Guardrails enforced here (not by the model): a spoken "yes" only counts if it is the owner's **latest** line and
was said **after** the card appeared; every RM amount the Voice CFO says is checked against the tool results it
was given in this session; and "it's sent / approved / done" is flagged when no change actually ran.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.core import clock
from backend.models import AuditEvent
from backend.services.audit import queue_event, record_step

ACTOR = "Voice CFO"
YOU = "You (by voice)"

SESSION = "voice_session"
SESSION_END = "voice_session_end"
LINE = "voice_line"
TOOL = "voice_tool"
CONFIRMATION = "voice_confirmation"
DECISION = "voice_decision"
LIVE_CONNECT = "live_connect"  # the ``voice_tool`` step that records a GPT-Live call being created (once per session)

_SID = re.compile(r"^vs_[0-9a-f]{16}$")
_CID = re.compile(r"^vc_[0-9a-f]{16}$")


class VoiceError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def new_session_id() -> str:
    return "vs_" + secrets.token_hex(8)


def new_confirmation_id() -> str:
    return "vc_" + secrets.token_hex(8)


def valid_session_id(sid: str) -> bool:
    return bool(_SID.match(sid or ""))


def valid_confirmation_id(cid: str) -> bool:
    return bool(_CID.match(cid or ""))


def rm(sen: int) -> str:
    sign = "-" if sen < 0 else ""
    return f"{sign}RM {abs(sen) / 100:,.2f}"


def long_day(d: date) -> str:
    """2026-12-04 → "Friday 4 December"."""
    return f"{d:%A} {d.day} {d:%B}"


def duration_label(ms: int) -> str:
    s = max(int(ms // 1000), 0)
    return f"{s // 60}:{s % 60:02d}"


# --------------------------------------------------------------------------------------- yes / no


_NEGATIVE = re.compile(
    r"\b(no|nope|nah|don'?t|do not|can'?t|cannot|not now|not yet|cancel|stop|wait|hold on|hold off|never ?mind|later|"
    r"jangan|tak nak|tak mahu|tak payah|tidak|belum|nanti|tunggu|batal|tak|x nak)\b"
)
# A "yes" is a short, unambiguous confirmation — never a request that merely contains "approve" or "send". The
# owner's opening request ("approve the reminder to Kedai Maju") must not be mistaken for the answer to the card.
_STARTERS = frozenset(
    "yes yeah yep yup ya yaa iya ok okay okey sure confirm confirmed boleh setuju go send hantar hantarlah do proceed "
    "please pls log save teruskan betul correct alright fine can jom".split()
)
_YES_VOCAB = _STARTERS | frozenset(
    "approve approved luluskan lulus it them both all now thanks thank you may and ahead the that this one reminder "
    "reminders message messages email to him her for me tolong lagi right yes-please".split()
)


def _tokens(utterance: str) -> list[str]:
    return re.findall(r"[a-z]+", _norm(utterance))


def is_negative(utterance: str) -> bool:
    return bool(_NEGATIVE.search(_norm(utterance)))


def is_affirmative(utterance: str) -> bool:
    """An explicit, short yes (EN / BM / Manglish) with no "no" in it. Questions and requests don't count:
    "yes, send it" / "ya" / "boleh" / "you can send it" do; "approve the reminder to Kedai Maju" does not."""
    t = _norm(utterance)
    words = _tokens(t)
    if not words or t.rstrip().endswith("?") or is_negative(t) or len(words) > 7:
        return False
    extras = [w for w in words if w not in _YES_VOCAB]
    if len(extras) > 1 or not any(w in _YES_VOCAB for w in words):
        return False
    if words[0] in _STARTERS:
        return True
    if len(words) >= 3 and words[0] == "you" and words[1] in ("can", "may"):
        return True
    return len(words) <= 3  # "approve", "approve it", "send it"


def _norm(s: str) -> str:
    s = (s or "").strip().lower().replace("’", "'")
    s = re.sub(r"\b(lah|la|leh|lor|ah|meh|one)\b", " ", s)  # Manglish particles
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------------------- money mentions

_MONEY = re.compile(r"RM\s?(\d[\d,]*(?:\.\d{1,2})?)|(\d[\d,]*(?:\.\d{1,2})?)\s?(?:ringgit|RM\b)", re.IGNORECASE)


def money_mentions(text_: str) -> list[int]:
    out: list[int] = []
    for a, b in _MONEY.findall(text_ or ""):
        raw = (a or b).replace(",", "")
        whole, _, frac = raw.partition(".")
        if whole.isdigit():
            out.append(int(whole) * 100 + (int((frac + "00")[:2]) if frac else 0))
    return out


def _variants(sen: int) -> set[int]:
    return {sen, ((sen + 50) // 100) * 100, (sen // 100) * 100}


# --------------------------------------------------------------------------------------- "it's done" claims

# The Voice CFO saying a change happened ("I've sent it", "approved", "dah hantar"). Only a statement counts:
# a sentence that negates it or makes it conditional ("nothing is sent yet", "once you say yes it goes out") doesn't.
_DONE_WORDS = r"(?:sent|approved|logged|saved|remembered|done|scheduled|queued|filed|posted|undone)"
_CLAIM = re.compile(
    rf"(?:^|\b(?:i'?ve|i have|it'?s|it is|it has been|it was|they'?re|they are|they have been|that'?s|that is|"
    rf"that has been|has been|have been|was|were|all|now|just)\s+(?:been\s+)?){_DONE_WORDS}\b"
    r"|\b(?:dah|sudah|telah)\s+(?:di)?(?:hantar|lulus|luluskan|simpan|catat|batal)",
    re.IGNORECASE,
)
_NOT_YET = re.compile(
    r"n't\b|\b(?:not|nothing|no|never|until|unless|once|after|when|if|before|belum|tak|tidak|bila|kalau|lepas|selepas)\b",
    re.IGNORECASE,
)


def claims_completion(text_: str) -> bool:
    """Does the Voice CFO say (as a plain statement) that a change was made? A negation or condition *before* the
    claim ("nothing was sent", "once you say yes, it's sent") and questions don't count."""
    norm = (text_ or "").replace("’", "'")
    for sentence in re.split(r"(?<=[.!?])\s+|\s+[—–-]\s+", norm):
        s = sentence.strip()
        m = _CLAIM.search(s)
        if m and "?" not in s and not _NOT_YET.search(s[: m.start()]):
            return True
    return False


# --------------------------------------------------------------------------------------- queries


def _kind(kind: str) -> Any:
    return AuditEvent.details_json["kind"].astext == kind


def _of(sid: str) -> Any:
    return AuditEvent.details_json["session_id"].astext == sid


async def session_start(session: AsyncSession, sid: str, workspace_id: int | None = None) -> AuditEvent | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if not valid_session_id(sid):
        return None
    stmt = select(AuditEvent).where(AuditEvent.workspace_id == workspace_id, _kind(SESSION), _of(sid)).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


async def session_ended(session: AsyncSession, sid: str) -> AuditEvent | None:
    stmt = select(AuditEvent).where(_kind(SESSION_END), _of(sid)).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


async def require_session(session: AsyncSession, sid: str, *, open_: bool = True) -> AuditEvent:
    start = await session_start(session, sid)
    if start is None:
        raise VoiceError("Unknown voice session — start a new one.", 404)
    if open_ and await session_ended(session, sid) is not None:
        raise VoiceError("This voice session has ended — start a new one.", 409)
    return start


async def steps(session: AsyncSession, sid: str) -> list[AuditEvent]:
    stmt = select(AuditEvent).where(_of(sid)).order_by(AuditEvent.id)
    return list((await session.execute(stmt)).scalars())


async def latest_user_line(session: AsyncSession, sid: str) -> AuditEvent | None:
    stmt = (
        select(AuditEvent)
        .where(_kind(LINE), _of(sid), AuditEvent.details_json["role"].astext == "user")
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def live_connected(session: AsyncSession, sid: str) -> bool:
    """Has a GPT-Live call already been created for this session? (Each one is billed, so only once.)"""
    stmt = select(AuditEvent.id).where(
        _kind(TOOL), _of(sid), AuditEvent.details_json["tool"].astext == LIVE_CONNECT, AuditEvent.details_json["status"].astext == "ok"
    ).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def change_done_since_last_card(session: AsyncSession, sid: str) -> bool:
    """Did a change actually run (a ``done`` tool result: a confirmed card or an undo) since the newest card was
    shown — or anywhere in the session when there's no card? Backs the "it's done" claim check."""
    anchor = (
        await session.execute(select(func.max(AuditEvent.id)).where(_kind(CONFIRMATION), _of(sid)))
    ).scalar_one_or_none() or 0
    stmt = select(AuditEvent.id).where(
        _kind(TOOL), _of(sid), AuditEvent.details_json["status"].astext == "done", AuditEvent.id > anchor
    ).limit(1)
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def told_amounts(session: AsyncSession, sid: str) -> set[int]:
    """Every RM amount the Voice CFO was given by a tool (or showed on a card) in this session."""
    stmt = select(AuditEvent.details_json).where(_of(sid), AuditEvent.details_json["kind"].astext.in_((TOOL, CONFIRMATION)))
    allowed: set[int] = set()
    for details in (await session.execute(stmt)).scalars():
        for sen in money_mentions(_flatten(details)):
            allowed |= _variants(sen)
    return allowed


def _flatten(obj: Any) -> str:
    if isinstance(obj, dict):
        return " ".join(_flatten(v) for v in obj.values())
    if isinstance(obj, list):
        return " ".join(_flatten(v) for v in obj)
    return str(obj) if isinstance(obj, str) else ""


# --------------------------------------------------------------------------------------- writes


async def start(
    session: AsyncSession,
    *,
    sid: str,
    provider: str,
    model: str,
    voice: str | None,
    backend: dict[str, str] | None = None,
    workspace_id: int | None = None,
) -> AuditEvent:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    label = "Simulated voice session (offline)" if provider == "fake" else f"Live call · {model}"
    if provider == "telegram":
        label = "Ask Jer on Telegram"
    if backend and backend.get("model"):
        label += f" + {backend['model']}"
    ev = await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title="Voice session started",
        summary=f"{label} · English, BM or Manglish. Answers come from your books; changes wait for your yes.",
        details={"kind": SESSION, "session_id": sid, "provider": provider, "model": model, "voice": voice, "backend": backend,
                 "started_at": clock.now().isoformat()},  # fmt: skip
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(session, "voice.session", agent=ACTOR, summary="Voice session started", data={"session_id": sid, "state": "started"})
    return ev


async def end(
    session: AsyncSession,
    sid: str,
    *,
    duration_ms: int,
    usage: dict[str, Any] | None,
    cost_usd: float | None,
    workspace_id: int | None = None,
) -> AuditEvent:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    await require_session(session, sid, open_=False)
    done = await session_ended(session, sid)
    if done is not None:
        return done
    lines = [s for s in await steps(session, sid) if (s.details_json or {}).get("kind") == LINE]
    cost = f" · about US${cost_usd:.3f}" if cost_usd is not None else ""
    ev = await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=f"Voice session ended · {duration_label(duration_ms)}",
        summary=f"{len(lines)} transcript line{'s' if len(lines) != 1 else ''}{cost}.",
        details={"kind": SESSION_END, "session_id": sid, "duration_ms": duration_ms, "usage": usage, "cost_usd": cost_usd},
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(session, "voice.session", agent=ACTOR, summary="Voice session ended", data={"session_id": sid, "state": "ended"})
    return ev


async def add_line(
    session: AsyncSession,
    sid: str,
    *,
    role: str,
    text_: str,
    source: str = "speech",
    item_id: str | None = None,
    workspace_id: int | None = None,
) -> tuple[AuditEvent, list[int]]:
    """Append one transcript line. The Voice CFO's lines are checked: any RM amount it didn't get from a tool in
    this session is flagged on the line (and the step is amber), because it must never invent a number; so is a
    claim that something was sent / approved / logged when no change actually ran (``unconfirmed_claim``)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if role not in ("user", "assistant"):
        raise VoiceError("role must be 'user' or 'assistant'")
    words = text_.strip()
    if not words:
        raise VoiceError("Empty transcript line")
    unknown: list[int] = []
    unconfirmed = False
    if role == "assistant":
        allowed = await told_amounts(session, sid)
        unknown = [sen for sen in money_mentions(words) if not (_variants(sen) & allowed)]
        unconfirmed = claims_completion(words) and not await change_done_since_last_card(session, sid)
    flagged = bool(unknown) or unconfirmed
    who = ("You (Telegram)" if source == "telegram" else YOU) if role == "user" else ACTOR
    ev = await record_step(
        session,
        actor_type="human" if role == "user" else "agent",
        actor_name=who,
        step_title=("You said" if role == "user" else "Voice CFO said") + (" (typed)" if source == "typed" else ""),
        summary=words if source == "telegram" else words[:2000],
        details={"kind": LINE, "session_id": sid, "role": role, "source": source, "item_id": item_id,
                 "unverified_amounts": [rm(s) for s in unknown] or None, "unconfirmed_claim": unconfirmed or None},  # fmt: skip
        tier="amber" if flagged else None,
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(
        session, "voice.transcript", agent=who, summary=words[:120], tier="amber" if flagged else None,
        data={"session_id": sid, "role": role, "line_id": ev.id, "unverified": flagged},
    )  # fmt: skip
    return ev, unknown


async def add_tool_step(
    session: AsyncSession,
    sid: str,
    *,
    tool: str,
    title: str,
    say: str,
    status: str,
    arguments: dict[str, Any],
    output: dict[str, Any],
    call_id: str | None = None,
    record_code: str | None = None,
    transaction_id: int | None = None,
    tier: str | None = None,
    workspace_id: int | None = None,
) -> AuditEvent:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    ev = await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=title,
        summary=say[:2000],
        record_code=record_code,
        transaction_id=transaction_id,
        details={"kind": TOOL, "session_id": sid, "tool": tool, "status": status, "arguments": arguments,
                 "output": output, "call_id": call_id},  # fmt: skip
        tier=tier,
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(session, "voice.tool", agent=ACTOR, summary=title, tier=tier, data={"session_id": sid, "tool": tool, "status": status})
    return ev


@dataclass
class Confirmation:
    id: str
    session_id: str
    tool: str
    action: dict[str, Any]  # what to do on "yes" (ids, prepared draft, expense text …)
    card: dict[str, Any]
    event: AuditEvent
    expires_at: datetime
    state: str  # pending | confirmed | declined | expired | superseded | failed
    decision: AuditEvent | None = None

    @property
    def record_code(self) -> str | None:
        return self.event.record_code

    @property
    def transaction_id(self) -> int | None:
        return self.event.transaction_id

    def card_view(self) -> dict[str, Any]:
        return {**self.card, "id": self.id, "state": self.state, "expires_at": self.expires_at.isoformat()}


async def add_confirmation(
    session: AsyncSession,
    sid: str,
    *,
    tool: str,
    title: str,
    say: str,
    arguments: dict[str, Any],
    action: dict[str, Any],
    card: dict[str, Any],
    call_id: str | None = None,
    record_code: str | None = None,
    transaction_id: int | None = None,
    workspace_id: int | None = None,
) -> Confirmation:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    cid = new_confirmation_id()
    expires = clock.now() + timedelta(seconds=max(15, int(get_settings().voice_confirm_ttl_seconds)))
    ev = await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=title,
        summary=f"{say} Nothing has changed yet — it waits for your yes.",
        record_code=record_code,
        transaction_id=transaction_id,
        details={"kind": CONFIRMATION, "session_id": sid, "confirmation_id": cid, "tool": tool, "arguments": arguments,
                 "action": action, "card": card, "expires_at": expires.isoformat(), "call_id": call_id},  # fmt: skip
        tier="amber",
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(session, "voice.confirmation", agent=ACTOR, summary=title, tier="amber",
                data={"session_id": sid, "confirmation_id": cid, "tool": tool})  # fmt: skip
    return Confirmation(cid, sid, tool, action, card, ev, expires, "pending")


def _parse(ev: AuditEvent) -> tuple[str, dict[str, Any]]:
    d = ev.details_json or {}
    return str(d.get("confirmation_id")), d


async def get_confirmation(session: AsyncSession, sid: str, cid: str | None = None, *, now: datetime | None = None) -> Confirmation | None:
    """The card ``cid`` (or the session's newest card) with its current state."""
    now = now or clock.now()
    stmt = select(AuditEvent).where(_kind(CONFIRMATION), _of(sid)).order_by(AuditEvent.id.desc())
    cards = list((await session.execute(stmt)).scalars())
    if not cards:
        return None
    target = cards[0] if cid is None else next((c for c in cards if _parse(c)[0] == cid), None)
    if target is None:
        return None
    tcid, d = _parse(target)
    expires = datetime.fromisoformat(d["expires_at"])
    decision = (
        await session.execute(
            select(AuditEvent).where(_kind(DECISION), AuditEvent.details_json["confirmation_id"].astext == tcid).order_by(AuditEvent.id).limit(1)
        )
    ).scalar_one_or_none()
    if decision is not None:
        state = str((decision.details_json or {}).get("outcome") or "confirmed")
    elif target.id != cards[0].id:
        state = "superseded"
    elif now >= (expires if expires.tzinfo else expires.replace(tzinfo=timezone.utc)):
        state = "expired"
    else:
        state = "pending"
    return Confirmation(tcid, sid, str(d.get("tool")), dict(d.get("action") or {}), dict(d.get("card") or {}), target, expires, state, decision)


async def lock(session: AsyncSession, key: str) -> None:
    """Serialise "yes" for the same card (a double click + a spoken yes must not run it twice)."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": key})


async def add_decision(
    session: AsyncSession,
    conf: Confirmation,
    *,
    outcome: str,  # confirmed | declined | expired
    via: str,  # voice | click
    utterance: str | None,
    owner: str,
    workspace_id: int | None = None,
) -> AuditEvent:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    what = conf.card.get("title") or conf.tool
    if outcome == "confirmed":
        title = f"You said yes: {what}" if via == "voice" else f"You clicked {conf.card.get('confirm_label') or 'Approve'}: {what}"
        tier = "green"
    else:
        title = f"You said not now: {what}" if via == "voice" else f"You clicked Not now: {what}"
        tier = None
    if via == "telegram":
        title = f"You replied on Telegram: {what}"
    ev = await record_step(
        session,
        actor_type="human",
        actor_name=YOU if via == "voice" else owner,
        step_title=title[:200],
        summary=(f"“{utterance.strip()[:300]}”" if utterance else "On the Voice CFO card.")
        + (" Nothing was changed." if outcome != "confirmed" else ""),
        record_code=conf.record_code,
        transaction_id=conf.transaction_id,
        details={"kind": DECISION, "session_id": conf.session_id, "confirmation_id": conf.id, "tool": conf.tool,
                 "outcome": outcome, "via": via},  # fmt: skip
        tier=tier,
        workspace_id=workspace_id,
        publish=False,
    )
    queue_event(session, "voice.decision", agent=ev.actor_name, summary=title[:160], tier=tier,
                data={"session_id": conf.session_id, "confirmation_id": conf.id, "outcome": outcome})  # fmt: skip
    return ev
