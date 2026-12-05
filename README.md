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
| Live Knowledge | Upload supplier terms and price lists, search cited passages, edit the company profile, and review or forget what let jer learned from owner corrections. Ask Jer uses the same sources. |
| Live Records | Browse posted records, inspect reconciliation and supporting evidence, and edit eligible records. |

## Quick start

Start the API and Postgres using [Local development](docs/local-development.md). With Node.js 22.12 or newer, start the web app from the repo root.

```bash
(cd frontend && npm ci && npm run dev)
```

Set `VOICE_PROVIDER=fake` on the API for typed Voice CFO sessions without credentials. Use `openai` for Realtime or `live` for GPT-Live with a configured OpenAI key. Ask Jer uses `/api/voice`. Set `FINANCE_INVOICE_WORKER=1` for invoice delivery and the invoice-specific `/api/invoices/voice` endpoints.

Open [let jer](http://localhost:5173) to preview sign-in and sign-up. For the live demo, open the [local workspace](http://localhost:5173/#mission-control) and select **Capture** to add evidence or **Ask Jer** to open the assistant.

### Web app sign-in

Open `/auth`, `/auth/sign-in`, or `/auth/sign-up`. By default the forms validate synthetic entries locally. To sign in with a real account, enable Supabase Auth on the API and build the frontend with live auth enabled. The API establishes a browser session and checks workspace membership before returning financial data. This deployment serves one workspace. Every listed member has access to the same books.

1. Run the [database migrations](docs/local-development.md#start-the-database-and-api). On the backend set `WEB_AUTH_ENABLED=true`, `WEB_AUTH_ORIGIN` to the exact **frontend** origin (such as `http://localhost:5173` for local development), and set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` from the project’s Connect dialog. Use HTTPS for hosted deployments. Forward `/api/*` through the frontend origin as in the existing Vite and Vercel configurations.
2. In Supabase **Authentication → URL Configuration**, set the Site URL to the frontend origin. For an additional origin, allow the app callback at `<origin>/api/auth/callback?state=*`. Enable the email provider for email/password registration. With email confirmation enabled, the app prompts the owner to check their inbox. Open the confirmation link in the browser used to register.
3. In Supabase **Authentication → Users**, find the UUID of each owner who should access this workspace. Set `WEB_AUTH_WORKSPACE_MEMBERS` to those comma-separated IDs and restart the API. Registration alone grants no workspace access. An empty list denies access to every account.
4. Start Vite or rebuild the frontend with `VITE_AUTH_API=true`. Open the app, sign in, and follow the workspace link. Sign out and reopen a workspace deep link to verify that it requires a new sign-in.

| Same-origin endpoint | Response |
| --- | --- |
| `POST /api/auth/sign-up` | Accepts JSON with `email` and `password`. Returns 202 for a pending email confirmation or 204 when a session starts. |
| `POST /api/auth/sign-in` | Accepts the same JSON. Returns 204 and an HttpOnly session cookie on success. |
| `GET /api/auth/callback` | Completes email confirmation and starts the browser session. |
| `GET /api/auth/session` | Returns the authorized owner’s ID, 401 when signed out, or 403 when the account has no workspace access. |
| `POST /api/auth/sign-out` | Revokes this browser session and clears its cookie. |

The API stores a hash of the session identifier and the Supabase user ID. When the session expires, the owner signs in again.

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
