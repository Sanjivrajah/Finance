"""Pure-Python A4 invoice PDF generator using ``fpdf2``.

Renders ``classic``, ``minimal``, and ``modern`` layouts using integer-sen MYR amounts,
optional company logo, SSM/address/bank details, and an embedded DuitNow QR PNG.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from fpdf import FPDF, XPos, YPos

from backend.models import Invoice, InvoiceTemplate
from backend.services import ledger


def _clean_text(val: Any) -> str:
    """Normalize text to Latin-1 safe characters for built-in PDF Helvetica fonts."""
    raw = str(val or "")
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u00b7": "|",
        "\u2026": "...",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2192": "->",
        "\u2713": "OK",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        raw = raw.replace(src, dst)
    return raw.encode("latin-1", "replace").decode("latin-1")


def _parse_hex_rgb(hex_color: str | None) -> tuple[int, int, int]:
    raw = (hex_color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) == 6:
        try:
            return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
        except ValueError:
            pass
    return (29, 78, 216)  # let jer default blue #1D4ED8


def _tint_rgb(rgb: tuple[int, int, int], factor: float = 0.90) -> tuple[int, int, int]:
    """Blend ``rgb`` toward white for soft table headers / cards."""
    r, g, b = rgb
    return (
        int(r + (255 - r) * factor),
        int(g + (255 - g) * factor),
        int(b + (255 - b) * factor),
    )


def format_rm(sen: int) -> str:
    sign = "-" if sen < 0 else ""
    return f"{sign}RM {abs(sen) / 100:,.2f}"


def _format_qty(qty: Any) -> str:
    try:
        d = Decimal(str(qty))
        normalized = d.normalize()
        text = format(normalized, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "1"
    except Exception:
        return str(qty or "1")


def _format_date(d: date | None) -> str:
    if d is None:
        return "-"
    return f"{d.day} {d:%b %Y}"


def _resolve_logo(template: InvoiceTemplate) -> Path | None:
    if not template.show_logo or not template.logo_path:
        return None
    return ledger.resolve_document_path(template.logo_path)


def render_invoice_pdf(
    invoice: Invoice,
    template: InvoiceTemplate,
    *,
    duitnow_png_bytes: bytes | None = None,
) -> bytes:
    """Render a crisp A4 PDF invoice in bytes matching the workspace's ``InvoiceTemplate``."""
    style = (template.layout_style or "classic").lower()
    if style not in ("classic", "minimal", "modern"):
        style = "classic"

    accent = _parse_hex_rgb(template.accent_color)
    tint = _tint_rgb(accent, 0.91)
    ink = (15, 23, 42)
    muted = (100, 116, 139)
    border = (226, 232, 240)

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.set_margins(16, 14, 16)
    pdf.add_page()

    page_w = pdf.w - pdf.l_margin - pdf.r_margin  # ~178 mm
    company_name = _clean_text(template.company_name or "Kopi & Co Sdn Bhd")
    ssm = _clean_text(template.ssm_number or "")
    addr = _clean_text(template.company_address or "")
    comp_email = _clean_text(template.company_email or "")
    comp_phone = _clean_text(template.company_phone or "")
    logo_path = _resolve_logo(template)

    # ------------------------------------------------------------------ Header
    if style == "modern":
        banner_h = 34
        pdf.set_fill_color(*accent)
        pdf.rect(0, 0, pdf.w, banner_h, style="F")
        x_start = pdf.l_margin
        if logo_path is not None:
            try:
                pdf.image(str(logo_path), x=pdf.l_margin, y=7, h=18)
                x_start += 24
            except Exception:
                pass
        pdf.set_xy(x_start, 8)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 16)
        pdf.cell(100, 7, company_name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if ssm:
            pdf.set_x(x_start)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(100, 4.5, f"Reg: {ssm}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        contact_line = "  |  ".join(p for p in [comp_email, comp_phone] if p)
        if contact_line:
            pdf.set_x(x_start)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(100, 4.5, contact_line)

        pdf.set_xy(pdf.l_margin, 9)
        pdf.set_font("Helvetica", "B", 20)
        pdf.cell(page_w, 8, "INVOICE", align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.cell(page_w, 5, _clean_text(invoice.invoice_number), align="R")

        pdf.set_y(banner_h + 7)
        if addr:
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.multi_cell(90, 4.2, addr)
            pdf.ln(2)
    else:
        if style == "classic":
            pdf.set_fill_color(*accent)
            pdf.rect(0, 0, pdf.w, 4.5, style="F")
            pdf.set_y(13)
        else:
            pdf.set_y(14)

        top_y = pdf.get_y()
        x_start = pdf.l_margin
        if logo_path is not None:
            try:
                pdf.image(str(logo_path), x=pdf.l_margin, y=top_y, h=15)
                x_start += 20
            except Exception:
                pass

        pdf.set_xy(x_start, top_y)
        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "B", 15 if style == "classic" else 14)
        pdf.cell(96, 6.5, company_name, new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if ssm:
            pdf.set_x(x_start)
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(96, 4.2, f"Reg: {ssm}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        if addr:
            pdf.set_x(x_start)
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.multi_cell(92, 4.0, addr)
        contact_line = "  |  ".join(p for p in [comp_email, comp_phone] if p)
        if contact_line:
            pdf.set_x(x_start)
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "", 8.5)
            pdf.cell(96, 4.2, contact_line)
        left_bottom = pdf.get_y() + 6

        pdf.set_xy(pdf.l_margin + 100, top_y)
        if style == "classic":
            pdf.set_text_color(*accent)
        else:
            pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "B", 20 if style == "classic" else 18)
        pdf.cell(page_w - 100, 8, "INVOICE", align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_x(pdf.l_margin + 100)
        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "B", 10.5)
        pdf.cell(page_w - 100, 5.5, _clean_text(invoice.invoice_number), align="R")

        pdf.set_y(max(left_bottom, top_y + 22))
        if style == "minimal":
            pdf.set_draw_color(*accent)
            pdf.set_line_width(0.45)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + page_w, pdf.get_y())
            pdf.ln(5)
        else:
            pdf.set_draw_color(*border)
            pdf.set_line_width(0.3)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + page_w, pdf.get_y())
            pdf.ln(5)

    # ------------------------------------------------------------------ Bill To & Dates
    meta_y = pdf.get_y()
    pdf.set_xy(pdf.l_margin, meta_y)
    pdf.set_text_color(*muted)
    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(90, 4.5, "BILL TO", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_x(pdf.l_margin)
    pdf.set_text_color(*ink)
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(95, 5.5, _clean_text(invoice.customer_name), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if invoice.customer_email:
        pdf.set_x(pdf.l_margin)
        pdf.set_text_color(*muted)
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(95, 4.5, _clean_text(invoice.customer_email), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    if invoice.customer_address:
        pdf.set_x(pdf.l_margin)
        pdf.set_text_color(*muted)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.multi_cell(92, 4.0, _clean_text(invoice.customer_address))
    bill_bottom = pdf.get_y()

    # Right metadata box
    box_x = pdf.l_margin + 108
    box_w = page_w - 108
    if style in ("classic", "modern"):
        pdf.set_fill_color(*tint)
        pdf.rect(box_x, meta_y, box_w, 24, style="F")

    def _meta_row(row_y: float, label: str, val: str, bold_val: bool = False) -> None:
        pdf.set_xy(box_x + 4, row_y)
        pdf.set_text_color(*muted)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(26, 5, label)
        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "B" if bold_val else "", 9)
        pdf.cell(box_w - 34, 5, val, align="R")

    _meta_row(meta_y + 2.5, "Issue Date", _format_date(invoice.issue_date))
    _meta_row(meta_y + 9.0, "Due Date", _format_date(invoice.due_date), bold_val=True)
    _meta_row(meta_y + 15.5, "Amount Due", format_rm(int(invoice.total_sen)), bold_val=True)

    pdf.set_y(max(bill_bottom, meta_y + 27) + 5)

    # ------------------------------------------------------------------ Line Items Table
    col_desc = 98.0
    col_qty = 20.0
    col_unit = 30.0
    col_amt = page_w - col_desc - col_qty - col_unit

    if style == "modern":
        pdf.set_fill_color(*accent)
        pdf.set_text_color(255, 255, 255)
    elif style == "classic":
        pdf.set_fill_color(*tint)
        pdf.set_text_color(*ink)
    else:
        pdf.set_fill_color(248, 250, 252)
        pdf.set_text_color(*muted)

    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(col_desc, 8, "  DESCRIPTION", fill=True)
    pdf.cell(col_qty, 8, "QTY", align="R", fill=True)
    pdf.cell(col_unit, 8, "UNIT PRICE", align="R", fill=True)
    pdf.cell(col_amt, 8, "AMOUNT  ", align="R", fill=True, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    items = invoice.line_items_json or []
    pdf.set_draw_color(*border)
    pdf.set_line_width(0.25)
    for idx, item in enumerate(items):
        desc = _clean_text(item.get("description") or "Item")
        qty_str = _format_qty(item.get("qty", 1))
        unit_sen = int(item.get("unit_price_sen") or 0)
        line_sen = int(item.get("line_total_sen") or 0)

        row_y = pdf.get_y()
        if style == "modern" and idx % 2 == 1:
            pdf.set_fill_color(248, 250, 252)
            pdf.rect(pdf.l_margin, row_y, page_w, 8.5, style="F")

        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "", 9.2)
        pdf.cell(col_desc, 8.5, f"  {desc[:62]}")
        pdf.cell(col_qty, 8.5, qty_str, align="R")
        pdf.cell(col_unit, 8.5, format_rm(unit_sen), align="R")
        pdf.set_font("Helvetica", "B", 9.2)
        pdf.cell(col_amt, 8.5, f"{format_rm(line_sen)}  ", align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + page_w, pdf.get_y())

    # ------------------------------------------------------------------ Totals
    pdf.ln(4)
    tot_x = pdf.l_margin + 106
    tot_w = page_w - 106

    def _tot_line(label: str, val: str, *, bold: bool = False, highlight: bool = False) -> None:
        y = pdf.get_y()
        if highlight:
            if style == "modern":
                pdf.set_fill_color(*accent)
                pdf.rect(tot_x, y, tot_w, 9.5, style="F")
                pdf.set_text_color(255, 255, 255)
            else:
                pdf.set_fill_color(*tint)
                pdf.rect(tot_x, y, tot_w, 9.5, style="F")
                pdf.set_text_color(*accent if style == "classic" else ink)
            pdf.set_xy(tot_x + 3, y + 1.5)
            pdf.set_font("Helvetica", "B", 10.5)
            pdf.cell(32, 6.5, label)
            pdf.cell(tot_w - 38, 6.5, val, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.set_y(y + 11)
        else:
            pdf.set_xy(tot_x + 3, y)
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "B" if bold else "", 9)
            pdf.cell(32, 6, label)
            pdf.set_text_color(*ink)
            pdf.set_font("Helvetica", "B" if bold else "", 9.2)
            pdf.cell(tot_w - 38, 6, val, align="R", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    _tot_line("Subtotal", format_rm(int(invoice.subtotal_sen)))
    if int(invoice.discount_sen or 0) > 0:
        _tot_line("Discount", f"-{format_rm(int(invoice.discount_sen))}")
    if int(invoice.sst_pct or 0) > 0 or int(invoice.sst_sen or 0) > 0:
        _tot_line(f"SST ({int(invoice.sst_pct or 0)}%)", format_rm(int(invoice.sst_sen)))
    pdf.ln(1.5)
    _tot_line("TOTAL DUE", format_rm(int(invoice.total_sen)), bold=True, highlight=True)

    # ------------------------------------------------------------------ Notes
    if invoice.notes:
        pdf.ln(3)
        pdf.set_x(pdf.l_margin)
        pdf.set_text_color(*muted)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(page_w, 4.5, "NOTES", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.set_x(pdf.l_margin)
        pdf.set_text_color(*ink)
        pdf.set_font("Helvetica", "", 8.8)
        pdf.multi_cell(page_w, 4.3, _clean_text(invoice.notes))

    # ------------------------------------------------------------------ Payment Details & DuitNow QR
    has_bank = any([template.bank_name, template.bank_account_no, template.bank_account_name])
    has_qr = bool(template.show_duitnow_qr and duitnow_png_bytes)
    if has_bank or has_qr:
        pdf.ln(6)
        pay_y = pdf.get_y()
        if pay_y > 235:
            pdf.add_page()
            pay_y = pdf.get_y()

        card_h = 34 if has_qr else 24
        pdf.set_fill_color(248, 250, 252)
        pdf.set_draw_color(*border)
        pdf.rect(pdf.l_margin, pay_y, page_w, card_h, style="DF")

        pdf.set_xy(pdf.l_margin + 5, pay_y + 4)
        pdf.set_text_color(*accent if style != "minimal" else ink)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(100, 4.5, "PAYMENT INSTRUCTIONS", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

        text_y = pay_y + 9.5
        if has_bank:
            if template.bank_name:
                pdf.set_xy(pdf.l_margin + 5, text_y)
                pdf.set_text_color(*ink)
                pdf.set_font("Helvetica", "B", 9.2)
                pdf.cell(110, 4.8, _clean_text(template.bank_name))
                text_y += 5
            if template.bank_account_no:
                pdf.set_xy(pdf.l_margin + 5, text_y)
                pdf.set_text_color(*ink)
                pdf.set_font("Helvetica", "", 9.2)
                pdf.cell(110, 4.8, f"Account No: {_clean_text(template.bank_account_no)}")
                text_y += 4.8
            if template.bank_account_name:
                pdf.set_xy(pdf.l_margin + 5, text_y)
                pdf.set_text_color(*muted)
                pdf.set_font("Helvetica", "", 8.5)
                pdf.cell(110, 4.5, f"Account Name: {_clean_text(template.bank_account_name)}")
                text_y += 4.5
        if template.duitnow_id:
            pdf.set_xy(pdf.l_margin + 5, text_y)
            pdf.set_text_color(*muted)
            pdf.set_font("Helvetica", "", 8.2)
            pdf.cell(110, 4.2, f"DuitNow ID: {_clean_text(template.duitnow_id)}  |  Ref: {_clean_text(invoice.invoice_number)}")

        if has_qr and duitnow_png_bytes is not None:
            try:
                qr_size = 25
                qr_x = pdf.l_margin + page_w - qr_size - 5
                qr_y = pay_y + 3
                pdf.image(io.BytesIO(duitnow_png_bytes), x=qr_x, y=qr_y, w=qr_size, h=qr_size)
                pdf.set_xy(qr_x - 3, qr_y + qr_size + 0.5)
                pdf.set_text_color(*muted)
                pdf.set_font("Helvetica", "B", 6.8)
                pdf.cell(qr_size + 6, 3.5, "Scan to pay (DuitNow)", align="C")
            except Exception:
                pass

        pdf.set_y(pay_y + card_h + 4)

    # ------------------------------------------------------------------ Footer
    if template.footer_notes:
        pdf.ln(3)
        pdf.set_x(pdf.l_margin)
        pdf.set_text_color(*muted)
        pdf.set_font("Helvetica", "", 8.2)
        pdf.multi_cell(page_w, 4.0, _clean_text(template.footer_notes))

    raw_out = pdf.output()
    return bytes(raw_out)
