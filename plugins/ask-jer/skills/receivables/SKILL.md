---
name: receivables
description: Use when a let jer owner asks how many customer invoices they have, which are overdue, who owes them money, or for details of an invoice by source reference.
---

For a total customer invoice count, call `count_customer_invoices`. It counts active customer invoice records across payment states in the ledger.

Use Ask Jer’s `list_overdue_invoices` to retrieve current overdue receivables. Include the as-of date and the source reference for each row you cite. Show MYR amounts in RM to two decimal places.

For a specific source reference, call `get_receivable_invoice`. If the owner supplies a customer-facing invoice number, use an exact match from the overdue list when available, or ask for the source reference shown in let jer. Report the payment and approval statuses returned by the tool.

If the tool asks for sign-in, use the host’s OAuth connection flow. If the workspace denies access or the service is unavailable, tell the owner why the lookup could not complete.
