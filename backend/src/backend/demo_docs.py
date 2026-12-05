"""Tiny dependency-free PDF generator for realistic demo receipts & invoices.

Used by ``backend.seed`` (so seeded approvals have a real "View original" document) and to write
the sample upload files in ``samples/``::

    uv run python -m backend.demo_docs ../samples

The bank statement sample (``samples/maybank-statement-nov-2026.csv``) comes from
``uv run python -m backend.seed_ledger ../samples``.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Line:
    text: str
    size: float = 9.5
    bold: bool = False
    gray: float = 0.0  # 0 = black, 1 = white
    right: str | None = None  # right-aligned column (amounts)
    gap: float = 14.0


@dataclass
class DocSpec:
    filename: str
    lines: list[Line]
    width: float = 260.0
    smudges: list[tuple[float, float, float, float]] = field(default_factory=list)  # x, y-from-top, w, h


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_pdf(spec: DocSpec) -> bytes:
    margin = 22.0
    height = margin * 2 + sum(line.gap for line in spec.lines) + 10
    ops: list[str] = []
    y = height - margin
    for line in spec.lines:
        y -= line.gap
        font = "F2" if line.bold else "F1"
        ops.append(f"{line.gray:.2f} g BT /{font} {line.size:.1f} Tf {margin:.1f} {y:.1f} Td ({_esc(line.text)}) Tj ET")
        if line.right:
            approx_w = len(line.right) * line.size * 0.55
            x = spec.width - margin - approx_w
            ops.append(f"{line.gray:.2f} g BT /{font} {line.size:.1f} Tf {x:.1f} {y:.1f} Td ({_esc(line.right)}) Tj ET")
    for x, top, w, h in spec.smudges:
        ops.append(f"0.80 g {x:.1f} {height - top - h:.1f} {w:.1f} {h:.1f} re f")
    stream = "\n".join(ops).encode("latin-1", "replace")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {spec.width:.0f} {height:.0f}] "
            f"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>"
        ).encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _receipt(
    filename: str,
    merchant: str,
    address: str,
    when: str,
    ref: str,
    items: list[tuple[str, str]],
    total: str,
    footer: str = "Terima kasih! Sila datang lagi.",
) -> DocSpec:
    lines = [
        Line(merchant, size=13, bold=True, gap=18),
        Line(address, size=8, gray=0.35),
        Line(f"{when}    {ref}", size=8, gray=0.35, gap=18),
    ]
    lines += [Line(desc, right=amt) for desc, amt in items]
    lines += [Line("-" * 52, gray=0.6), Line("TOTAL", size=11, bold=True, right=total, gap=18), Line(footer, size=8, gray=0.4, gap=22)]
    return DocSpec(filename=filename, lines=lines)


def _invoice(
    filename: str,
    supplier: str,
    to: str,
    inv_no: str,
    when: str,
    items: list[tuple[str, str]],
    total: str,
    terms: str = "Payment terms: 30 days. Maybank 5123 4567 8901",
) -> DocSpec:
    lines = [
        Line(supplier, size=13, bold=True, gap=18),
        Line("INVOICE", size=11, bold=True, gray=0.25, gap=18),
        Line(f"Invoice no: {inv_no}", size=9),
        Line(f"Date: {when}", size=9),
        Line(f"Bill to: {to}", size=9, gap=18),
    ]
    lines += [Line(desc, right=amt) for desc, amt in items]
    lines += [Line("-" * 52, gray=0.6), Line("TOTAL DUE", size=11, bold=True, right=total, gap=18), Line(terms, size=7.5, gray=0.4, gap=20)]
    return DocSpec(filename=filename, lines=lines, width=300)


def _commercial(
    filename: str,
    *,
    title: str,
    issuer: str,
    to: str,
    ref_label: str,
    ref: str,
    when: str,
    items: list[tuple[str, str]],
    total: str,
    note: str | None = None,
    extra: str | None = None,
) -> DocSpec:
    """Quotation / invoice with printed quantity x unit price lines (what the Auditor compares)."""
    lines = [
        Line(issuer, size=13, bold=True, gap=18),
        Line(title, size=11, bold=True, gray=0.25, gap=18),
        Line(f"{ref_label}: {ref}", size=9),
        Line(f"Date: {when}", size=9),
    ]
    if extra:
        lines.append(Line(extra, size=9))
    lines.append(Line(f"To: {to}", size=9, gap=18))
    lines += [Line(desc, right=amt) for desc, amt in items]
    lines += [Line("-" * 52, gray=0.6), Line("TOTAL", size=11, bold=True, right=total, gap=18)]
    if note:
        lines.append(Line(note, size=7.5, gray=0.4, gap=20))
    return DocSpec(filename=filename, lines=lines, width=300)


def _quote(filename: str, issuer: str, to: str, ref: str, when: str, items: list[tuple[str, str]], total: str) -> DocSpec:
    return _commercial(
        filename,
        title="QUOTATION",
        issuer=issuer,
        to=to,
        ref_label="Quotation no",
        ref=ref,
        when=when,
        items=items,
        total=total,
        note="Valid for 30 days. Prices in MYR.",
    )


def _inv(
    filename: str,
    issuer: str,
    to: str,
    ref: str,
    when: str,
    items: list[tuple[str, str]],
    total: str,
    po: str | None = None,
) -> DocSpec:
    return _commercial(
        filename,
        title="INVOICE",
        issuer=issuer,
        to=to,
        ref_label="Invoice no",
        ref=ref,
        when=when,
        items=items,
        total=total,
        extra=f"Your PO / quotation: {po}" if po else None,
        note="Payment terms: 14 days.",
    )


def ledger_documents() -> dict[str, DocSpec]:
    """Slice 2 quotations, invoices and receipts (seeded, plus the Sri Murni sample pair)."""
    me = "Kopi & Co Sdn Bhd"
    return {
        "ayam_po118": _quote("ayam-segar-quotation-PO-118.pdf", "AYAM SEGAR ENTERPRISE", me, "PO-118", "10/11/2026", [("Ayam kampung 20 kg x RM 60.00", "1,200.00")], "RM 1,200.00"),
        "ayam_inv552": _inv("ayam-segar-INV-552.pdf", "AYAM SEGAR ENTERPRISE", me, "INV-552", "24/11/2026", [("Ayam kampung 20 kg x RM 71.00", "1,420.00")], "RM 1,420.00", "PO-118"),
        "ayam_po109": _quote("ayam-segar-quotation-PO-109.pdf", "AYAM SEGAR ENTERPRISE", me, "PO-109", "04/11/2026", [("Ayam kampung 20 kg x RM 68.00", "1,360.00")], "RM 1,360.00"),
        "ayam_inv541": _inv("ayam-segar-INV-541.pdf", "AYAM SEGAR ENTERPRISE", me, "INV-541", "19/11/2026", [("Ayam kampung 20 kg x RM 68.00", "1,360.00")], "RM 1,360.00", "PO-109"),
        "maju_po130": _quote("syarikat-maju-quotation-PO-130.pdf", "SYARIKAT MAJU TRADING SDN BHD", me, "PO-130", "06/11/2026", [("Robusta beans 5kg x 4 @ RM 245.00", "980.00")], "RM 980.00"),
        "maju_inv298": _inv("syarikat-maju-INV-298.pdf", "SYARIKAT MAJU TRADING SDN BHD", me, "INV-298", "20/11/2026", [("Robusta beans 5kg x 4 @ RM 245.00", "980.00")], "RM 980.00", "PO-130"),
        "maju_po134": _quote("syarikat-maju-quotation-PO-134.pdf", "SYARIKAT MAJU TRADING SDN BHD", me, "PO-134", "10/11/2026", [("Arabica beans 5kg x 4 @ RM 312.70", "1,250.80")], "RM 1,250.80"),
        "maju_inv311": _inv("syarikat-maju-INV-311.pdf", "SYARIKAT MAJU TRADING SDN BHD", me, "INV-311", "26/11/2026", [("Arabica beans 5kg x 4 @ RM 312.70", "1,250.80")], "RM 1,250.80", "PO-134"),
        "jaya_qt18": _quote("catering-quotation-QT-18.pdf", me, "SYARIKAT JAYA", "QT-18", "14/11/2026", [("Catering 50 pax x RM 30.00", "1,500.00")], "RM 1,500.00"),
        "jaya_invk231": _inv("catering-invoice-INV-K231.pdf", me, "SYARIKAT JAYA", "INV-K231", "20/11/2026", [("Catering 50 pax x RM 30.00", "1,500.00")], "RM 1,500.00", "QT-18"),
        "tnb": _receipt("tnb-electricity-nov.pdf", "TENAGA NASIONAL BERHAD", "Bil elektrik Oktober-November", "Date: 24/11/2026", "Acct 2210-4471", [("Caj elektrik", "618.40")], "RM 618.40"),
        "unifi": _receipt("unifi-business-nov.pdf", "UNIFI BUSINESS", "Monthly fibre 500Mbps", "Date: 20/11/2026", "Acct UB-88213", [("Business fibre plan", "249.00")], "RM 249.00"),
        "mrdiy": _receipt("mrdiy-kitchen.pdf", "MR DIY SS15", "Jalan SS15/4, Subang Jaya", "Date: 18/11/2026 13:05", "Rcpt 5521-09", [("Rak dapur keluli", "44.90"), ("Pengapit x4", "20.00")], "RM 64.90"),
        # ---- Sample uploads (not seeded): a quotation/invoice pair with a +22% price jump ----
        "sri_po121": _quote("sri-murni-quotation-PO-121.pdf", "SRI MURNI PACKAGING SDN BHD", me, "PO-121", "12/11/2026", [("Paper cups 12oz 5,000 pcs x RM 0.18", "900.00")], "RM 900.00"),
        "sri_inv3307": _inv("sri-murni-INV-3307.pdf", "SRI MURNI PACKAGING SDN BHD", me, "INV-3307", "27/11/2026", [("Paper cups 12oz 5,000 pcs x RM 0.22", "1,100.00")], "RM 1,100.00", "PO-121"),
        # ---- Slice 3: the receipt the Chaser asks staff for (the unmatched RM 1,250 bank outflow on 26 Nov) ----
        "lim_chong": _receipt("lim-chong-hardware-receipt.pdf", "LIM CHONG HARDWARE", "Jalan SS15/4C, Subang Jaya", "Date: 26/11/2026 15:30", "Rcpt LCH-20418",
                              [("PVC pipe 1in x10", "180.00"), ("Sink mixer tap stainless", "865.00"), ("Silicone sealant x5", "205.00")], "RM 1,250.00",
                              footer="Paid by DuitNow. Terima kasih!"),
    }


def customer_invoice(ref: str, customer: str, when: str, items: list[tuple[str, str]], total: str) -> DocSpec:
    """Slice 3: an invoice Kopi & Co issued to a customer (attached to the Chaser's reminders)."""
    spec = _commercial(
        f"{ref}.pdf",
        title="INVOICE",
        issuer="KOPI & CO SDN BHD",
        to=customer.upper(),
        ref_label="Invoice no",
        ref=ref,
        when=when,
        items=items,
        total=total,
        note="Payment terms: 14 days. Pay by DuitNow QR or Maybank 5123 4567 8901.",
    )
    return spec


def demo_documents() -> dict[str, DocSpec]:
    """Named demo documents keyed by a short slug (used by the seed and sample writer)."""
    mydin = _receipt(
        "mydin-faded-receipt.pdf",
        "MYDIN MALL USJ",
        "Jalan USJ 1/1, Subang Jaya",
        "Date: 28/11/2026 14:12",
        "Rcpt 0081-4471",
        [("Kotak kertas 8oz x200", "120.00"), ("Cawan kertas 12oz x100", "28.50"), ("Penutup cawan x500", "50.00")],
        "1 8.50",
    )
    # Fade the lids line and the second digit of the total (thermal paper faded in the sun).
    mydin.lines[5].gray = 0.82
    mydin.smudges = [(207, 134, 8, 13)]
    econsave = _receipt(
        "econsave-faded-receipt.pdf",
        "ECONSAVE KLANG",
        "Jalan Meru, Klang",
        "Date: 01/12/2026 18:47",
        "Rcpt 3310-0962",
        [("Susu pekat manis x12", "45.60"), ("Serbuk koko 1kg", "17.60"), ("Plastik bungkus x5", "5.00")],
        "6 .20",
    )
    econsave.lines[5].gray = 0.82
    econsave.smudges = [(213, 134, 8, 13)]
    return {
        "mydin_faded": mydin,
        # Slice 6a: last week's Econsave receipt (seeded as SA-0396; the owner moved it to "Kopi ingredients")
        "econsave_nov": _receipt(
            "econsave-receipt-nov.pdf",
            "ECONSAVE KLANG",
            "Jalan Meru, Klang",
            "Date: 25/11/2026 17:05",
            "Rcpt 3310-0871",
            [("Susu sejat x6", "21.00"), ("Susu pekat manis x6", "17.60")],
            "RM 38.60",
        ),
        "inv_204": _invoice(
            "syarikat-maju-INV-204.pdf",
            "SYARIKAT MAJU TRADING SDN BHD",
            "Kopi & Co Sdn Bhd",
            "INV-204",
            "12/11/2026",
            [("Arabica beans 5kg x 6", "2,880.00"), ("Robusta beans 5kg x 4", "1,000.00")],
            "RM 3,880.00",
        ),
        "kitchen": _invoice(
            "kitchen-equipment-invoice.pdf",
            "CHEFPRO KITCHEN SUPPLIES",
            "Kopi & Co Sdn Bhd",
            "CP-7781",
            "27/11/2026",
            [("Commercial blender 2L", "1,850.00"), ("Milk frothing jug set", "800.00")],
            "RM 2,650.00",
        ),
        "petronas": _receipt(
            "petronas-fuel-receipt.pdf",
            "PETRONAS SS15",
            "Jalan SS15/4, Subang Jaya",
            "Date: 30/11/2026 08:03",
            "Rcpt 22-918",
            [("RON95  42.35L", "86.40")],
            "RM 86.40",
        ),
        "tesco": _receipt(
            "lotus-milk-sugar.pdf",
            "LOTUS'S SUBANG",
            "Persiaran Kewajipan, Subang Jaya",
            "Date: 01/12/2026 10:21",
            "Rcpt 7719-02",
            [("Fresh milk 2L x4", "35.60"), ("Gula pasir 1kg x2", "7.30")],
            "RM 42.90",
        ),
        "duitnow": _receipt(
            "duitnow-kedai-kopi-jaya.pdf",
            "DuitNow Transfer Successful",
            "Maybank2u · Ref DN20261126-8812",
            "Date: 26/11/2026 16:40",
            "From: KEDAI KOPI JAYA",
            [("To: Kopi & Co Sdn Bhd", ""), ("Recipient ref: Wholesale beans Nov", "")],
            "RM 1,250.00",
            footer="Transfer completed",
        ),
        # ---- Sample uploads (not seeded, so the first upload of each is not a duplicate) ----
        "speedmart": _receipt(
            "99speedmart-cleaning-supplies.pdf",
            "99 SPEED MART SS14",
            "Jalan SS14/1, Subang Jaya",
            "Date: 02/12/2026 09:15",
            "Rcpt 1402-5530",
            [("Sabun pinggan 900ml x2", "11.80"), ("Tisu dapur x4", "11.60")],
            "RM 23.40",
        ),
        "econsave_faded": econsave,
        # Slice 6a: a clean Econsave receipt — after two corrections Susun AI files it under "Kopi ingredients"
        "econsave_dec": _receipt(
            "econsave-receipt-dec.pdf",
            "ECONSAVE KLANG",
            "Jalan Meru, Klang",
            "Date: 04/12/2026 11:32",
            "Rcpt 3310-1024",
            [("Serbuk koko 1kg", "17.60"), ("Gula perang 1kg x2", "9.80"), ("Susu pekat manis x4", "15.20")],
            "RM 42.60",
        ),
        "aircond": _invoice(
            "sejuk-aircond-service-invoice.pdf",
            "SEJUK AIRCOND SERVICES",
            "Kopi & Co Sdn Bhd",
            "SJK-1193",
            "01/12/2026",
            [("Chemical wash 2.5HP x3", "1,080.00"), ("Gas top-up R32 x2", "1,300.00")],
            "RM 2,380.00",
        ),
    }


SAMPLE_KEYS = ("speedmart", "econsave_faded", "econsave_dec", "inv_204", "aircond")
LEDGER_SAMPLE_KEYS = ("sri_po121", "sri_inv3307", "lim_chong")


def knowledge_documents() -> dict[str, DocSpec]:
    """Slice 6b uploads for Knowledge → Company knowledge: a supplier price list with a text layer, and a "scan"
    (only shapes, no text) that the upload refuses."""
    price_list = DocSpec(
        "econsave-price-list-dec-2026.pdf",
        [
            Line("ECONSAVE CASH & CARRY · TRADE PRICE LIST", size=11, bold=True, gap=18),
            Line("For Kopi & Co Sdn Bhd · valid 1-31 Dec 2026", size=8, gray=0.35, gap=16),
            Line("Evaporated milk 390g, carton of 48", right="RM 129.60"),
            Line("Sweetened condensed milk 500g, carton of 24", right="RM 98.40"),
            Line("Fresh milk 1L, crate of 12", right="RM 86.40"),
            Line("Payment: cash or DuitNow on collection. No credit terms.", size=8.5, gap=18),
            Line("Price questions: Encik Faizal, trade@econsave.my", size=8.5),
        ],
        width=320,
    )
    scanned = DocSpec("scanned-supplier-terms.pdf", [Line(" ", gap=120)], width=300,
                      smudges=[(20, 20, 260, 14), (20, 44, 200, 10), (20, 62, 230, 10), (20, 80, 180, 10)])  # fmt: skip
    return {"econsave_price_list": price_list, "scanned_terms": scanned}


def write_samples(target: Path) -> list[Path]:
    target.mkdir(parents=True, exist_ok=True)
    written = []
    groups = ((demo_documents(), SAMPLE_KEYS), (ledger_documents(), LEDGER_SAMPLE_KEYS),
              (knowledge_documents(), ("econsave_price_list", "scanned_terms")))  # fmt: skip
    for docs, keys in groups:
        for key in keys:
            spec = docs[key]
            path = target / spec.filename
            path.write_bytes(render_pdf(spec))
            written.append(path)
    return written


if __name__ == "__main__":
    dest = Path(sys.argv[1] if len(sys.argv) > 1 else "samples")
    for p in write_samples(dest):
        print(p)
