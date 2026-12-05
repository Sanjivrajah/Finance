"""Lazy dispatch into ``susunai_agents`` so ``backend`` never imports agents at module import time."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from backend.config import get_settings

log = logging.getLogger("susunai")


def get_auditor() -> Any:
    from susunai_agents.auditor import AuditorAgent, AuditorError

    try:
        return AuditorAgent.from_settings()
    except AuditorError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def get_auditor_optional() -> Any | None:
    """Capture must still succeed if the Auditor can't start; matching simply waits for the next run."""
    try:
        return get_auditor()
    except HTTPException as exc:
        log.warning("Auditor unavailable after capture: %s", exc.detail)
        return None


def get_orchestrator() -> Any:
    """The Finance Controller: the one place that runs Collector → Auditor → Chaser."""
    from susunai_agents.extraction import CollectorError
    from susunai_agents.orchestrator import Orchestrator

    try:
        return Orchestrator.from_settings()
    except CollectorError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def get_chaser() -> Any:
    from finance_agents.chaser import ChaserAgent, ChaserAgentError

    try:
        return ChaserAgent.from_settings()
    except ChaserAgentError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def get_voice_cfo() -> Any:
    """The Voice CFO (Slice 5): runs the voice model's tools on the same services the screens use."""
    from susunai_agents.voice_cfo import VoiceCFO

    return VoiceCFO.from_settings()


def get_treasury() -> Any:
    from susunai_agents.treasury import TreasuryAgentError, TreasurySentinel

    try:
        return TreasurySentinel.from_settings()
    except TreasuryAgentError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def treasury_check() -> None:
    """Best effort, in its own session (run as a background task after the response): something changed the cash
    picture, so the Treasury Sentinel raises a new Heads up — or an All clear — if the dip changed."""
    try:
        from backend.db import get_session_factory
        from susunai_agents.treasury import TreasurySentinel

        async with get_session_factory()() as session:
            await TreasurySentinel.from_settings().check(session)
    except Exception as exc:  # the change itself already succeeded
        log.warning("Treasury check skipped: %s", exc)


def get_learner() -> Any:
    """The Learner (Slice 6a): turns owner decisions on the audit trail into memories."""
    from susunai_agents.learner import Learner

    return Learner.from_settings()


async def learner_run() -> None:
    """Best effort, in its own session (a background task after an owner decision): learn from it right away.
    The periodic scan catches anything missed (Telegram / voice decisions, a failed run)."""
    try:
        from backend.db import get_session_factory

        async with get_session_factory()() as session:
            await get_learner().run(session)
    except Exception as exc:  # the decision itself already succeeded
        log.warning("Learner skipped: %s", exc)


async def open_graph_store() -> str | None:
    """Slice 6c: with ``ORCHESTRATOR_ENGINE=langgraph`` the follow-up graph checkpoints in Postgres (its tables are
    created here, idempotently). Returns the store kind; falls back to in-memory (logged) if Postgres can't be used."""
    settings = get_settings()
    if settings.engine != "langgraph":
        return None
    from susunai_agents.graphs import checkpoint

    try:
        await checkpoint.open_postgres(settings.database_url)
    except Exception as exc:  # the API still starts; a decision then adopts its draft into a fresh thread
        log.warning("LangGraph Postgres checkpointer unavailable, using in-memory checkpoints: %s", exc)
    return checkpoint.kind()


async def close_graph_store() -> None:
    if get_settings().engine != "langgraph":
        return
    from susunai_agents.graphs import checkpoint

    await checkpoint.close()


def describe_graphs() -> dict[str, Any]:
    """Both Finance Controller graphs (Mermaid + nodes / edges) for Mission Control."""
    from susunai_agents.graphs import describe

    return describe()
