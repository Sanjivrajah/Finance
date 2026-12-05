"""Slice 6a — Company Brain memory: pgvector, ``memories``, ``memory_evidence``, the Learner's cursor.

Revision ID: 0007_memory
Revises: 0006_transaction_adjustments
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0007_memory"
down_revision = "0006_transaction_adjustments"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 1536


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "memories",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("subject_key", sa.String(160), nullable=False),
        sa.Column("subject_label", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("statement", sa.String(300), nullable=False),
        sa.Column("value_json", postgresql.JSONB, nullable=False),
        sa.Column("value_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("evidence_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("contradiction_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("embedding", Vector(EMBEDDING_DIM)),
        sa.Column("embedding_model", sa.String(80)),
        sa.Column("use_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("scope IN ('workspace', 'counterparty', 'person', 'category')", name="ck_memories_scope"),
        sa.CheckConstraint("status IN ('proposed', 'active', 'archived')", name="ck_memories_status"),
        sa.CheckConstraint("source IN ('learned', 'owner', 'seed')", name="ck_memories_source"),
        sa.UniqueConstraint("workspace_id", "subject_key", "kind", "value_hash", name="uq_memories_subject_kind_value"),
    )
    op.create_index("ix_memories_subject", "memories", ["workspace_id", "subject_key", "kind", "status"])
    op.execute(
        "CREATE INDEX ix_memories_embedding ON memories USING hnsw (embedding vector_cosine_ops) "
        "WHERE embedding IS NOT NULL"
    )
    op.create_table(
        "memory_evidence",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("memory_id", sa.Integer, sa.ForeignKey("memories.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("audit_event_id", sa.BigInteger, sa.ForeignKey("audit_events.id"), nullable=False, index=True),
        sa.Column("signal", sa.String(12), nullable=False),
        sa.Column("record_code", sa.String(20)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("signal IN ('supports', 'contradicts')", name="ck_memory_evidence_signal"),
        sa.UniqueConstraint("memory_id", "audit_event_id", name="uq_memory_evidence_memory_event"),
    )
    op.add_column("workspace_settings", sa.Column("learner_cursor_event_id", sa.BigInteger, nullable=True))


def downgrade() -> None:
    op.drop_column("workspace_settings", "learner_cursor_event_id")
    op.drop_table("memory_evidence")
    op.execute("DROP INDEX IF EXISTS ix_memories_embedding")
    op.drop_index("ix_memories_subject", table_name="memories")
    op.drop_table("memories")
    # The vector extension is left installed: Slice 6b's knowledge tables (and other databases) may use it.
