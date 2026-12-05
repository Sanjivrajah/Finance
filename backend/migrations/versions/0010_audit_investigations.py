"""Identify investigation outcomes in the append-only audit history."""

import sqlalchemy as sa
from alembic import op

revision = "0010_audit_investigations"
down_revision = "0009_invoices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_events", sa.Column("investigation_id", sa.String(120)))
    op.create_index("ix_audit_runs_workspace_time", "audit_events", ["workspace_id", "created_at", "id"],
                    postgresql_where=sa.text("investigation_id IS NOT NULL"))


def downgrade() -> None:
    op.drop_index("ix_audit_runs_workspace_time", table_name="audit_events")
    op.drop_column("audit_events", "investigation_id")
