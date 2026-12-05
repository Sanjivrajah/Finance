# let jer

let jer is an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, review what gets posted, reconcile expenses against bank statements, and see how upcoming commitments affect cash runway.

The stack is React, TypeScript, and Vite on the web, FastAPI and Python for the API and agents, and PostgreSQL with SQLAlchemy and Alembic for persistence.

## What runs today

The transaction ledger uses FastAPI and Postgres. Local demo capture uses the deterministic fake provider. Live extraction uses an OpenAI project key and a vision-capable model.

| Mode or feature | Available behavior |
| --- | --- |
| Live capture and review | The local API handles files, typed notes and voice notes, as well as approvals, policy settings, original evidence, and the audit trail. |
| Audit history | Search records or investigation runs by ID in **Audit & History**. Each bank reconciliation shows its version, trigger, new findings and related records or approvals. Export the selected timeline as CSV. Cancelled reminders include the approval and cancellation reason. |
| Live intake and matching | Import a bank statement CSV from Capture. With the channel enabled, file evidence from Telegram or email through the same capture flow. The import runs matching and returns a reconciliation summary. |
| Live Follow-ups and Inbox | Review reminders, approve delivery, and undo sends within eight seconds. Read incoming mail and draft editable replies. |
| Live Voice CFO | Open **Ask Jer** for a cash forecast, pending approvals, or a reminder draft. Confirm by voice, typing, or clicking the card. Scheduled reminders have an eight-second Undo window. |
| Live Invoice Design | Save templates and drafts, preview branded PDFs, and send invoices with an eight-second Undo window. Invoice requests in **Ask Jer** require confirmation. |
| Overview and Cashflow | See the briefing, Needs you, and live agent activity. In Cashflow, view bank actuals or open **Projection** to forecast cash, edit commitments, and simulate collections. |
| Live Knowledge | Upload supplier terms and price lists, ask questions and open the cited clause in place from Knowledge, Ask Jer, or invoice review, edit the company profile, and review or forget what let jer learned from owner corrections. Ask Jer uses the same sources. |
| Live Records | Browse posted records, inspect reconciliation and supporting evidence, and edit eligible records. |

## Quick start

Start the API and Postgres using [Local development](docs/local-development.md). With Node.js 22.12 or newer, start the web app from the repo root.

```bash
(cd frontend && npm ci && VITE_AUTH_API=false npm run dev)
```

Set `VOICE_PROVIDER=fake` on the API for typed Voice CFO sessions without credentials. Use `openai` for Realtime or `live` for GPT-Live with a configured OpenAI key. Ask Jer uses `/api/voice`. Set `FINANCE_INVOICE_WORKER=1` for invoice delivery and the invoice-specific `/api/invoices/voice` endpoints.

### Accounts and workspaces

Open `/auth/sign-up` to register with email and password. Confirm the email from Supabase, then sign in. The first successful sign-in provisions an empty business workspace with default policy rules. Returning users reopen that workspace. Sign out in the sidebar to revoke the current browser session. Sessions expire after seven days.

The frontend uses same-origin `/api/auth/*` routes. FastAPI verifies credentials with Supabase Auth, issues an HttpOnly cookie, and resolves the workspace on every protected request. PostgreSQL policies restrict reads and writes to that workspace. Account mappings and hashed session identifiers live in the private `finance_auth` schema.

The backend defaults to the Finance AI Hack Supabase project. For another project, set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` together. Set `DATABASE_URL` to the application database, run `alembic upgrade head`, and ensure the backend connection role can set role `let_jer_workspace`. Set `CORS_ORIGINS` to the frontend origin when using a reverse proxy. In Supabase Authentication, enable email/password and email confirmations, set the Site URL to the frontend sign-in URL, and configure SMTP for delivery to external users. No service-role API key is needed.

For the live demo, follow [Local development](docs/local-development.md) to start Postgres, the API, and Vite and try Follow-ups, Inbox, and Invoice Design. Follow [Intake and approvals](docs/intake-and-approvals.md) to try a clean receipt, review an ambiguous total, and repeat a bank import using the [synthetic samples](samples/).

The local demo also includes runtime Settings, connection tests, worker reloads, knowledge reindexing, and four injectable scenarios with reset. See [Local development](docs/local-development.md) for the loopback-only setup.

## Documentation

| Guide | What it covers |
| --- | --- |
| [Architecture](docs/architecture.md) | Package boundaries, request flows, storage, and preview behavior |
| [Local development](docs/local-development.md) | Setup, simulator configuration, tests, and troubleshooting |
| [Intake and approvals](docs/intake-and-approvals.md) | Capture, policy decisions, audit, and reconciliation |
| [Design guidelines](design-guidelines.md) | Web design system and interaction patterns |
| [Product plan](docs/PLAN.md) and [slice roadmap](specs/00-slice-roadmap.md) | Product flows, architecture, and acceptance criteria |
| [Working with Codex](AGENTS.md#working-with-codex) | Planning a ticket, implementing and debugging a change, verifying it, and preparing it for team review |
| [Repository guide](AGENTS.md) | Jira workflow, coding conventions, and verification |

## Roadmap

The iOS companion is planned. Track implementation scope on the [Jira board](https://forge-testing-jt.atlassian.net/jira/software/projects/OH/boards/35).

## Deployment entry points

- [Backend package](backend/pyproject.toml) declares the FastAPI entry point for Vercel. The project root is `backend`, with files outside the root included for the shared `uv.lock`. Set `DATABASE_URL` as a deployment secret and use `/api/health` to check database connectivity.
- The root [Dockerfile](Dockerfile) packages FastAPI and the Finance agents in one ECS image. The agents run inside the API process. Supply `DATABASE_URL` through Secrets Manager. For live capture, set `MODEL_PROVIDER=openai` and supply `OPENAI_API_KEY` through Secrets Manager. Check `/api/health` for database connectivity and `/api/agents/graph` to verify that the API can load the agent package.
- Deploy the Vercel web project from `frontend`. [The Vercel configuration](frontend/vercel.json) forwards same-origin `/api/*` requests to ECS and serves the auth pages at their direct URLs. Check `/api/health` on the frontend domain to verify the proxy.
- The [let jer Codex plugin](plugins/finance/README.md) is a standalone MCP greeting demo.

## Contributing

Work from an assigned Jira ticket and branch from `main` using `<type>/OH-<number>`, such as `feature/OH-123`. Include the ticket and verification in the pull request. See [AGENTS.md](AGENTS.md) for the full workflow.
