"""The follow-up graph (Slice 6c): one message cycle per follow-up, ``thread_id = follow_up:{id}``.

``draft → gate → wait_for_owner ⏸ → schedule_send (8 s Undo) | pause (not now, 2 days) → END``

* ``draft`` asks the Chaser for the next message (scheduled scan, "Nudge now", the Voice CFO card, Treasury's
  "Send both reminders") or adopts one that is already written (an email reply draft, a seeded or Python-engine
  draft, a draft whose send was undone).
* ``gate`` reports what the Policy Gate decided when the draft was saved: Amber (waits for you) or Red (held, needs
  an override). A message is never automatic.
* ``wait_for_owner`` is the human-in-the-loop ``interrupt()``. The thread is checkpointed there (Postgres in the
  API), so the pause survives a restart. ``approvals.decide`` — in the app, on Telegram or by voice — resumes it
  with ``Command(resume={"decision": …, "decided_via": …})``. The node does nothing else before ``interrupt()``, so
  re-running it on resume is safe.
* ``schedule_send`` / ``pause`` call the same ``backend.services.chaser`` functions as the Python engine. The
  dispatcher loop stays the durable timer: it sends due messages and the next scan starts the next cycle.

State is ids + position only. If the checkpoint store fails, the decision is applied directly (logged), so a
broken store never loses an approval; a domain error is raised exactly as the Python engine raises it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import Approval, FollowUp
from backend.services import chaser as chaser_svc
from susunai_agents.graphs import checkpoint, publish_node

log = logging.getLogger("susunai.graphs")

GRAPH = "follow_up"
WAIT = "wait_for_owner"


class FollowUpState(TypedDict, total=False):
    follow_up_id: int
    approval_id: int | None
    tier: str | None
    decision: str | None  # approved | rejected (the owner's answer)
    decided_via: str | None  # ui | telegram | voice


@dataclass
class FollowUpContext:
    session: AsyncSession
    draft: Callable[[], Awaitable[Approval]] | None = None
    publish: bool = True
    approval: Approval | None = None
    attempted: bool = False  # a domain step (draft / schedule_send / pause) started
    applied: bool = False  # … and finished


def thread_id(fu_id: int) -> str:
    return f"follow_up:{fu_id}"


def _config(fu_id: int) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id(fu_id)}}


def _pulse(ctx: FollowUpContext, node: str, summary: str, state: FollowUpState, agent: str = "Chaser") -> None:
    if ctx.publish:
        publish_node(GRAPH, node, agent=agent, summary=summary, follow_up_id=state.get("follow_up_id"), approval_id=state.get("approval_id"))  # fmt: skip


# ------------------------------------------------------------------------------------------------ nodes


async def draft(state: FollowUpState, runtime: Runtime[FollowUpContext]) -> FollowUpState:
    ctx = runtime.context
    session = ctx.session
    approval: Approval | None = None
    if state.get("approval_id"):
        approval = await session.get(Approval, state["approval_id"])
    elif ctx.draft is not None:
        _pulse(ctx, "draft", "Drafting the next message", state)
        ctx.attempted = True
        approval = await ctx.draft()  # create_message_approval: idempotent, refuses a second pending draft
        ctx.applied = True
    else:
        fu = await session.get(FollowUp, state["follow_up_id"])
        approval = await chaser_svc.pending_approval(session, fu) if fu is not None else None
    ctx.approval = approval
    return {"approval_id": approval.id if approval is not None else None, "decision": None, "decided_via": None}


async def gate(state: FollowUpState, runtime: Runtime[FollowUpContext]) -> FollowUpState:
    ctx = runtime.context
    approval = ctx.approval or (await ctx.session.get(Approval, state["approval_id"]) if state.get("approval_id") else None)
    if approval is None:
        return {"tier": None}
    held = approval.tier == "red"
    _pulse(ctx, "gate", "Held back by your rules" if held else "Waiting for your OK — it's a message on your behalf", state, agent="Your rules")  # fmt: skip
    return {"tier": approval.tier}


def after_gate(state: FollowUpState) -> str:
    return WAIT if state.get("approval_id") else END


async def wait_for_owner(state: FollowUpState, runtime: Runtime[FollowUpContext]) -> FollowUpState:
    # Nothing before interrupt() has side effects: LangGraph re-runs this node from the top on resume.
    answer = interrupt({"follow_up_id": state.get("follow_up_id"), "approval_id": state.get("approval_id"), "tier": state.get("tier")})  # fmt: skip
    answer = answer if isinstance(answer, dict) else {"decision": str(answer)}
    return {"decision": answer.get("decision"), "decided_via": answer.get("decided_via")}


def after_owner(state: FollowUpState) -> str:
    decision = state.get("decision")
    if decision == "approved":
        return "schedule_send"
    if decision == "rejected":
        return "pause"
    return END


async def _decided(state: FollowUpState, ctx: FollowUpContext) -> Approval:
    approval = await ctx.session.get(Approval, state["approval_id"])
    if approval is None:
        raise chaser_svc.ChaserError("That drafted message no longer exists.", 404)
    return approval


async def schedule_send(state: FollowUpState, runtime: Runtime[FollowUpContext]) -> FollowUpState:
    ctx = runtime.context
    _pulse(ctx, "schedule_send", "Approved — it goes out after the Undo window", state)
    ctx.attempted = True
    await chaser_svc.schedule_send(ctx.session, await _decided(state, ctx), decided_via=state.get("decided_via") or "ui")
    ctx.applied = True
    return {}


async def pause(state: FollowUpState, runtime: Runtime[FollowUpContext]) -> FollowUpState:
    ctx = runtime.context
    _pulse(ctx, "pause", "Not now — checking again in a couple of days", state)
    ctx.attempted = True
    await chaser_svc.on_message_rejected(ctx.session, await _decided(state, ctx))
    ctx.applied = True
    return {}


NODES: dict[str, dict[str, Any]] = {  # what Mission Control shows for each node (kept out of the Mermaid text)
    "draft": {"label": "Draft", "agent": "Chaser", "detail": "Writes the reminder, nudge or reply"},
    "gate": {"label": "Policy Gate", "agent": "Your rules", "detail": "Amber: a message on your behalf waits for you"},
    WAIT: {"label": "Your OK", "agent": "You", "detail": "Paused until you decide — survives a restart", "interrupt": True},
    "schedule_send": {"label": "Send", "agent": "Chaser", "detail": "Goes out after the 8 s Undo window"},
    "pause": {"label": "Not now", "agent": "Chaser", "detail": "Checks again in 2 days"},
}


def build_follow_up_graph() -> StateGraph:
    g = StateGraph(FollowUpState, context_schema=FollowUpContext)
    g.add_node("draft", draft)
    g.add_node("gate", gate)
    g.add_node(WAIT, wait_for_owner)
    g.add_node("schedule_send", schedule_send)
    g.add_node("pause", pause)
    g.add_edge(START, "draft")
    g.add_edge("draft", "gate")
    g.add_conditional_edges("gate", after_gate, {WAIT: WAIT, END: END})
    g.add_conditional_edges(WAIT, after_owner, {"schedule_send": "schedule_send", "pause": "pause", END: END})
    g.add_edge("schedule_send", END)
    g.add_edge("pause", END)
    return g


_compiled: tuple[Any, Any] | None = None


def follow_up_graph() -> Any:
    """The compiled graph on the current checkpointer (recompiled when the checkpointer changes)."""
    global _compiled
    saver = checkpoint.get_checkpointer()
    if _compiled is None or _compiled[0] is not saver:
        _compiled = (saver, build_follow_up_graph().compile(checkpointer=saver, name="follow_up"))
    return _compiled[1]


# ------------------------------------------------------------------------------------------------ entrypoints


def _fresh(fu_id: int, approval_id: int | None) -> FollowUpState:
    """A new cycle on the thread: every field is reset (new input on a thread restarts it from START)."""
    return {"follow_up_id": fu_id, "approval_id": approval_id, "tier": None, "decision": None, "decided_via": None}


async def open_cycle(
    session: AsyncSession,
    fu_id: int,
    *,
    draft: Callable[[], Awaitable[Approval]] | None = None,
    approval_id: int | None = None,
    publish: bool = True,
) -> Approval | None:
    """Start a message cycle and stop at ``wait_for_owner``. ``draft`` writes a new message; ``approval_id`` adopts
    one that already exists. Returns the drafted (or adopted) approval."""
    ctx = FollowUpContext(session=session, draft=None if approval_id else draft, publish=publish)
    try:
        await follow_up_graph().ainvoke(_fresh(fu_id, approval_id), _config(fu_id), context=ctx)
    except Exception as exc:
        if ctx.attempted and not ctx.applied:
            raise  # the Chaser itself refused or failed: same error as the Python engine
        log.warning("Follow-up graph checkpoint failed for follow-up %s: %s", fu_id, exc)
        if draft is not None and not approval_id and not ctx.attempted:
            return await draft()  # the store failed before drafting — draft anyway; a decision adopts it later
    if ctx.approval is None and approval_id:
        return await session.get(Approval, approval_id)
    return ctx.approval


async def waiting_for(fu_id: int) -> int | None:
    """The approval id the follow-up thread is paused on (``None`` if it isn't waiting)."""
    state = await follow_up_graph().aget_state(_config(fu_id))
    if WAIT in (state.next or ()):
        return (state.values or {}).get("approval_id")
    return None


async def resume_decision(session: AsyncSession, approval: Approval, *, decided_via: str = "ui") -> None:
    """The owner decided a drafted message: resume its thread from the checkpoint. A thread that isn't waiting for
    this approval (seeded draft, Python-engine draft, a fresh process with the in-memory store) first adopts it."""
    if approval.follow_up_id is None and approval.status == "approved" and approval.action_type == "request_credit_note":
        await chaser_svc.link_credit_note(session, approval)  # the supplier-dispute loop starts now (as schedule_send would)
    if approval.follow_up_id is None:  # nothing to follow up (e.g. a credit-note request you said "not now" to)
        await chaser_svc.apply_message_decision(session, approval, decided_via=decided_via)
        return

    fu_id = approval.follow_up_id
    graph = follow_up_graph()
    ctx = FollowUpContext(session=session)
    try:
        if await waiting_for(fu_id) != approval.id:
            await graph.ainvoke(_fresh(fu_id, approval.id), _config(fu_id), context=ctx)
        await graph.ainvoke(Command(resume={"decision": approval.status, "decided_via": decided_via}), _config(fu_id), context=ctx)
    except Exception as exc:
        if ctx.attempted and not ctx.applied:
            raise  # schedule_send / on_message_rejected raised: same error as the Python engine
        if ctx.applied:
            log.warning("Follow-up %s: decision applied, but its checkpoint wasn't saved: %s", fu_id, exc)
            return
        log.warning("Follow-up %s: checkpoint store failed, applying the decision directly: %s", fu_id, exc)
    if not ctx.applied:
        await chaser_svc.apply_message_decision(session, approval, decided_via=decided_via)
