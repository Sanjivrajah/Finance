"""Slice 4 Treasury Sentinel: recurring cash commitments (payroll, rent, EPF/SOCSO).

Revision ID: 0004_treasury
Revises: 0003_follow_ups
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004_treasury"
down_revision = "0003_follow_ups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "commitments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("direction", sa.String(3), nullable=False, server_default="out"),
        sa.Column("amount_sen", sa.BigInteger, nullable=False),
        # Day of the month it falls on; 29–31 fall on the last day in shorter months.
        sa.Column("due_day", sa.SmallInteger, nullable=False),
        sa.Column("category", sa.String(40), nullable=False, server_default="other"),
        sa.Column("note", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("direction IN ('in', 'out')", name="ck_commitments_direction"),
        sa.CheckConstraint("amount_sen > 0", name="ck_commitments_amount"),
        sa.CheckConstraint("due_day BETWEEN 1 AND 31", name="ck_commitments_due_day"),
    )


def downgrade() -> None:
    op.drop_table("commitments")
