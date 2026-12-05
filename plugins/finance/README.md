# let jer Codex plugin

This demo exposes one read-only tool, `say_hi`, which returns `Hi Chuan Zhe!`. It uses no database, credentials, or financial data.

## Try the plugin in Codex

1. Install Python 3.12 or later and make `uv` available on Codex's PATH. The first run needs access to PyPI to install the locked dependencies.
2. Open the repository in Codex. Restart the desktop app if you already had it open, then install **finance** from the **let jer local** source in the Plugins directory.
3. Start a new chat and ask, “Use the finance plugin to say hi to Chuan Zhe.”

If **let jer local** is missing, run `codex plugin marketplace add .` from the repository root to register it, then reopen the Plugins directory.

During development, run the smoke test from the repository root. It launches a copy of the plugin from a temporary directory using the MCP manifest.

```bash
uv run --locked --project plugins/finance/server python plugins/finance/server/smoke_test.py
```

## Deploy the greeting on Railway

1. For a GitHub-backed service, push the demo branch and set its Railway **Root Directory** to `/plugins/finance/server`. Railway detects the Dockerfile and uses its startup command. Clear any existing start-command override for this demo service.
2. Under **Networking → Public Networking**, select **Generate Domain**. Railway supplies an HTTPS hostname. A custom subdomain is optional.
3. In ChatGPT **Plugins → + → Add custom MCP server**, enter the generated HTTPS URL with `/mcp` appended and choose no authentication for this greeting demo.

To deploy the working copy instead, link the Railway CLI to your project, then run this from the repository root and select the demo service.

```bash
railway up ./plugins/finance/server --path-as-root
```

Verify the deployed MCP connection with a client. Replace the example hostname with Railway's generated domain.

```bash
uv run --locked --project plugins/finance/server python plugins/finance/server/smoke_test.py --url https://your-service.up.railway.app/mcp
```

## Authenticated Ask Jer invoices

Ask Jer reads customer invoices from the signed-in owner's let jer workspace. The first successful web sign-in provisions that workspace. The plugin resolves the same Supabase account ID on each request. An owner can ask “Which customer invoices are overdue?”, then select an invoice reference in the ChatGPT card or ask “Show me the invoice for source AJ-0001” using a source reference from the result. The detail shows the payment state, approval state and source record. Codex can return both results as text.

### Staging server

Deploy the OH-29 web frontend and API together. The selected web origin is `https://frontend-pied-eight-38.vercel.app`. It serves the existing let jer sign-in. The OH-29 release adds the authorization page and discovery route. Include this origin in the API's `CORS_ORIGINS` when proxying requests through Vercel. Apply the backend Alembic migrations to the staging database, including the private OAuth grants table. Deploy the repository-root Dockerfile to a separate Railway service for MCP. The web API and MCP must use the same staging accounts and financial records.

| Setting | Where | Value |
| --- | --- | --- |
| `DATABASE_URL` | Web API and MCP | The same migrated PostgreSQL database, using `postgresql+asyncpg`. The app role must be able to set role `let_jer_workspace`. |
| `SUPABASE_URL` | Web API and MCP | The existing staging Supabase project URL. Keep the matching publishable key on the web API. |
| `ASK_JER_OAUTH_ISSUER` | Web API and MCP | The public HTTPS **web origin** serving let jer. Omit the trailing slash. |
| `ASK_JER_MCP_URL` | Web API and MCP | The public HTTPS **Railway endpoint**, including `/mcp`. |
| `ASK_JER_OAUTH_SIGNING_KEY` | Web API and MCP | A shared random server-only signing key of at least 32 characters. Generate it separately from the client secret. |
| `ASK_JER_OAUTH_CLIENT_ID` | Web API and ChatGPT | The ID you assign to this ChatGPT connection. |
| `ASK_JER_OAUTH_CLIENT_SECRET` | Web API and ChatGPT | A randomly generated confidential client secret of at least 32 characters. Enter it in the hosts' secret settings. |
| `ASK_JER_OAUTH_REDIRECT_URIS` | Web API | A JSON array containing the **exact HTTPS callback** displayed for this ChatGPT connection. |

