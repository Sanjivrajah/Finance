"""Translate owner instructions into an editable proposal. This agent has no execution tools."""

import re
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel

from backend.config import get_settings
from susunai_agents.models import model_settings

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
HELP = ("The available steps are listing overdue customer invoices and drafting individual reminders. "
        "Choose a cadence and time, or use the step editor to specify the workflow.")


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
    steps = [{"op": "list_overdue_invoices", "days": days}]
    if re.search(r"\b(draft|prepare)\b", action):
        steps.append({"op": "draft_reminders", "when": "has_findings"})
    return {"definition": {
        "name": "Overdue invoice reminders" if len(steps) == 2 else "Overdue invoice review",
        "steps": steps, "cron": f"{minute} {hour} * * {CADENCES[cadence[0]]}",
        "timezone": timezone, "catch_up": "latest",
    }}


class Proposal(BaseModel):
    clarification: str | None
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
            "Propose a recurring schedule. The ONLY operations are listing overdue customer invoices "
            "and optionally drafting one reminder per invoice. Only filter: days overdue, strictly greater than "
            "an integer from 0 to 3650. Set clarification for unsupported filters, compound requests that "
            "cannot be represented in full, external sends, or ambiguous action, cadence or time. "
            "Use 5-field cron and an IANA timezone. The local default is Asia/Kuala_Lumpur. "
            "Use list_and_draft only for an explicit drafting instruction. Never execute anything."
        ),
        output_type=Proposal, model=settings.openai_model_default, model_settings=model_settings(settings),
    )
    result = await Runner.run(agent, instruction, max_turns=1, run_config=RunConfig(tracing_disabled=True))
    parsed = result.final_output_as(Proposal, raise_if_incorrect_type=True)
    if parsed.clarification:
        return {"clarification": parsed.clarification}
    steps = [{"op": "list_overdue_invoices", "days": parsed.days}]
    if parsed.action == "list_and_draft":
        steps.append({"op": "draft_reminders", "when": "has_findings"})
    return {"definition": {"name": parsed.name, "cron": parsed.cron, "timezone": parsed.timezone,
                           "catch_up": "latest", "steps": steps}}
