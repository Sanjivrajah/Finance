# Finance architecture

Finance runs as a Vite web app and a FastAPI process backed by PostgreSQL. The API runs finance agents in the same process through lazy dispatch. The web app also has an independent, synthetic preview for screens whose API routes have yet to be wired.

```mermaid
flowchart LR
    Web[React web app] --> Transport{Frontend transport}
    Transport -->|Preview calls| Preview[In-browser fixtures]
    Transport -->|Live calls via Vite proxy| API[FastAPI /api routes]
    Telegram[Telegram polling or simulator] --> Intake[Shared capture]
    Mail[IMAP polling or simulator] --> Intake
    API -->|Files, notes, audio| Intake
    API -->|Bank CSV| Bank[CSV parser and Auditor matching]
    Mail -->|Bank CSV attachment| Bank
    Intake --> Controller[Finance Controller and Collector]
    Controller --> Policy[Policy Gate]
    Policy --> Records[Record, approval and audit services]
    API -->|Owner decisions| Records
    Bank --> Records
    API -->|Follow-ups and Inbox| Messages[Drafts and send approvals]
    Messages --> Records
    Records --> DB[(PostgreSQL)]
    DB -->|Approved sends due| Dispatch[Delivery dispatcher]
    Dispatch --> Providers[Email and Telegram providers]
    Controller --> Files[Local evidence files]
    Records -->|After database commit| SSE[In-process event bus and SSE]
    SSE --> Web
```

## Package boundaries

| Area | Owns |
| --- | --- |
| [Web entry point](../frontend/src/App.tsx) and [API client](../frontend/src/api/client.ts) | UI state, transport and preview fixtures. [`receiptTransport.ts`](../frontend/src/api/receiptTransport.ts) defines the default live route families. Bank import and channel actions explicitly opt into live requests. |
| [FastAPI application](../backend/src/backend/app.py) and [routes](../backend/src/backend/routes/) | Request validation, response shapes and API registration. The application lifespan manages the database engine, optional demo seed, configured Telegram and IMAP pollers, and the [follow-up delivery runtime](../backend/src/backend/follow_up_runtime.py). |
| [Channel adapters](../backend/src/backend/channels/) | Telegram updates and inbound email parsing. Adapters hand financial evidence to shared capture and send bank statement attachments through CSV import. |
| [Backend services](../backend/src/backend/services/) | Capture persistence, approvals, matching, audit, and domain rules. [`core/policy.py`](../backend/src/backend/core/policy.py) evaluates facts against ordered rules without database access. |
| [Finance agents](../agents/src/finance_agents/) and [shared agents](../agents/src/susunai_agents/) | Extraction, orchestration, and specialist work. The Finance Controller runs Collector, Auditor, Chaser, and Treasury steps when applicable. Agents call backend services directly, and [`agent_deps.py`](../backend/src/backend/routes/agent_deps.py) imports agents lazily. |
| [Persistence](../backend/src/backend/models.py) | Async SQLAlchemy models and [Alembic revisions](../backend/migrations/versions/). The Compose database is PostgreSQL 16 with pgvector. |

## Live and preview boundaries

In the default web mode, the in-browser preview handles product actions. Vite proxies requests that go to `/api` to port `8000`. Set `VITE_RECEIPT_API=true` when starting Vite to use the live API for Capture, Approvals, Audit & Policy, Follow-ups, Inbox, and workspace data, and to connect to the live activity stream. Bank CSV import uses the live API from Capture. Telegram settings and Capture's email controls depend on the server's channel configuration.

Set `VITE_INVOICE_API=true` in Vite and `FINANCE_INVOICE_WORKER=1` in the API to use live invoice templates, drafts, PDF generation, email delivery, and invoice-specific Voice CFO confirmation. Posted invoices appear in the Records receivables section. Ask Finance calls the full `/api/voice` routes for sessions, tools, confirmations, transcripts and Undo. The invoice-specific `/api/invoices/voice` routes continue to use the invoice agent. The Knowledge screen calls the live `/api/brain` routes through the Vite proxy. Documents, profile edits, learned memories, and their supporting evidence persist in Postgres. [`create_app()` and its registration calls](../backend/src/backend/app.py) define the API surface that is actually available. FastAPI exposes the registered routes at `/docs` while the API is running.

## Records, policy, and events

- **Money** uses integer sen for storage and calculations. The UI formats it as RM.
- **Evidence** has a database row for source metadata and a local file in `UPLOAD_DIR`. Repeated file content can reuse the stored bytes while preserving a separate capture and audit record.
- **Decisions** attach a rule, reason, and tier to the proposed action. Owner decisions go through the approval service. The [capture guide](intake-and-approvals.md) describes each outcome.
- **Bank lines** come from structured CSV import. Fingerprints scoped to the workspace catch repeated rows, and proof links associate statement lines with supporting transactions and documents.
- **Delivery** uses the same approval and scheduling services for Follow-ups and Inbox. The API process runs a dispatcher that sends approved messages after the Undo window closes.
- **Audit** is persisted in `audit_events`. `commit_and_publish()` publishes its queued events after a successful database commit. [`GET /api/events/stream`](../backend/src/backend/routes/events.py) streams recent and new events from the current API process. The audit API serves the durable history.

## Runtime choices

The capture orchestrator defaults to LangGraph. `ORCHESTRATOR_ENGINE=python` selects the direct Python chain. The model and embedding providers default to deterministic fakes for local development. The [local guide](local-development.md) covers provider flags and database setup.