Use this Railway start command for the MCP service.

```sh
/bin/sh -c 'exec uvicorn backend.ask_jer.server:create_mcp_app --factory --host 0.0.0.0 --port "$PORT"'
```

### Connect ChatGPT

1. Check `/.well-known/oauth-protected-resource/mcp` on the Railway host. Its authorization server must match the web origin. Open `/.well-known/oauth-authorization-server` on the web origin and verify it lists the authorization and token endpoints, the invoice and approval read scopes, and S256.
2. In ChatGPT, add a custom MCP server with the Railway URL ending in `/mcp`. Select OAuth and configure the predefined client ID and secret. Copy the displayed callback to the web API's redirect allowlist.
3. In a new chat, select Ask Jer and ask “Which customer invoices are overdue?” Follow the connection prompt, sign in with your existing let jer account, and allow read access to invoices. If you already have a web session, the consent screen opens directly.
4. Compare the card with **Owed to you** in the same workspace. Select an invoice reference to inspect its details. An account with no overdue invoices should see an empty result. The scope for both operations is `finance:invoices:read`.

Ask “How many customer invoices do I have?” to count incoming invoice records in the ledger across payment states. Ask “What needs my approval?” to see the pending queue and its total, including receipts and policy checks. The queue returns up to 50 items per page. Both tools are read-only.

To enable approval reads for an existing connection, refresh its tool list and request both `finance:invoices:read` and `finance:approvals:read` when reconnecting. If the client uses manually configured default scopes, add the approvals scope there. The consent screen lists both permissions. Invoice-only connections retain their existing access.

### Workspace tools in ChatGPT

For the full owner workflow, refresh the tools in the existing Ask Jer plugin and reconnect. The consent screen shows workspace records and workspace changes. A manually configured client can request `finance:invoices:read finance:approvals:read finance:workspace:read finance:workspace:write`. Existing grants keep their approved permissions.

Ask “What needs my approval?”, “Show my 30-day cash runway”, “Find the proof for this ledger entry”, or “Draft an invoice”. The plugin calls the same workspace-scoped handlers used by the web app. Changes open a review card. The owner checks the action and confirms it before the app applies it. Each review expires after ten minutes and can be used once. File imports use the file picker in the card. With a text-only client, complete a proposed change in the web app.

The app catalog covers receipts and bank imports, ledger and proof, approvals, audit and policy, treasury and commitments, inbox and follow-ups, invoice design and delivery, company knowledge and memory, and scheduled tasks. Provider management, demo utilities and voice transport remain host controls. When running the MCP server on a separate replica, set `FINANCE_INVOICE_API=1` to serve invoice tools. Use the same evidence storage and provider configuration as the web app for file and delivery workflows. On staging replicas without the web app’s evidence volume, set `ASK_JER_SHARED_FILES=false` so uploads and invoice delivery direct the owner to the web app. Keep delivery workers on the deployment that owns dispatch.

The web API issues a resource-bound access token and a rotating refresh token. The MCP server checks the token signature, grant, expiry, scope and account. ChatGPT can use a predefined client with PKCE. [OpenAI plugin authentication guide](https://developers.openai.com/plugins/build/auth)

### Local Codex package

For the local Codex package, export `ASK_JER_MCP_URL` with the deployed service URL, then run these commands from the repository root.

```sh
python3 plugins/configure_ask_jer.py "$ASK_JER_MCP_URL"
codex plugin marketplace add .
codex plugin add ask-jer@finance-local
```

The setup command generates the package's local `mcp.json`. The initial confidential client registration targets ChatGPT. End-to-end linking in Codex needs a supported Codex client registration and callback.

With the test PostgreSQL instance running, exercise the signed MCP calls, workspace isolation and signing keys from the repository root.

```sh
(cd backend && uv run --locked pytest tests/test_ask_jer_mcp.py tests/test_ask_jer_es256.py tests/test_ask_jer_chatgpt_connection.py)
```
