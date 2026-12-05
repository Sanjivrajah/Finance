"""Finance Controller graphs (Slice 6c): the same pipeline as :class:`~susunai_agents.orchestrator.Orchestrator`, as
explicit LangGraph graphs you can inspect.

* :mod:`.capture` — ``collect → (route) → audit → chase → treasury``. No checkpointer: it runs inside the request.
* :mod:`.follow_up` — one message cycle per follow-up thread: ``draft → gate → wait_for_owner (interrupt) →
  schedule_send | pause``. The owner's decision is the ``Command(resume=…)``; the checkpoint lives in Postgres.

Graph state holds only ids and the workflow position. Domain tables stay the source of truth, so every node reads
and writes through the same ``backend`` services the Python engine uses. ``ORCHESTRATOR_ENGINE`` picks the engine.
"""

from __future__ import annotations

from typing import Any

from backend.config import get_settings
from backend.core.events import event_bus


def engine() -> str:
    """``langgraph`` or ``python`` (read on every call so tests and ``.env`` changes switch it at once)."""
    return get_settings().engine


def uses_graph() -> bool:
    return engine() == "langgraph"


def publish_node(graph: str, node: str, *, agent: str, summary: str, **data: Any) -> None:
    """A live-only ``agent.step`` pulse saying which node is running (Mission Control highlights it). Not kept in the
    replay buffer: a stale "running" node is meaningless after a reconnect."""
    event_bus.publish(
        "agent.step",
        agent=agent,
        summary=summary,
        data={"graph": graph, "node": node, **{k: v for k, v in data.items() if v is not None}},
        history=False,
    )


def describe() -> dict[str, Any]:
    """Both graphs for ``GET /api/agents/graph``: Mermaid (``draw_mermaid``) plus nodes / edges for the UI."""
    from susunai_agents.graphs import capture, checkpoint, follow_up

    return {
        "engine": engine(),
        "checkpointer": checkpoint.kind() if uses_graph() else None,
        "graphs": [
            _describe("capture", "Every capture", capture.capture_graph(), capture.NODES),
            _describe("follow_up", "Every message on your behalf", follow_up.build_follow_up_graph().compile(), follow_up.NODES),
        ],
    }


def _describe(key: str, title: str, compiled: Any, meta_by_node: dict[str, dict[str, Any]]) -> dict[str, Any]:
    drawn = compiled.get_graph()
    nodes = []
    for node_id in drawn.nodes:
        meta = dict(meta_by_node.get(node_id) or {})
        if node_id == "__start__":
            meta = {"label": "Start"}
        elif node_id == "__end__":
            meta = {"label": "Done"}
        nodes.append(
            {
                "id": node_id,
                "label": meta.get("label") or node_id.replace("_", " "),
                "agent": meta.get("agent"),
                "detail": meta.get("detail"),
                "interrupt": bool(meta.get("interrupt")),
            }
        )
    edges = [
        {
            "source": e.source,
            "target": e.target,
            "conditional": bool(e.conditional),
            "label": str(e.data) if e.data is not None else None,
        }
        for e in drawn.edges
    ]
    return {"key": key, "title": title, "mermaid": drawn.draw_mermaid(), "nodes": nodes, "edges": edges}
