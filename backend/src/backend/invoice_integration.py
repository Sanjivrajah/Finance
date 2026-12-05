"""Finance entry-point adapters for the pinned invoice routes."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.core.events import event_bus
from backend.db import get_session, get_session_factory, run_for_workspaces
from backend.models import EmailMessage, Invoice, Transaction
from backend.services.auth import stream_session_active
from backend.routes import invoice_voice, invoices
from backend.services.invoices import dispatch_due_invoices


def invoices_enabled(request: Request) -> None:
    if not request.app.state.invoices_enabled:
        raise HTTPException(503, "Enable the local invoice service to use invoices.")


router = APIRouter(dependencies=[Depends(invoices_enabled)])


@router.get("/invoices/receivables")
async def receivables(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Invoice, Transaction).join(
        Transaction, Invoice.transaction_id == Transaction.id,
    ).where(Invoice.workspace_id == current_workspace()).order_by(Transaction.id.desc()))).all()
    return {"entries": [{
        "id": txn.id, "record_code": txn.record_code, "reference_no": txn.reference_no,
        "due_date": txn.due_date, "counterparty_name": txn.counterparty_name, "amount_sen": txn.amount_sen,
        "pdf_url": f"/api/documents/{txn.document_id}/file",
    } for _, txn in rows]}


@router.get("/invoices/sent")
async def sent(session: AsyncSession = Depends(get_session)):
    rows = (await session.execute(select(Invoice, EmailMessage).join(
        EmailMessage, Invoice.email_message_id == EmailMessage.id,
    ).where(Invoice.workspace_id == current_workspace(), Invoice.status == "sent")
        .order_by(Invoice.sent_at.desc()))).all()
    return {"messages": [{
        "id": message.id, "to": message.to_addr, "subject": message.subject, "body": message.body_text,
        "sent_at": invoice.sent_at, "invoice_number": invoice.invoice_number, "provider": message.provider,
        "pdf_url": f"/api/documents/{message.document_id}/file",
    } for invoice, message in rows]}


@router.get("/invoices/events")
async def invoice_events(request: Request):
    async def events():
        queue = event_bus.subscribe()
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    if not await stream_session_active(request):
                        return
                    yield ": heartbeat\n\n"
                    continue
                if not await stream_session_active(request):
                    return
                if event.type.startswith("invoice.") or event.data.get("invoice_id"):
                    yield "event: invoice.changed\ndata: {}\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def run_invoice_delivery() -> None:
    async def tick():
        async with get_session_factory()() as session:
            await dispatch_due_invoices(session)

    while True:
        try:
            await run_for_workspaces(tick)
        except (SQLAlchemyError, OSError):
            logging.getLogger(__name__).exception("Invoice delivery tick failed")
        await asyncio.sleep(1)


@asynccontextmanager
async def invoice_lifespan() -> AsyncIterator[None]:
    worker = None
    if os.getenv("FINANCE_INVOICE_WORKER") == "1":
        worker = asyncio.create_task(run_invoice_delivery())
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


def mount_invoicing(app: FastAPI) -> None:
    # Web and MCP replicas can serve invoice requests while one designated worker handles delivery.
    app.state.invoices_enabled = os.getenv("FINANCE_INVOICE_API") == "1" or os.getenv("FINANCE_INVOICE_WORKER") == "1"
    app.include_router(router, prefix="/api")
    for module in (invoices, invoice_voice):
        app.include_router(module.router, prefix="/api", dependencies=[Depends(invoices_enabled)])
