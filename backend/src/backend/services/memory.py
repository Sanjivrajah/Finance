"""Company Brain memory service (Slice 6a): what let jer has learned about the business.

A memory is one statement about a subject (a supplier, a staff member, the whole workspace), with a machine
value and the audit events that support or contradict it (``memory_evidence``).

Lifecycle::

    owner decision (audit_events, actor_type='human')
        → Learner signal → apply_signal()  → proposed (1 of N) → active (N of N) → used by agents
        → a different owner decision on the same subject → contradiction → archived ("unlearned")
    owner says "Forget"  → archived;  owner adds a fact → active at once (source='owner')

Hard rule: memories never feed ``PolicyFacts`` (amount, confidence) or the tier. See
``specs/06-company-brain.md`` §2.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.config import get_settings
from backend.core import clock
from backend.core.embeddings import Embedder, embed_one, get_embedder
from backend.models import AuditEvent, Memory, MemoryEvidence
from backend.services.audit import queue_event, record_step

ACTOR = "Learner"
SCOPES = ("workspace", "counterparty", "person", "category")
KINDS = ("category", "alias", "extraction_hint", "language", "style", "preference", "fact")
# One value per subject: a new value for the same subject contradicts the old one.
EXCLUSIVE_KINDS = frozenset({"category", "alias", "extraction_hint", "language"})
KIND_LABELS = {
    "category": "Category",
    "alias": "Same supplier",
    "extraction_hint": "Reading hint",
    "language": "Language",
    "style": "Writing style",
    "preference": "Preference",
    "fact": "Fact",
}

_SLUG = re.compile(r"[^a-z0-9]+")


class BrainError(ValueError):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def slug(label: str | None) -> str:
    return _SLUG.sub("-", (label or "").lower()).strip("-")[:120]


def subject_key(scope: str, label: str | None = None) -> str:
    return "workspace" if scope == "workspace" else f"{scope}:{slug(label)}"


def _norm_value(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split()).lower()
    if isinstance(value, dict):
        return {k: _norm_value(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_norm_value(v) for v in value]
    return value


def value_hash(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(_norm_value(value), sort_keys=True, default=str).encode()).hexdigest()


def required_evidence(kind: str, source: str = "learned") -> int | None:
    """Owner decisions needed before a learned memory is used. ``None`` = only when the owner confirms it."""
    if source in ("owner", "seed"):
        return 1
    if kind in ("alias", "language", "fact"):
        return 1  # the owner typed it themselves — one decision is explicit enough
    if kind == "preference":
        return None  # a free-text rejection reason may be one-off: proposed until the owner confirms it
    return max(1, int(get_settings().memory_min_evidence))


# --------------------------------------------------------------------------------------------------- signals


@dataclass
class Signal:
    """One owner decision that supports a value for a subject (built by the Learner's distillers)."""

    scope: str
    label: str
    kind: str
    value: dict[str, Any]
    statement: str
    audit_event_id: int
    record_code: str | None = None
    transaction_id: int | None = None
    distiller: str = ""


@dataclass
class SignalResult:
    memory: Memory
    change: str  # created | activated | reinforced | revived | duplicate | noted
    unlearned: list[Memory] = field(default_factory=list)


async def _find(session: AsyncSession, workspace_id: int, key: str, kind: str, vhash: str) -> Memory | None:
    stmt = select(Memory).where(
        Memory.workspace_id == workspace_id, Memory.subject_key == key, Memory.kind == kind, Memory.value_hash == vhash
    )
    return (await session.execute(stmt.with_for_update())).scalar_one_or_none()


async def _add_evidence(session: AsyncSession, memory: Memory, event_id: int, signal: str, record_code: str | None) -> bool:
    stmt = (
        pg_insert(MemoryEvidence)
        .values(memory_id=memory.id, audit_event_id=event_id, signal=signal, record_code=record_code)
        .on_conflict_do_nothing(constraint="uq_memory_evidence_memory_event")
        .returning(MemoryEvidence.id)
    )
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def _codes(session: AsyncSession, memory_id: int, signal: str = "supports") -> list[str]:
    stmt = (
        select(MemoryEvidence.record_code)
        .where(MemoryEvidence.memory_id == memory_id, MemoryEvidence.signal == signal, MemoryEvidence.record_code.is_not(None))
        .order_by(MemoryEvidence.id)
    )
    return [c for c in (await session.execute(stmt)).scalars() if c]


def _now(at: datetime | None) -> datetime:
    return at or clock.now()


async def _step(
    session: AsyncSession,
    *,
    title: str,
    summary: str,
    memory: Memory,
    record_code: str | None,
    transaction_id: int | None,
    at: datetime | None,
    publish: bool,
    extra: dict[str, Any] | None = None,
) -> None:
    await record_step(
        session,
        actor_type="agent",
        actor_name=ACTOR,
        step_title=title,
        summary=summary,
        record_code=record_code,
        transaction_id=transaction_id,
        details={"kind": "memory", "memory_id": memory.id, "memory_kind": memory.kind, "status": memory.status, **(extra or {})},
        at=at,
        workspace_id=memory.workspace_id,
        publish=publish,
    )
    if publish:
        queue_event(
            session,
            "brain.learned" if memory.status == "active" else "brain.memory_updated",
            agent=ACTOR,
            summary=f"{title}: {memory.statement}",
            data={"memory_id": memory.id, "status": memory.status, "record_code": record_code},
        )


async def apply_signal(
    session: AsyncSession,
    sig: Signal,
    *,
    at: datetime | None = None,
    publish: bool = True,
    workspace_id: int | None = None,
    embedder: Embedder | None = None,
) -> SignalResult:
    """Record one supporting owner decision. Idempotent per (memory, audit event)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    key = subject_key(sig.scope, sig.label)
    vhash = value_hash(sig.value)
    when = _now(at)
    mem = await _find(session, workspace_id, key, sig.kind, vhash)
    created = mem is None
    if mem is None:
        vector, model = await embed_one(f"{sig.label}: {sig.statement}", embedder)
        mem = Memory(
            workspace_id=workspace_id,
            scope=sig.scope,
            subject_key=key,
            subject_label=sig.label[:200],
            kind=sig.kind,
            statement=sig.statement[:300],
            value_json=sig.value,
            value_hash=vhash,
            status="proposed",
            source="learned",
            evidence_count=0,
            contradiction_count=0,
            embedding=vector,
            embedding_model=model,
            use_count=0,
            created_by=ACTOR,
            created_at=when,
            updated_at=when,
        )
        session.add(mem)
        await session.flush()

    if not await _add_evidence(session, mem, sig.audit_event_id, "supports", sig.record_code):
        return SignalResult(memory=mem, change="duplicate")

    revived = mem.status == "archived"
    if revived:  # forgotten / unlearned earlier: start counting again from this decision
        mem.evidence_count, mem.contradiction_count = 0, 0
        mem.status = "proposed"
    mem.evidence_count += 1
    mem.updated_at = when
    need = required_evidence(mem.kind, mem.source)
    was_active = mem.status == "active"
    if not was_active and need is not None and mem.evidence_count - mem.contradiction_count >= need:
        mem.status = "active"
    await session.flush()

    unlearned: list[Memory] = []
    if mem.kind in EXCLUSIVE_KINDS:
        rivals = (
            await session.execute(
                select(Memory).where(
                    Memory.workspace_id == workspace_id,
                    Memory.subject_key == key,
                    Memory.kind == mem.kind,
                    Memory.id != mem.id,
                    Memory.status != "archived",
                ).with_for_update()
            )
        ).scalars()
        for rival in rivals:
            if not await _add_evidence(session, rival, sig.audit_event_id, "contradicts", sig.record_code):
                continue
            rival.contradiction_count += 1
            rival.updated_at = when
            if rival.contradiction_count >= rival.evidence_count:
                rival.status = "archived"
                unlearned.append(rival)
        await session.flush()

    common = {"record_code": sig.record_code, "transaction_id": sig.transaction_id, "at": at, "publish": publish}
    codes = await _codes(session, mem.id)
    times = f"{mem.evidence_count} time{'s' if mem.evidence_count != 1 else ''}"
    if mem.status == "active" and not was_active:
        change = "activated"
        why = (
            "You did it yourself, so let jer will do the same from now on."
            if (need or 0) <= 1
            else f"You did this {times} ({', '.join(codes)}), so let jer will do it from now on."
        )
        await _step(session, title="Learned something new", summary=f"{mem.statement} {why}", memory=mem,
                    extra={"evidence": codes}, **common)  # fmt: skip
    elif mem.status == "active":
        change = "reinforced"
        await _step(session, title="Confirmed what it knew", summary=f"{mem.statement} Confirmed {times}.", memory=mem,
                    extra={"evidence": codes}, **common)  # fmt: skip
    else:
        change = "revived" if revived else ("created" if created else "noted")
        if need is None:
            tail = "Confirm it under Knowledge if let jer should remember it."
        else:
            tail = f"Seen {mem.evidence_count} of {need} times — let jer starts using it after {need}."
        await _step(session, title="Started learning", summary=f"{mem.statement} {tail}", memory=mem,
                    extra={"evidence": codes}, **common)  # fmt: skip
    for rival in unlearned:
        await _step(
            session,
            title="Unlearned something",
            summary=f"{rival.statement} You chose differently, so let jer stopped using it.",
            memory=rival,
            extra={"replaced_by": mem.id},
            **common,
        )
    return SignalResult(memory=mem, change=change, unlearned=unlearned)


# --------------------------------------------------------------------------------------------------- recall


async def recall(
    session: AsyncSession,
    subject_keys: list[str],
    *,
    kinds: tuple[str, ...] | None = None,
    statuses: tuple[str, ...] = ("active",),
    workspace_id: int | None = None,
) -> list[Memory]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if not subject_keys:
        return []
    stmt = select(Memory).where(
        Memory.workspace_id == workspace_id, Memory.subject_key.in_(subject_keys), Memory.status.in_(statuses)
    )
    if kinds:
        stmt = stmt.where(Memory.kind.in_(kinds))
    rows = list((await session.execute(stmt)).scalars())
    rows.sort(key=lambda m: (-(m.evidence_count - m.contradiction_count), -m.id))
    return rows


async def best(session: AsyncSession, key: str, kind: str, workspace_id: int | None = None) -> Memory | None:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    found = await recall(session, [key], kinds=(kind,), workspace_id=workspace_id)
    return found[0] if found else None


async def top(session: AsyncSession, kinds: tuple[str, ...], *, limit: int = 12, workspace_id: int | None = None) -> list[Memory]:
    """The best-supported active memories of these kinds across every subject (prompt hints before a subject is known)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = (
        select(Memory)
        .where(Memory.workspace_id == workspace_id, Memory.status == "active", Memory.kind.in_(kinds))
        .order_by((Memory.evidence_count - Memory.contradiction_count).desc(), Memory.id.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars())


async def search(
    session: AsyncSession,
    query: str,
    *,
    k: int = 5,
    statuses: tuple[str, ...] = ("active",),
    scopes: tuple[str, ...] | None = None,
    workspace_id: int | None = None,
    embedder: Embedder | None = None,
) -> list[tuple[Memory, float]]:
    """Memories closest in meaning to ``query`` (cosine similarity, 1.0 = identical). Only vectors from the same
    embedding model are compared: another model's vectors are noise (run ``python -m backend.kb_reindex``)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    vector, model = await embed_one(query, embedder or get_embedder())
    if vector is None:
        return []
    distance = Memory.embedding.cosine_distance(vector)
    stmt = (
        select(Memory, distance.label("d"))
        .where(Memory.workspace_id == workspace_id, Memory.status.in_(statuses), Memory.embedding.is_not(None),
               Memory.embedding_model == model)  # fmt: skip
        .order_by("d")
        .limit(k)
    )
    if scopes:
        stmt = stmt.where(Memory.scope.in_(scopes))
    return [(m, round(1.0 - float(d), 4)) for m, d in (await session.execute(stmt)).all()]


async def reembed(
    session: AsyncSession, *, everything: bool = False, embedder: Embedder | None = None, workspace_id: int | None = None
) -> dict[str, Any]:
    """Re-embed memories after switching ``EMBEDDING_PROVIDER`` / model (archived ones have no vector to keep).
    Only memories embedded by another model (or not at all) are rebuilt, unless ``everything``."""
    emb = embedder or get_embedder()
    stmt = select(Memory).where(Memory.status != "archived")
    if workspace_id is not None:
        stmt = stmt.where(Memory.workspace_id == workspace_id)
    if not everything:
        stmt = stmt.where(or_(Memory.embedding.is_(None), Memory.embedding_model.is_distinct_from(emb.model)))
    mems = list((await session.execute(stmt.order_by(Memory.id))).scalars())
    if mems:
        vectors = await emb.embed([f"{m.subject_label}: {m.statement}" for m in mems])
        for m, vec in zip(mems, vectors, strict=True):
            m.embedding, m.embedding_model = vec, emb.model
        await session.flush()
    return {"memories": [m.id for m in mems], "model": emb.model}


async def mark_used(
    session: AsyncSession,
    memories: list[Memory],
    *,
    purpose: str,
    actor: str,
    record_code: str | None = None,
    transaction_id: int | None = None,
    at: datetime | None = None,
    publish: bool = True,
) -> None:
    """Count the use and put it on the record's audit trail ("Used what let jer knows")."""
    if not memories:
        return
    when = _now(at)
    for m in memories:
        m.use_count = (m.use_count or 0) + 1
        m.last_used_at = when
    await session.flush()
    await record_step(
        session,
        actor_type="agent",
        actor_name=actor,
        step_title="Used what let jer knows",
        summary=" · ".join(m.statement for m in memories)[:600],
        record_code=record_code,
        transaction_id=transaction_id,
        details={
            "kind": "memory_used",
            "purpose": purpose,
            "memory_ids": [m.id for m in memories],
            "memories": [{"id": m.id, "kind": m.kind, "statement": m.statement} for m in memories],
        },
        at=at,
        workspace_id=memories[0].workspace_id,
        publish=publish,
    )


# --------------------------------------------------------------------------------------------------- owner actions


async def get(session: AsyncSession, memory_id: int, workspace_id: int | None = None) -> Memory:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    mem = await session.get(Memory, memory_id)
    if mem is None or mem.workspace_id != workspace_id:
        raise BrainError("Memory not found", 404)
    return mem


async def _owner_step(session: AsyncSession, mem: Memory, *, by: str, title: str, summary: str, extra: dict[str, Any] | None = None) -> None:
    await record_step(
        session,
        actor_type="human",
        actor_name=by,
        step_title=title,
        summary=summary,
        details={"kind": "memory_owner", "memory_id": mem.id, "status": mem.status, **(extra or {})},
        workspace_id=mem.workspace_id,
    )
    queue_event(session, "brain.memory_updated", agent=by, summary=f"{title}: {mem.statement}",
                data={"memory_id": mem.id, "status": mem.status})  # fmt: skip


async def add_fact(
    session: AsyncSession,
    *,
    statement: str,
    scope: str = "workspace",
    label: str | None = None,
    kind: str = "fact",
    value: dict[str, Any] | None = None,
    by: str = "Chuan Zhe",
    via: str = "ui",
    workspace_id: int | None = None,
) -> Memory:
    """An owner-told fact, active at once. ``via='voice'`` when the owner said yes to a Voice CFO card (Slice 6b)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    statement = " ".join((statement or "").split())
    if not 3 <= len(statement) <= 300:
        raise BrainError("Write the fact in 3–300 characters.")
    if scope not in SCOPES:
        raise BrainError(f"scope must be one of {', '.join(SCOPES)}")
    if kind not in KINDS:
        raise BrainError(f"kind must be one of {', '.join(KINDS)}")
    if scope != "workspace" and not (label or "").strip():
        raise BrainError("Say who this is about (a supplier, customer or person).")
    label = (label or "").strip() or "Your business"
    value = value or {"text": statement}
    key, vhash = subject_key(scope, label), value_hash(value)
    if await _find(session, workspace_id, key, kind, vhash) is not None:
        raise BrainError("let jer already knows that.", 409)
    vector, model = await embed_one(f"{label}: {statement}")
    now = clock.now()
    mem = Memory(
        workspace_id=workspace_id, scope=scope, subject_key=key, subject_label=label[:200], kind=kind,
        statement=statement, value_json=value, value_hash=vhash, status="active", source="owner",
        evidence_count=1, contradiction_count=0, embedding=vector, embedding_model=model, use_count=0,
        created_by=by, created_at=now, updated_at=now,
    )  # fmt: skip
    session.add(mem)
    await session.flush()
    if via == "voice":
        await _owner_step(session, mem, by=by, title="You confirmed it by voice", summary=f"let jer will remember: {statement}",
                          extra={"decided_via": "voice"})  # fmt: skip
    else:
        await _owner_step(session, mem, by=by, title="You taught let jer something", summary=statement,
                          extra={"decided_via": via} if via != "ui" else None)  # fmt: skip
    return mem


async def confirm(session: AsyncSession, memory_id: int, *, by: str = "Chuan Zhe") -> Memory:
    mem = await get(session, memory_id)
    if mem.status == "active":
        raise BrainError("let jer already uses this.", 409)
    mem.status = "active"
    mem.evidence_count = max(mem.evidence_count, 1)
    mem.contradiction_count = 0
    mem.updated_at = clock.now()
    await session.flush()
    await _owner_step(session, mem, by=by, title="You confirmed what let jer learned", summary=mem.statement)
    return mem


async def edit(session: AsyncSession, memory_id: int, *, statement: str, by: str = "Chuan Zhe") -> Memory:
    mem = await get(session, memory_id)
    statement = " ".join((statement or "").split())
    if not 3 <= len(statement) <= 300:
        raise BrainError("Write the fact in 3–300 characters.")
    if statement == mem.statement:
        return mem
    before = mem.statement
    mem.statement = statement
    if mem.kind in ("fact", "preference", "style"):
        mem.value_json = {**(mem.value_json or {}), "text": statement}
    mem.embedding, mem.embedding_model = await embed_one(f"{mem.subject_label}: {statement}")
    mem.updated_at = clock.now()
    await session.flush()
    await _owner_step(session, mem, by=by, title="You edited what let jer knows", summary=statement,
                      extra={"changes": {"statement": {"from": before, "to": statement}}})  # fmt: skip
    return mem


async def forget(session: AsyncSession, memory_id: int, *, by: str = "Chuan Zhe") -> Memory:
    mem = await get(session, memory_id)
    if mem.status == "archived":
        raise BrainError("Already forgotten.", 409)
    mem.status = "archived"
    mem.updated_at = clock.now()
    await session.flush()
    await _owner_step(session, mem, by=by, title="You told let jer to forget", summary=mem.statement)
    return mem


# --------------------------------------------------------------------------------------------------- views


def progress(mem: Memory) -> dict[str, Any]:
    need = required_evidence(mem.kind, mem.source)
    net = max(0, mem.evidence_count - mem.contradiction_count)
    if mem.status == "active":
        label = "Active" if mem.source != "owner" else "You told let jer"
    elif mem.status == "archived":
        label = "Forgotten"
    elif need is None:
        label = "Waiting for you to confirm"
    else:
        label = f"Learning · {min(net, need)} of {need}"
    return {"required": need, "net": net, "label": label}


def view(mem: Memory, evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out = {
        "id": mem.id,
        "scope": mem.scope,
        "subject_key": mem.subject_key,
        "subject_label": mem.subject_label,
        "kind": mem.kind,
        "kind_label": KIND_LABELS.get(mem.kind, mem.kind.title()),
        "statement": mem.statement,
        "value": mem.value_json,
        "status": mem.status,
        "source": mem.source,
        "evidence_count": mem.evidence_count,
        "contradiction_count": mem.contradiction_count,
        "progress": progress(mem),
        "use_count": mem.use_count or 0,
        "last_used_at": mem.last_used_at.isoformat() if mem.last_used_at else None,
        "created_at": mem.created_at.isoformat() if mem.created_at else None,
        "updated_at": mem.updated_at.isoformat() if mem.updated_at else None,
    }
    if evidence is not None:
        out["evidence"] = evidence
    return out


async def evidence_of(session: AsyncSession, memory_id: int) -> list[dict[str, Any]]:
    stmt = (
        select(MemoryEvidence, AuditEvent)
        .join(AuditEvent, AuditEvent.id == MemoryEvidence.audit_event_id)
        .where(MemoryEvidence.memory_id == memory_id)
        .order_by(AuditEvent.created_at, AuditEvent.id)
    )
    return [
        {
            "audit_event_id": ev.audit_event_id,
            "signal": ev.signal,
            "record_code": ev.record_code or step.record_code,
            "step_title": step.step_title,
            "summary": step.summary,
            "actor_name": step.actor_name,
            "at": step.created_at.isoformat() if step.created_at else None,
        }
        for ev, step in (await session.execute(stmt)).all()
    ]


async def evidence_codes(session: AsyncSession, memory_ids: list[int]) -> dict[int, list[str]]:
    if not memory_ids:
        return {}
    stmt = (
        select(MemoryEvidence.memory_id, MemoryEvidence.record_code)
        .where(MemoryEvidence.memory_id.in_(memory_ids), MemoryEvidence.signal == "supports")
        .order_by(MemoryEvidence.id)
    )
    out: dict[int, list[str]] = {}
    for mid, code in (await session.execute(stmt)).all():
        if code and code not in out.setdefault(mid, []):
            out[mid].append(code)
    return out


async def list_memories(
    session: AsyncSession,
    *,
    status: str | None = None,
    scope: str | None = None,
    q: str | None = None,
    workspace_id: int | None = None,
) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Memory).where(Memory.workspace_id == workspace_id)
    if status:
        stmt = stmt.where(Memory.status == status)
    if scope:
        stmt = stmt.where(Memory.scope == scope)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where((Memory.statement.ilike(like)) | (Memory.subject_label.ilike(like)))
    rows = list((await session.execute(stmt.order_by(Memory.updated_at.desc(), Memory.id.desc()))).scalars())
    codes = await evidence_codes(session, [m.id for m in rows])
    return [{**view(m), "evidence_codes": codes.get(m.id, [])} for m in rows]


async def counts(session: AsyncSession, workspace_id: int | None = None) -> dict[str, int]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Memory.status, func.count()).where(Memory.workspace_id == workspace_id).group_by(Memory.status)
    found = dict((await session.execute(stmt)).all())
    return {"active": found.get("active", 0), "proposed": found.get("proposed", 0), "archived": found.get("archived", 0)}
