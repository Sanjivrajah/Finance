# let jer architecture

let jer turns receipts, invoices, bank lines and owner instructions into records a Malaysian SME can act on. Its Finance Controller coordinates specialists around the same evidence. For example, filing a receipt can match an existing bank line, close the request for that receipt and refresh the cash forecast in one workflow. An owner can follow those decisions from the source document to the audit trail.

The React web app calls FastAPI. The API hosts the agents and background workers in one Python process. PostgreSQL holds business state across requests and restarts. The diagram follows evidence into the system and approved messages back out.

```mermaid
flowchart LR
    Web[React web app] --> Transport{Frontend transport}
    Transport -->|Live calls via Vite proxy| API[FastAPI /api routes]
    Telegram[Telegram polling or simulator] --> Intake[Shared capture]
    Mail[IMAP polling or simulator] --> Intake
    API -->|Files, notes, audio| Intake
    API -->|Bank CSV| Bank[CSV parser and Auditor matching]
    Mail -->|Bank CSV attachment| Bank
    Intake --> Controller[finance controller and Collector]
    Controller -->|Proposed action and facts| Policy[Policy Gate]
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

## How the agents work together

The [Finance Controller](../agents/src/finance_agents/orchestrator.py) determines which specialists run and in what order. Models can extract fields, interpret language and draft messages. Backend services calculate amounts, apply policy rules and persist the outcome. An extracted total can therefore inform a posting decision while its confidence and supporting evidence determine whether the owner needs to review it.

| Specialist | Trigger and responsibility |
| --- | --- |
| [Collector](../agents/src/finance_agents/collector.py) | Reads a file, typed note or transcript. Extracts candidate amounts and source fields, checks for duplicates and passes the evidence into intake for a policy decision. |
| [Auditor](../agents/src/finance_agents/auditor.py) | After a capture or bank import, compares quotations, invoices and bank lines. Links corroborating evidence and surfaces discrepancies. A quotation arriving later can trigger a fresh comparison. |
| [Chaser](../agents/src/finance_agents/chaser.py) | Checks whether new evidence closes a missing-receipt request. Scans open items and prepares reminders or disputes for owner review. |
| [Treasury Sentinel](../agents/src/finance_agents/treasury.py) | Rechecks cash runway against commitments and overdue receivables. Raises or clears a cash warning and can propose reminders through Chaser. |
| [Voice CFO](../agents/src/finance_agents/voice_cfo.py) | Powers Ask Jer. A session can look up records, explain cash positions and present actions for confirmation through the voice API. |
| [Learner](../agents/src/finance_agents/learner.py) | Turns owner feedback, such as a correction or a reason for deferring a reminder, into memory that can inform later work. |

### Filing evidence in one request

The [capture graph](../agents/src/finance_agents/graphs/capture.py) runs **Collector → Auditor → Chaser → Treasury Sentinel**. Graph state carries record identifiers and status. The database session and specialist instances live in the request context. A refused or failed capture stops at Collector. Once intake has saved the record, a later matching or follow-up failure is logged and the remaining steps can continue. This graph needs no restart checkpoint.

For example, upload the [synthetic faded receipt](../samples/econsave-faded-receipt.pdf). Collector returns candidate totals, and the seeded policy sends the transaction to Amber review. The owner picks an amount in Approvals. The approval service records the decision and audit history retains the link to the evidence. Bank CSVs enter through the structured statement parser and then matching, so each imported line can be reconciled against evidence already on file. See the [capture walkthrough](intake-and-approvals.md).

### Waiting for an owner across requests

The [follow-up graph](../agents/src/finance_agents/graphs/follow_up.py) handles work that can span days. Chaser drafts a message, the gate records its tier, and the graph pauses at `wait_for_owner`. A decision from the web, Telegram or Ask Jer resumes the thread for that follow-up. Approval schedules delivery with an eight-second Undo window. Deferring the reminder pauses it for a later scan. The dispatcher reads due sends from the database and calls the configured provider.

The [checkpointer](../agents/src/finance_agents/graphs/checkpoint.py) stores graph position in PostgreSQL so the approval pause survives a restart. Tests can use an in-memory saver. If checkpoint setup fails, the API can use memory and recover the decision from the persisted draft and approval. The business records hold what was proposed and decided independently of the graph’s position.

### How company knowledge informs a decision

The [context builder](../agents/src/finance_agents/context.py) gathers the company profile, relevant owner memories, similar transactions and cited excerpts from Company Brain. It passes retrieved text to specialists as reference material. This lets an invoice reviewer trace an agreed price to its source clause. For model-written drafts that use the [grounding checks](../agents/src/finance_agents/grounding.py), amounts and dates must be traceable to supplied facts or cited snippets. A failed check selects a deterministic fallback. The owner’s approval still governs an external send.

## Package boundaries

| Area | Owns |
| --- | --- |
| [Web entry point](../frontend/src/App.tsx) and [API client](../frontend/src/api/client.ts) | UI state and same-origin API requests. |
| [FastAPI application](../backend/src/backend/app.py) and [routes](../backend/src/backend/routes/) | Request validation, response shapes and API registration. The application lifespan manages the database engine, optional demo seed, configured Telegram and IMAP pollers, and the [follow-up delivery runtime](../backend/src/backend/follow_up_runtime.py). |
| [Channel adapters](../backend/src/backend/channels/) | Telegram updates and inbound email parsing. Adapters hand financial evidence to shared capture and send bank statement attachments through CSV import. |
| [Backend services](../backend/src/backend/services/) | Capture persistence, approvals, matching, audit, and domain rules. [`core/policy.py`](../backend/src/backend/core/policy.py) evaluates facts against ordered rules without database access. |
| [Finance agents](../agents/src/finance_agents/) | Extraction, orchestration, and specialist work. The finance controller runs Collector, Auditor, Chaser, and Treasury steps when applicable. Agents call backend services directly, and [`agent_deps.py`](../backend/src/backend/routes/agent_deps.py) imports agents lazily. |
| [Persistence](../backend/src/backend/models.py) | Async SQLAlchemy models and [Alembic revisions](../backend/migrations/versions/). The Compose database is PostgreSQL 16 with pgvector. |

The [uv workspace](../pyproject.toml) shares a lockfile across backend and agents. The root [Dockerfile](../Dockerfile) packages both into one API image. [Compose](../deploy/docker-compose.yml) runs the local database. [CI](../.github/workflows/ci.yml) exercises the Python packages and frontend. [Samples](../samples/) supply synthetic evidence for those flows, while [specs](../specs/) describe product slices. The [Codex plugin](../plugins/finance/README.md) is a standalone MCP greeting demo with its own server.

## Workspace access and client surfaces

In account mode, FastAPI verifies email credentials with Supabase Auth and issues an HttpOnly session cookie. [Workspace access middleware](../backend/src/backend/workspace_access.py) resolves that cookie on protected requests and carries the workspace context through streaming responses. PostgreSQL row-level policies scope business reads and writes. Local preview runs on loopback against a dedicated demo database. See the [account setup](../README.md#accounts-and-workspaces).

Vite proxies `/api` to the Finance API. Capture, approvals, audit, records, cashflow, inbox, follow-ups, knowledge, and invoice design use persisted data. The optional standalone invoice design preview uses `VITE_INVOICE_API=false`.

Set `FINANCE_INVOICE_WORKER=1` for invoice delivery. Posted invoices appear in the Records receivables section. Ask Jer calls the full `/api/voice` routes for sessions, tools, confirmations, transcripts and Undo. The invoice-specific `/api/invoices/voice` routes continue to use the invoice agent. The Knowledge screen calls the live `/api/brain` routes through the Vite proxy. Documents, profile edits, learned memories, and their supporting evidence persist in Postgres. [`create_app()` and its registration calls](../backend/src/backend/app.py) define the API surface that is actually available. FastAPI exposes the registered routes at `/docs` while the API is running.

## Records, policy, and events

- **Money** uses integer sen for storage and calculations. The UI formats it as RM.
- **Evidence** has a database row for source metadata and a local file in `UPLOAD_DIR`. Repeated file content can reuse the stored bytes while preserving a separate capture and audit record.
- **Decisions** attach a rule, reason, and tier to the proposed action. The first matching enabled rule wins. Green permits eligible auto-posts, Amber waits for review, and Red holds the action pending rejection or an explicit override with a reason. External sends require owner approval. Owner decisions go through the approval service. The [capture guide](intake-and-approvals.md) describes each outcome.
- **Bank lines** come from structured CSV import. Fingerprints scoped to the workspace catch repeated rows, and proof links associate statement lines with supporting transactions and documents.
- **Delivery** uses the same approval and scheduling services for Follow-ups and Inbox. The API process runs a dispatcher that sends approved messages after the Undo window closes.
- **Audit** is persisted in `audit_events`. `commit_and_publish()` publishes its queued events after a successful database commit. [`GET /api/events/stream`](../backend/src/backend/routes/events.py) streams recent and new events from the current API process. Graph nodes also publish live progress directly for Mission Control. The audit API serves the durable history.

## Runtime choices

The capture orchestrator defaults to LangGraph. `ORCHESTRATOR_ENGINE=python` selects the direct Python chain. The model and embedding providers default to deterministic fakes for local development. The [local guide](local-development.md) covers provider flags and database setup.
