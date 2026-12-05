"""Discover registered Finance processes without granting the scheduler HTTP access."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Process:
    id: str
    group: str
    label: str
    description: str
    keywords: tuple[str, ...]
    routes: tuple[str, ...]
    interactive_reason: str = ""


def process(id: str, group: str, label: str, description: str, terms: str, *routes: str, reason: str = "") -> Process:
    return Process(id, group, label, description, tuple(terms.split("|")), routes, reason)


# Each app process names the actual methods supporting it. Multiple endpoints
# can belong to the same owner workflow, such as viewing an email thread.
APP_PROCESSES = (
    process("capture_evidence", "Capture", "Capture financial evidence",
            "Extract financial records from an uploaded receipt, invoice, typed note or voice recording.",
            "receipt capture|document intake|expense extraction|voice note",
            "POST /api/capture/file", "POST /api/capture/text", "POST /api/capture/voice",
            reason="Capture needs evidence supplied by a person or an intake channel."),
    process("import_bank_statement", "Bank reconciliation", "Import and reconcile a bank statement",
            "Import bank CSV lines, match transactions to evidence and identify missing receipts or mismatches.",
            "bank import|bank reconciliation|match payments|statement CSV|missing receipts",
            "POST /api/bank/import", reason="The import requires a bank statement file."),
    process("open_source_document", "Ledger", "Open a source document", "Retrieve the original file attached to a financial record.",
            "proof|receipt file|supporting evidence", "GET /api/documents/{document_id}/file"),
    process("list_ledger_transactions", "Ledger", "Review ledger transactions",
            "Search the ledger and inspect a transaction's amounts, counterparty and linked proof.",
            "ledger|transactions|transaction history|income and expenses|ledger records",
            "GET /api/transactions", "GET /api/transactions/{txn_id}"),
    process("edit_ledger_transaction", "Ledger", "Correct a ledger transaction",
            "Edit transaction details or file a linked adjustment with supporting evidence.",
            "edit transaction|record adjustment|correct an amount", "PATCH /api/transactions/{txn_id}",
            "POST /api/transactions/{txn_id}/adjustments",
            reason="An owner reviews the record and supplies the correction."),
    process("resolve_price_discrepancy", "Ledger", "Resolve a supplier price discrepancy",
            "Request a credit note or accept the price on a selected transaction.",
            "supplier dispute|price variance|credit note|accept price", "POST /api/transactions/{txn_id}/request-credit-note",
            "POST /api/transactions/{txn_id}/accept-price", reason="Resolution requires an owner decision on the transaction."),
    process("export_ledger", "Ledger", "Export the ledger", "Download a ledger extract for review.",
            "ledger export|spreadsheet|CSV", "GET /api/export/ledger"),
    process("review_approval_queue", "Approvals", "Review the approval queue",
            "Inspect proposed financial actions, their evidence, policy tiers and outstanding decisions.",
            "pending approvals|approval queue|policy holds", "GET /api/approvals", "GET /api/approvals/{approval_id}"),
    process("decide_approvals", "Approvals", "Decide pending approvals",
            "Approve, edit or reject an item, or approve eligible items together.", "approve|reject|override|batch approval",
            "POST /api/approvals/{approval_id}/decide", "POST /api/approvals/batch-approve",
            reason="These decisions require explicit owner authorization."),
    process("review_audit_history", "Audit and policy", "Inspect and export audit history",
            "Review recorded actions and export a record's audit trail.", "audit trail|decision history|evidence trail",
            "GET /api/audit", "GET /api/audit/{record_code}", "GET /api/audit/{record_code}/export.csv"),
    process("inspect_policy", "Audit and policy", "Review and simulate policy rules",
            "Inspect the rule order and preview policy outcomes.", "policy rules|policy gate|simulate policy",
            "GET /api/policy/rules", "GET /api/policy/simulation"),
    process("change_policy", "Audit and policy", "Change a policy rule", "Update the rules that govern financial actions.",
            "change policy|policy thresholds", "PUT /api/policy/rules/{rule_id}", reason="Policy changes require an owner decision."),
    process("list_follow_ups", "Follow-ups", "Review customer and supplier follow-ups",
            "Find overdue receivables, missing receipts and supplier disputes awaiting a follow-up.",
            "collections|missing receipts|overdue receivables|disputes", "GET /api/follow-ups"),
    process("customer_payment_habits", "Follow-ups", "Inspect a customer's payment habits",
            "Open an invoice follow-up to inspect its history, available payment habit and average days late.",
            "customer payment habits|payment habits|payment history|late payer|payment behavior|payment behaviour|average days late",
            "GET /api/follow-ups/{fu_id}"),
    process("nudge_follow_up", "Follow-ups", "Prepare a follow-up nudge", "Prepare a new follow-up draft through the Chaser.",
            "nudge|chase payment|follow-up draft", "POST /api/follow-ups/{fu_id}/nudge"),
    process("decide_follow_up_send", "Follow-ups", "Approve or undo a follow-up send",
            "Approve a prepared message and undo delivery during the waiting period.",
            "send reminder|approve delivery|undo send", "POST /api/follow-ups/{fu_id}/approve-send",
            "POST /api/follow-ups/{fu_id}/undo-send", reason="External messages require owner approval."),
    process("mark_invoice_paid", "Follow-ups", "Mark an invoice paid", "Record the owner's decision that the receivable has settled.",
            "mark paid|settle invoice", "POST /api/follow-ups/{fu_id}/mark-paid", reason="Marking payment requires a settlement decision."),
    process("review_mission_control", "Mission Control", "Read the finance briefing and activity",
            "Review the dashboard summary and the recent activity feed.", "overview|finance briefing|agent activity",
            "GET /api/dashboard/summary", "GET /api/dashboard/totals", "GET /api/dashboard/activity"),
    process("inspect_agent_graph", "Mission Control", "View the agent workflow", "Inspect the Finance agent workflow structure.",
            "agent graph|agent workflow", "GET /api/agents/graph"),
    process("review_cash_actuals", "Treasury", "Review actual cash flows",
            "Review cash received and paid over a selected reporting period.", "cash flow|cash position|cash receipts|cash paid",
            "GET /api/treasury/summary"),
    process("project_cash_runway", "Treasury", "Project cash runway",
            "Forecast the balance over 14, 30 or 60 days and compare scenarios for closing a projected cash shortfall.",
            "cash projections|cash projection|cash forecast|cash runway|cash shortfall|what-if scenario|liquidity",
            "GET /api/treasury/runway"),
    process("chase_cash_gap", "Treasury", "Approve reminders to close a cash gap",
            "Select receivables to chase against a forecast shortfall.", "close cash gap|chase receivables",
            "POST /api/treasury/send-gap-reminders", reason="The owner chooses and approves the external reminders."),
    process("view_commitments", "Treasury", "List recurring commitments",
            "Inspect recurring inflows and outflows used in treasury planning.", "recurring commitments|recurring costs|regular income",
            "GET /api/commitments"),
    process("manage_commitments", "Treasury", "Manage recurring commitments",
            "Create, update or remove a recurring financial commitment.", "add commitment|rent|recurring payment",
            "POST /api/commitments", "PUT /api/commitments/{cid}", "DELETE /api/commitments/{cid}",
            reason="The owner establishes or changes a recurring commitment."),
    process("search_company_knowledge", "Company Knowledge", "Search company knowledge and terms",
            "Find supporting passages in supplier or customer terms, price lists, policies and company memories.",
            "supplier terms|payment terms|customer terms|credit terms|contract terms|terms|price list|company knowledge|SOP",
            "GET /api/brain/search"),
    process("read_knowledge_documents", "Company Knowledge", "Read company documents",
            "Browse the knowledge library and inspect a document and its indexed passages.",
            "company documents|supplier agreements|customer agreements", "GET /api/brain/knowledge", "GET /api/brain/knowledge/{doc_id}"),
    process("maintain_knowledge_documents", "Company Knowledge", "Maintain company documents",
            "Create, upload, edit or archive knowledge documents.", "upload contract|update knowledge|archive document",
            "POST /api/brain/knowledge", "POST /api/brain/knowledge/upload", "PUT /api/brain/knowledge/{doc_id}",
            "POST /api/brain/knowledge/{doc_id}/archive", reason="Changing source documents requires owner input."),
    process("review_memories", "Company Knowledge", "Read company memories",
            "Inspect remembered facts and their current status.", "memories|learned facts|company facts",
            "GET /api/brain/memories", "GET /api/brain/memories/{memory_id}"),
    process("curate_memories", "Company Knowledge", "Curate company memories",
            "Add, edit, confirm or forget remembered facts and run learning again.", "confirm memory|forget fact|relearn",
            "POST /api/brain/memories", "PUT /api/brain/memories/{memory_id}", "POST /api/brain/memories/{memory_id}/confirm",
            "POST /api/brain/memories/{memory_id}/forget", "POST /api/brain/relearn",
            reason="A person controls which company facts Finance retains."),
    process("read_company_profile", "Company Knowledge", "Read the company profile", "Review the business profile held in company knowledge.",
            "business profile|company profile", "GET /api/brain/company-profile"),
    process("update_company_profile", "Company Knowledge", "Update the company profile", "Change company profile information.",
            "edit business profile", "PUT /api/brain/company-profile", reason="Profile changes require owner input."),
    process("read_inbox", "Inbox", "Review messages and conversations",
            "Read inbound messages, email threads, replies and delivery history.", "inbox|email threads|email history|outbox",
            "GET /api/mail/messages", "GET /api/mail/threads", "GET /api/mail/threads/{thread_id}", "GET /api/mail/outbox"),
    process("draft_email", "Inbox", "Prepare an email or reply", "Draft a new email or a reply in an existing thread for owner review.",
            "compose email|draft reply|email draft", "POST /api/mail/ai-draft", "POST /api/mail/threads/{thread_id}/ai-draft"),
    process("decide_email_send", "Inbox", "Send or undo an email", "Approve an outbound email or undo its scheduled delivery.",
            "send email|undo email", "POST /api/mail/send", "POST /api/mail/send/{approval_id}/undo",
            reason="External messages require owner approval."),
    process("check_inbound_mail", "Inbox", "Check for inbound email", "Poll the configured inbox for new messages and attachments.",
            "poll inbox|check mail|email attachments", "POST /api/mail/poll-now"),
    process("review_telegram_delivery", "Telegram", "Review Telegram delivery", "Inspect the Telegram outbox.",
            "telegram outbox|telegram messages", "GET /api/telegram/outbox"),
    process("review_customer_invoices", "Invoicing", "Review customer invoices and receivables",
            "Find saved invoices, posted receivables, sent invoice mail and PDF copies in the invoice service.",
            "invoices|sent invoices|accounts receivable|invoice PDF", "GET /api/invoices", "GET /api/invoices/receivables",
            "GET /api/invoices/sent", "GET /api/invoices/{invoice_id}", "GET /api/invoices/{invoice_id}/pdf"),
    process("create_invoice", "Invoicing", "Create an invoice draft",
            "Create a customer invoice with line items, a fixed-amount discount, payment terms in days or an explicit due date.",
            "create invoice|generate invoice|new invoice|billing|fixed-amount discount|terms in days|due date", "POST /api/invoices"),
    process("edit_invoice", "Invoicing", "Edit an invoice draft",
            "Update customer details, line items, a fixed-amount discount or the due date on a saved invoice.",
            "edit invoice|update invoice|fixed-amount discount|invoice discount|change due date", "PUT /api/invoices/{invoice_id}"),
    process("find_invoice_customers", "Invoicing", "Find invoice customers", "Look up customers when preparing a new invoice.",
            "customers|customer lookup", "GET /api/invoices/customers"),
    process("view_invoice_template", "Invoicing", "View the invoice template", "Read the saved invoice layout, default payment terms in days and company logo.",
            "invoice template|invoice branding|default payment terms", "GET /api/invoices/template", "GET /api/invoices/template/logo"),
    process("design_invoice_template", "Invoicing", "Design the invoice template", "Save the invoice design, set default payment terms in days or upload a logo.",
            "invoice design|company logo|default payment terms", "PUT /api/invoices/template", "POST /api/invoices/template/logo",
            reason="Brand and template changes require an owner's input."),
    process("decide_invoice_send", "Invoicing", "Send or undo an invoice", "Confirm invoice email delivery or undo it during the waiting period.",
            "send invoice|invoice delivery|cancel invoice send", "POST /api/invoices/{invoice_id}/send",
            "POST /api/invoices/{invoice_id}/undo-send", reason="Sending an invoice requires explicit owner approval."),
    process("voice_finance_session", "Voice CFO", "Ask Finance by voice",
            "Start a voice conversation, submit turns or a transcript, inspect the session and close it.",
            "voice CFO|voice session|ask Finance|transcript", "POST /api/voice/session", "POST /api/voice/session/{sid}/connect",
            "POST /api/voice/session/{sid}/end", "GET /api/voice/session/{sid}", "POST /api/voice/transcript",
            "POST /api/voice/turn", reason="Voice interaction requires an active owner session."),
    process("voice_invoice_session", "Voice CFO", "Compose an invoice by voice",
            "Start and end a spoken invoice session or provide an invoice instruction.", "voice invoice|dictate invoice",
            "POST /api/invoices/voice/session", "POST /api/invoices/voice/session/{session_id}/end",
            "POST /api/invoices/voice/session/{session_id}/turn", reason="Voice input requires an active owner session."),
    process("voice_confirmation", "Voice CFO", "Confirm a voice action", "Respond to a voice or invoice confirmation card.",
            "voice approval|confirmation card", "POST /api/voice/confirmations/{cid}",
            "POST /api/invoices/voice/session/{session_id}/confirmations/{confirmation_id}",
            reason="Only the owner can confirm a proposed action."),
    process("manage_account_session", "Workspace", "Sign in or manage an account session",
            "Register an owner account, sign in, check the current session or sign out.", "sign in|sign out|account session",
            "POST /api/auth/sign-up", "POST /api/auth/sign-in", "GET /api/auth/session", "POST /api/auth/sign-out",
            reason="Account access requires the owner."),
    process("connect_ask_jer", "Workspace", "Connect Ask Jer to ChatGPT",
            "Review the requested access and authorize a ChatGPT connection.", "connect ChatGPT|Ask Jer connection",
            "GET /.well-known/oauth-authorization-server", "GET /api/oauth/authorize", "GET /api/oauth/consent",
            "POST /api/oauth/consent", "POST /api/oauth/token", reason="Connecting an account requires owner consent."),
    process("inspect_workspace", "Workspace", "Inspect the workspace", "Read the business workspace summary.",
            "workspace|business settings", "GET /api/workspace"),
    process("manage_workspace", "Workspace", "Update workspace settings", "Change workspace preferences.",
            "workspace settings", "PUT /api/workspace/settings", reason="Changing workspace configuration requires the owner."),
    process("check_services", "Settings", "Check service connections",
            "Inspect API, database and channel status or test configured integrations.",
            "health|integration status|connection test|IMAP|Telegram setup", "GET /", "GET /api/health",
            "GET /api/capture/status", "GET /api/telegram/status", "GET /api/mail/status",
            "POST /api/settings/test/openai", "POST /api/settings/test/telegram", "POST /api/settings/test/email",
            "POST /api/settings/test/imap", reason="These operations inspect or test local service configuration."),
    process("manage_integrations", "Settings", "Manage integrations and indexing",
            "Review or change local settings and rebuild the knowledge index.", "model settings|integrations|reindex",
            "GET /api/settings", "PUT /api/settings", "POST /api/settings/brain/reindex",
            reason="Local administrators control providers, credentials and indexing."),
    process("manage_demo_data", "Local demo", "Manage demo data and channel simulators",
            "Reset or inject synthetic scenarios and simulate incoming Telegram or email messages.",
            "demo reset|test data|channel simulator", "POST /api/demo/reset", "GET /api/demo/scenarios",
            "POST /api/demo/inject/{scenario}", "POST /api/telegram/simulate/message", "POST /api/telegram/simulate/callback",
            "POST /api/mail/simulate/reply", "POST /api/mail/simulate/inbound", reason="Local demo controls are intended for manual testing."),
    process("subscribe_to_events", "Activity", "Watch live activity", "Subscribe to live Finance or invoice events.",
            "event stream|live updates", "GET /api/events/stream", "GET /api/invoices/events",
            reason="An event stream needs a connected client."),
    process("author_scheduled_skills", "Scheduled Tasks Studio", "Create and preview a scheduled skill",
            "Explore available processes, propose a skill, preview its behavior and save a version.",
            "skill authoring|catalog|schedule preview", "GET /api/studio/tools", "POST /api/studio/interpret",
            "POST /api/studio/preview", "POST /api/studio/dry-run", "POST /api/studio/tasks",
            reason="An owner defines and previews a skill in the Studio."),
    process("inspect_scheduled_work", "Scheduled Tasks Studio", "Inspect scheduled work",
            "Review schedules, skill files, run histories, open approval counts and attention items.",
            "schedule history|run history|skill file|scheduled tasks", "GET /api/studio/tasks",
            "GET /api/studio/tasks/{task_id}/versions/{version}/skill", "GET /api/studio/tasks/{task_id}/counts",
            "GET /api/studio/tasks/{task_id}/runs", "GET /api/studio/attention"),
    process("manage_scheduled_work", "Scheduled Tasks Studio", "Manage scheduled work",
            "Activate, pause, resume or disable a task, run it now, or hold and release an invoice reminder.",
            "activate schedule|pause task|run now|reminder hold", "POST /api/studio/tasks/{task_id}/activate",
            "POST /api/studio/tasks/{task_id}/run", "POST /api/studio/tasks/{task_id}/{action}",
            "POST /api/studio/invoices/{transaction_id}/hold", reason="Only the owner controls the schedule and invoice holds."),
)

# Voice exposes a single route with a tool parameter. These aliases identify
# the underlying owner process. The catalogue test checks the live voice registry.
VOICE_DISPATCH = "POST /api/voice/tools/{tool}"
VOICE_PROCESSES = {
    "get_summary": "review_mission_control",
    "get_cash_runway": "project_cash_runway",
    "list_approvals": "review_approval_queue",
    "check_emails": "read_inbox",
    "search_company_knowledge": "search_company_knowledge",
    "approve_and_send": "decide_approvals",
    "send_gap_reminders": "chase_cash_gap",
    "stage_chaser_reminder": "nudge_follow_up",
    "log_cash_expense": "log_cash_expense",
    "remember_fact": "curate_memories",
    "create_and_send_invoice": "compose_and_send_invoice",
    "confirm_action": "voice_confirmation",
    "cancel_action": "voice_confirmation",
    "undo_last_send": "voice_confirmation",
}
VOICE_ONLY = (
    process("log_cash_expense", "Ledger", "Log a cash expense by voice",
            "Prepare a cash expense with its amount and payee, then confirm it in the voice session.",
            "log cash expense|record cash purchase|petty cash|cash payment",
            reason="The owner confirms the cash expense before it is recorded."),
    process("compose_and_send_invoice", "Invoicing", "Compose and send an invoice by voice",
            "Prepare an invoice from a voice instruction and request confirmation before sending.",
            "create and send invoice|send invoice by voice", reason="Invoice delivery needs explicit owner confirmation."),
)

# The runtime adapters operate on workspace-scoped records directly. They are
# deliberately separate from the HTTP catalogue. Registering an HTTP endpoint
# never adds permission to a skill.
SCHEDULED_TOOLS = (
    process("list_overdue_invoices", "Receivables", "Find overdue invoices",
            "Find unpaid customer invoices beyond the overdue threshold approved for a scheduled skill.",
            "list overdue invoices|outstanding invoices|past due invoices|overdue receivables"),
    process("inspect_invoice", "Receivables", "Inspect an overdue invoice",
            "Check a listed invoice's verified balance, holds and current reminder approval.",
            "inspect invoice|outstanding balance|existing reminder|partial payment"),
    process("draft_reminder", "Receivables", "Draft an invoice reminder",
            "Prepare a reminder for one inspected invoice, reusing a pending approval when one exists.",
            "draft payment reminder|draft reminders|remind customer|stage reminder"),
)

_HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def _entry(item: Process, availability: str, reason: str, routes: list[str], voice_tools: list[str]) -> dict:
    operations = []
    for route in routes:
        method, path = route.split(" ", 1)
        operations.append({"method": method, "path": path})
    return {"id": item.id, "group": item.group, "label": item.label, "description": item.description,
            "keywords": list(item.keywords), "availability": availability, "reason": reason,
            "operations": operations, "voice_tools": voice_tools}


def build_catalog(openapi: dict) -> list[dict]:
    """Describe processes registered in this app's OpenAPI document. Never dispatch them."""
    registered = {
        f"{method.upper()} {path}": operation
        for path, item in openapi.get("paths", {}).items()
        for method, operation in item.items()
        if method in _HTTP_METHODS
    }
    tools = [
        _entry(item, "schedulable", "Available within a skill's approved tool permissions.", [], [])
        for item in SCHEDULED_TOOLS
    ]
    covered = set()
    for item in (*APP_PROCESSES, *VOICE_ONLY):
        routes = [route for route in item.routes if route in registered]
        voice_tools = []
        if VOICE_DISPATCH in registered:
            voice_tools = [name for name, process_id in VOICE_PROCESSES.items() if process_id == item.id]
            if voice_tools:
                routes.append(VOICE_DISPATCH)
        if not routes:
            continue
        covered.update(routes)
        availability = "interactive" if item.interactive_reason else "app_only"
        reason = item.interactive_reason or "Available in the app. The Studio has no scheduled tool for this process."
        if item.group == "Invoicing" or item.id == "voice_invoice_session":
            reason += " The invoice service must be enabled."
        tools.append(_entry(item, availability, reason, routes, voice_tools))

    # Newly mounted endpoints stay discoverable pending a business description.
    # Default them to manual use regardless of the HTTP method or operation ID.
    for route in sorted(registered.keys() - covered):
        metadata = registered[route]
        method, path = route.split(" ", 1)
        label = metadata.get("summary") or metadata.get("operationId") or route
        item = process(f"api_operation_{method.lower()}:{path}", "Other app operations", label,
                       metadata.get("description") or label, label)
        tools.append(_entry(item, "interactive", "This operation requires manual use until its Studio scope is reviewed.",
                            [route], []))
    return tools
