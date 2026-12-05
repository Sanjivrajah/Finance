"""Outbound & inbound email tracking for threading and restart-safe deduplication.

Revision ID: 0005_email
Revises: 0004_treasury
Create Date: 2026-12-03
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005_email"
down_revision = "0004_treasury"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_messages",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("message_id", sa.String(255), nullable=False),
        sa.Column("in_reply_to", sa.String(255), index=True),
        sa.Column("references", sa.Text),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("from_addr", sa.String(255), nullable=False),
        sa.Column("to_addr", sa.String(255), nullable=False),
        sa.Column("original_to_addr", sa.String(255)),
        sa.Column("subject", sa.String(300)),
        sa.Column("body_text", sa.Text),
        sa.Column("follow_up_id", sa.Integer, sa.ForeignKey("follow_ups.id", ondelete="SET NULL"), index=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("approval_id", sa.Integer, sa.ForeignKey("approvals.id", ondelete="SET NULL")),
        sa.Column("provider", sa.String(20), nullable=False, server_default="fake"),
        sa.Column("status", sa.String(20), nullable=False, server_default="recorded"),
        sa.Column("classification", sa.String(40)),
        sa.Column("meta_json", postgresql.JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("direction IN ('out', 'in')", name="ck_email_messages_direction"),
        sa.UniqueConstraint("workspace_id", "message_id", name="uq_email_messages_workspace_message_id"),
    )


def downgrade() -> None:
    op.drop_table("email_messages")
