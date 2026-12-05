"""Join the Studio and account histories and scope scheduled tasks to their owners."""
from alembic import op

revision = "0013_studio_workspace_access"
down_revision = ("0011_scheduled_tasks", "0012_ask_jer_oauth")
branch_labels = None
depends_on = None

ROLE = "let_jer_workspace"
TABLES = ("studio_tasks", "studio_task_versions", "studio_runs")
SEQUENCES = ("studio_tasks_id_seq", "studio_runs_id_seq")


def upgrade():
    for table in TABLES:
        condition = (
            "workspace_id = nullif(current_setting('app.workspace_id', true), '')::int"
            if table == "studio_tasks"
            else "EXISTS (SELECT FROM public.studio_tasks t WHERE t.id = task_id)"
        )
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY finance_workspace ON public.{table} TO {ROLE} "
                   f"USING ({condition}) WITH CHECK ({condition})")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO {ROLE}")
    for sequence in SEQUENCES:
        op.execute(f"GRANT USAGE ON SEQUENCE public.{sequence} TO {ROLE}")


def downgrade():
    for sequence in SEQUENCES:
        op.execute(f"REVOKE USAGE ON SEQUENCE public.{sequence} FROM {ROLE}")
    for table in reversed(TABLES):
        op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON public.{table} FROM {ROLE}")
        op.execute(f"DROP POLICY finance_workspace ON public.{table}")
        op.execute(f"ALTER TABLE public.{table} DISABLE ROW LEVEL SECURITY")
