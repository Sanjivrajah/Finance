# Finance

**Finance** is the working title for an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, reconcile them against bank transactions, follow up on missing proof and overdue payments, and see how upcoming commitments affect cash runway.

## Project status

The React preview covers the Finance web workspace with synthetic data. It runs with the API and Postgres stopped. The local development scaffold also provides Postgres and a FastAPI health endpoint.

## Build roadmap

Each milestone should leave behind a runnable demo. Bring the database migration, API, agent behavior, UI, and tests together when the feature needs them.

| Milestone | Demo |
| --- | --- |
| 0. Local scaffold | Start Postgres, check `/api/health`, and open the web shell. |
| 1. Capture and approvals | Upload a sample receipt, see the policy decision, and review the audit trail. |
| 2. Bank reconciliation | Import a bank CSV, open matching proof in the Ledger, and review a mismatch. |
| 3. Follow-ups and Telegram | Stage and approve a reminder, undo it, and see activity update live. |
| 4. Treasury | Forecast 14-, 30-, or 60-day cash runway and simulate collecting overdue invoices. |
| 5. Voice CFO | Ask about cash runway and confirm a proposed action by voice or in the UI. |
| 6. Company Brain | Cite company documents, learn from owner corrections, and resume a pending workflow after a restart. |
| 7. iOS companion | Review approvals and cash runway and capture evidence from the companion app. |

Track email, ledger editing, UI refinements, and runtime configuration as separate Jira tickets.

## Run the web preview

From the repository root, install dependencies and start Vite.

```bash
(cd frontend && npm ci && npm run dev)
```

Open [Finance](http://localhost:5173). Use the sidebar to navigate, **Add something** to capture evidence, and **Ask Finance** to open Voice CFO. Actions affect synthetic data in the current browser session and reset on reload. Voice CFO accepts typed questions in preview mode.

## Local development

Install Docker with the Compose plugin, Python 3.12+, `uv`, and Node.js 22.12 or newer. Run the following commands from the repository root.

Start the database and install the Python packages.

```bash
docker compose -f deploy/docker-compose.yml up -d --wait
uv sync --locked --all-packages
(cd backend && uv run alembic upgrade head)
```

In one terminal, start the API on port 8000.

```bash
(cd backend && uv run uvicorn backend.app:app --reload)
```

In a second terminal, start the web app on port 5173.

```bash
(cd frontend && npm ci && npm run dev)
```

Open [the web app](http://localhost:5173). Under **Settings → Local services**, select **Check local services**. The API and Postgres should show **Connected**. The [health endpoint](http://localhost:8000/api/health) returns HTTP 503 with a database status of `unavailable` if Postgres cannot be reached.

The default database is the local Compose service. To use another database, export `DATABASE_URL` before running the API and Alembic. Use `backend/.env.example` as a reference for the connection format.

### Verification

```bash
(cd backend && uv run pytest)
(cd agents && uv run pytest)
(cd frontend && npm run lint && npm run build)
```

## Hosted backend

The demo API runs as a FastAPI project on Vercel. Set the project root to `backend` and include source files outside the root so Vercel can access the shared `uv.lock`.

Set `DATABASE_URL` as a Vercel secret for the deployment environment. Use the Supabase session pooler on port `5432` with the `postgresql+asyncpg` driver and `ssl=require`. The deployed `/api/health` endpoint should return HTTP 200 with `status: ok` and `database: ready`.

## Contributing

Track work in Jira project `OH` on [Jira board 35](https://forge-testing-jt.atlassian.net/jira/software/projects/OH/boards/35). Branch from `main` using `<type>/OH-<number>`, with the number from your assigned ticket. For example, use `feature/OH-123` for a feature or `bugfix/OH-124` for a fix. Link the ticket in your pull request and include what you verified. See [AGENTS.md](AGENTS.md) for branch types, coding conventions, and verification commands.
