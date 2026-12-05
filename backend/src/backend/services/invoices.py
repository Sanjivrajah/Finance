"""Invoice Design Template & Outbound Customer Invoice service.

Handles:
* Workspace ``InvoiceTemplate`` configuration (layout preset, accent color, logo, SSM, bank/DuitNow QR, defaults).
* Customer autocomplete from past AR transactions, follow-ups, emails, and invoices.
* Integer-sen invoice totals calculation and sequential ``INV-xxxx`` allocation.
* Pure-Python PDF generation via ``invoice_pdf.render_invoice_pdf`` saved into the ``documents`` vault.
* 8-second Undo send pipeline (``schedule_send_invoice`` -> ``undo_send_invoice`` | ``dispatch_due_invoices``)
  with full closed-loop wiring into ``email_messages`` (Inbox), ``transactions`` (AR Ledger, Treasury,
  Bank CSV matching, and Chaser overdue follow-ups), ``audit_events``, and SSE live events.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.channels import duitnow_qr, mail
from backend.config import get_settings
from backend.core import clock
from backend.models import (
    Document,
    EmailMessage,
    FollowUp,
    Invoice,
    InvoiceTemplate,
    Transaction,
    WorkspaceSettings,
)
from backend.services import chaser as chaser_svc
from backend.services import invoice_pdf, ledger
from backend.services.audit import commit_and_publish, queue_event, record_step

log = logging.getLogger("finance.invoices")
KL = ZoneInfo("Asia/Kuala_Lumpur")
ACTOR = "Invoicing"
LAYOUT_STYLES = ("classic", "minimal", "modern")
LOGO_TYPES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
}


class InvoiceError(ValueError):
    """Invalid invoice or template request (mapped to HTTP 4xx)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _aware(at: datetime | None) -> datetime | None:
    if at is None:
        return None
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _kl_today(now: datetime | None = None) -> date:
    return (now or clock.now()).astimezone(KL).date()


def _rm(sen: int) -> str:
    return invoice_pdf.format_rm(sen)


def _valid_hex(color: str | None) -> str:
    raw = (color or "").strip()
    if re.fullmatch(r"#[0-9A-Fa-f]{6}", raw):
        return raw.upper()
    if re.fullmatch(r"#[0-9A-Fa-f]{3}", raw):
        return "#" + "".join(c * 2 for c in raw[1:]).upper()
    return "#1D4ED8"


# --------------------------------------------------------------------------------------
# Template CRUD
# --------------------------------------------------------------------------------------


