"""Slice 6b — Company knowledge base: ``kb_documents`` (profile, terms, price lists, SOPs) and their ``kb_chunks``.

Each chunk carries a pgvector embedding (HNSW, cosine) and a generated ``tsvector`` (``simple`` config, so English
and Bahasa Melayu both work without stemming) for hybrid search.

Revision ID: 0008_knowledge
Revises: 0007_memory
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = "0008_knowledge"
down_revision = "0007_memory"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 1536
KINDS = "('company_profile', 'supplier_terms', 'customer_terms', 'price_list', 'sop', 'reference')"


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "kb_documents",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("counterparty_name", sa.String(200)),
        sa.Column("counterparty_key", sa.String(160)),  # memory.slug(counterparty_name), for subject lookups
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id", ondelete="SET NULL")),
        sa.Column("body_text", sa.Text, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("indexed_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(120)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(f"kind IN {KINDS}", name="ck_kb_documents_kind"),
        sa.CheckConstraint("source IN ('editor', 'upload', 'seed')", name="ck_kb_documents_source"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="ck_kb_documents_status"),
    )
    op.create_index("ix_kb_documents_subject", "kb_documents", ["workspace_id", "status", "kind", "counterparty_key"])
    # One live company profile per workspace.
    op.create_index(
        "uq_kb_documents_profile",
        "kb_documents",
        ["workspace_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'company_profile' AND status = 'active'"),
    )
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kb_document_id", sa.Integer, sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("ordinal", sa.Integer, nullable=False),
        sa.Column("heading", sa.String(300)),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("token_estimate", sa.Integer, nullable=False, server_default="0"),
        sa.Column("embedding", Vector(EMBEDDING_DIM)),
        sa.Column("embedding_model", sa.String(80)),
        sa.Column(
            "tsv",
            postgresql.TSVECTOR,
            sa.Computed("setweight(to_tsvector('simple', coalesce(heading, '')), 'A') || setweight(to_tsvector('simple', text), 'D')", persisted=True),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("kb_document_id", "ordinal", name="uq_kb_chunks_document_ordinal"),
    )
    op.execute(
        "CREATE INDEX ix_kb_chunks_embedding ON kb_chunks USING hnsw (embedding vector_cosine_ops) "
        "WHERE embedding IS NOT NULL"
    )
    op.execute("CREATE INDEX ix_kb_chunks_tsv ON kb_chunks USING gin (tsv)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_kb_chunks_tsv")
    op.execute("DROP INDEX IF EXISTS ix_kb_chunks_embedding")
    op.drop_table("kb_chunks")
    op.drop_index("uq_kb_documents_profile", table_name="kb_documents")
    op.drop_index("ix_kb_documents_subject", table_name="kb_documents")
    op.drop_table("kb_documents")
