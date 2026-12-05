"""Resolve the edited Markdown against the process catalog without running finance tools."""

import json
import re

from agents import Agent, RunConfig, Runner, set_default_openai_key
from pydantic import BaseModel

from backend.config import get_settings
from backend.services.studio_failures import PROVIDER_ERRORS
from backend.services.studio_skill import DRAFT_TOOL, READ_TOOLS
from finance_agents.models import model_settings
from finance_agents.studio_authoring import _advisory_gaps, _discover
from finance_agents.studio_runner import Context, OfflinePlanner
from backend.core.clock import now


class ProcessMatch(BaseModel):
    process_ids: list[str]
    gaps: list[str]


async def match_skill(definition: dict, catalog: list[dict]) -> tuple[list[dict], list[str]]:
    skill = definition["skill_file"]
    if re.search(r"^## Open requirements\s*$", skill, re.MULTILINE | re.IGNORECASE):
        return [], ["Resolve the open requirements in SKILL.md, then preview the revised skill."]
    settings = get_settings()
    context = Context(skill, definition["allowed_tools"], definition["overdue_days"], True, now())
    offline = OfflinePlanner.read(context)
    gaps = _advisory_gaps(skill)
    thresholds = re.findall(r"overdue (?:by )?more than (\d+) days?", skill, re.I)
    if any(int(days) != context.overdue_days for days in thresholds):
        gaps.append("The overdue-day scope differs from SKILL.md. Match the scope to the file before running.")
    if not offline.problem:
        ids = list(READ_TOOLS) if offline.inspect or offline.draft else [READ_TOOLS[0]]
        if offline.draft:
            ids.append(DRAFT_TOOL)
    else:
        ids = _discover(skill, catalog)
        if settings.model_provider == "openai" and settings.openai_api_key:
            set_default_openai_key(settings.openai_api_key, use_for_tracing=False)
            agent = Agent(name="Studio skill preview", model=settings.openai_model_default,
                          model_settings=model_settings(settings), output_type=ProcessMatch,
                          instructions="Identify processes required by the entire supplied SKILL.md, including prerequisites. "
                          "Use only supplied catalog IDs. Identify missing calculations, inputs and effects. "
                          "Do not substitute proxy operations. The cron is provided separately. Never execute anything.")
            payload = {"skill": skill, "cron": definition["cron"], "timezone": definition["timezone"],
                       "catalog": [{k: t[k] for k in ("id","label","description","availability")} for t in catalog]}
            try:
                response = await Runner.run(agent, json.dumps(payload), max_turns=1, run_config=RunConfig(tracing_disabled=True))
                match = response.final_output_as(ProcessMatch, raise_if_incorrect_type=True)
                ids = list(dict.fromkeys([*match.process_ids, *_discover(skill, catalog, exact=True)]))
                gaps.extend(match.gaps)
            except (*PROVIDER_ERRORS, TimeoutError):
                gaps.append("Process matching is unavailable. Preview again before running this skill.")
        else:
            gaps.append(offline.problem)
    by_id = {t["id"]: t for t in catalog}
    if not ids or any(i not in by_id for i in ids):
        gaps.append("The backend has no verified process for part of this skill.")
    if DRAFT_TOOL in ids:
        ids = list(dict.fromkeys([*READ_TOOLS, *ids]))
    elif READ_TOOLS[1] in ids:
        ids = list(dict.fromkeys([READ_TOOLS[0], *ids]))
    processes = [by_id[i] for i in ids if i in by_id]
    for t in processes:
        if t["availability"] != "schedulable":
            gaps.append(f"{t['label']} · {t['reason']}")
        elif t["id"] not in definition["allowed_tools"]:
            gaps.append(f"Enable permission for {t['label']} to run this skill.")
    return processes, list(dict.fromkeys(gaps))
