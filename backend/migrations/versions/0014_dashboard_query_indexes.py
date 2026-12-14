"""Composite indexes for dashboard and treasury hot-path queries."""

from alembic import op

revision = "0014_dashboard_query_indexes"
down_revision = "0013_studio_workspace_access"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_transactions_ws_date", "transactions", ["workspace_id", "date"]),
    ("ix_approvals_ws_created_at", "approvals", ["workspace_id", "created_at"]),
    ("ix_approvals_ws_status", "approvals", ["workspace_id", "status"]),
    ("ix_audit_events_ws_created_at", "audit_events", ["workspace_id", "created_at"]),
    ("ix_bank_lines_ws_date", "bank_lines", ["workspace_id", "date"]),
)


def upgrade() -> None:
    for name, table, cols in INDEXES:
        op.create_index(name, table, cols)


def downgrade() -> None:
    for name, table, _ in reversed(INDEXES):
        op.drop_index(name, table_name=table)
