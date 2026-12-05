# Finance

**Finance** is the working title for an AI finance workspace for Malaysian SMEs, built for the Sea Open AI Hackathon. It helps owners capture receipts and invoices, reconcile them against bank transactions, follow up on missing proof and overdue payments, and see how upcoming commitments affect cash runway.

## Project status

This repository starts with documentation. The first implementation milestone is a local Postgres database, a working API health check, and a React shell. Update this README with setup and demo commands as each milestone becomes runnable.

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

## Local development

The planned stack is Docker Compose and Postgres for local data, Python 3.12+ with `uv` for the FastAPI backend and agents, and Node.js with npm for the React/Vite frontend. Use synthetic demo data and fake providers for local verification without API keys. The scaffold milestone will add the exact commands to install, run, and test the app.

## Contributing

Track work in Jira project `OH` on [Jira board 35](https://forge-testing-jt.atlassian.net/jira/software/projects/OH/boards/35). Branch from `main` using `<type>/OH-<number>`, with the number from your assigned ticket. For example, use `feature/OH-123` for a feature or `bugfix/OH-124` for a fix. Link the ticket in your pull request and include what you verified. See [AGENTS.md](AGENTS.md) for branch types, coding conventions, and verification commands.
