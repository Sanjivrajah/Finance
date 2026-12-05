"""Private account sessions and database-enforced workspace isolation."""
from alembic import op

revision = "0011_workspace_sessions"
down_revision = "0010_audit_investigations"
branch_labels = None
depends_on = None

TABLES = (
    "workspace_settings", "documents", "transactions", "policy_rules", "approvals",
    "audit_events", "bank_lines", "proof_links", "follow_ups", "commitments",
    "email_messages", "memories", "memory_evidence", "kb_documents", "kb_chunks",
    "invoice_templates", "invoices",
)
ROLE = "let_jer_workspace"
SCOPE = "nullif(current_setting('app.workspace_id', true), '')::int"


def upgrade():
    op.execute("CREATE SCHEMA finance_auth")
    op.execute("REVOKE ALL ON SCHEMA finance_auth FROM PUBLIC")
    op.execute("""CREATE TABLE finance_auth.accounts (
        user_id uuid PRIMARY KEY, workspace_id int UNIQUE NOT NULL REFERENCES public.workspace_settings(id)
    )""")
    op.execute("""CREATE TABLE finance_auth.sessions (
        digest text PRIMARY KEY, user_id uuid NOT NULL REFERENCES finance_auth.accounts ON DELETE CASCADE,
        expires_at timestamptz NOT NULL
    )""")
    # The offline Postgres test database has no Supabase-managed auth schema.
    op.execute("""DO $$ BEGIN IF to_regclass('auth.users') IS NOT NULL THEN
        ALTER TABLE finance_auth.accounts ADD FOREIGN KEY (user_id)
            REFERENCES auth.users(id) ON DELETE CASCADE;
    END IF; END $$""")
    op.execute("CREATE INDEX sessions_expiry ON finance_auth.sessions(expires_at)")
    op.execute(f"""DO $$ BEGIN
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{ROLE}') THEN
            CREATE ROLE {ROLE} NOLOGIN NOBYPASSRLS;
        END IF;
    END $$""")
    op.execute(f"GRANT {ROLE} TO CURRENT_USER")
    op.execute(f"GRANT USAGE ON SCHEMA public TO {ROLE}")
    op.execute(f"""DO $$ BEGIN IF to_regnamespace('extensions') IS NOT NULL THEN
        GRANT USAGE ON SCHEMA extensions TO {ROLE};
    END IF; END $$""")
    op.execute("ALTER TABLE public.transactions DROP CONSTRAINT transactions_record_code_key")
    op.execute("ALTER TABLE public.transactions ADD UNIQUE (workspace_id, record_code)")
    for table in TABLES:
        condition = f"workspace_id = {SCOPE}"
        if table == "workspace_settings":
            condition = f"id = {SCOPE}"
        elif table == "proof_links":
            condition = "EXISTS (SELECT FROM public.transactions t WHERE t.id = transaction_id)"
        elif table == "memory_evidence":
            condition = "EXISTS (SELECT FROM public.memories m WHERE m.id = memory_id)"
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY finance_workspace ON public.{table} TO {ROLE} USING ({condition}) WITH CHECK ({condition})")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO {ROLE}")
        op.execute(f"GRANT USAGE ON SEQUENCE public.{table}_id_seq TO {ROLE}")


def downgrade():
    # Refuse to discard live account mappings.
    op.execute("""DO $$ BEGIN IF EXISTS (SELECT FROM finance_auth.accounts) THEN
        RAISE EXCEPTION 'Cannot downgrade with registered accounts'; END IF; END $$""")
    for table in TABLES:
        op.execute(f"DROP POLICY finance_workspace ON public.{table}")
        op.execute(f"REVOKE ALL ON public.{table}, public.{table}_id_seq FROM {ROLE}")
    op.execute("ALTER TABLE public.transactions DROP CONSTRAINT transactions_workspace_id_record_code_key")
    op.execute("ALTER TABLE public.transactions ADD UNIQUE(record_code)")
    op.execute("DROP SCHEMA finance_auth CASCADE")
