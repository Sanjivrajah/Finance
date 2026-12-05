"""Shared OpenAI model settings for every specialist agent (Collector, Auditor, Chaser, Treasury Sentinel).

``OPENAI_MODEL_DEFAULT`` picks the model (``gpt-6-luna`` by default: OpenAI's cost-efficient model for focused,
high-volume tasks). Reasoning models also get ``OPENAI_REASONING_EFFORT`` (``low`` by default): these are short
structured tasks, and every answer is verified in code anyway, so long hidden reasoning only adds cost and latency.
Older non-reasoning models (``gpt-4.1-mini``, ``gpt-4o…``) reject the parameter, so it isn't sent to them.
"""

from __future__ import annotations

from backend.config import Settings

EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_NO_REASONING = ("gpt-4", "gpt-3")


def supports_reasoning(model: str) -> bool:
    return not model.strip().lower().startswith(_NO_REASONING)


def model_settings(settings: Settings):  # -> agents.ModelSettings
    from agents import ModelSettings
    from openai.types.shared import Reasoning

    effort = (settings.openai_reasoning_effort or "").strip().lower()
    if effort in EFFORTS and supports_reasoning(settings.openai_model_default):
        return ModelSettings(reasoning=Reasoning(effort=effort))  # type: ignore[arg-type]
    return ModelSettings()
