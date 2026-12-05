"""Linked adjustment / credit-note transactions.

Revision ID: 0006_transaction_adjustments
Revises: 0005_email
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006_transaction_adjustments"
down_revision = "0005_email"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "transactions",
        sa.Column("adjusts_transaction_id", sa.Integer, sa.ForeignKey("transactions.id"), nullable=True),
    )
    op.create_index(
        "ix_transactions_adjusts_transaction_id",
        "transactions",
        ["adjusts_transaction_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_transactions_adjusts_transaction_id", table_name="transactions")
    op.drop_column("transactions", "adjusts_transaction_id")
