"""Company Brain: what let jer has learned (Slice 6a — list, inspect, confirm, edit, forget, teach, relearn) and
what the company has agreed (Slice 6b — knowledge documents, uploads, the company profile, retrieval preview)."""

from __future__ import annotations

import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import get_settings
from backend.db import get_session
from backend.routes.agent_deps import get_learner
from backend.services import knowledge as kb
from backend.services import memory as svc
from backend.services import policy_store
from backend.services.audit import commit_and_publish, discard_pending

router = APIRouter(prefix="/brain", tags=["brain"])

Status = Literal["proposed", "active", "archived"]
Scope = Literal["workspace", "counterparty", "person", "category"]


async def _owner(session: AsyncSession) -> str:
    ws = await policy_store.get_workspace(session)
    return ws.owner_name if ws else "Chuan Zhe"


async def _run(session: AsyncSession, coro: Any) -> Any:
    try:
        result = await coro
        await commit_and_publish(session)
        return result
    except svc.BrainError as exc:
        discard_pending(session)
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


async def _detail(session: AsyncSession, memory_id: int) -> dict[str, Any]:
    try:
        mem = await svc.get(session, memory_id)
    except svc.BrainError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return svc.view(mem, await svc.evidence_of(session, mem.id))


@router.get("/memories")
async def list_memories(
    status: Status | None = None,
    scope: Scope | None = None,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return {
        "items": await svc.list_memories(session, status=status, scope=scope, q=q),
        "counts": await svc.counts(session),
    }


@router.get("/memories/{memory_id}")
async def get_memory(memory_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await _detail(session, memory_id)


class FactBody(BaseModel):
    statement: str = Field(min_length=3, max_length=300)
    scope: Scope = "workspace"
    label: str | None = Field(default=None, max_length=200)


@router.post("/memories", status_code=201)
async def add_fact(body: FactBody, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    mem = await _run(
        session,
        svc.add_fact(session, statement=body.statement, scope=body.scope, label=body.label, by=await _owner(session)),
    )
    return {"memory": await _detail(session, mem.id), "counts": await svc.counts(session)}


class EditBody(BaseModel):
    statement: str = Field(min_length=3, max_length=300)


@router.put("/memories/{memory_id}")
async def edit_memory(memory_id: int, body: EditBody, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _run(session, svc.edit(session, memory_id, statement=body.statement, by=await _owner(session)))
    return {"memory": await _detail(session, memory_id), "counts": await svc.counts(session)}


@router.post("/memories/{memory_id}/confirm")
async def confirm_memory(memory_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _run(session, svc.confirm(session, memory_id, by=await _owner(session)))
    return {"memory": await _detail(session, memory_id), "counts": await svc.counts(session)}


@router.post("/memories/{memory_id}/forget")
async def forget_memory(memory_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _run(session, svc.forget(session, memory_id, by=await _owner(session)))
    return {"memory": await _detail(session, memory_id), "counts": await svc.counts(session)}


@router.get("/search")
async def search(
    q: str = Query(min_length=2, max_length=200),
    counterparty: str | None = Query(default=None, max_length=200),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Return the cited answer and the scored documents and memories behind the lookup."""
    found = await svc.search(session, q, k=8, statuses=("active", "proposed"))
    about = counterparty or await kb.detect_counterparty(session, q)
    hits, answer = await kb.lookup_answer(session, q, counterparty=about)
    if answer is None and (facts := kb.cited_facts(found, about)):
        answer = {"text": facts[0]["quote"], "citation": facts[0]}
    return {
        "query": q,
        "answer": answer,
        "counterparty": about,
        "memories": [{**svc.view(m), "score": score} for m, score in found],
        "chunks": [h.view() for h in hits],
        "min_similarity": kb.MIN_SIMILARITY,
    }


# --------------------------------------------------------------------------------------------------- knowledge (6b)

Kind = Literal["company_profile", "supplier_terms", "customer_terms", "price_list", "sop", "reference"]
DocKind = Literal["supplier_terms", "customer_terms", "price_list", "sop", "reference"]


async def _kb_run(session: AsyncSession, coro: Any) -> Any:
    try:
        result = await coro
        await commit_and_publish(session)
        return result
    except kb.KnowledgeError as exc:
        discard_pending(session)
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


async def _kb_detail(session: AsyncSession, doc_id: int) -> dict[str, Any]:
    try:
        doc = await kb.get_document(session, doc_id)
    except kb.KnowledgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    chunks = await kb.chunks_of(session, doc.id)
    return kb.view(doc, chunk_count=len(chunks), with_body=True, chunks=chunks)


@router.get("/knowledge")
async def list_knowledge(
    status: Literal["active", "archived"] | None = "active",
    kind: Kind | None = None,
    q: str | None = Query(default=None, max_length=100),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return {"items": await kb.list_documents(session, status=status, kind=kind, q=q), "counts": await kb.counts(session)}


@router.get("/knowledge/{doc_id}")
async def get_knowledge(doc_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    return await _kb_detail(session, doc_id)


class KnowledgeBody(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    kind: DocKind
    body: str = Field(min_length=20, max_length=kb.MAX_BODY_CHARS)
    counterparty_name: str | None = Field(default=None, max_length=200)


@router.post("/knowledge", status_code=201)
async def add_knowledge(body: KnowledgeBody, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    doc = await _kb_run(
        session,
        kb.create_document(session, title=body.title, kind=body.kind, body=body.body, counterparty_name=body.counterparty_name,
                           by=await _owner(session)),  # fmt: skip
    )
    return {"document": await _kb_detail(session, doc.id), "counts": await kb.counts(session)}


@router.post("/knowledge/upload", status_code=201)
async def upload_knowledge(
    file: UploadFile = File(...),
    kind: DocKind = Form("reference"),
    title: str | None = Form(default=None, max_length=200),
    counterparty_name: str | None = Form(default=None, max_length=200),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """``.md`` / ``.txt`` / a PDF with a text layer. Scanned PDFs are refused with a clear message (422)."""
    limit = get_settings().max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"File is larger than {get_settings().max_upload_mb} MB.")
    if not data:
        raise HTTPException(status_code=400, detail="The file is empty.")
    filename = (file.filename or "upload.txt").rsplit("/", 1)[-1]
    try:
        text, media = kb.extract_upload(filename, data)
    except kb.KnowledgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    default_title = re.sub(r"[-_]+", " ", filename.rsplit(".", 1)[0]).strip().capitalize() or "Uploaded document"

    async def _save() -> Any:
        stored = await kb.store_upload(session, filename=filename, data=data, media_type=media)
        return await kb.create_document(
            session, title=(title or "").strip() or default_title[:200], kind=kind, body=text,
            counterparty_name=counterparty_name, source="upload", document_id=stored.id, by=await _owner(session),
        )  # fmt: skip

    doc = await _kb_run(session, _save())
    return {"document": await _kb_detail(session, doc.id), "counts": await kb.counts(session)}


class KnowledgeEdit(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    kind: DocKind | None = None
    body: str | None = Field(default=None, min_length=20, max_length=kb.MAX_BODY_CHARS)
    counterparty_name: str | None = Field(default=None, max_length=200)


@router.put("/knowledge/{doc_id}")
async def edit_knowledge(doc_id: int, body: KnowledgeEdit, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if "counterparty_name" in body.model_fields_set:
        extra["counterparty_name"] = body.counterparty_name
    await _kb_run(
        session,
        kb.update_document(session, doc_id, title=body.title, kind=body.kind, body=body.body, by=await _owner(session), **extra),
    )
    return {"document": await _kb_detail(session, doc_id), "counts": await kb.counts(session)}


@router.post("/knowledge/{doc_id}/archive")
async def archive_knowledge(doc_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await _kb_run(session, kb.archive_document(session, doc_id, by=await _owner(session)))
    return {"document": await _kb_detail(session, doc_id), "counts": await kb.counts(session)}


@router.get("/company-profile")
async def get_company_profile(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    doc = await kb.get_profile(session)
    ws = await policy_store.get_workspace(session)
    return {
        "company_name": ws.company_name if ws else None,
        "profile": await _kb_detail(session, doc.id) if doc else None,
        "summary": kb.profile_summary(doc),
    }


class ProfileBody(BaseModel):
    body: str = Field(min_length=20, max_length=kb.MAX_BODY_CHARS)


@router.put("/company-profile")
async def put_company_profile(body: ProfileBody, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    ws = await policy_store.get_workspace(session)
    doc = await _kb_run(
        session, kb.put_profile(session, body=body.body, by=await _owner(session), company=ws.company_name if ws else None)
    )
    return {"company_name": ws.company_name if ws else None, "profile": await _kb_detail(session, doc.id),
            "summary": kb.profile_summary(doc)}  # fmt: skip


@router.post("/relearn")
async def relearn(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Forget what was learned (facts you added stay) and read every owner decision on the audit trail again."""
    summary = await get_learner().relearn(session, by=await _owner(session))
    return {"summary": summary.to_dict(), "counts": await svc.counts(session)}
