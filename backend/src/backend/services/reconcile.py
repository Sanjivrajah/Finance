"""Database side of reconciliation: views for the matcher, linking, 3-way artifacts and ``proof_links``.

The Auditor agent (``finance_agents.auditor``) decides *what* to do and writes the audit steps; this
module owns *how* rows are read and linked so the Ledger API, seed and tests share one implementation.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.tenancy import current_workspace
from backend.models import (
    Approval,
    AuditEvent,
    BankLine,
    Document,
    ProofLink,
    Transaction,
)
from backend.services.matcher import LineView, TxnView, name_similarity, norm_ref
from backend.services.proof import Artifact

KL = ZoneInfo("Asia/Kuala_Lumpur")
HIDDEN_STATUSES = ("rejected", "merged")
QUOTE_LOOKBACK_DAYS = 120
COMPARE_STEP_TITLE = "Compared quotation, invoice and bank"
OWNER_PROOF = "owner"


def is_bank_derived(txn: Transaction) -> bool:
    """A ledger entry the Auditor created from a bank line because nothing else explained it."""
    return txn.channel == "bank" and txn.document_id is None


def line_view(line: BankLine) -> LineView:
    return LineView(
        id=line.id,
        date=line.date,
        description=line.description,
        reference=line.reference,
        amount_sen=line.amount_sen,
        direction=line.direction,
    )


def txn_view(txn: Transaction, *, has_file: bool, is_duplicate: bool) -> TxnView:
    return TxnView(
        id=txn.id,
        record_code=txn.record_code,
        counterparty=txn.counterparty_name,
        reference_no=txn.reference_no,
        date=txn.date,
        amount_sen=txn.amount_sen,
        direction=txn.direction,
        type=txn.type,
        has_file=has_file,
        channel=txn.channel,
        is_duplicate=is_duplicate,
    )


async def open_duplicate_ids(session: AsyncSession, txn_ids: list[int]) -> set[int]:
    if not txn_ids:
        return set()
    rows = (
        await session.execute(
            select(Approval.transaction_id, Approval.payload_json).where(
                Approval.transaction_id.in_(txn_ids), Approval.status.in_(("blocked", "pending"))
            )
        )
    ).all()
    return {tid for tid, payload in rows if (payload or {}).get("rule_key") == "possible_duplicate"}


async def match_candidates(session: AsyncSession, workspace_id: int | None = None) -> list[TxnView]:
    """Document / note transactions that don't yet have a bank line (the pool bank lines match into)."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    linked = select(BankLine.matched_transaction_id).where(BankLine.matched_transaction_id.is_not(None))
    stmt = (
        select(Transaction, Document.file_path)
        .outerjoin(Document, Transaction.document_id == Document.id)
        .where(
            Transaction.workspace_id == workspace_id,
            Transaction.type.notin_(("quotation", "adjustment")),
            Transaction.channel != "bank",
            Transaction.approval_status.notin_(HIDDEN_STATUSES),
            Transaction.id.notin_(linked),
        )
        .order_by(Transaction.id)
    )
    rows = (await session.execute(stmt)).all()
    dupes = await open_duplicate_ids(session, [t.id for t, _ in rows])
    return [txn_view(t, has_file=bool(fp), is_duplicate=t.id in dupes) for t, fp in rows]


