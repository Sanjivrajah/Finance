"""Invoice Design Template & Outbound Invoice endpoints."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.clock import Clock, get_clock
from backend.db import get_session
from backend.services import invoices as svc
from backend.services import ledger

router = APIRouter(prefix="/invoices", tags=["invoices"])


def _http(exc: svc.InvoiceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


# --------------------------------------------------------------------------------------
# Template Studio
# --------------------------------------------------------------------------------------


@router.get("/template")
async def get_template(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    tpl = await svc.get_or_create_template(session)
    await session.commit()
    return svc.serialize_template(tpl)


class TemplateUpdateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    layout_style: Literal["classic", "minimal", "modern"] | None = None
    accent_color: str | None = Field(default=None, max_length=16)
    company_name: str | None = Field(default=None, max_length=200)
    ssm_number: str | None = Field(default=None, max_length=80)
    company_address: str | None = Field(default=None, max_length=1000)
    company_email: str | None = Field(default=None, max_length=200)
    company_phone: str | None = Field(default=None, max_length=60)
    show_logo: bool | None = None
    invoice_prefix: str | None = Field(default=None, max_length=20)
    next_number: int | None = Field(default=None, ge=1, le=9999999)
    default_terms_days: int | None = Field(default=None, ge=0, le=365)
    default_sst_pct: int | None = Field(default=None, ge=0, le=100)
    bank_name: str | None = Field(default=None, max_length=120)
    bank_account_name: str | None = Field(default=None, max_length=200)
    bank_account_no: str | None = Field(default=None, max_length=80)
    show_duitnow_qr: bool | None = None
    duitnow_id: str | None = Field(default=None, max_length=80)
    footer_notes: str | None = Field(default=None, max_length=2000)


@router.put("/template")
async def put_template(
    body: TemplateUpdateBody,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    try:
        return await svc.update_template(session, body.model_dump(exclude_unset=True))
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.post("/template/logo")
async def upload_logo(
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    data = await file.read()
    try:
        return await svc.save_template_logo(
            session,
            data=data,
            media_type=file.content_type or "image/png",
            filename=file.filename,
        )
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.get("/template/logo")
async def get_logo(session: AsyncSession = Depends(get_session)) -> FileResponse:
    tpl = await svc.get_or_create_template(session)
    if not tpl.logo_path:
        raise HTTPException(status_code=404, detail="No logo uploaded")
    path = ledger.resolve_document_path(tpl.logo_path)
    if path is None:
        raise HTTPException(status_code=404, detail="Logo file missing")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=300"})


# --------------------------------------------------------------------------------------
# Customers autocomplete
# --------------------------------------------------------------------------------------


@router.get("/customers")
async def list_customers(
    q: str | None = Query(default=None, max_length=120),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return {"customers": await svc.suggest_customers(session, q=q)}


# --------------------------------------------------------------------------------------
# Invoices CRUD & Send Pipeline
# --------------------------------------------------------------------------------------


class LineItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1, max_length=300)
    qty: float | int | str = Field(default=1)
    unit_price_sen: int = Field(ge=0)


class CreateInvoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_name: str = Field(min_length=1, max_length=200)
    customer_email: str = Field(default="", max_length=255)
    customer_address: str | None = Field(default=None, max_length=1000)
    invoice_number: str | None = Field(default=None, max_length=40)
    issue_date: str | None = None
    due_date: str | None = None
    terms_days: int | None = Field(default=None, ge=0, le=365)
    line_items: list[LineItemBody] = Field(min_length=1, max_length=100)
    discount_sen: int = Field(default=0, ge=0)
    sst_pct: int | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)
    email_subject: str | None = Field(default=None, max_length=300)
    email_body: str | None = Field(default=None, max_length=4000)


class UpdateInvoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_name: str | None = Field(default=None, min_length=1, max_length=200)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_address: str | None = Field(default=None, max_length=1000)
    issue_date: str | None = None
    due_date: str | None = None
    line_items: list[LineItemBody] | None = Field(default=None, min_length=1, max_length=100)
    discount_sen: int | None = Field(default=None, ge=0)
    sst_pct: int | None = Field(default=None, ge=0, le=100)
    notes: str | None = Field(default=None, max_length=2000)
    email_subject: str | None = Field(default=None, max_length=300)
    email_body: str | None = Field(default=None, max_length=4000)


class SendInvoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email_subject: str | None = Field(default=None, max_length=300)
    email_body: str | None = Field(default=None, max_length=4000)


@router.get("")
async def list_invoices(
    status: str | None = Query(default=None, max_length=30),
    q: str | None = Query(default=None, max_length=120),
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    items = await svc.list_invoices(session, status=status, q=q, now=clk.now())
    return {"invoices": items}


@router.post("", status_code=201)
async def create_invoice(
    body: CreateInvoiceBody,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    try:
        inv = await svc.create_invoice(session, body.model_dump(), created_via="ui", now=clk.now())
        return {"invoice": svc.serialize_invoice(inv, now=clk.now())}
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.get("/{invoice_id}")
async def get_invoice(
    invoice_id: int,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    try:
        inv = await svc.get_invoice(session, invoice_id)
        return {"invoice": svc.serialize_invoice(inv, now=clk.now())}
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.put("/{invoice_id}")
async def update_invoice(
    invoice_id: int,
    body: UpdateInvoiceBody,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    try:
        inv = await svc.update_invoice(session, invoice_id, body.model_dump(exclude_unset=True), now=clk.now())
        return {"invoice": svc.serialize_invoice(inv, now=clk.now())}
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.get("/{invoice_id}/pdf")
async def get_invoice_pdf(
    invoice_id: int,
    session: AsyncSession = Depends(get_session),
) -> Response:
    try:
        pdf_bytes, filename = await svc.render_invoice_pdf_bytes(session, invoice_id)
    except svc.InvoiceError as exc:
        raise _http(exc) from exc
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/{invoice_id}/send")
async def send_invoice(
    invoice_id: int,
    body: SendInvoiceBody | None = None,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    body = body or SendInvoiceBody()
    try:
        return await svc.schedule_send_invoice(
            session,
            invoice_id,
            email_subject=body.email_subject,
            email_body=body.email_body,
            decided_via="ui",
            now=clk.now(),
        )
    except svc.InvoiceError as exc:
        raise _http(exc) from exc


@router.post("/{invoice_id}/undo-send")
async def undo_send_invoice(
    invoice_id: int,
    session: AsyncSession = Depends(get_session),
    clk: Clock = Depends(get_clock),
) -> dict[str, Any]:
    try:
        return await svc.undo_send_invoice(session, invoice_id, now=clk.now())
    except svc.InvoiceError as exc:
        raise _http(exc) from exc
