"""Translate owner instructions into an editable proposal. This agent has no execution tools."""

import re
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel

from backend.config import get_settings
from backend.services.studio_skill import DRAFT_TOOL, READ_TOOLS, make_overdue_skill
from finance_agents.models import model_settings

DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
CADENCES = {"daily": "*", "every day": "*", "each day": "*", "every weekday": "1-5", "weekdays": "1-5"}
for index, weekday in enumerate(DAYS, start=1):
    for prefix in ("every ", "each ", "on "):
        CADENCES[prefix + weekday] = str(index % 7)

CADENCE = re.compile(r"\b(" + "|".join(CADENCES) + r")\b", re.I)
TIME = re.compile(r"\bat\s+(\d{1,2})(?::(\d\d))?\s*(am|pm)?\b", re.I)
ZONE = re.compile(r"\b(Kuala Lumpur(?: time)?|Malaysia(?:n)? time|MYT|UTC|[A-Za-z_]+/[A-Za-z_/+-]+)\b", re.I)
ACTION = re.compile(
    r"(?:please )?(?:list|find|check|review|show)(?: (?:my|the|all|customer|unpaid))* "
    r"(?:overdue (?:customer )?invoices|(?:customer )?invoices (?:that are |which are )?(?:overdue|past due))"
    r"(?: (?:by )?(?:more than|over|older than) (\d+) days?)?"
    r"(?: (?:and |then |and then )?(?:draft|prepare) (?:a |the |email )?reminders?(?: for (?:each|them))?)?",
    re.I,
)
HELP = ("The available tools check overdue customer invoices, inspect balances and approvals, and draft reminders. "
        "Describe the invoice check and its timing, or edit SKILL.md directly.")


def _proposal(name: str, cron: str, timezone: str, days: int, draft: bool, markdown: str) -> dict:
    tools = list(READ_TOOLS)
    if draft:
        tools.append(DRAFT_TOOL)
    return {"definition": {
        "name": name, "cron": cron, "timezone": timezone, "catch_up": "latest",
        "overdue_days": days, "allowed_tools": tools, "skill_file": markdown,
    }}


def _offline(instruction: str) -> dict:
    text = " ".join(instruction.lower().split())
    if ("invoice" not in text and "receivable" not in text) or re.search(
        r"\b(supplier|vendor|post|send|transfer|pay|delete)\b", text
    ):
        return {"clarification": HELP}
    cadence = CADENCE.search(text)
    at = TIME.search(text)
    if not cadence or not at:
        return {"clarification": "When should this run? Specify the cadence and time, for example every Monday at 9 AM."}
    hour, minute = int(at[1]), int(at[2] or 0)
    if minute > 59 or hour > 23 or (at[3] and not 1 <= hour <= 12):
        return {"clarification": "Choose a valid local time for this schedule."}
    if at[3]:
        hour = hour % 12 + (12 if at[3] == "pm" else 0)
    zone = ZONE.search(text)
    timezone = "Asia/Kuala_Lumpur"
    if zone and zone[0] == "utc":
        timezone = "UTC"
    elif zone and "/" in zone[0]:
        timezone = next((z for z in available_timezones() if z.lower() == zone[0]), "")
        if not timezone:
            return {"clarification": "Choose a valid IANA time zone, such as Asia/Kuala_Lumpur."}
    # Consume every clause. An unsupported filter or action must never silently disappear.
    for match in sorted(filter(None, [cadence, at, zone]), key=lambda m: m.start(), reverse=True):
        text = text[:match.start()] + text[match.end():]
    action = re.sub(r"\s+", " ", text.strip(" .,;")).strip()
    action = re.sub(r"\s*[,;]\s*(?=and |then )", " ", action)
    match = ACTION.fullmatch(action)
    if not match:
        return {"clarification": HELP}
    days = int(match[1] or 0)
    if days > 3650:
        return {"clarification": "Choose an overdue threshold between 0 and 3650 days."}
    draft = bool(re.search(r"\b(draft|prepare)\b", action))
    return _proposal(
        "Overdue invoice reminders" if draft else "Overdue invoice review",
        f"{minute} {hour} * * {CADENCES[cadence[0]]}", timezone, days, draft, make_overdue_skill(days, draft),
    )


class Proposal(BaseModel):
    clarification: str | None
    skill_markdown: str
    name: str
    cron: str
    timezone: str
    days: int
    action: Literal["list", "list_and_draft"]


async def interpret(instruction: str) -> dict:
    proposal = _offline(instruction)
    settings = get_settings()
    if "definition" in proposal or settings.model_provider != "openai" or not settings.openai_api_key:
        return proposal

    from agents import Agent, RunConfig, Runner, set_default_openai_key

    set_default_openai_key(settings.openai_api_key, use_for_tracing=False)
    agent = Agent(
        name="Studio schedule interpreter",
        instructions=(
            "Translate the owner's entire request into a recurring schedule and an editable Markdown skill. "
            "Describe the goal, decision criteria, evidence, and expected outcome. Preserve restrictions, "
            "including conditional instructions. The runtime will choose its own tool calls. Available tools "
            "search overdue customer invoices, inspect balances and existing approvals, and stage one reminder "
            "draft per invoice. Use list_and_draft only for an explicit request to prepare drafts. "
            "Always require fresh human approval for external sends. Ask for clarification when intent, cadence "
            "or time is ambiguous or any requested work exceeds these tools. "
            "Use a five-field cron, an IANA timezone (local default Asia/Kuala_Lumpur) and a strict minimum "
            "overdue-days scope from 0 to 3650. Never execute the request."
        ),
        output_type=Proposal, model=settings.openai_model_default, model_settings=model_settings(settings),
    )
    result = await Runner.run(agent, instruction, max_turns=1, run_config=RunConfig(tracing_disabled=True))
    parsed = result.final_output_as(Proposal, raise_if_incorrect_type=True)
    if parsed.clarification:
        return {"clarification": parsed.clarification}
    return _proposal(parsed.name, parsed.cron, parsed.timezone, parsed.days,
                     parsed.action == "list_and_draft", parsed.skill_markdown)
