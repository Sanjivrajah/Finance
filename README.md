# let jer

let jer is an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, review what gets posted, reconcile expenses against bank statements, and see how upcoming commitments affect cash runway.

The stack is React, TypeScript, and Vite on the web, FastAPI and Python for the API and agents, and PostgreSQL with SQLAlchemy and Alembic for persistence.

## Inside the working app

These examples use the synthetic Kopi & Co workspace. To follow along, start the seeded app with the [quick start](#quick-start).

### What needs my attention today?

Open **Overview** for cash on hand, overdue invoices and the items waiting for you. Under **Needs you**, choose **Open proof check** next to Sri Murni Packaging to inspect the price increase.

![Kopi & Co’s Overview shows its cash balance, overdue invoices and the decisions waiting for the owner.](docs/screenshots/overview.png)

### Why was a paid invoice held?

In **Records**, select **Nov 2026** and open **Sri Murni Packaging · INV-3307**. The quotation lists 5,000 paper cups at RM 0.18 each. The invoice charges RM 0.22 each, and the DuitNow payment matches the RM 1,100 invoice. The three-way proof check shows exactly where the extra RM 200 came from. You can inspect the [sample quotation](samples/sri-murni-quotation-PO-121.pdf) and [invoice](samples/sri-murni-INV-3307.pdf) yourself.

![Records compares the RM 900 quotation, RM 1,100 invoice and RM 1,100 bank payment for Sri Murni Packaging.](docs/screenshots/sri-murni-proof.png)

In **Approvals**, open **Sri Murni Packaging · price above quote** under **Blocked**. The review shows the original invoice, the rule that held it, and a link to the audit trail for record `SA-0430`. An owner can reject the item or enter a reason to override the hold.

![Approvals shows the blocked Sri Murni item beside its extracted fields, policy rule and owner decision controls.](docs/screenshots/sri-murni-approval.png)

### Will there be enough cash after payroll?

Open **Cashflow → Projection** and select **30 days**. Compare **Lowest point** with **Safety buffer**, then use the chart to see which payment causes the dip. In the run shown here, payroll on 4 January brings projected cash to RM 37,634.20, still above the RM 30,000 buffer. The forecast changes with the date and the workspace transactions.

![The 30-day cash projection marks rent and payroll on the chart and shows the forecast low against the safety buffer.](docs/screenshots/cashflow-projection.png)

### Which customer needs a reminder?

Open **Follow-ups → Customers owe you**. In the demo, Kedai Maju’s RM 4,200 invoice sits under **Needs your OK**. Select the row to read the earlier conversation and review the drafted reminder.

![The Follow-ups queue separates Kedai Maju’s reminder from three customer accounts already in follow-up.](docs/screenshots/follow-ups.png)

### What will the customer’s invoice look like?

Open **Invoice Design → Template** to see how the same coffee order appears in different layouts. The sample invoice bills Kedai Maju RM 2,400 for two varieties of beans.

![Invoice Design shows layout choices and a preview of the Kopi & Co customer invoice.](docs/screenshots/invoice-design.png)

### Where does Jer get the company’s details?

Open **Knowledge → Company knowledge** to inspect the Kopi & Co profile. It records which outlets the business runs, what it sells, and its payroll and cash-buffer commitments.

![Company knowledge displays the Kopi & Co profile alongside its reference documents.](docs/screenshots/company-knowledge.png)

## What runs today

The transaction ledger uses FastAPI and Postgres. Local demo capture uses the deterministic fake provider. Live extraction uses an OpenAI project key and a vision-capable model.

| Mode or feature | Available behavior |
| --- | --- |
| Live capture and review | The local API handles files, typed notes and voice notes, as well as approvals, policy settings, original evidence, and the audit trail. |
| Audit history | Search records or investigation runs by ID in **Audit & History**. Each bank reconciliation shows its version, trigger, new findings and related records or approvals. Export the selected timeline as CSV. Cancelled reminders include the approval and cancellation reason. |
| Live intake and matching | Import a bank statement CSV from Capture. With the channel enabled, file evidence from Telegram or email through the same capture flow. The import runs matching and returns a reconciliation summary. |
| Scheduled Tasks Studio | Find backend processes for a recurring goal, choose which to include, and see what Studio can run. Save a cron schedule and versioned SKILL.md and inspect actual calls and reminder approvals. Schedules use the live API and Postgres. |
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

## Try Scheduled Tasks Studio

Start the migrated local API with deterministic providers and the Vite app as described in [Local development](docs/local-development.md). Keep the API running for scheduled work. In a synthetic workspace, run the following against the same database as the API to add a RM1,000 invoice that is 45 days overdue. The fixture is safe to run again.

```bash
(cd backend && uv run python -m backend.seed_studio)
```

1. Open **Scheduled Tasks Studio → New task**. Enter “Every Monday at 9 AM Kuala Lumpur time, list invoices overdue by more than 30 days and draft reminders.” Choose **Generate proposal**. Jer fills the editor with the goal, evidence and scope, instructions, and expected result. A runnable proposal also fills the schedule. Incomplete drafts list open requirements. If you have edited the form, choose **Replace editor with proposal** to apply the new draft. You can also edit the Markdown directly. Set the invoice scope and choose whether the agent may prepare reminder drafts.
2. Preview the matched processes and next local runs. Choose **Dry run** to exercise the previewed skill and check the result for **DEMO-AR-001**. The preview reads the live ledger. Choose **Activate schedule**, then **Run now** to try the first run immediately.
3. Open the run result and follow its approval link. Running again reuses an outstanding reminder. Use **Pause** to stop future scheduled runs while keeping drafts available for review.

For a different task, enter its whole description in **Describe a task to Jer** or choose processes from the catalog. Generate a proposal to see matching processes, their scheduling availability and any missing capabilities. Try “Every Monday at 9 AM, review customer payment habits and recommend early-payment incentives.” Finance has payment-history and invoice-term operations. Predicting the effect of a discount is a separate capability. The catalog is available from the live API at `GET /api/studio/tools`.

Each run loads its pinned file. The agent can look up overdue invoices, inspect an invoice and stage an eligible reminder through the shared approval flow. Read-only scope and dry runs prevent draft creation. The run history preserves the tool trace, findings and approvals. Published edits need a new preview and activation. Earlier schedules retain their scope.

Use `MODEL_PROVIDER=fake` for the local simulator, or the app's configured OpenAI model and API key for model-selected tool calls. The simulator supports the overdue-invoice example and reports unsupported instructions. Use fake mail for local trials. The scheduler checks due tasks about every ten seconds while idle. Set `STUDIO_WORKER_ENABLED=false` to exercise only manual runs.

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

In the owner's private Telegram chat, text Ask Jer a question such as “How much cash do we have before payroll?” and follow up in the same chat. Ask Jer uses the configured text model and the same finance tools as voice. Review a proposed action and reply `yes` or `no`. Staff can continue sending documents and voice notes for capture.
