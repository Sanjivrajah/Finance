"""Slice 2 bank matching: bank_lines (imported statement rows) and proof_links (3-way proof artifacts).

Revision ID: 0002_bank_matching
Revises: 0001_core_intake
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_bank_matching"
down_revision = "0001_core_intake"
branch_labels = None
depends_on = None


def _ts() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "bank_lines",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id")),
        sa.Column("account_name", sa.String(120), nullable=False),
        sa.Column("date", sa.Date, nullable=False),
        sa.Column("time", sa.Time),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("reference", sa.String(120)),
        sa.Column("amount_sen", sa.BigInteger, nullable=False),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("balance_sen", sa.BigInteger),
        sa.Column("matched_transaction_id", sa.Integer, sa.ForeignKey("transactions.id"), index=True),
        sa.Column("match_method", sa.String(20)),
        sa.Column("match_confidence", sa.Float),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        _ts(),
        sa.CheckConstraint("direction IN ('in', 'out')", name="ck_bank_lines_direction"),
        sa.CheckConstraint("amount_sen > 0", name="ck_bank_lines_amount_pos"),
        sa.UniqueConstraint("workspace_id", "fingerprint", name="uq_bank_lines_workspace_fingerprint"),
    )
    op.create_index("ix_bank_lines_workspace_date", "bank_lines", ["workspace_id", "date"])

    op.create_table(
        "proof_links",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("transaction_id", sa.Integer, sa.ForeignKey("transactions.id"), nullable=False, index=True),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id")),
        sa.Column("bank_line_id", sa.Integer, sa.ForeignKey("bank_lines.id")),
        sa.Column("ref_no", sa.String(80)),
        sa.Column("doc_date", sa.Date),
        sa.Column("item_label", sa.String(200)),
        sa.Column("unit", sa.String(20)),
        sa.Column("quantity", sa.Numeric(12, 3)),
        sa.Column("unit_price_sen", sa.BigInteger),
        sa.Column("total_sen", sa.BigInteger),
        sa.Column("status", sa.String(20), nullable=False, server_default="matched"),
        sa.Column("match_method", sa.String(20)),
        _ts(),
        sa.CheckConstraint("role IN ('quotation', 'invoice', 'bank_slip')", name="ck_proof_links_role"),
        sa.CheckConstraint(
            "document_id IS NOT NULL OR bank_line_id IS NOT NULL", name="ck_proof_links_has_artifact"
        ),
    )
    # A bank line proves at most one transaction.
    op.create_index(
        "uq_proof_links_bank_line",
        "proof_links",
        ["bank_line_id"],
        unique=True,
        postgresql_where=sa.text("bank_line_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_proof_links_bank_line", table_name="proof_links")
    op.drop_table("proof_links")
    op.drop_index("ix_bank_lines_workspace_date", table_name="bank_lines")
    op.drop_table("bank_lines")
