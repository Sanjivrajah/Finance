# let jer repository guide

## Scope and workflow

- Read the Jira ticket and its acceptance criteria before editing. Start with [Architecture](docs/architecture.md) for package boundaries, [Local development](docs/local-development.md) for setup and checks, and [Intake and approvals](docs/intake-and-approvals.md) for the live capture flow.
- Build one vertical slice at a time. A slice includes the migration, backend service and API, agent behavior, UI, and tests it needs to run end to end. Add or update a synthetic demo fixture when the flow needs one.
- Use **let jer** as the product name and **Ask Jer** for the assistant.
- Keep the initial build local-first. Defer MyInvois, enterprise approval chains, and production infrastructure unless the ticket explicitly includes them.
- Read [AWS.md](AWS.md) before working on AWS. The Finance repository instructions take precedence.

## Working with Codex

- **Plan the change.** Give Codex the owner’s goal and a concrete example. Ask it to trace the existing flow and draft observable acceptance criteria for the Jira ticket. The team decides the intended behavior.
- **Implement and debug.** Give Codex the ticket and a dedicated worktree when another ticket is in progress. For a defect, reproduce it with synthetic data, follow the request across the affected packages, and use the same input to verify the fix.
- **Verify and review.** Have Codex run the checks below and prepare the pull request. For each acceptance criterion, identify a test or demo step and report its observed result. A teammate reviews the diff and verification evidence and decides when to merge.

For example, to check receipt approvals, give Codex this task on a fresh seeded workspace:

> Upload the [faded Econsave receipt](samples/econsave-faded-receipt.pdf) through Capture. Check that the receipt waits for owner review. In Approvals, select one of the proposed amounts, then find that choice in the audit trail. Report what happened at each step.

## Git and Jira

Track work in Jira project `OH` on [Jira board 35](https://forge-testing-jt.atlassian.net/jira/software/projects/OH/boards/35). Branch from `main` using `<type>/OH-<number>`. Use a lowercase branch type, uppercase `OH`, and the number from your assigned ticket. The table shows the supported branch types.

| Branch | Use |
| --- | --- |
| `feature/OH-123` | New or expanded product functionality |
| `bugfix/OH-124` | A defect or regression |
| `hotfix/OH-125` | An urgent fix to the current release |
| `docs/OH-126` | Documentation-only changes |
| `refactor/OH-127` | Code restructuring that preserves behavior |
| `chore/OH-128` | Setup, tooling, dependencies, or CI |
| `test/OH-129` | Test-only changes |

- Keep each branch and pull request focused on its Jira ticket. Use small commits with an imperative summary, for example `OH-123 Add receipt capture endpoint`.
- Open a pull request into `main` with the Jira link, a short summary, and the checks you ran. Include a screenshot or demo steps for user-facing changes.
- Commit dependency lockfiles with dependency changes. Keep secrets, local environment files, real financial data, database dumps, and generated build output out of Git.

## Coding conventions

- **Backend** (`backend/`): Own FastAPI routes under `/api/*`, SQLAlchemy models, Alembic migrations, domain services, the Policy Gate, audit events, and SSE. Keep route handlers thin and put business rules in services. Apply new schema changes through Alembic revisions.
- **Agents** (`agents/`): Keep prompts, orchestration, specialists, and tool wrappers in the agents package. Agents call backend services directly. Wire agents into the backend through dispatch entry points or dependency injection to avoid circular imports.
- **Web** (`frontend/`): Use React, TypeScript, and Vite. Access business data through `/api/*`. Use shared CSS tokens and primitives. Use tabular figures for RM amounts and monospace for record IDs.
  - Use the [let jer web skill](.agents/skills/let-jer-web/SKILL.md) for visual design, components, navigation, and owner-facing copy.
  - The web app defaults to the live API. When wiring a slice to the backend, check the route registration and the frontend transport for every request in the flow. Update the [README](README.md) when a screen's data source changes.
- **iOS** (`ios/`, once added): Keep SwiftUI views and presentation state in the app. Use the same backend API for access and business rules. Follow the repository's iOS design guidance once it is present.
- **Money**: Store and calculate MYR amounts as integer sen (`amount_sen`). Format amounts as RM at the display boundary.
- **Financial actions**: Route agent-initiated mutations and external messages through the Policy Gate. Green may auto-post, Amber requires explicit owner approval, and Red holds the action with a reason. External messages require owner approval. Use the same controls across web, Telegram, and voice.
- **Audit and retries**: Append an `audit_events` row and emit an SSE event for captures, agent steps, policy decisions, and approvals. Preserve idempotency for imports, approvals, and sends.
- **Offline verification**: Give model calls and external integrations deterministic fakes. Keep default local tests independent of credentials and real recipients.

## Verification

Run the package checks from the repository root after the final edit. Start the Compose Postgres service before running the Python suites so database-backed checks run against their dedicated test database.

```bash
(cd backend && uv run pytest)
(cd agents && uv run pytest)
(cd frontend && npm run lint && npm run build)
```

For a user-facing slice, exercise one representative flow through the browser with local demo data. For iOS changes, run the glass checks if present and run the app's Xcode test scheme on a supported simulator. Report any skipped tests or checks you could not run in the pull request.
