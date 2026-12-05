"""Slice 3 Chaser loops: follow_ups (+ the FK from approvals.follow_up_id).

Revision ID: 0003_follow_ups
Revises: 0002_bank_matching
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_follow_ups"
down_revision = "0002_bank_matching"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "follow_ups",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("tab", sa.String(20), nullable=False),
        sa.Column("transaction_id", sa.Integer, sa.ForeignKey("transactions.id"), index=True),
        sa.Column("counterparty_name", sa.String(200), nullable=False),
        sa.Column("invoice_ref", sa.String(80)),
        sa.Column("amount_sen", sa.BigInteger, nullable=False),
        sa.Column("due_date", sa.Date),
        sa.Column("customer_habit", JSONB),
        sa.Column("status", sa.String(20), nullable=False, index=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("recipient_name", sa.String(120)),
        sa.Column("recipient_contact", sa.String(200)),
        sa.Column("language", sa.String(5), nullable=False, server_default="en"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("next_nudge_at", sa.DateTime(timezone=True)),
        sa.Column("send_after", sa.DateTime(timezone=True)),
        sa.Column("conversation_json", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("draft_json", JSONB),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("tab IN ('ar_overdue', 'missing_receipt', 'supplier_dispute')", name="ck_follow_ups_tab"),
        sa.CheckConstraint(
            "status IN ('over_month', 'needs_ok', 'handling', 'paid', 'resolved')", name="ck_follow_ups_status"
        ),
        sa.CheckConstraint("channel IN ('email', 'telegram')", name="ck_follow_ups_channel"),
        sa.CheckConstraint("amount_sen >= 0", name="ck_follow_ups_amount"),
    )
    # One loop per (tab, ledger entry): re-running the Chaser never duplicates a follow-up.
    op.create_index(
        "uq_follow_ups_tab_transaction",
        "follow_ups",
        ["workspace_id", "tab", "transaction_id"],
        unique=True,
        postgresql_where=sa.text("transaction_id IS NOT NULL"),
    )
    op.create_index(
        "ix_follow_ups_send_after", "follow_ups", ["send_after"], postgresql_where=sa.text("send_after IS NOT NULL")
    )
    op.create_index("ix_approvals_follow_up_id", "approvals", ["follow_up_id"])
    op.create_foreign_key(
        "fk_approvals_follow_up_id", "approvals", "follow_ups", ["follow_up_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("fk_approvals_follow_up_id", "approvals", type_="foreignkey")
    op.drop_index("ix_approvals_follow_up_id", table_name="approvals")
    op.drop_index("ix_follow_ups_send_after", table_name="follow_ups")
    op.drop_index("uq_follow_ups_tab_transaction", table_name="follow_ups")
    op.drop_table("follow_ups")
