"""SQLAlchemy ORM models — Slice 1 (`0001_core_intake`), Slice 2 (`0002_bank_matching`), Slice 3 (`0003_follow_ups`),
Slice 4 (`0004_treasury`), Slice 6a (`0007_memory`), Slice 6b (`0008_knowledge`).

All MYR money is stored as integer ``amount_sen``. ``workspace_settings.id`` doubles as the
workspace id so every table is ready for multi-tenant expansion via ``workspace_id``.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Computed,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from backend.db import Base

DEFAULT_WORKSPACE_ID = 1


class WorkspaceSettings(Base):
    __tablename__ = "workspace_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_name: Mapped[str] = mapped_column(String(200))
    owner_name: Mapped[str] = mapped_column(String(120))
    safety_buffer_sen: Mapped[int] = mapped_column(BigInteger)
    telegram_chat_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Slice 6a: the last audit_events.id the Learner has read (owner decisions after it are still to learn from).
    learner_cursor_event_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    # receipt | invoice | quotation | bank_slip | bank_csv | voice_note | text_note
    kind: Mapped[str] = mapped_column(String(32))
    # web | telegram | email | voice
    channel: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    extracted_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "record_code"),
        Index("ix_transactions_ws_date", "workspace_id", "date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    record_code: Mapped[str] = mapped_column(String(20))
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    adjusts_transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True, index=True)
    # expense | bill | invoice | income | claim | quotation | adjustment
    type: Mapped[str] = mapped_column(String(20))
    counterparty_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    date: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount_sen: Mapped[int] = mapped_column(BigInteger)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    channel: Mapped[str] = mapped_column(String(32))
    reference_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # quote_bill_bank | bill_bank | bank_only | missing_receipt | mismatch | receipt_only (Slice 1)
    proof_status: Mapped[str] = mapped_column(String(32))
    # auto_posted | needs_approval | blocked | approved | rejected
    approval_status: Mapped[str] = mapped_column(String(20), index=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PolicyRule(Base):
    __tablename__ = "policy_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    order_index: Mapped[int] = mapped_column(Integer)
    tier: Mapped[str] = mapped_column(String(10))  # red | amber | green
    name: Mapped[str] = mapped_column(String(120))
    rule_key: Mapped[str] = mapped_column(String(60))
    params_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (
        Index("ix_approvals_ws_created_at", "workspace_id", "created_at"),
        Index("ix_approvals_ws_status", "workspace_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    follow_up_id: Mapped[int | None] = mapped_column(ForeignKey("follow_ups.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_name: Mapped[str] = mapped_column(String(60))
    tier: Mapped[str] = mapped_column(String(10))
    # pending | blocked | approved | rejected | auto_posted
    status: Mapped[str] = mapped_column(String(20), index=True)
    title: Mapped[str] = mapped_column(String(200))
    subtitle: Mapped[str | None] = mapped_column(String(300), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # post_transaction | send_reminder | confirm_duplicate | pick_amount | request_credit_note
    action_type: Mapped[str] = mapped_column(String(40))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    matched_rule_id: Mapped[int | None] = mapped_column(ForeignKey("policy_rules.id"), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    decided_via: Mapped[str | None] = mapped_column(String(20), nullable=True)  # ui | voice | telegram
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    """Append-only step timeline (UPDATE/DELETE blocked by a DB trigger)."""

    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_events_ws_created_at", "workspace_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    investigation_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    record_code: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    # channel | agent | policy | human | system
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_name: Mapped[str] = mapped_column(String(60))
    step_title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    tier: Mapped[str | None] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BankLine(Base):
    """One imported bank statement row (Slice 2). ``fingerprint`` makes re-imports idempotent."""

    __tablename__ = "bank_lines"
    __table_args__ = (Index("ix_bank_lines_ws_date", "workspace_id", "date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)  # the bank_csv file
    account_name: Mapped[str] = mapped_column(String(120))
    date: Mapped[date] = mapped_column(Date)
    time: Mapped[time | None] = mapped_column(Time, nullable=True)
    description: Mapped[str] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    amount_sen: Mapped[int] = mapped_column(BigInteger)  # always > 0; see direction
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    balance_sen: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    matched_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id"), nullable=True, index=True
    )
    # reference | amount_date | name | split | llm | created
    match_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    match_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ProofLink(Base):
    """Links a transaction to one 3-way proof artifact (quotation / invoice / bank slip)."""

    __tablename__ = "proof_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # quotation | invoice | bank_slip
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    bank_line_id: Mapped[int | None] = mapped_column(ForeignKey("bank_lines.id"), nullable=True)
    ref_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    doc_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    item_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(20), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(12, 3), nullable=True)
    unit_price_sen: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    total_sen: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # matched | mismatch | accepted
    status: Mapped[str] = mapped_column(String(20), default="matched")
    match_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FollowUp(Base):
    """A Chaser loop (Slice 3): an overdue customer invoice, a missing receipt, or a supplier dispute.

    ``conversation_json`` is the message timeline (and the recorded outbox: emails are never really
    sent in v1). ``send_after`` is set while an approved message waits out its Undo window.
    """

    __tablename__ = "follow_ups"

    reminder_hold_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    # ar_overdue | missing_receipt | supplier_dispute
    tab: Mapped[str] = mapped_column(String(20))
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True, index=True)
    counterparty_name: Mapped[str] = mapped_column(String(200))
    invoice_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    amount_sen: Mapped[int] = mapped_column(BigInteger)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    # {"label": "On time", "sub": "last 6 invoices", "avg_days_late": 0, "sample": 6}
    customer_habit: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # over_month | needs_ok | handling | paid | resolved
    status: Mapped[str] = mapped_column(String(20), index=True)
    channel: Mapped[str] = mapped_column(String(20))  # email | telegram
    recipient_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    recipient_contact: Mapped[str | None] = mapped_column(String(200), nullable=True)
    language: Mapped[str] = mapped_column(String(5), default="en")  # en | ms
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_nudge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    send_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    conversation_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    draft_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Commitment(Base):
    """A recurring cash item (Slice 4): payroll, rent, EPF/SOCSO… powering Treasury bars & markers.

    ``due_day`` is the day of the month; 29–31 fall on the month's last day in shorter months.
    """

    __tablename__ = "commitments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    direction: Mapped[str] = mapped_column(String(3), default="out")  # in | out
    amount_sen: Mapped[int] = mapped_column(BigInteger)
    due_day: Mapped[int] = mapped_column(SmallInteger)
    category: Mapped[str] = mapped_column(String(40), default="other")  # payroll | rent | statutory | utilities | loan | other
    note: Mapped[str | None] = mapped_column(String(120), nullable=True)  # e.g. "9 staff"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailMessage(Base):
    """Sent & received email records for RFC-5322 threading and restart-safe inbound deduplication."""

    __tablename__ = "email_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    # RFC-5322 Message-ID (or synthetic outbox id in fake mode). Unique per workspace for idempotency.
    message_id: Mapped[str] = mapped_column(String(255), index=True)
    in_reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    references: Mapped[str | None] = mapped_column(Text, nullable=True)
    direction: Mapped[str] = mapped_column(String(3))  # out | in
    from_addr: Mapped[str] = mapped_column(String(255))
    to_addr: Mapped[str] = mapped_column(String(255))
    original_to_addr: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    follow_up_id: Mapped[int | None] = mapped_column(ForeignKey("follow_ups.id", ondelete="SET NULL"), nullable=True, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("approvals.id", ondelete="SET NULL"), nullable=True)
    provider: Mapped[str] = mapped_column(String(20), default="fake")  # fake | smtp | resend | imap
    status: Mapped[str] = mapped_column(String(20), default="recorded")  # sent | recorded | failed | received | ignored
    classification: Mapped[str | None] = mapped_column(String(40), nullable=True)
    meta_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


EMBEDDING_DIM = 1536  # text-embedding-3-small; the fake embedder uses the same size


class Memory(Base):
    """Slice 6a: one thing let jer knows about the business (learned from the owner, or told by them).

    A memory never changes the Policy Gate's facts (amount, confidence) or tier — it only shapes categories,
    payee names, drafts and prompt context. ``memory_evidence`` links it to the audit events it came from.
    """

    __tablename__ = "memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    scope: Mapped[str] = mapped_column(String(20))  # workspace | counterparty | person | category
    subject_key: Mapped[str] = mapped_column(String(160))  # e.g. counterparty:econsave, person:aisyah, workspace
    subject_label: Mapped[str] = mapped_column(String(200))  # "Econsave"
    # category | alias | extraction_hint | language | style | preference | fact
    kind: Mapped[str] = mapped_column(String(30))
    statement: Mapped[str] = mapped_column(String(300))
    value_json: Mapped[dict[str, Any]] = mapped_column(JSONB)
    value_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))  # proposed | active | archived
    source: Mapped[str] = mapped_column(String(20))  # learned | owner | seed
    evidence_count: Mapped[int] = mapped_column(Integer, default=0)
    contradiction_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Section headings weigh more than body text in ts_rank ('simple' config: no stemming, so BM and EN both work).
KB_TSV_SQL = "setweight(to_tsvector('simple', coalesce(heading, '')), 'A') || setweight(to_tsvector('simple', text), 'D')"


class KbDocument(Base):
    """Slice 6b: one piece of company knowledge — the profile, agreed supplier / customer terms, a price list, an SOP.

    Reference data only: agents read it inside a delimited reference block and cite it; it never changes the
    Policy Gate's facts or tier. Text uploaded here is untrusted (it may come from a supplier's document).
    """

    __tablename__ = "kb_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    # company_profile | supplier_terms | customer_terms | price_list | sop | reference
    kind: Mapped[str] = mapped_column(String(30))
    counterparty_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    counterparty_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    source: Mapped[str] = mapped_column(String(20))  # editor | upload | seed
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    body_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    version: Mapped[int] = mapped_column(Integer, default=1)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class KbChunk(Base):
    """A heading-aware slice (~800 chars) of a knowledge document, embedded + full-text indexed (``tsv`` is generated)."""

    __tablename__ = "kb_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kb_document_id: Mapped[int] = mapped_column(ForeignKey("kb_documents.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    heading: Mapped[str | None] = mapped_column(String(300), nullable=True)
    text: Mapped[str] = mapped_column(Text)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, Computed(KB_TSV_SQL, persisted=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MemoryEvidence(Base):
    """One audit event that supports (or contradicts) a memory. Unique per (memory, event) so replays are idempotent."""

    __tablename__ = "memory_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    memory_id: Mapped[int] = mapped_column(ForeignKey("memories.id", ondelete="CASCADE"), index=True)
    audit_event_id: Mapped[int] = mapped_column(ForeignKey("audit_events.id"), index=True)
    signal: Mapped[str] = mapped_column(String(12))  # supports | contradicts
    record_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class InvoiceTemplate(Base):
    """Workspace-level invoice design & default terms for outbound AR invoices."""

    __tablename__ = "invoice_templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), unique=True)
    layout_style: Mapped[str] = mapped_column(String(20), default="classic")  # classic | minimal | modern
    accent_color: Mapped[str] = mapped_column(String(16), default="#1D4ED8")
    company_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ssm_number: Mapped[str | None] = mapped_column(String(80), nullable=True)
    company_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    company_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company_phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    logo_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    show_logo: Mapped[bool] = mapped_column(Boolean, default=True)
    invoice_prefix: Mapped[str] = mapped_column(String(20), default="INV-")
    next_number: Mapped[int] = mapped_column(Integer, default=1046)
    default_terms_days: Mapped[int] = mapped_column(Integer, default=14)
    default_sst_pct: Mapped[int] = mapped_column(Integer, default=0)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bank_account_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    bank_account_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    show_duitnow_qr: Mapped[bool] = mapped_column(Boolean, default=True)
    duitnow_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    footer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invoice(Base):
    """Outbound customer (AR) invoice created from template or by Voice/Agent."""

    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    invoice_number: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | pending_approval | scheduled | sent | paid | void
    customer_name: Mapped[str] = mapped_column(String(200))
    customer_email: Mapped[str] = mapped_column(String(255))
    customer_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    issue_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date] = mapped_column(Date)
    line_items_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    subtotal_sen: Mapped[int] = mapped_column(BigInteger, default=0)
    discount_sen: Mapped[int] = mapped_column(BigInteger, default=0)
    sst_pct: Mapped[int] = mapped_column(Integer, default=0)
    sst_sen: Mapped[int] = mapped_column(BigInteger, default=0)
    total_sen: Mapped[int] = mapped_column(BigInteger, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_subject: Mapped[str | None] = mapped_column(String(300), nullable=True)
    email_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True)
    email_message_id: Mapped[int | None] = mapped_column(ForeignKey("email_messages.id", ondelete="SET NULL"), nullable=True)
    approval_id: Mapped[int | None] = mapped_column(ForeignKey("approvals.id", ondelete="SET NULL"), nullable=True)
    send_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StudioTask(Base):
    __tablename__ = "studio_tasks"
    __table_args__ = (Index("ix_studio_tasks_due", "state", "next_run"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspace_settings.id"), index=True)
    state: Mapped[str] = mapped_column(String(16), default="draft")
    latest_version: Mapped[int] = mapped_column(Integer)
    active_version: Mapped[int | None] = mapped_column(Integer)
    next_run: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StudioTaskVersion(Base):
    __tablename__ = "studio_task_versions"

    task_id: Mapped[int] = mapped_column(ForeignKey("studio_tasks.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB)


class StudioRun(Base):
    __tablename__ = "studio_runs"
    __table_args__ = (
        ForeignKeyConstraint(["task_id", "version"], ["studio_task_versions.task_id", "studio_task_versions.version"],
                             ondelete="CASCADE"),
        UniqueConstraint("task_id", "occurrence_key", name="uq_studio_run_occurrence"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    occurrence_key: Mapped[str] = mapped_column(String(180))
    trigger: Mapped[str] = mapped_column(String(16))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    outcome: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
