"""Owner-facing Studio API in Finance's local workspace."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import secrets
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import now
from backend.db import get_session
from backend.tenancy import current_workspace
from backend.services import studio, studio_operations, studio_views
from backend.services.audit import commit_and_publish, discard_pending
from backend.services.chaser import ChaserError
from backend.services.studio_skill import Definition

router = APIRouter(prefix="/studio", tags=["scheduled tasks studio"])
Session = Annotated[AsyncSession, Depends(get_session)]
# Local single-process service. After a restart the owner previews again before activating an edit.
_PREVIEW_KEY = secrets.token_bytes(32)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Instruction(Input):
    instruction: str = Field(default="", max_length=32_000)
    selected_tools: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(default_factory=list)


class Preview(Input):
    definition: Definition
    task_id: int | None = Field(default=None, gt=0)


class Save(Preview):
    preview_token: str = Field(min_length=1, max_length=128)


class Activate(Input):
    version: int = Field(gt=0)
    preview_token: str = Field(min_length=1, max_length=128)


class Hold(Input):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None


def preview_token(definition: dict, task_id: int | None, *, draft_only: bool = False) -> str:
    signed = [current_workspace(), task_id, definition]
    if draft_only:
        signed.append("draft-only")
    snapshot = json.dumps(signed, sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(_PREVIEW_KEY, snapshot, hashlib.sha256).hexdigest()


def verify_preview(token: str, definition: dict, task_ids: tuple[int | None, ...], *, activate: bool = False) -> None:
    for task_id in task_ids:
        if hmac.compare_digest(token.encode(), preview_token(definition, task_id).encode()):
            return
        if hmac.compare_digest(token.encode(), preview_token(definition, task_id, draft_only=True).encode()):
            if activate:
                raise HTTPException(409, "Edit the skill and run a successful tool preview before activating it.")
            return
    raise HTTPException(409, "The preview has changed or expired. Preview this version again.")


def task_view(task: dict) -> dict:
    return {**task, "status": task["state"], "version": task["latest_version"], "next_run_at": task["next_run"],
            "last_result": task["last_run"]}


@asynccontextmanager
async def operation(session: AsyncSession, *, write: bool = False) -> AsyncIterator[None]:
    try:
        yield
        if write:
            await commit_and_publish(session)
    except (studio.StudioConflict, ValueError, LookupError, ChaserError) as exc:
        await session.rollback()
        discard_pending(session)
        status = 409 if isinstance(exc, studio.StudioConflict) else 404 if isinstance(exc, LookupError) else 422
        raise HTTPException(getattr(exc, "status_code", status), str(exc)) from exc


@router.post("/interpret")
async def interpret_task(body: Instruction, request: Request) -> dict:
    from backend.services.studio_catalog import build_catalog
    from finance_agents.studio_authoring import interpret

    if not body.instruction.strip() and not body.selected_tools:
        raise HTTPException(422, "Describe a task or choose a process to include.")
    catalog = build_catalog(request.app.openapi())
    selected = list(dict.fromkeys(body.selected_tools))
    if set(selected).difference(item["id"] for item in catalog):
        raise HTTPException(422, "A selected process is unavailable. Refresh the process list and choose again.")
    answer = await interpret(body.instruction, catalog=catalog, selected_tools=selected)
    if "definition" in answer:
        try:
            definition = Definition.model_validate(answer["definition"])
            studio.occurrences(definition.model_dump(), now(), 1)
        except ValueError:
            answer.pop("definition")
            answer["clarification"] = "Review the proposed skill, tool permissions and schedule before trying again."
    return answer


class DryRun(Preview):
    plan_token: str


@router.post("/preview")
async def plan(body: Preview, request: Request) -> dict:
    from backend.services.studio_catalog import build_catalog
    from finance_agents.studio_preview import match_skill

    definition = body.definition.model_dump()
    try:
        dates = studio.occurrences(definition, now())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    processes, gaps = await match_skill(definition, build_catalog(request.app.openapi()))
    if not gaps:
        definition["allowed_tools"] = [item["id"] for item in processes]
    return {"definition": definition, "processes": processes, "gaps": gaps,
            "occurrences": [date.isoformat() for date in dates],
            "plan_token": None if gaps else preview_token({"plan": definition}, body.task_id),
            "draft_token": preview_token(definition, body.task_id, draft_only=True)}


@router.post("/dry-run")
async def dry_run(body: DryRun, session: Session) -> dict:
    expected = preview_token({"plan": body.definition.model_dump()}, body.task_id)
    if not hmac.compare_digest(expected.encode(), body.plan_token.encode()):
        raise HTTPException(409, "The skill or its processes changed. Preview it again.")
    definition = body.definition.model_dump()
    async with operation(session):
        proposal = await studio.preview(session, current_workspace(), definition, task_id=body.task_id, pause_for_approval=True)
    result = proposal["example"]
    can_activate = not result.get("activation_blocked", False) and (
        result["outcome"] == "completed" or any(step["status"] == "completed" for step in result["steps"])
    )
    return {"definition": definition, "occurrences": proposal["next_occurrences"], "result": result,
            "preview_token": preview_token(definition, body.task_id, draft_only=not can_activate), "can_activate": can_activate}


@router.get("/tasks")
async def tasks(session: Session) -> dict:
    return {"tasks": [task_view(t) for t in await studio.list_tasks(session, current_workspace())]}


@router.post("/tasks")
async def save(body: Save, session: Session) -> dict:
    definition = body.definition.model_dump()
    verify_preview(body.preview_token, definition, (body.task_id,))
    async with operation(session, write=True):
        saved = await studio.save_version(session, current_workspace(), definition, task_id=body.task_id)
    return task_view(saved)


@router.post("/tasks/{task_id}/activate")
async def activate(task_id: int, body: Activate, session: Session) -> dict:
    async with operation(session, write=True):
        task = await studio.get_task(session, current_workspace(), task_id)
        if body.version != task["latest_version"]:
            raise HTTPException(409, "A newer draft is available. Preview the latest version.")
        # A first preview can precede allocation of the new task's id.
        previewed_ids = (task_id, None) if body.version == 1 else (task_id,)
        verify_preview(body.preview_token, task["definition"], previewed_ids, activate=True)
        saved = await studio.activate(session, current_workspace(), task_id, body.version)
    return task_view(saved)


@router.get("/tasks/{task_id}/versions/{version}/skill", response_class=PlainTextResponse)
async def skill_file(task_id: int, version: int, session: Session) -> PlainTextResponse:
    async with operation(session):
        body = await studio.get_skill_file(session, current_workspace(), task_id, version)
    return PlainTextResponse(body, media_type="text/markdown", headers={
        "Content-Disposition": 'attachment; filename="SKILL.md"',
    })


@router.get("/tasks/{task_id}/counts")
async def counts(task_id: int, session: Session) -> dict:
    async with operation(session):
        task = await studio.get_task(session, current_workspace(), task_id)
        return {key: task[key] for key in ('pending_drafts', 'approved_sends')}


@router.get("/tasks/{task_id}/runs")
async def runs(task_id: int, session: Session) -> dict:
    async with operation(session):
        history = await studio.list_runs(session, current_workspace(), task_id)
        latest = history[0]["result"] if history else {}
        ids = {row["transaction_id"] for row in latest.get("findings", [])}
        return {"runs": history, "invoice_holds": await studio_views.invoice_holds(session, current_workspace(), ids)}


@router.post("/tasks/{task_id}/run")
async def manual(task_id: int, session: Session, idempotency_key: Annotated[str | None, Header(max_length=100)] = None) -> dict:
    async with operation(session, write=True):
        return await studio.run_now(session, current_workspace(), task_id, request_key=idempotency_key or uuid4().hex)


@router.post("/tasks/{task_id}/{action}")
async def change_state(task_id: int, action: Literal["pause", "resume", "disable"], session: Session) -> dict:
    async with operation(session, write=True):
        return task_view(await studio.change_state(session, current_workspace(), task_id, action))


@router.get("/attention")
async def attention(session: Session) -> dict:
    return {"findings": await studio_views.attention(session, current_workspace())}


@router.post("/invoices/{transaction_id}/hold")
async def hold(transaction_id: int, body: Hold, session: Session) -> dict:
    async with operation(session, write=True):
        return await studio_operations.set_invoice_hold(session, current_workspace(), transaction_id, body.reason, now=now())


@router.get("/tools")
async def list_tools(request: Request) -> dict:
    from backend.services.studio_catalog import build_catalog

    return {"tools": build_catalog(request.app.openapi())}
