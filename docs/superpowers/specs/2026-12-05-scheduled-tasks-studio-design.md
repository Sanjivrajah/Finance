# Scheduled Tasks Studio

## Product and ownership

Finance owners use the Studio to run existing app operations on a schedule. OH-22 owns authoring, versioning, activation, execution and inspection. OH-21 supplies official skills built on this engine. The owner chose this arrangement over requiring an investigation for every schedule. Supplier price checks can be added when Finance supports them.

## Owner workflow

Save a recurring task as a cron schedule and an immutable UTF-8 `SKILL.md` snapshot. Describe the task in everyday language, or edit or import the Markdown file directly. The file describes the goal, evidence to consider and conditions for taking action. The owner can inspect and download the file used by a particular run.

Preview the skill instructions, cron expression, IANA time zone, next local occurrences, catch-up behavior and allowed effects. A dry run lets the agent use current data and simulate a draft. The owner activates the previewed version. Editing saves a new version. An active schedule keeps its pinned version until the owner previews and activates its replacement.

The runtime presents supported finance tools and their inputs to the agent. At each decision the agent can choose a tool using earlier results, or finish. The backend enforces workspace, invoice scope, tool permissions and approval rules regardless of the wording of the file. In the first workflow the tools search overdue receivables, inspect an invoice and stage a reminder. A read-only skill cannot acquire drafting permission by editing its text. The execution trace records the tools actually called. The local simulator makes testing possible without credentials.

Owners can edit, run on demand, pause, resume and disable tasks. Show last result, failures and next run. Persist trigger, scheduled time, evaluated period, pinned version, findings, approvals and the tool calls and their results. A completed run can have zero findings. Flag incomplete evidence separately. Route attention-worthy findings to Mission Control with a link to the Studio run. Keep routine output in run history unless the owner selects another supported destination. Link to the existing approval for each staged draft that needs a decision.

## Execution and approvals

Use durable occurrence identity, single execution per task at a time, bounded retries and idempotent effects. Roll back incomplete tool effects with the failed attempt before a bounded retry. The proposed implementation uses PostgreSQL with a local worker, existing Policy Gate, audit and after-commit SSE paths. A closed app can recover missed work when its worker returns. Each missed occurrence remains visible. Preview a suggested catch-up policy and allow edits before activation. Reminder checks catch up once using current balances. Monthly partner invoices evaluate each missed period independently, once per period.

Explicit draft instructions stop at a draft. Explicit posting instructions may post when policy permits. An external send always requires owner approval. Official skills can perform read-only checks by default, including when hidden from the catalog. Any skill that creates drafts or posts requires a visible preview and owner activation. Apply these permissions at execution time across all authoring paths.

## Finding processes for a proposal

Generate proposal reads the owner's whole description and any processes they selected. It searches the backend's registered operations and the tools behind shared routes, then identifies processes that could contribute to the goal. The owner can browse the same inventory, choose processes and refine the request. Each match shows whether Studio can run it today, whether it is available elsewhere in the app, or whether an owner must perform it interactively. A partial match keeps the requested work visible. The owner can generate a narrower proposal by changing the request.

A registered endpoint gives the planner evidence that a process exists. A scheduled tool also needs defined inputs and outputs, workspace scoping, permission to perform its effects and safe retry behavior. For example, Finance can read customer payment habits, project collections and create an invoice with fixed payment terms and a discount. Estimating the effect of a proposed early-payment discount requires a comparison method and supporting evidence. Generating the proposal surfaces that gap. It creates no invoice, changes no terms and sends no message.

## First hands-on workflow

Describe “Every Monday at 9 AM Kuala Lumpur time, list customer invoices overdue by more than 30 days and draft reminders.” Preview Monday at 09:00, cron 0 9 * * 1, Asia/Kuala_Lumpur, the next occurrences, the threshold and proposed drafts. Allow editing the skill file and running the same activated version on demand. Use synthetic data and fake delivery for the local walkthrough.

Create one draft and approval per eligible invoice. Reuse a pending draft. If the prior reminder was sent and the invoice remains unpaid, the next Monday can create a fresh one. Calculate the verified outstanding balance in integer sen. Flag an unclear balance for review and skip the draft. A hold persists per invoice until released or paid, with its reason visible on subsequent runs. Recheck on release. Before dispatch, revalidate the balance. Cancel a stale approved send, require fresh approval for a changed verified amount, close fully paid reminders and hold uncertain balances. Pausing affects future starts and skips catch-up for deliberately paused occurrences. Show pending draft and approved-awaiting-dispatch counts. Existing drafts remain reviewable and approved sends retain their balance check and Undo window.

## Chained workflow and feasibility

The monthly acceptance example calculates the prior month's net income. When positive, it drafts a partner invoice for 5% of the result. The preview exposes the condition and the run explains its outcome. Replaying a period must not create a duplicate invoice. A separate explicitly selected action can post a receivable independently of email. Implement financial calculations and posting in their owning services, reusable by the Studio. An approved definition of period net income and sufficient ledger inputs are prerequisites for exposing that operation.

On inspected main commit 60c084c, Follow-ups already reads overdue receivables, stages approvals and checks for payment before delivery. Its overdue query excludes any matched bank line. A verified partial balance needs additional allocation evidence or must go to review. Invoice creation exists. Ledger posting currently happens within invoice delivery. Treasury cash forecasting alone does not provide period net income. Existing investigation audit events record execution outcomes, but durable schedule claims, persisted step effects and versioned tasks require new storage. Broader catalog coverage can proceed operation by operation.

## Delivery and evidence

Build the shared engine, tool interface, skill file authoring, and the live reminder workflow first. Exercise the monthly conditional chain as the next vertical slice, including false conditions and missed periods. The reminder walkthrough is the first feedback milestone. Completing v1 also requires the agreed chained operations, official-skill permissions, Mission Control routing and independent posting. Verify restart, retries, preview isolation and approval boundaries against local Postgres and deterministic providers. Exercise owner flows through the browser with live transport. Keep preview fixtures distinct from persisted runs.

Ticket references: [OH-22](https://forge-testing-jt.atlassian.net/browse/OH-22) and [OH-21](https://forge-testing-jt.atlassian.net/browse/OH-21).