async def open_lines(session: AsyncSession, workspace_id: int | None = None) -> list[BankLine]:
    """Bank lines that are unmatched, or only held by an Auditor-created (receipt-less) record."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    owner_proof = select(ProofLink.id).where(
        ProofLink.transaction_id == Transaction.id, ProofLink.match_method == OWNER_PROOF
    ).exists()
    stmt = (
        select(BankLine)
        .outerjoin(Transaction, BankLine.matched_transaction_id == Transaction.id)
        .where(
            BankLine.workspace_id == workspace_id,
            (BankLine.matched_transaction_id.is_(None))
            | ((Transaction.channel == "bank") & Transaction.document_id.is_(None) & ~owner_proof),
        )
        .order_by(BankLine.date, BankLine.id)
    )
    return list((await session.execute(stmt)).scalars())


async def lines_for(session: AsyncSession, txn_id: int) -> list[BankLine]:
    stmt = (
        select(BankLine)
        .where(BankLine.matched_transaction_id == txn_id)
        .order_by(BankLine.date, BankLine.time, BankLine.id)
    )
    return list((await session.execute(stmt)).scalars())


async def get_document(session: AsyncSession, document_id: int | None) -> Document | None:
    return await session.get(Document, document_id) if document_id else None


async def owner_proof_links(session: AsyncSession, txn_id: int) -> dict[str, ProofLink]:
    stmt = select(ProofLink).where(ProofLink.transaction_id == txn_id, ProofLink.match_method == OWNER_PROOF)
    return {link.role: link for link in (await session.scalars(stmt))}


# --------------------------------------------------------------------------- artifacts


def _dec(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def artifact_from_txn(role: str, txn: Transaction, doc: Document | None) -> Artifact:
    """Reduce a document-backed transaction to the quantity / unit price / total the comparison uses."""
    extracted = (doc.extracted_json if doc else None) or {}
    items = [i for i in (extracted.get("line_items") or []) if isinstance(i, dict)]
    art = Artifact(
        role=role,
        ref=txn.reference_no,
        date=txn.date,
        at=doc.created_at if doc else txn.created_at,
        total_sen=txn.amount_sen,
        document_id=doc.id if doc else None,
        transaction_id=txn.id,
        record_code=txn.record_code,
    )
    if len(items) == 1:
        item = items[0]
        art.label = item.get("description")
        art.unit = item.get("unit")
        art.quantity = _dec(item.get("quantity"))
        price = item.get("unit_price_sen")
        art.unit_price_sen = int(price) if isinstance(price, (int, float)) and price else None
    elif items:
        art.label = f"{len(items)} items"
    return art


def artifact_from_link(link: ProofLink) -> Artifact:
    return Artifact(
        role=link.role,
        ref=link.ref_no,
        date=link.doc_date,
        label=link.item_label,
        unit=link.unit,
        quantity=link.quantity,
        unit_price_sen=link.unit_price_sen,
        total_sen=link.total_sen,
        document_id=link.document_id,
        transaction_id=link.transaction_id,
    )


async def invoice_proof(
    session: AsyncSession, txn: Transaction, doc: Document | None, owner_link: ProofLink | None
) -> tuple[Artifact | None, Document | None]:
    if owner_link:
        invoice_doc = await get_document(session, owner_link.document_id)
        return artifact_from_link(owner_link), invoice_doc
    if doc and doc.kind not in ("bank_slip", "text_note", "voice_note"):
        return artifact_from_txn("invoice", txn, doc), doc
    return None, None


def bank_artifact(lines: list[BankLine]) -> Artifact | None:
    if not lines:
        return None
    first = lines[0]
    stamp = None
    if first.time:
        stamp = datetime.combine(first.date, first.time, tzinfo=KL)
    return Artifact(
        role="bank_slip",
        ref=first.reference,
        date=first.date,
        at=stamp,
        label=first.description,
        total_sen=sum(ln.amount_sen for ln in lines),
        bank_line_id=first.id,
    )


# --------------------------------------------------------------------------- quotation discovery


async def quotation_link(session: AsyncSession, txn_id: int) -> ProofLink | None:
    stmt = select(ProofLink).where(ProofLink.transaction_id == txn_id, ProofLink.role == "quotation").limit(1)
    return (await session.execute(stmt)).scalar_one_or_none()


async def quotation_txn_for_link(session: AsyncSession, link: ProofLink) -> Transaction | None:
    if link.document_id is None:
        return None
    stmt = (
        select(Transaction)
        .where(Transaction.document_id == link.document_id, Transaction.type == "quotation")
        .order_by(Transaction.id)
        .limit(1)
    )
    return (await session.execute(stmt)).scalar_one_or_none()


def _label_overlap(a: str | None, b: str | None) -> float:
    ta = {t for t in (a or "").lower().replace(",", " ").split() if len(t) > 2 and not t.isdigit()}
    tb = {t for t in (b or "").lower().replace(",", " ").split() if len(t) > 2 and not t.isdigit()}
    if not ta or not tb:
        return 0.0  # no item evidence on one side → never guess a quotation without a PO number
    return len(ta & tb) / min(len(ta), len(tb))


async def find_quotation(
    session: AsyncSession, txn: Transaction, doc: Document | None, workspace_id: int | None = None
) -> Transaction | None:
    """The quotation an invoice should be compared with: by PO number, else same supplier + same item."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    if txn.type in ("quotation", "claim", "income") and txn.document_id is None:
        return None
    if txn.type in ("quotation", "adjustment") or doc is None or doc.kind in ("bank_slip", "text_note", "voice_note"):
        return None
    extracted = doc.extracted_json or {}
    po = norm_ref(extracted.get("po_reference"))
    stmt = select(Transaction).where(
        Transaction.workspace_id == workspace_id,
        Transaction.type == "quotation",
        Transaction.direction == txn.direction,
        Transaction.approval_status.notin_(HIDDEN_STATUSES),
        Transaction.id != txn.id,
    )
    quotes = list((await session.execute(stmt)).scalars())
    if po:
        for q in quotes:
            if norm_ref(q.reference_no) == po:
                return q
    anchor = txn.date or date.today()
    this = artifact_from_txn("invoice", txn, doc)
    best: tuple[date, Transaction] | None = None
    for q in quotes:
        if not q.date or q.date > anchor + timedelta(days=5) or q.date < anchor - timedelta(days=QUOTE_LOOKBACK_DAYS):
            continue
        if name_similarity(q.counterparty_name, txn.counterparty_name) < 0.8:
            continue
        q_doc = await get_document(session, q.document_id)
        q_art = artifact_from_txn("quotation", q, q_doc)
        if _label_overlap(q_art.label, this.label) < 0.5:
            continue
        if best is None or q.date > best[0]:
            best = (q.date, q)
    return best[1] if best else None


