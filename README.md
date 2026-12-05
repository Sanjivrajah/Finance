# Finance

Finance is an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, review what gets posted, reconcile expenses against bank statements, and see how upcoming commitments affect cash runway.

The stack is React, TypeScript, and Vite on the web, FastAPI and Python for the API and agents, and PostgreSQL with SQLAlchemy and Alembic for persistence.

## What runs today

The transaction ledger uses FastAPI and Postgres. Receipt extraction requires an OpenAI project key and a vision-capable model available to that project.

| Mode or feature | Available behavior |
| --- | --- |
| Live capture and review | The local API handles files, typed notes and voice notes, as well as approvals, policy settings, original evidence, and the audit trail. |
| Audit history | Search records or investigation runs by ID in **Audit & History**. Each bank reconciliation shows its version, trigger, new findings and related records or approvals. Export the selected timeline as CSV. Cancelled reminders include the approval and cancellation reason. |
| Live intake and matching | Import a bank statement CSV from Capture. With the channel enabled, file evidence from Telegram or email through the same capture flow. The import runs matching and returns a reconciliation summary. |
| Live Follow-ups and Inbox | Review reminders, approve delivery, and undo sends within eight seconds. Read incoming mail and draft editable replies. |
| Live Voice CFO | Open **Ask Finance** for a cash forecast, pending approvals, or a reminder draft. Confirm by voice, typing, or clicking the card. Scheduled reminders have an eight-second Undo window. |
| Live Invoice Design | Save templates and drafts, preview branded PDFs, and send invoices with an eight-second Undo window. Invoice requests in **Ask Finance** require confirmation. |
| Live Mission Control and Treasury | See the briefing, Needs you, and live agent activity. In Cashflow, view bank actuals or open **Projection** to forecast cash, edit commitments, and simulate collections. |
| Live Knowledge | Upload supplier terms and price lists, search cited passages, edit the company profile, and review or forget what Finance learned from owner corrections. Ask Finance uses the same sources. |
| Live Ledger | Browse posted records, inspect reconciliation and supporting evidence, and edit eligible records. |

## Quick start

Start the API and Postgres using [Local development](docs/local-development.md). With Node.js 22.12 or newer, start the web app from the repo root.

```bash
(cd frontend && npm ci && npm run dev)
```

Set `VOICE_PROVIDER=fake` on the API for typed Voice CFO sessions without credentials. Use `openai` for Realtime or `live` for GPT-Live with a configured OpenAI key. Ask Finance uses `/api/voice`. Set `FINANCE_INVOICE_WORKER=1` for invoice delivery and the invoice-specific `/api/invoices/voice` endpoints.

Open [Finance](http://localhost:5173). Select **Capture** to add evidence or **Ask Finance** to open the assistant.

For the live demo, follow [Local development](docs/local-development.md) to start Postgres, the API, and Vite and try Follow-ups, Inbox, and Invoice Design. Follow [Intake and approvals](docs/intake-and-approvals.md) to try a clean receipt, review an ambiguous total, and repeat a bank import using the [synthetic samples](samples/).

## Documentation

| Guide | What it covers |
| --- | --- |
| [Architecture](docs/architecture.md) | Package boundaries, request flows, storage, and preview behavior |
| [Local development](docs/local-development.md) | Setup, simulator configuration, tests, and troubleshooting |
| [Intake and approvals](docs/intake-and-approvals.md) | Capture, policy decisions, audit, and reconciliation |
| [Design guidelines](design-guidelines.md) | Web design system and interaction patterns |
| [Repository guide](AGENTS.md) | Jira workflow, coding conventions, and verification |

## Roadmap

The iOS companion is planned. Track implementation scope on the [Jira board](https://forge-testing-jt.atlassian.net/jira/software/projects/OH/boards/35).

## Deployment entry points

- [Backend package](backend/pyproject.toml) declares the FastAPI entry point for Vercel. The project root is `backend`, with files outside the root included for the shared `uv.lock`. Set `DATABASE_URL` as a deployment secret and use `/api/health` to check database connectivity.
- The root [Dockerfile](Dockerfile) packages FastAPI and the Finance agents in one ECS image. The agents run inside the API process. Supply `DATABASE_URL` through Secrets Manager. For live capture, set `MODEL_PROVIDER=openai` and supply `OPENAI_API_KEY` through Secrets Manager. Check `/api/health` for database connectivity and `/api/agents/graph` to verify that the API can load the agent package.
- The [Finance Codex plugin](plugins/finance/README.md) is a standalone MCP greeting demo.

## Contributing

Work from an assigned Jira ticket and branch from `main` using `<type>/OH-<number>`, such as `feature/OH-123`. Include the ticket and verification in the pull request. See [AGENTS.md](AGENTS.md) for the full workflow.
