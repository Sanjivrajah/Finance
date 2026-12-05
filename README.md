# Finance

**Finance** is the working title for an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, reconcile them against bank transactions, follow up on missing proof and overdue payments, and see how upcoming commitments affect cash runway.

## Project status

The React preview covers the Finance web workspace with synthetic data. It runs with the API and Postgres stopped. Local development also runs receipt capture, approvals, the audit trail, Follow-ups, and Inbox against FastAPI and Postgres.

## Build roadmap

Each milestone should leave behind a runnable demo. Bring the database migration, API, agent behavior, UI, and tests together when the feature needs them.

| Milestone | Demo |
| --- | --- |
| 0. Local scaffold | Start Postgres, check `/api/health`, and open the web shell. |
| 1. Capture and approvals | Upload a sample receipt, see the policy decision, and review the audit trail. |
| 2. Bank reconciliation | Import a bank CSV, open matching proof in the Ledger, and review a mismatch. |
| 3. Follow-ups and Inbox | Stage and approve a reminder, undo it, and see delivery update live. Receive a supplier email and draft a reply. |
| 4. Treasury | Forecast 14-, 30-, or 60-day cash runway and simulate collecting overdue invoices. |
| 5. Voice CFO | Ask about cash runway and confirm a proposed action by voice or in the UI. |
| 6. Company Brain | Cite company documents, learn from owner corrections, and resume a pending workflow after a restart. |
| 7. iOS companion | Review approvals and cash runway and capture evidence from the companion app. |

Track ledger editing, UI refinements, and runtime configuration as separate Jira tickets.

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
(cd backend && AUTO_SEED_DEMO=true MODEL_PROVIDER=fake uv run uvicorn backend.app:app --reload)
```

In a second terminal, start the web app on port 5173.

```bash
(cd frontend && npm ci && VITE_RECEIPT_API=true npm run dev)
```

Open [the web app](http://localhost:5173). Under **Settings → Local services**, select **Check local services**. The API and Postgres should show **Connected**. The [health endpoint](http://localhost:8000/api/health) returns HTTP 503 with a database status of `unavailable` if Postgres cannot be reached.

Use **Capture** to upload the PDFs in [`samples/`](samples/). The 99 Speed Mart receipt auto-posts, the faded Econsave receipt asks you to pick an amount, and the seeded Syarikat Maju duplicate is blocked. **Open** shows the decision and original document in Approvals. **Audit trail** shows the recorded steps. A repeat upload reuses the stored file and records a separate duplicate hold.

`AUTO_SEED_DEMO=true` seeds an empty migrated database with synthetic workspace data. Keep the same `UPLOAD_DIR` (default `backend/uploads/` when starting the API from `backend/`) to retain the original files. With `VITE_RECEIPT_API=true`, Capture, Approvals, Audit & Policy, Follow-ups, and Inbox use the database. Other screens use preview data.

The default database is the local Compose service. To use another database, export `DATABASE_URL` before running the API and Alembic. Use `backend/.env.example` as a reference for the connection format.

### Follow-ups and Inbox

With the default fake mail and Telegram providers, open **Follow-ups → Kedai Maju** to edit and approve a reminder. Select **Undo** within eight seconds to restore the draft. Approve again and let the window expire to see the fake delivery in the conversation and Audit trail.

Start the API with `MAIL_SIMULATOR_ENABLED=true` to use **Inbox → Simulate incoming → Supplier invoice**. The incoming thread shows the attachment and captured record. Select **Ask AI to reply** to draft an editable response. Sending from Inbox uses the same eight-second Undo window. The API process runs the delivery dispatcher and any configured inbound pollers.

### Telegram capture

For a local demo, add `TELEGRAM_SIMULATOR_ENABLED=true` to the API startup command and keep `TELEGRAM_PROVIDER=fake`. In the live web app, open **Settings → Telegram → Simulate Telegram receipt**. The synthetic Lim Chong receipt goes through capture, and **Open audit trail** opens the saved record and its source.

For a local Bot API connection, set `TELEGRAM_PROVIDER=telegram`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_CHAT_ID`, and `TELEGRAM_STAFF_CHAT_IDS` (comma-separated `chat_id:Name` entries) before starting the API. One API process polls for the bot. The allow-listed chats can send photos, supported documents, and voice notes. Keep the fake simulator on localhost.

### Email and bank statement intake

For a local email demo, add `MAIL_SIMULATOR_ENABLED=true` to the API startup command. With the default fake inbound provider, open **Capture → Simulate invoice email** and follow **Open audit trail** to the filed record.

For a configured inbox, set `MAIL_INBOUND_PROVIDER=imap`, `IMAP_HOST`, `IMAP_USER`, and `IMAP_PASSWORD` before starting the local API. The worker checks the inbox, and **Capture → Check inbox** runs a check on demand. Receipts and invoices use the shared capture rules. Bank statement attachments go to reconciliation.

In **Capture → Bank statement (CSV)**, upload [the sample Maybank statement](samples/maybank-statement-nov-2026.csv). The import summary shows new, duplicate, matched, and unresolved lines. Upload the same file again to see the repeat result.

### Try customer invoicing locally

Start the API on localhost with `FINANCE_INVOICE_WORKER=1 MAIL_PROVIDER=fake` after applying the migrations. Start Vite with `VITE_INVOICE_API=true` to open the live composer. Set `UPLOAD_DIR` to a local directory for document and logo storage. The web app uses the Invoice Design route and composer from SusunAI2 at `42699f7660e3515fa0c6c70b84eb838959083a00`.

1. Open **Invoice Design**, upload a company logo, and save the template.
2. Choose **New invoice**, enter a customer such as `accounts@example.test`, and add a line item. Save a draft or preview its PDF.
3. Review the email in the composer and choose **Send invoice**. Use **Undo** within eight seconds.
4. Schedule the invoice again and let the worker dispatch it. Check **Inbox → Sent**, **Records**, and **Audit & History**. The fake provider records the email locally.

In **Ask Finance**, try `Invoice Kedai Maju RM 240 for coffee beans, due in 14 days`. In the local fake session, the invoice stays in draft until you confirm the card.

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
