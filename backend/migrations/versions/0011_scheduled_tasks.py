"""Versioned Studio tasks, schedule cursors, run results and persistent reminder holds."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011_scheduled_tasks"
down_revision = "0010_audit_investigations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("follow_ups", sa.Column("reminder_hold_reason", sa.Text()))
    op.create_table(
        "studio_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspace_settings.id"), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("latest_version", sa.Integer(), nullable=False),
        sa.Column("active_version", sa.Integer()),
        sa.Column("next_run", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_studio_tasks_workspace_id", "studio_tasks", ["workspace_id"])
    op.create_index("ix_studio_tasks_due", "studio_tasks", ["state", "next_run"])
    op.create_table(
        "studio_task_versions",
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("studio_tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("definition", JSONB, nullable=False),
    )
    op.create_table(
        "studio_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("occurrence_key", sa.String(180), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("result", JSONB, nullable=False),
        sa.ForeignKeyConstraint(["task_id", "version"], ["studio_task_versions.task_id", "studio_task_versions.version"],
                                ondelete="CASCADE"),
        sa.UniqueConstraint("task_id", "occurrence_key", name="uq_studio_run_occurrence"),
    )


def downgrade() -> None:
    op.drop_table("studio_runs")
    op.drop_table("studio_task_versions")
    op.drop_table("studio_tasks")
    op.drop_column("follow_ups", "reminder_hold_reason")
