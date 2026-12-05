"""Single-use, owner-bound reviews for ChatGPT workspace actions."""

from alembic import op

revision = "0014_ask_jer_action_reviews"
down_revision = "0013_studio_workspace_access"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE finance_auth.action_reviews (
        digest text PRIMARY KEY,
        user_id uuid NOT NULL REFERENCES finance_auth.accounts ON DELETE CASCADE,
        workspace_id bigint NOT NULL,
        operation text NOT NULL, arguments jsonb NOT NULL, snapshot jsonb,
        expires_at timestamptz NOT NULL DEFAULT now() + interval '10 minutes'
    )""")
    op.execute("CREATE INDEX action_reviews_expiry ON finance_auth.action_reviews (expires_at)")


def downgrade():
    op.execute("DROP TABLE finance_auth.action_reviews")
