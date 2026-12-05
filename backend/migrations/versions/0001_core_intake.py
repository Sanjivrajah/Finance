"""Slice 1 core intake: documents, transactions, approvals, policy_rules, workspace_settings, audit_events.

Revision ID: 0001_core_intake
Revises:
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_core_intake"
down_revision = None
branch_labels = None
depends_on = None


def _ts() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "workspace_settings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("owner_name", sa.String(120), nullable=False),
        sa.Column("safety_buffer_sen", sa.BigInteger, nullable=False),
        sa.Column("telegram_chat_id", sa.String(64)),
        _ts(),
    )

    op.create_table(
        "documents",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("filename", sa.String(255)),
        sa.Column("media_type", sa.String(100)),
        sa.Column("file_path", sa.String(500)),
        sa.Column("sha256", sa.String(64), index=True),
        sa.Column("extracted_json", postgresql.JSONB),
        sa.Column("confidence", sa.Float),
        _ts(),
    )

    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("record_code", sa.String(20), nullable=False, unique=True),
        sa.Column("document_id", sa.Integer, sa.ForeignKey("documents.id")),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("counterparty_name", sa.String(200)),
        sa.Column("description", sa.Text),
        sa.Column("category", sa.String(80)),
        sa.Column("date", sa.Date),
        sa.Column("amount_sen", sa.BigInteger, nullable=False),
        sa.Column("direction", sa.String(3), nullable=False),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("reference_no", sa.String(80)),
        sa.Column("proof_status", sa.String(32), nullable=False),
        sa.Column("approval_status", sa.String(20), nullable=False, index=True),
        sa.Column("due_date", sa.Date),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        _ts(),
        sa.CheckConstraint("direction IN ('in', 'out')", name="ck_transactions_direction"),
        sa.CheckConstraint("amount_sen >= 0", name="ck_transactions_amount_nonneg"),
    )

    op.create_table(
        "policy_rules",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("order_index", sa.Integer, nullable=False),
        sa.Column("tier", sa.String(10), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("rule_key", sa.String(60), nullable=False),
        sa.Column("params_json", postgresql.JSONB, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.UniqueConstraint("workspace_id", "rule_key", name="uq_policy_rules_workspace_key"),
    )

    op.create_table(
        "approvals",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("transaction_id", sa.Integer, sa.ForeignKey("transactions.id")),
        sa.Column("follow_up_id", sa.Integer),
        sa.Column("agent_name", sa.String(60), nullable=False),
        sa.Column("tier", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, index=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("subtitle", sa.String(300)),
        sa.Column("rationale", sa.Text),
        sa.Column("action_type", sa.String(40), nullable=False),
        sa.Column("payload_json", postgresql.JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("confidence", sa.Float),
        sa.Column("matched_rule_id", sa.Integer, sa.ForeignKey("policy_rules.id")),
        sa.Column("decided_by", sa.String(120)),
        sa.Column("decided_via", sa.String(20)),
        sa.Column("decision_note", sa.Text),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        _ts(),
    )

    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("workspace_id", sa.Integer, sa.ForeignKey("workspace_settings.id"), nullable=False, index=True),
        sa.Column("record_code", sa.String(20), index=True),
        sa.Column("transaction_id", sa.Integer, sa.ForeignKey("transactions.id")),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column("actor_name", sa.String(60), nullable=False),
        sa.Column("step_title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text),
        sa.Column("details_json", postgresql.JSONB),
        sa.Column("tier", sa.String(10)),
        _ts(),
    )

    # Append-only guard: row-level UPDATE/DELETE on audit_events is rejected.
    # (TRUNCATE is still allowed so the local `POST /api/demo/reset` can wipe the demo workspace.)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION audit_events_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only (% blocked)', TG_OP;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_append_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_append_only();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION IF EXISTS audit_events_append_only()")
    op.drop_table("audit_events")
    op.drop_table("approvals")
    op.drop_table("policy_rules")
    op.drop_table("transactions")
    op.drop_table("documents")
    op.drop_table("workspace_settings")
