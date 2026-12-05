"""Serve stored proof documents (receipt photos, invoice PDFs, voice notes)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.db import get_session
from backend.models import Document
from backend.services import ledger

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/{document_id}/file")
async def document_file(document_id: int, session: AsyncSession = Depends(get_session)) -> FileResponse:
    doc = await session.get(Document, document_id)
    if doc is None or doc.workspace_id != current_workspace() or not doc.file_path:
        raise HTTPException(status_code=404, detail="Document not found")
    path = ledger.resolve_document_path(doc.file_path)
    if path is None:
        raise HTTPException(status_code=404, detail="Original file is missing from the vault")
    return FileResponse(
        path,
        media_type=doc.media_type or "application/octet-stream",
        filename=doc.filename or path.name,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=300"},
    )
