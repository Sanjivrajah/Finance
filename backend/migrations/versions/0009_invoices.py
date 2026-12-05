"""Slice 8 — Invoice Design Templates & Outbound Customer Invoices.

Revision ID: 0009_invoices
Revises: 0008_knowledge
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_invoices"
down_revision = "0008_knowledge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invoice_templates",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Integer,
            sa.ForeignKey("workspace_settings.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("layout_style", sa.String(20), nullable=False, server_default="classic"),
        sa.Column("accent_color", sa.String(16), nullable=False, server_default="#1D4ED8"),
        sa.Column("company_name", sa.String(200)),
        sa.Column("ssm_number", sa.String(80)),
        sa.Column("company_address", sa.Text),
        sa.Column("company_email", sa.String(200)),
        sa.Column("company_phone", sa.String(60)),
        sa.Column("logo_path", sa.String(500)),
        sa.Column("show_logo", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("invoice_prefix", sa.String(20), nullable=False, server_default="INV-"),
        sa.Column("next_number", sa.Integer, nullable=False, server_default="1046"),
        sa.Column("default_terms_days", sa.Integer, nullable=False, server_default="14"),
        sa.Column("default_sst_pct", sa.Integer, nullable=False, server_default="0"),
        sa.Column("bank_name", sa.String(120)),
        sa.Column("bank_account_name", sa.String(200)),
        sa.Column("bank_account_no", sa.String(80)),
        sa.Column("show_duitnow_qr", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("duitnow_id", sa.String(80)),
        sa.Column("footer_notes", sa.Text),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "layout_style IN ('classic', 'minimal', 'modern')",
            name="ck_invoice_templates_layout_style",
        ),
        sa.CheckConstraint("default_terms_days >= 0", name="ck_invoice_templates_terms_nonneg"),
        sa.CheckConstraint("default_sst_pct >= 0 AND default_sst_pct <= 100", name="ck_invoice_templates_sst_range"),
        sa.CheckConstraint("next_number >= 1", name="ck_invoice_templates_next_num_pos"),
    )

    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("invoice_number", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft", index=True),
        sa.Column("customer_name", sa.String(200), nullable=False),
        sa.Column("customer_email", sa.String(255), nullable=False),
        sa.Column("customer_address", sa.Text),
        sa.Column("issue_date", sa.Date, nullable=False),
        sa.Column("due_date", sa.Date, nullable=False),
        sa.Column("line_items_json", postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("subtotal_sen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("discount_sen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("sst_pct", sa.Integer, nullable=False, server_default="0"),
        sa.Column("sst_sen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("total_sen", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("notes", sa.Text),
        sa.Column("email_subject", sa.String(300)),
        sa.Column("email_body", sa.Text),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("transaction_id", sa.Integer, sa.ForeignKey("transactions.id", ondelete="SET NULL")),
        sa.Column("email_message_id", sa.Integer, sa.ForeignKey("email_messages.id", ondelete="SET NULL")),
        sa.Column("approval_id", sa.Integer, sa.ForeignKey("approvals.id", ondelete="SET NULL")),
        sa.Column("send_after", sa.DateTime(timezone=True)),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("workspace_id", "invoice_number", name="uq_invoices_workspace_number"),
        sa.CheckConstraint(
            "status IN ('draft', 'pending_approval', 'scheduled', 'sent', 'paid', 'void')",
            name="ck_invoices_status",
        ),
        sa.CheckConstraint("subtotal_sen >= 0 AND discount_sen >= 0 AND sst_sen >= 0 AND total_sen >= 0", name="ck_invoices_amounts_nonneg"),
    )


def downgrade() -> None:
    op.drop_table("invoices")
    op.drop_table("invoice_templates")
