"""Owner-facing Studio API in Finance's local workspace."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hashlib
import hmac
import json
import secrets
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import now
from backend.db import get_session
from backend.models import DEFAULT_WORKSPACE_ID
from backend.services import studio, studio_operations, studio_views
from backend.services.audit import commit_and_publish, discard_pending
from backend.services.chaser import ChaserError

router = APIRouter(prefix="/studio", tags=["scheduled tasks studio"])
Session = Annotated[AsyncSession, Depends(get_session)]
WORKSPACE = DEFAULT_WORKSPACE_ID
# Local single-process service. After a restart the owner previews again before activating an edit.
_PREVIEW_KEY = secrets.token_bytes(32)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ListOverdue(Input):
    op: Literal["list_overdue_invoices"]
    days: Annotated[StrictInt, Field(ge=0, le=3650)]


class DraftReminders(Input):
    op: Literal["draft_reminders"]
    when: Literal["has_findings"]


class Definition(Input):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    cron: str = Field(min_length=1, max_length=100)
    timezone: str = Field(min_length=1, max_length=100)
    catch_up: Literal["latest", "each"]
    steps: list[Annotated[ListOverdue | DraftReminders, Field(discriminator="op")]] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def validate_chain(self):
        if not isinstance(self.steps[0], ListOverdue) or any(isinstance(s, ListOverdue) for s in self.steps[1:]):
            raise ValueError("Start with an overdue invoice check, then optionally draft reminders.")
        return self


class Instruction(Input):
    instruction: str = Field(min_length=1, max_length=2000)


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


def preview_token(definition: dict, task_id: int | None) -> str:
    snapshot = json.dumps([WORKSPACE, task_id, definition], sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(_PREVIEW_KEY, snapshot, hashlib.sha256).hexdigest()


def verify_preview(token: str, definition: dict, task_id: int | None) -> None:
    if not hmac.compare_digest(token.encode(), preview_token(definition, task_id).encode()):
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
async def interpret_task(body: Instruction) -> dict:
    from susunai_agents.studio_authoring import interpret

    answer = await interpret(body.instruction)
    if "definition" in answer:
        try:
            Definition.model_validate(answer["definition"])
        except ValueError:
            return {"clarification": "The instruction needs an edit. Choose supported steps and a schedule in the editor."}
    return answer


@router.post("/preview")
async def preview(body: Preview, session: Session) -> dict:
    definition = body.definition.model_dump()
    async with operation(session):
        proposal = await studio.preview(session, WORKSPACE, definition, task_id=body.task_id)
    return {"definition": definition, "occurrences": proposal["next_occurrences"], "result": proposal["example"],
            "preview_token": preview_token(definition, body.task_id)}


@router.get("/tasks")
async def tasks(session: Session) -> dict:
    return {"tasks": [task_view(t) for t in await studio.list_tasks(session, WORKSPACE)]}


@router.post("/tasks")
async def save(body: Save, session: Session) -> dict:
    definition = body.definition.model_dump()
    verify_preview(body.preview_token, definition, body.task_id)
    async with operation(session, write=True):
        saved = await studio.save_version(session, WORKSPACE, definition, task_id=body.task_id)
    return task_view(saved)


@router.post("/tasks/{task_id}/activate")
async def activate(task_id: int, body: Activate, session: Session) -> dict:
    async with operation(session, write=True):
        task = await studio.get_task(session, WORKSPACE, task_id)
        if body.version != task["latest_version"]:
            raise HTTPException(409, "A newer draft is available. Preview the latest version.")
        key_id = task_id
        if body.version == 1 and hmac.compare_digest(body.preview_token.encode(), preview_token(task["definition"], None).encode()):
            key_id = None
        verify_preview(body.preview_token, task["definition"], key_id)
        saved = await studio.activate(session, WORKSPACE, task_id, body.version)
    return task_view(saved)


@router.get("/tasks/{task_id}/counts")
async def counts(task_id: int, session: Session) -> dict:
    async with operation(session):
        task = await studio.get_task(session, WORKSPACE, task_id)
        return {key: task[key] for key in ('pending_drafts', 'approved_sends')}


@router.get("/tasks/{task_id}/runs")
async def runs(task_id: int, session: Session) -> dict:
    async with operation(session):
        history = await studio.list_runs(session, WORKSPACE, task_id)
        latest = history[0]["result"] if history else {}
        ids = {row["transaction_id"] for row in latest.get("findings", [])}
        return {"runs": history, "invoice_holds": await studio_views.invoice_holds(session, WORKSPACE, ids)}


@router.post("/tasks/{task_id}/run")
async def manual(task_id: int, session: Session, idempotency_key: Annotated[str | None, Header(max_length=100)] = None) -> dict:
    async with operation(session, write=True):
        return await studio.run_now(session, WORKSPACE, task_id, request_key=idempotency_key or uuid4().hex)


@router.post("/tasks/{task_id}/{action}")
async def change_state(task_id: int, action: Literal["pause", "resume", "disable"], session: Session) -> dict:
    async with operation(session, write=True):
        return task_view(await studio.change_state(session, WORKSPACE, task_id, action))


@router.get("/attention")
async def attention(session: Session) -> dict:
    return {"findings": await studio_views.attention(session, WORKSPACE)}


@router.post("/invoices/{transaction_id}/hold")
async def hold(transaction_id: int, body: Hold, session: Session) -> dict:
    async with operation(session, write=True):
        return await studio_operations.set_invoice_hold(session, WORKSPACE, transaction_id, body.reason, now=now())
