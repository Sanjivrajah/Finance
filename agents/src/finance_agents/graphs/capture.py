"""The capture graph (Slice 6c): ``collect → (route) → audit → chase → treasury``.

Same semantics as the Python chain in :meth:`Orchestrator._after_capture_chain`:

* ``collect`` runs the Collector (or adopts an outcome that was already captured). If the Collector refuses the
  upload (not a receipt / invoice) or fails, ``route`` ends the graph and the caller gets the same exception.
* Quotations are *not* routed away: the Auditor re-evaluates the invoices quoted against them.
* ``audit`` and ``chase`` failures are logged and the graph continues — the capture is already saved.

No checkpointer: it runs inside the request. The ``AsyncSession`` and the agents travel in the runtime
``context``; graph state holds only ids and record codes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession

from finance_agents.graphs import publish_node

log = logging.getLogger("susunai.orchestrator")

GRAPH = "capture"
Source = Literal["file", "text", "voice", "outcome"]


class CaptureState(TypedDict, total=False):
    source: Source
    status: str  # filed | refused | failed
    transaction_id: int | None
    record_code: str | None
    document_id: int | None


@dataclass
class CaptureContext:
    orchestrator: Any  # finance_agents.orchestrator.Orchestrator
    session: AsyncSession
    kwargs: dict[str, Any]
    reply_from: dict[str, Any] | None = None
    outcome: Any = None  # backend.services.intake.CaptureOutcome
    result: Any = None  # finance_agents.orchestrator.PipelineResult
    error: Exception | None = None


async def collect(state: CaptureState, runtime: Runtime[CaptureContext]) -> CaptureState:
    ctx = runtime.context
    if ctx.outcome is None:
        publish_node(GRAPH, "collect", agent="Collector", summary="Reading what you sent")
        capture = getattr(ctx.orchestrator.collector, f"capture_{state['source']}")
        try:
            ctx.outcome = await capture(ctx.session, **ctx.kwargs)
        except Exception as exc:  # re-raised by run_capture once the graph has ended
            ctx.error = exc
            refused = exc.__class__.__name__ == "NotAFinancialDocument"
            return {"status": "refused" if refused else "failed"}
    from finance_agents.orchestrator import PipelineResult

    ctx.result = PipelineResult(outcome=ctx.outcome)
    txn, doc = ctx.outcome.transaction, ctx.outcome.document
    return {
        "status": "filed",
        "transaction_id": txn.id,
        "record_code": txn.record_code,
        "document_id": doc.id if doc is not None else None,
    }


def route(state: CaptureState) -> str:
    """Filed → the Auditor. Refused (not a receipt or invoice) or failed → end; nothing was filed."""
    return "audit" if state.get("status") == "filed" else END


async def audit(state: CaptureState, runtime: Runtime[CaptureContext]) -> CaptureState:
    ctx = runtime.context
    auditor = ctx.orchestrator.auditor
    if auditor is not None:
        publish_node(GRAPH, "audit", agent="Auditor", summary="Matching it to quotations and the bank", record_code=state.get("record_code"))
        try:  # the capture itself is already saved — never fail it because matching failed
            ctx.result.audit = await auditor.after_capture(ctx.session, ctx.outcome)
        except Exception as exc:
            log.warning("Auditor failed after capture %s: %s", state.get("record_code"), exc)
    return {}


async def chase(state: CaptureState, runtime: Runtime[CaptureContext]) -> CaptureState:
    ctx = runtime.context
    chaser = ctx.orchestrator.chaser
    if chaser is not None:
        publish_node(GRAPH, "chase", agent="Chaser", summary="Closing loops and drafting nudges", record_code=state.get("record_code"))
        try:
            ctx.result.chaser = await chaser.after_capture(ctx.session, ctx.outcome, reply_from=ctx.reply_from)
        except Exception as exc:
            log.warning("Chaser failed after capture %s: %s", state.get("record_code"), exc)
    return {}


async def treasury(state: CaptureState, runtime: Runtime[CaptureContext]) -> CaptureState:
    ctx = runtime.context
    if ctx.orchestrator.treasury is not None:
        publish_node(GRAPH, "treasury", agent="Treasury Sentinel", summary="Re-checking the cash runway")
    ctx.result.treasury = await ctx.orchestrator.run_treasury(ctx.session)  # never raises
    return {}


NODES: dict[str, dict[str, str]] = {  # what Mission Control shows for each node (kept out of the Mermaid text)
    "collect": {"label": "Collect", "agent": "Collector", "detail": "Reads the receipt, invoice, slip, text or voice note"},
    "audit": {"label": "Audit", "agent": "Auditor", "detail": "Quotation ↔ invoice ↔ bank, duplicates, price creep"},
    "chase": {"label": "Chase", "agent": "Chaser", "detail": "Closes the loop it answers, drafts due nudges"},
    "treasury": {"label": "Treasury", "agent": "Treasury Sentinel", "detail": "Raises or clears the cash Heads up"},
}


def build_capture_graph() -> StateGraph:
    g = StateGraph(CaptureState, context_schema=CaptureContext)
    g.add_node("collect", collect)
    g.add_node("audit", audit)
    g.add_node("chase", chase)
    g.add_node("treasury", treasury)
    g.add_edge(START, "collect")
    g.add_conditional_edges("collect", route, {"audit": "audit", END: END})
    g.add_edge("audit", "chase")
    g.add_edge("chase", "treasury")
    g.add_edge("treasury", END)
    return g


@lru_cache(maxsize=1)
def capture_graph() -> Any:
    return build_capture_graph().compile(name="capture")


async def run_capture(
    orchestrator: Any,
    session: AsyncSession,
    *,
    source: Source,
    kwargs: dict[str, Any] | None = None,
    outcome: Any = None,
    reply_from: dict[str, Any] | None = None,
) -> Any:
    """Run one capture through the graph and return the same ``PipelineResult`` the Python chain returns."""
    ctx = CaptureContext(orchestrator=orchestrator, session=session, kwargs=dict(kwargs or {}), reply_from=reply_from, outcome=outcome)
    await capture_graph().ainvoke({"source": source}, context=ctx)
    if ctx.error is not None:
        raise ctx.error
    return ctx.result