async def invoices_for_quotation(
    session: AsyncSession, quote: Transaction, workspace_id: int | None = None
) -> list[Transaction]:
    """Document transactions that may now be comparable with a freshly captured quotation."""
    workspace_id = current_workspace() if workspace_id is None else workspace_id
    stmt = select(Transaction).where(
        Transaction.workspace_id == workspace_id,
        Transaction.type.notin_(("quotation", "adjustment")),
        Transaction.direction == quote.direction,
        Transaction.document_id.is_not(None),
        Transaction.approval_status.notin_(HIDDEN_STATUSES),
    )
    out = []
    for t in (await session.execute(stmt)).scalars():
        if name_similarity(t.counterparty_name, quote.counterparty_name) >= 0.8:
            out.append(t)
    return out


# --------------------------------------------------------------------------- links


async def current_links(session: AsyncSession, txn_id: int) -> list[ProofLink]:
    stmt = select(ProofLink).where(ProofLink.transaction_id == txn_id).order_by(ProofLink.id)
    return list((await session.execute(stmt)).scalars())


async def rebuild_links(
    session: AsyncSession,
    txn: Transaction,
    *,
    quote: Artifact | None,
    invoice: Artifact | None,
    lines: list[BankLine],
    method_by_line: dict[int, str],
    accepted: bool,
    invoice_is_bank_slip: bool,
) -> None:
    """Rebuild automatic links while preserving proof entered by the owner."""
    owner_links = await owner_proof_links(session, txn.id)
    await session.execute(delete(ProofLink).where(
        ProofLink.transaction_id == txn.id,
        or_(ProofLink.match_method.is_(None), ProofLink.match_method != OWNER_PROOF),
    ))
    await session.flush()
    rows: list[ProofLink] = []
    if quote is not None and "quotation" not in owner_links:
        rows.append(
            ProofLink(
                transaction_id=txn.id,
                role="quotation",
                document_id=quote.document_id,
                ref_no=quote.ref,
                doc_date=quote.date,
                item_label=quote.label,
                unit=quote.unit,
                quantity=quote.quantity,
                unit_price_sen=quote.unit_price_sen,
                total_sen=quote.total_sen,
                status="matched",
            )
        )
    if invoice is not None and invoice.document_id is not None and (invoice_is_bank_slip or "invoice" not in owner_links):
        rows.append(
            ProofLink(
                transaction_id=txn.id,
                role="bank_slip" if invoice_is_bank_slip else "invoice",
                document_id=invoice.document_id,
                ref_no=invoice.ref,
                doc_date=invoice.date,
                item_label=invoice.label,
                unit=invoice.unit,
                quantity=invoice.quantity,
                unit_price_sen=invoice.unit_price_sen,
                total_sen=invoice.total_sen,
                status="accepted" if accepted else "matched",
            )
        )
    for line in lines:
        rows.append(
            ProofLink(
                transaction_id=txn.id,
                role="bank_slip",
                bank_line_id=line.id,
                ref_no=line.reference,
                doc_date=line.date,
                item_label=line.description[:200],
                total_sen=line.amount_sen,
                status="matched",
                match_method=method_by_line.get(line.id) or line.match_method,
            )
        )
    session.add_all(rows)
    await session.flush()


async def was_accepted(session: AsyncSession, txn_id: int, invoice_total_sen: int | None) -> bool:
    """An owner-accepted price stays accepted while the invoice total is unchanged."""
    stmt = (
        select(ProofLink)
        .where(ProofLink.transaction_id == txn_id, ProofLink.role == "invoice", ProofLink.status == "accepted")
        .limit(1)
    )
    link = (await session.execute(stmt)).scalar_one_or_none()
    return link is not None and link.total_sen == invoice_total_sen


async def last_signature(session: AsyncSession, txn_id: int) -> dict[str, Any] | None:
    stmt = (
        select(AuditEvent.details_json)
        .where(AuditEvent.transaction_id == txn_id, AuditEvent.step_title == COMPARE_STEP_TITLE)
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    details = (await session.execute(stmt)).scalar_one_or_none()
    return (details or {}).get("signature") if details else None


async def last_note(session: AsyncSession, txn_id: int) -> str | None:
    stmt = (
        select(AuditEvent.details_json)
        .where(AuditEvent.transaction_id == txn_id, AuditEvent.step_title == COMPARE_STEP_TITLE)
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    details = (await session.execute(stmt)).scalar_one_or_none()
    return (details or {}).get("note") if details else None


async def last_knowledge(session: AsyncSession, txn_id: int) -> list[dict[str, Any]]:
    """Slice 6b: the company-knowledge citations behind the latest comparison note (e.g. Supplier terms · Ayam Segar)."""
    stmt = (
        select(AuditEvent.details_json)
        .where(AuditEvent.transaction_id == txn_id, AuditEvent.step_title == COMPARE_STEP_TITLE)
        .order_by(AuditEvent.id.desc())
        .limit(1)
    )
    details = (await session.execute(stmt)).scalar_one_or_none()
    return list((details or {}).get("knowledge_used") or [])
