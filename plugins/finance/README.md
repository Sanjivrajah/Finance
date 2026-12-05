# Finance Codex plugin

This demo exposes one read-only tool, `say_hi`, which returns `Hi Chuan Zhe!`. It uses no database, credentials, or financial data.

## Try the plugin in Codex

1. Install Python 3.12 or later and make `uv` available on Codex's PATH. The first run needs access to PyPI to install the locked dependencies.
2. Open the repository in Codex. Restart the desktop app if you already had it open, then install **finance** from the **Finance local** source in the Plugins directory.
3. Start a new chat and ask, “Use the Finance plugin to say hi to Chuan Zhe.”

If **Finance local** is missing, run `codex plugin marketplace add .` from the repository root to register it, then reopen the Plugins directory.

During development, run the smoke test from the repository root. It launches a copy of the plugin from a temporary directory using the MCP manifest.

```bash
uv run --locked --project plugins/finance/server python plugins/finance/server/smoke_test.py
```

## Deploy the greeting on Railway

1. For a GitHub-backed service, push the demo branch and set its Railway **Root Directory** to `/plugins/finance/server`. Railway detects the Dockerfile and uses its startup command. Clear any existing start-command override for this demo service.
2. Under **Networking → Public Networking**, select **Generate Domain**. Railway supplies an HTTPS hostname. A custom subdomain is optional.
3. In ChatGPT **Plugins → + → Add custom MCP server**, enter the generated HTTPS URL with `/mcp` appended and choose no authentication for this greeting demo.

To deploy the working copy instead, link the Railway CLI to your project, then run this from the Finance repo root and select the demo service.

```bash
railway up ./plugins/finance/server --path-as-root
```

Verify the deployed MCP connection with a client. Replace the example hostname with Railway's generated domain.

```bash
uv run --locked --project plugins/finance/server python plugins/finance/server/smoke_test.py --url https://your-service.up.railway.app/mcp
```