async def get_or_create_template(
    session: AsyncSession, workspace_id: int | None = None, *, lock: bool = False
) -> InvoiceTemplate:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(InvoiceTemplate).where(InvoiceTemplate.workspace_id == workspace_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    tpl = (await session.execute(stmt)).scalar_one_or_none()
    if tpl is not None:
        return tpl

    ws = await session.get(WorkspaceSettings, workspace_id)
    company_name = ws.company_name if ws else "Kopi & Co Sdn Bhd"
    tpl = InvoiceTemplate(
        workspace_id=workspace_id,
        layout_style="classic",
        accent_color="#1D4ED8",
        company_name=company_name,
        company_email=mail.extract_email_addr(mail.default_from_addr()) or "finance@kopico.my",
        show_logo=True,
        invoice_prefix="INV-",
        next_number=1052,
        default_terms_days=14,
        default_sst_pct=0,
        show_duitnow_qr=True,
        footer_notes="Thank you for your business. Please include the invoice number in your payment reference.",
    )
    session.add(tpl)
    await session.flush()
    return tpl


def serialize_template(tpl: InvoiceTemplate) -> dict[str, Any]:
    has_logo = bool(tpl.logo_path and ledger.resolve_document_path(tpl.logo_path))
    return {
        "id": tpl.id,
        "workspace_id": tpl.workspace_id,
        "layout_style": tpl.layout_style,
        "accent_color": tpl.accent_color,
        "company_name": tpl.company_name or "",
        "ssm_number": tpl.ssm_number or "",
        "company_address": tpl.company_address or "",
        "company_email": tpl.company_email or "",
        "company_phone": tpl.company_phone or "",
        "logo_url": "/api/invoices/template/logo" if has_logo else None,
        "show_logo": bool(tpl.show_logo),
        "invoice_prefix": tpl.invoice_prefix,
        "next_number": tpl.next_number,
        "next_invoice_number": f"{tpl.invoice_prefix}{tpl.next_number}",
        "default_terms_days": tpl.default_terms_days,
        "default_sst_pct": tpl.default_sst_pct,
        "bank_name": tpl.bank_name or "",
        "bank_account_name": tpl.bank_account_name or "",
        "bank_account_no": tpl.bank_account_no or "",
        "show_duitnow_qr": bool(tpl.show_duitnow_qr),
        "duitnow_id": tpl.duitnow_id or "",
        "footer_notes": tpl.footer_notes or "",
        "updated_at": tpl.updated_at.isoformat() if tpl.updated_at else None,
    }


async def update_template(
    session: AsyncSession,
    data: dict[str, Any],
    *,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    tpl = await get_or_create_template(session, workspace_id, lock=True)

    if "layout_style" in data and data["layout_style"] is not None:
        style = str(data["layout_style"]).strip().lower()
        if style not in LAYOUT_STYLES:
            raise InvoiceError(f"Unsupported layout_style: {style}")
        tpl.layout_style = style

    if "accent_color" in data and data["accent_color"] is not None:
        tpl.accent_color = _valid_hex(str(data["accent_color"]))

    for field in (
        "company_name",
        "ssm_number",
        "company_address",
        "company_email",
        "company_phone",
        "bank_name",
        "bank_account_name",
        "bank_account_no",
        "duitnow_id",
        "footer_notes",
    ):
        if field in data:
            val = str(data[field] or "").strip()
            setattr(tpl, field, val or None)

    for bool_field in ("show_logo", "show_duitnow_qr"):
        if bool_field in data and data[bool_field] is not None:
            setattr(tpl, bool_field, bool(data[bool_field]))

    if "invoice_prefix" in data and data["invoice_prefix"] is not None:
        prefix = str(data["invoice_prefix"]).strip()[:20]
        if not prefix:
            raise InvoiceError("Invoice prefix cannot be empty.")
        tpl.invoice_prefix = prefix

    if "next_number" in data and data["next_number"] is not None:
        num = int(data["next_number"])
        if num < 1:
            raise InvoiceError("Next invoice number must be at least 1.")
        tpl.next_number = num

    if "default_terms_days" in data and data["default_terms_days"] is not None:
        terms = int(data["default_terms_days"])
        if terms < 0 or terms > 365:
            raise InvoiceError("Payment terms must be between 0 and 365 days.")
        tpl.default_terms_days = terms

    if "default_sst_pct" in data and data["default_sst_pct"] is not None:
        sst = int(data["default_sst_pct"])
        if sst < 0 or sst > 100:
            raise InvoiceError("SST percentage must be between 0 and 100.")
        tpl.default_sst_pct = sst

    tpl.updated_at = clock.now()
    owner = await chaser_svc._owner(session, workspace_id)
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title="Updated invoice design template",
        summary=f"{tpl.layout_style.title()} layout · prefix {tpl.invoice_prefix} · Net {tpl.default_terms_days}",
        details={"layout_style": tpl.layout_style, "accent_color": tpl.accent_color},
        tier="green",
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "invoice.template_updated",
        agent=owner,
        summary=f"Invoice design saved ({tpl.layout_style})",
        tier="green",
        data={"layout_style": tpl.layout_style},
    )
    await commit_and_publish(session)
    return serialize_template(tpl)


async def save_template_logo(
    session: AsyncSession,
    *,
    data: bytes,
    media_type: str,
    filename: str | None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if media_type not in LOGO_TYPES:
        raise InvoiceError("Logo must be PNG, JPEG, or WebP.")
    if not data or len(data) > 2 * 1024 * 1024:
        raise InvoiceError("Logo file must be under 2 MB.")
    if not ledger.sniff_matches(media_type, data):
        raise InvoiceError("Uploaded file bytes do not match its image type.")

    tpl = await get_or_create_template(session, workspace_id, lock=True)
    sha = ledger.sha256_hex(data)
    ext = LOGO_TYPES[media_type]
    safe_name = ledger.safe_filename(filename or f"logo{ext}", fallback=f"logo{ext}")
    if not safe_name.lower().endswith(ext):
        safe_name = f"logo{ext}"
    rel = ledger.store_file(data, safe_name, sha)
    tpl.logo_path = rel
    tpl.show_logo = True
    tpl.updated_at = clock.now()
    queue_event(
        session,
        "invoice.template_updated",
        agent="System",
        summary="Invoice template logo updated",
        tier="green",
    )
    await commit_and_publish(session)
    return serialize_template(tpl)


# --------------------------------------------------------------------------------------
# Customer autocomplete
# --------------------------------------------------------------------------------------


async def suggest_customers(
    session: AsyncSession,
    *,
    q: str | None = None,
    workspace_id: int | None = None,
) -> list[dict[str, Any]]:
    """Suggest customer name + email pairs from invoices, follow-ups, AR transactions, and emails."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    by_name: dict[str, dict[str, Any]] = {}

    def _put(name: str | None, email: str | None, address: str | None, source: str) -> None:
        clean_name = (name or "").strip()
        if not clean_name:
            return
        key = clean_name.lower()
        clean_email = (email or "").strip()
        clean_addr = (address or "").strip() or None
        existing = by_name.get(key)
        if existing is None:
            by_name[key] = {
                "name": clean_name,
                "email": clean_email,
                "address": clean_addr,
                "source": source,
            }
        else:
            if not existing["email"] and clean_email:
                existing["email"] = clean_email
            if not existing["address"] and clean_addr:
                existing["address"] = clean_addr

    inv_rows = (
        await session.execute(
            select(Invoice)
            .where(Invoice.workspace_id == workspace_id)
            .order_by(Invoice.id.desc())
            .limit(100)
        )
    ).scalars()
    for inv in inv_rows:
        _put(inv.customer_name, inv.customer_email, inv.customer_address, "invoice")

    fu_rows = (
        await session.execute(
            select(FollowUp)
            .where(FollowUp.workspace_id == workspace_id, FollowUp.tab == "ar_overdue", FollowUp.channel == "email")
            .order_by(FollowUp.id.desc())
            .limit(100)
        )
    ).scalars()
    for fu in fu_rows:
        _put(fu.counterparty_name, fu.recipient_contact, None, "follow_up")

    tx_rows = (
        await session.execute(
            select(Transaction, Document)
            .outerjoin(Document, Transaction.document_id == Document.id)
            .where(
                Transaction.workspace_id == workspace_id,
                Transaction.direction == "in",
                Transaction.type == "invoice",
                Transaction.counterparty_name.is_not(None),
            )
            .order_by(Transaction.id.desc())
            .limit(100)
        )
    ).all()
    for txn, doc in tx_rows:
        cust = ((doc.extracted_json or {}).get("customer") or {}) if doc and doc.extracted_json else {}
        _put(txn.counterparty_name, cust.get("email"), cust.get("address"), "ledger")

    items = list(by_name.values())
    if q and q.strip():
        needle = q.strip().lower()
        items = [
            c
            for c in items
            if needle in c["name"].lower() or needle in (c["email"] or "").lower()
        ]
    items.sort(key=lambda c: (0 if c["email"] else 1, c["name"].lower()))
    return items[:25]


# --------------------------------------------------------------------------------------
# Totals calculation (strict integer sen)
# --------------------------------------------------------------------------------------


def compute_totals(
    raw_items: list[dict[str, Any]],
    *,
    discount_sen: int = 0,
    sst_pct: int = 0,
) -> tuple[list[dict[str, Any]], int, int, int, int]:
    """Normalize line items and compute ``(items, subtotal_sen, discount_sen, sst_sen, total_sen)``."""
    if not raw_items:
        raise InvoiceError("Add at least one line item.")

    items: list[dict[str, Any]] = []
    subtotal_sen = 0
    for idx, raw in enumerate(raw_items, start=1):
        desc = str(raw.get("description") or "").strip()
        if not desc:
            raise InvoiceError(f"Line item #{idx} needs a description.")
        try:
            qty_dec = Decimal(str(raw.get("qty", 1)))
        except (InvalidOperation, ValueError) as exc:
            raise InvoiceError(f"Line item #{idx} has an invalid quantity.") from exc
        if qty_dec <= 0:
            raise InvoiceError(f"Line item #{idx} quantity must be greater than zero.")

        unit_sen = int(raw.get("unit_price_sen") or 0)
        if unit_sen < 0:
            raise InvoiceError(f"Line item #{idx} unit price cannot be negative.")

        line_total_sen = int((qty_dec * Decimal(unit_sen)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        subtotal_sen += line_total_sen
        qty_norm = qty_dec.normalize()
        qty_val: int | str
        if qty_norm == qty_norm.to_integral_value():
            qty_val = int(qty_norm)
        else:
            qty_val = format(qty_norm, "f").rstrip("0").rstrip(".")
        items.append(
            {
                "description": desc,
                "qty": qty_val,
                "unit_price_sen": unit_sen,
                "line_total_sen": line_total_sen,
            }
        )

    disc = max(0, min(int(discount_sen or 0), subtotal_sen))
    taxable_sen = max(0, subtotal_sen - disc)
    pct = max(0, min(int(sst_pct or 0), 100))
    sst_sen = int((Decimal(taxable_sen) * Decimal(pct) / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    total_sen = taxable_sen + sst_sen
    return items, subtotal_sen, disc, sst_sen, total_sen


# --------------------------------------------------------------------------------------
# Invoice CRUD & PDF
# --------------------------------------------------------------------------------------


async def get_invoice(
    session: AsyncSession,
    invoice_id: int,
    workspace_id: int | None = None,
    *,
    lock: bool = False,
) -> Invoice:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Invoice).where(Invoice.id == invoice_id, Invoice.workspace_id == workspace_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    inv = (await session.execute(stmt)).scalar_one_or_none()
    if inv is None:
        raise InvoiceError("Invoice not found.", 404)
    return inv


def default_email_copy(inv: Invoice, company_name: str) -> tuple[str, str]:
    subject = f"Invoice {inv.invoice_number} from {company_name} ({_rm(inv.total_sen)})"
    due_label = invoice_pdf._format_date(inv.due_date)
    body = (
        f"Hi {inv.customer_name},\n\n"
        f"Please find attached invoice {inv.invoice_number} for {_rm(inv.total_sen)}, due on {due_label}.\n\n"
        f"You can pay via bank transfer or scan the DuitNow QR code attached in the invoice.\n\n"
        f"Thank you for your business,\n{company_name}"
    )
    return subject, body


def serialize_invoice(inv: Invoice, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or clock.now()
    undo_ms = 0
    sa = _aware(inv.send_after)
    if inv.status == "scheduled" and sa is not None:
        undo_ms = max(int((sa - now).total_seconds() * 1000), 0)
    return {
        "id": inv.id,
        "workspace_id": inv.workspace_id,
        "invoice_number": inv.invoice_number,
        "status": inv.status,
        "customer_name": inv.customer_name,
        "customer_email": inv.customer_email,
        "customer_address": inv.customer_address or "",
        "issue_date": inv.issue_date.isoformat(),
        "due_date": inv.due_date.isoformat(),
        "line_items": list(inv.line_items_json or []),
        "subtotal_sen": int(inv.subtotal_sen),
        "discount_sen": int(inv.discount_sen),
        "sst_pct": int(inv.sst_pct),
        "sst_sen": int(inv.sst_sen),
        "total_sen": int(inv.total_sen),
        "notes": inv.notes or "",
        "email_subject": inv.email_subject or "",
        "email_body": inv.email_body or "",
        "document_id": inv.document_id,
        "pdf_url": f"/api/invoices/{inv.id}/pdf",
        "transaction_id": inv.transaction_id,
        "email_message_id": inv.email_message_id,
        "approval_id": inv.approval_id,
        "send_after": inv.send_after.isoformat() if inv.send_after else None,
        "undo_ms_left": undo_ms,
        "sent_at": inv.sent_at.isoformat() if inv.sent_at else None,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
        "updated_at": inv.updated_at.isoformat() if inv.updated_at else None,
    }


async def list_invoices(
    session: AsyncSession,
    *,
    status: str | None = None,
    q: str | None = None,
    workspace_id: int | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Invoice).where(Invoice.workspace_id == workspace_id)
    if status and status != "all":
        stmt = stmt.where(Invoice.status == status)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Invoice.invoice_number.ilike(like),
                Invoice.customer_name.ilike(like),
                Invoice.customer_email.ilike(like),
            )
        )
    rows = list((await session.execute(stmt.order_by(Invoice.id.desc()).limit(100))).scalars())
    now = now or clock.now()
    return [serialize_invoice(r, now=now) for r in rows]


async def _allocate_invoice_number(session: AsyncSession, tpl: InvoiceTemplate, workspace_id: int) -> str:
    prefix = tpl.invoice_prefix or "INV-"
    num = max(1, int(tpl.next_number or 1001))
    while True:
        candidate = f"{prefix}{num}"
        existing = (
            await session.execute(
                select(Invoice.id).where(Invoice.workspace_id == workspace_id, Invoice.invoice_number == candidate)
            )
        ).scalar_one_or_none()
        if existing is None:
            tpl.next_number = num + 1
            return candidate
        num += 1


async def create_invoice(
    session: AsyncSession,
    payload: dict[str, Any],
    *,
    created_via: str = "ui",
    workspace_id: int | None = None,
    now: datetime | None = None,
    commit: bool = True,
) -> Invoice:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    tpl = await get_or_create_template(session, workspace_id, lock=True)

    customer_name = str(payload.get("customer_name") or "").strip()
    if not customer_name:
        raise InvoiceError("Customer name is required.")
    customer_email = str(payload.get("customer_email") or "").strip()
    if not customer_email or "@" not in customer_email:
        # Look up known customer email automatically if omitted
        if not customer_email:
            matches = await suggest_customers(session, q=customer_name, workspace_id=workspace_id)
            exact = next((m for m in matches if m["name"].lower() == customer_name.lower() and m["email"]), None)
            if exact:
                customer_email = exact["email"]
        if not customer_email or "@" not in customer_email:
            raise InvoiceError("A valid customer email address is required.")

    issue_raw = payload.get("issue_date")
    issue_date = date.fromisoformat(str(issue_raw)) if issue_raw else _kl_today(now)
    terms_days = payload.get("terms_days")
    due_raw = payload.get("due_date")
    if due_raw:
        due_date = date.fromisoformat(str(due_raw))
    else:
        days = int(terms_days) if terms_days is not None else int(tpl.default_terms_days or 14)
        due_date = issue_date + timedelta(days=max(0, days))

    sst_pct = int(payload["sst_pct"]) if payload.get("sst_pct") is not None else int(tpl.default_sst_pct or 0)
    discount_sen = int(payload.get("discount_sen") or 0)
    items, subtotal_sen, disc_sen, sst_sen, total_sen = compute_totals(
        list(payload.get("line_items") or []),
        discount_sen=discount_sen,
        sst_pct=sst_pct,
    )

    custom_no = str(payload.get("invoice_number") or "").strip()
    if custom_no:
        dup = (
            await session.execute(
                select(Invoice.id).where(Invoice.workspace_id == workspace_id, Invoice.invoice_number == custom_no)
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise InvoiceError(f"Invoice number {custom_no} already exists.", 409)
        invoice_number = custom_no
    else:
        invoice_number = await _allocate_invoice_number(session, tpl, workspace_id)

    company_name = tpl.company_name or await chaser_svc._company(session, workspace_id)
    inv = Invoice(
        workspace_id=workspace_id,
        invoice_number=invoice_number,
        status="draft",
        customer_name=customer_name,
        customer_email=customer_email,
        customer_address=str(payload.get("customer_address") or "").strip() or None,
        issue_date=issue_date,
        due_date=due_date,
        line_items_json=items,
        subtotal_sen=subtotal_sen,
        discount_sen=disc_sen,
        sst_pct=sst_pct,
        sst_sen=sst_sen,
        total_sen=total_sen,
        notes=str(payload.get("notes") or "").strip() or None,
        created_at=now,
        updated_at=now,
    )
    default_subj, default_body = default_email_copy(inv, company_name)
    inv.email_subject = str(payload.get("email_subject") or "").strip() or default_subj
    inv.email_body = str(payload.get("email_body") or "").strip() or default_body
    session.add(inv)
    await session.flush()

    actor_name = await chaser_svc._owner(session, workspace_id) if created_via == "ui" else "Voice CFO"
    actor_type = "human" if created_via == "ui" else "agent"
    await record_step(
        session,
        actor_type=actor_type,
        actor_name=actor_name,
        step_title=f"Drafted invoice {inv.invoice_number} for {inv.customer_name}",
        summary=f"{_rm(inv.total_sen)} · due {invoice_pdf._format_date(inv.due_date)} · {inv.customer_email}",
        details={"invoice_id": inv.id, "invoice_number": inv.invoice_number, "created_via": created_via},
        tier="green",
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "invoice.created",
        agent=actor_name,
        summary=f"Invoice draft {inv.invoice_number} · {inv.customer_name} ({_rm(inv.total_sen)})",
        tier="green",
        data={"invoice_id": inv.id, "invoice_number": inv.invoice_number},
    )
    if commit:
        await commit_and_publish(session)
    return inv


async def update_invoice(
    session: AsyncSession,
    invoice_id: int,
    payload: dict[str, Any],
    *,
    workspace_id: int | None = None,
    now: datetime | None = None,
) -> Invoice:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    inv = await get_invoice(session, invoice_id, workspace_id, lock=True)
    if inv.status != "draft":
        raise InvoiceError("Only draft invoices can be edited.", 409)

    if "customer_name" in payload and payload["customer_name"] is not None:
        name = str(payload["customer_name"]).strip()
        if not name:
            raise InvoiceError("Customer name cannot be empty.")
        inv.customer_name = name
    if "customer_email" in payload and payload["customer_email"] is not None:
        email = str(payload["customer_email"]).strip()
        if not email or "@" not in email:
            raise InvoiceError("A valid customer email is required.")
        inv.customer_email = email
    if "customer_address" in payload:
        inv.customer_address = str(payload["customer_address"] or "").strip() or None
    if "issue_date" in payload and payload["issue_date"] is not None:
        inv.issue_date = date.fromisoformat(str(payload["issue_date"]))
    if "due_date" in payload and payload["due_date"] is not None:
        inv.due_date = date.fromisoformat(str(payload["due_date"]))
    if "notes" in payload:
        inv.notes = str(payload["notes"] or "").strip() or None
    if "email_subject" in payload:
        inv.email_subject = str(payload["email_subject"] or "").strip() or None
    if "email_body" in payload:
        inv.email_body = str(payload["email_body"] or "").strip() or None

    recalc = any(k in payload for k in ("line_items", "discount_sen", "sst_pct"))
    if recalc:
        raw_items = list(payload.get("line_items") if "line_items" in payload else (inv.line_items_json or []))
        disc = int(payload["discount_sen"]) if "discount_sen" in payload and payload["discount_sen"] is not None else int(inv.discount_sen)
        pct = int(payload["sst_pct"]) if "sst_pct" in payload and payload["sst_pct"] is not None else int(inv.sst_pct)
        items, subtotal_sen, disc_sen, sst_sen, total_sen = compute_totals(
            raw_items, discount_sen=disc, sst_pct=pct
        )
        inv.line_items_json = items
        inv.subtotal_sen = subtotal_sen
        inv.discount_sen = disc_sen
        inv.sst_pct = pct
        inv.sst_sen = sst_sen
        inv.total_sen = total_sen

    inv.updated_at = now
    await commit_and_publish(session)
    return inv


def _build_qr_bytes(inv: Invoice, tpl: InvoiceTemplate) -> bytes | None:
    if not tpl.show_duitnow_qr:
        return None
    return duitnow_qr.generate_duitnow_qr_png(
        merchant_name=tpl.company_name or "Kopi & Co Sdn Bhd",
        amount_sen=int(inv.total_sen),
        invoice_ref=inv.invoice_number,
    )


async def ensure_invoice_pdf(
    session: AsyncSession,
    inv: Invoice,
    tpl: InvoiceTemplate | None = None,
    *,
    now: datetime | None = None,
) -> tuple[bytes, Document]:
    """Generate the A4 PDF for ``inv``, store it under ``UPLOAD_DIR``, and upsert its ``Document`` row."""
    tpl = tpl or await get_or_create_template(session, inv.workspace_id)
    qr_bytes = _build_qr_bytes(inv, tpl)
    pdf_bytes = invoice_pdf.render_invoice_pdf(inv, tpl, duitnow_png_bytes=qr_bytes)
    sha = ledger.sha256_hex(pdf_bytes)
    filename = f"{inv.invoice_number}.pdf"
    rel_path = ledger.store_file(pdf_bytes, filename, sha)
    extracted = {
        "doc_kind": "invoice",
        "tx_type": "invoice",
        "counterparty_name": inv.customer_name,
        "reference_no": inv.invoice_number,
        "amount_sen": int(inv.total_sen),
        "due_date": inv.due_date.isoformat(),
        "issued_by": tpl.company_name or "Kopi & Co Sdn Bhd",
        "customer": {
            "contact_name": inv.customer_name,
            "email": inv.customer_email,
            "address": inv.customer_address,
        },
        "line_items": list(inv.line_items_json or []),
        "model": "invoice_builder",
    }

    doc = await session.get(Document, inv.document_id) if inv.document_id else None
    if doc is None:
        doc = Document(
            workspace_id=inv.workspace_id,
            kind="invoice",
            channel="web",
            filename=filename,
            media_type="application/pdf",
            file_path=rel_path,
            sha256=sha,
            extracted_json=extracted,
            confidence=1.0,
            created_at=now or clock.now(),
        )
        session.add(doc)
        await session.flush()
        inv.document_id = doc.id
    else:
        doc.filename = filename
        doc.file_path = rel_path
        doc.sha256 = sha
        doc.extracted_json = extracted
    return pdf_bytes, doc


async def render_invoice_pdf_bytes(
    session: AsyncSession,
    invoice_id: int,
    *,
    workspace_id: int | None = None,
) -> tuple[bytes, str]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    inv = await get_invoice(session, invoice_id, workspace_id)
    tpl = await get_or_create_template(session, workspace_id)
    qr_bytes = _build_qr_bytes(inv, tpl)
    pdf_bytes = invoice_pdf.render_invoice_pdf(inv, tpl, duitnow_png_bytes=qr_bytes)
    return pdf_bytes, f"{inv.invoice_number}.pdf"


# --------------------------------------------------------------------------------------
# 8-second Undo Send Pipeline & Closed-Loop Dispatch
# --------------------------------------------------------------------------------------


async def schedule_send_invoice(
    session: AsyncSession,
    invoice_id: int,
    *,
    email_subject: str | None = None,
    email_body: str | None = None,
    decided_via: str = "ui",
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    inv = await get_invoice(session, invoice_id, workspace_id, lock=True)
    if inv.status not in ("draft", "pending_approval"):
        raise InvoiceError(f"Invoice {inv.invoice_number} is already {inv.status}.", 409)
    if not inv.customer_email or "@" not in inv.customer_email:
        raise InvoiceError("Customer email address is required before sending.")

    tpl = await get_or_create_template(session, workspace_id)
    company = tpl.company_name or await chaser_svc._company(session, workspace_id)
    default_subj, default_body = default_email_copy(inv, company)
    inv.email_subject = (email_subject or inv.email_subject or default_subj).strip()
    inv.email_body = (email_body or inv.email_body or default_body).strip()

    pdf_bytes, doc = await ensure_invoice_pdf(session, inv, tpl, now=now)

    undo_secs = chaser_svc.undo_seconds()
    send_after = now + timedelta(seconds=undo_secs)
    inv.status = "scheduled"
    inv.send_after = send_after
    inv.updated_at = now

    s = get_settings()
    from_addr = mail.default_from_addr(s)
    sched_mid = f"inv-sched-{inv.id}-{uuid.uuid4().hex[:8]}"
    em = EmailMessage(
        workspace_id=workspace_id,
        message_id=sched_mid,
        direction="out",
        from_addr=from_addr,
        to_addr=inv.customer_email,
        subject=inv.email_subject,
        body_text=inv.email_body,
        document_id=doc.id,
        provider=s.mail_provider,
        status="scheduled",
        meta_json={
            "invoice_id": inv.id,
            "invoice_number": inv.invoice_number,
            "customer_name": inv.customer_name,
            "amount_sen": int(inv.total_sen),
            "attachments": [
                {
                    "filename": doc.filename or f"{inv.invoice_number}.pdf",
                    "media_type": "application/pdf",
                    "size": len(pdf_bytes),
                }
            ],
        },
        created_at=now,
    )
    session.add(em)
    await session.flush()
    inv.email_message_id = em.id

    owner = await chaser_svc._owner(session, workspace_id)
    via_label = "by voice" if decided_via == "voice" else "in the app"
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title=f"Scheduled invoice {inv.invoice_number} to {inv.customer_email}",
        summary=f"{_rm(inv.total_sen)} · approved {via_label} · {undo_secs}s undo window.",
        details={"invoice_id": inv.id, "invoice_number": inv.invoice_number, "decided_via": decided_via},
        tier="amber",
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "invoice.scheduled",
        agent=owner,
        summary=f"Sending {inv.invoice_number} to {inv.customer_name} ({undo_secs}s undo)",
        tier="amber",
        data={"invoice_id": inv.id, "invoice_number": inv.invoice_number, "undo_seconds": undo_secs},
    )
    queue_event(
        session,
        "mail.scheduled",
        agent=owner,
        summary=f"Invoice {inv.invoice_number} scheduled for {inv.customer_email}",
        tier="amber",
        data={"invoice_id": inv.id, "to": inv.customer_email},
    )
    await commit_and_publish(session)
    return {
        "invoice": serialize_invoice(inv, now=now),
        "undo_seconds": undo_secs,
        "send_after": send_after.isoformat(),
    }


async def undo_send_invoice(
    session: AsyncSession,
    invoice_id: int,
    *,
    now: datetime | None = None,
    workspace_id: int | None = None,
) -> dict[str, Any]:
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    now = now or clock.now()
    inv = await get_invoice(session, invoice_id, workspace_id, lock=True)
    if inv.status != "scheduled" or inv.send_after is None:
        raise InvoiceError("This invoice is not waiting to go out.", 409)
    sa = _aware(inv.send_after)
    assert sa is not None
    if now >= sa:
        raise InvoiceError("Too late — the undo window has closed and the invoice is being sent.", 409)

    left = max((sa - now).total_seconds(), 0.0)
    inv.status = "draft"
    inv.send_after = None
    inv.updated_at = now

    if inv.email_message_id:
        em = await session.get(EmailMessage, inv.email_message_id)
        if em is not None and em.status == "scheduled":
            em.status = "undone"

    owner = await chaser_svc._owner(session, workspace_id)
    await record_step(
        session,
        actor_type="human",
        actor_name=owner,
        step_title=f"You undid sending invoice {inv.invoice_number}",
        summary=f"Stopped {left:.0f}s before it went out to {inv.customer_email}.",
        details={"invoice_id": inv.id, "invoice_number": inv.invoice_number, "seconds_left": round(left, 1)},
        tier="amber",
        workspace_id=workspace_id,
    )
    queue_event(
        session,
        "invoice.undone",
        agent=owner,
        summary=f"Undid invoice {inv.invoice_number} send",
        tier="amber",
        data={"invoice_id": inv.id, "invoice_number": inv.invoice_number},
    )
    queue_event(
        session,
        "mail.undone",
        agent=owner,
        summary=f"Undid invoice email · {inv.invoice_number}",
        tier="amber",
        data={"invoice_id": inv.id},
    )
    await commit_and_publish(session)
    return {"undone": True, "invoice": serialize_invoice(inv, now=now)}


async def dispatch_due_invoices(session: AsyncSession, *, now: datetime | None = None) -> list[int]:
    """Send every scheduled invoice whose 8s Undo window has closed and post it to Ledger/Inbox."""
    now = now or clock.now()
    stmt = (
        select(Invoice.id)
        .where(Invoice.status == "scheduled", Invoice.send_after.is_not(None), Invoice.send_after <= now)
        .order_by(Invoice.id)
    )
    candidate_ids = list((await session.execute(stmt)).scalars())
    dispatched: list[int] = []

    for inv_id in candidate_ids:
        inv = await get_invoice(session, inv_id, current_workspace(), lock=True)
        sa = _aware(inv.send_after)
        if inv.status != "scheduled" or sa is None or sa > now:
            await session.commit()
            continue

        # Claim it before sending over the network so an undo in the same instant is refused.
        inv.send_after = None
        await session.commit()

        tpl = await get_or_create_template(session, inv.workspace_id)
        company = tpl.company_name or await chaser_svc._company(session, inv.workspace_id)
        pdf_bytes, doc = await ensure_invoice_pdf(session, inv, tpl, now=now)
        qr_bytes = _build_qr_bytes(inv, tpl)

        s = get_settings()
        client = mail.get_mail()
        original_to = inv.customer_email.strip()
        delivered_to, redirected = mail.resolve_recipient(original_to, s)
        from_addr = mail.default_from_addr(s)
        reply_to = s.mail_reply_to.strip() or from_addr
        message_id = (
            f"inv-{inv.id}-{uuid.uuid4().hex[:8]}"
            if client.name == "fake"
            else mail.make_message_id(from_addr, f"inv-{inv.id}")
        )
        subject = (inv.email_subject or f"Invoice {inv.invoice_number} from {company}").strip()
        body = inv.email_body or default_email_copy(inv, company)[1]

        attachments: list[mail.MailAttachment] = [
            mail.MailAttachment(
                filename=doc.filename or f"{inv.invoice_number}.pdf",
                media_type="application/pdf",
                data=pdf_bytes,
            )
        ]
        qr_cid: str | None = None
        if qr_bytes is not None:
            qr_cid = "duitnow-qr"
            attachments.append(
                mail.MailAttachment(
                    filename=duitnow_qr.qr_filename(inv.invoice_number),
                    media_type="image/png",
                    data=qr_bytes,
                    content_id=qr_cid,
                )
            )

        html_body = mail.render_email_html(
            company_name=company,
            subject=subject,
            body=body,
            redirected=redirected,
            original_to=original_to,
            invoice_ref=inv.invoice_number,
            amount_rm=_rm(int(inv.total_sen)),
            due_date_label=invoice_pdf._format_date(inv.due_date),
            show_bank_details=True,
            qr_cid=qr_cid,
        )
        outbound = mail.OutboundEmail(
            to=delivered_to,
            original_to=original_to,
            redirected=redirected,
            from_addr=from_addr,
            reply_to=reply_to,
            subject=subject,
            body=body,
            html_body=html_body,
            message_id=message_id,
            attachments=attachments,
        )

        em = await session.get(EmailMessage, inv.email_message_id) if inv.email_message_id else None
        try:
            res = await client.send(outbound)
        except mail.MailError as exc:
            inv.status = "draft"
            inv.updated_at = now
            if em is not None:
                em.status = "failed"
                em.meta_json = {**(em.meta_json or {}), "error": str(exc)}
            await record_step(
                session,
                actor_type="channel",
                actor_name="Email",
                step_title=f"Couldn't email invoice {inv.invoice_number}",
                summary=str(exc),
                details={"invoice_id": inv.id, "to": delivered_to, "error": str(exc)},
                tier="red",
                workspace_id=inv.workspace_id,
            )
            queue_event(
                session,
                "mail.failed",
                agent="Email",
                summary=f"Couldn't email {inv.invoice_number} to {original_to}: {exc}",
                tier="red",
                data={"invoice_id": inv.id, "to": original_to},
            )
            await commit_and_publish(session)
            dispatched.append(inv.id)
            continue

        # 1. Create AR Transaction in Ledger (feeds Treasury, Bank CSV match, and Chaser overdue loop)
        txn = await session.get(Transaction, inv.transaction_id) if inv.transaction_id else None
        if txn is None:
            record_code = await ledger.next_record_code(session)
            desc = ", ".join(str(i.get("description") or "") for i in (inv.line_items_json or [])[:3])
            if len(inv.line_items_json or []) > 3:
                desc += f" (+{len(inv.line_items_json) - 3} more)"
            txn = Transaction(
                workspace_id=inv.workspace_id,
                record_code=record_code,
                document_id=doc.id,
                type="invoice",
                counterparty_name=inv.customer_name,
                description=desc or f"Invoice {inv.invoice_number}",
                category="Sales",
                date=inv.issue_date,
                amount_sen=int(inv.total_sen),
                direction="in",
                channel="email",
                reference_no=inv.invoice_number,
                proof_status="receipt_only",
                approval_status="approved",
                due_date=inv.due_date,
                created_at=now,
            )
            session.add(txn)
            await session.flush()
            inv.transaction_id = txn.id

        # 2. Update EmailMessage so Inbox Sent/Threads shows the real delivery & attachment
        att_meta = [a.summary() for a in attachments]
        em_meta = {
            "invoice_id": inv.id,
            "invoice_number": inv.invoice_number,
            "customer_name": inv.customer_name,
            "amount_sen": int(inv.total_sen),
            "redirected": res.redirected,
            "attachments": att_meta,
            "captured_records": [txn.record_code],
            "summary": f"Invoice {inv.invoice_number} ({_rm(int(inv.total_sen))})",
        }
        if em is None:
            em = EmailMessage(
                workspace_id=inv.workspace_id,
                message_id=res.message_id,
                direction="out",
                from_addr=from_addr,
                to_addr=res.delivered_to,
                original_to_addr=res.original_to if res.redirected else None,
                subject=subject,
                body_text=body,
                document_id=doc.id,
                provider=res.provider,
                status=res.status,
                meta_json=em_meta,
                created_at=now,
            )
            session.add(em)
            await session.flush()
            inv.email_message_id = em.id
        else:
            em.message_id = res.message_id
            em.to_addr = res.delivered_to
            em.original_to_addr = res.original_to if res.redirected else None
            em.subject = subject
            em.body_text = body
            em.document_id = doc.id
            em.provider = res.provider
            em.status = res.status
            em.meta_json = em_meta
            em.created_at = now

        # 3. Mark Invoice sent
        inv.status = "sent"
        inv.sent_at = now
        inv.updated_at = now

        await record_step(
            session,
            actor_type="channel",
            actor_name="Email",
            step_title=f"Sent invoice {inv.invoice_number} to {res.delivered_to}"
            if res.status != "recorded"
            else f"Logged invoice {inv.invoice_number} in outbox",
            summary=f"{inv.customer_name} · {_rm(int(inv.total_sen))} · posted to Ledger as {txn.record_code}"
            + (f" (demo redirect from {res.original_to})" if res.redirected else ""),
            details={
                "invoice_id": inv.id,
                "invoice_number": inv.invoice_number,
                "message_id": res.message_id,
                "to": res.delivered_to,
                "provider": res.provider,
                "document_id": doc.id,
            },
            record_code=txn.record_code,
            transaction_id=txn.id,
            tier="green",
            workspace_id=inv.workspace_id,
        )
        queue_event(
            session,
            "invoice.sent",
            agent="Email",
            summary=f"Invoice {inv.invoice_number} {'logged' if res.status == 'recorded' else 'sent'} to {res.delivered_to}",
            tier="green",
            data={
                "invoice_id": inv.id,
                "invoice_number": inv.invoice_number,
                "transaction_id": txn.id,
                "record_code": txn.record_code,
            },
        )
        queue_event(
            session,
            "mail.sent",
            agent="Email",
            summary=f"Invoice {inv.invoice_number} sent to {res.delivered_to}",
            tier="green",
            data={"invoice_id": inv.id, "to": res.delivered_to, "message_id": res.message_id},
        )
        await commit_and_publish(session)
        dispatched.append(inv.id)

    return dispatched
