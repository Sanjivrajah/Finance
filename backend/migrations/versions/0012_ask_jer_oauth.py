"""Short-lived consent requests and scoped ChatGPT OAuth grants."""
from alembic import op

revision = "0012_ask_jer_oauth"
down_revision = "0011_workspace_sessions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE finance_auth.oauth_grants (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        request_digest text UNIQUE, browser_digest text, state text, challenge text,
        code_digest text UNIQUE, access_digest text UNIQUE, refresh_digest text UNIQUE,
        issuer text NOT NULL, resource text NOT NULL, scope text NOT NULL,
        client_id text NOT NULL, redirect_uri text NOT NULL,
        user_id uuid REFERENCES finance_auth.accounts ON DELETE CASCADE,
        access_expires_at timestamptz, expires_at timestamptz NOT NULL
    )""")
    op.execute("""CREATE TABLE finance_auth.oauth_spent_refresh (
        digest text PRIMARY KEY,
        grant_id bigint NOT NULL REFERENCES finance_auth.oauth_grants(id) ON DELETE CASCADE
    )""")
    op.execute("CREATE INDEX oauth_spent_refresh_grant ON finance_auth.oauth_spent_refresh (grant_id)")
    op.execute("CREATE INDEX oauth_grants_expiry ON finance_auth.oauth_grants (expires_at)")


def downgrade():
    op.execute("DROP TABLE finance_auth.oauth_spent_refresh")
    op.execute("DROP TABLE finance_auth.oauth_grants")
