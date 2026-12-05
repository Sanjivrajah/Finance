"""Stored Studio skills, their approved tool scope and legacy version compatibility."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator

READ_TOOLS = ("list_overdue_invoices", "inspect_invoice")
DRAFT_TOOL = "draft_reminder"
ToolName = Literal["list_overdue_invoices", "inspect_invoice", "draft_reminder"]


class Definition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    cron: str = Field(min_length=1, max_length=100)
    timezone: str = Field(min_length=1, max_length=100)
    catch_up: Literal["latest", "each"]
    skill_file: str = Field(min_length=1, max_length=32_000)
    allowed_tools: list[ToolName] = Field(min_length=2, max_length=3)
    overdue_days: Annotated[StrictInt, Field(ge=0, le=3650)]

    @field_validator("skill_file")
    @classmethod
    def readable_skill(cls, body: str) -> str:
        if not body.strip() or "\x00" in body:
            raise ValueError("Enter instructions for the SKILL.md file.")
        return body

    @field_validator("allowed_tools")
    @classmethod
    def supported_scope(cls, tools: list[ToolName]) -> list[ToolName]:
        if len(set(tools)) != len(tools) or not set(READ_TOOLS).issubset(tools):
            raise ValueError("Include both invoice read tools and select each tool only once.")
        return tools


def make_overdue_skill(days: int, draft: bool) -> str:
    lines = [
        "# Overdue invoice review",
        "",
        f"List customer invoices overdue by more than {days} days.",
        "Inspect each invoice and its verified outstanding balance.",
    ]
    if draft:
        lines.append("Draft one reminder per eligible invoice for owner approval.")
    lines.append("Report findings and flag missing or uncertain evidence for review.")
    return "\n".join(lines) + "\n"


def stored_definition(stored: dict) -> dict:
    """Read a version without rewriting its immutable JSON or expanding its permissions."""
    if "steps" not in stored:
        return stored
    match stored["steps"]:
        case [{"op": "list_overdue_invoices", "days": days}]:
            draft = False
        case [{"op": "list_overdue_invoices", "days": days}, {"op": "draft_reminders", "when": "has_findings"}]:
            draft = True
        case _:
            raise ValueError("This stored workflow has an unsupported operation.")
    definition = {key: value for key, value in stored.items() if key != "steps"}
    return Definition.model_validate({
        **definition,
        "skill_file": make_overdue_skill(days, draft),
        "allowed_tools": [*READ_TOOLS, DRAFT_TOOL] if draft else list(READ_TOOLS),
        "overdue_days": days,
    }).model_dump()
