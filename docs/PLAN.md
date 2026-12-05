# SusunAI2 — Master Product, Architecture & Slice Plan

## 1. Product Vision & Core Problem

**SusunAI** (*susun* = organize/arrange) is an **autonomous, multi-agent AI Finance Back-Office** built for **Malaysian SMEs** (owners/admins with no finance team).

### The Problem
1. **Chat-to-Spreadsheet Chaos:** Quotations, supplier invoices, thermal receipts, and DuitNow QR slips arrive scattered across Telegram, Email, and paper — forcing owners to manually re-key everything into fragile spreadsheets.
2. **Missing Proofs & Unreconciled Bank Outflows:** Money leaves the bank with no attached receipt or mismatched supplier invoice totals (duplicates, quiet unit-price increases).
3. **Cash Flow Leakage from Zero Follow-Up:** Overdue customer invoices sit unchased while upcoming payroll and rent squeeze the cash buffer.
4. **Passive Accounting Tools:** Traditional accounting dashboards wait for humans to upload files, chase staff, reconcile lines, and monitor cash.

### The One Goal
> **Every ringgit that enters or leaves the bank has proof, a match, and a next step before month-end — without the owner chasing anyone.**

Two headline metrics prove SusunAI is working:
1. **Proof Coverage / Handled Rate:** Share of bank transactions & expenses matched to source proof (and % auto-handled without owner intervention).
2. **Cash Runway vs. Safety Buffer:** 14/30/60-day projected cash against commitments (Payroll, Rent, EPF/SOCSO) with actionable AR chases that close the gap.

### Explicit v1 Scope Cuts (Moved to `docs/FUTURE-SCALING.md`)
To build systematically and test end-to-end feature-by-feature, v1 **intentionally skips**:
- LHDN MyInvois e-Invoice validation, TIN/BRN/MSIC compliance checks, and SST tax engine (no Compliance Guardian agent in v1; clean CSV/ZIP Accountant Export lives on the Ledger screen).
- Enterprise RBAC, multi-step approval chains, multi-entity consolidation, and ERP connectors.
- PII encryption vaults / crypto-shredding, dual Postgres roles, custom DB job queues, and AWS Terraform deployment (local-first until v1 works end-to-end!).

---

## 2. The 5-Agent Workforce

All 5 agents are built with the **OpenAI Agents SDK** (plus **OpenAI Realtime API** for Voice CFO) and coordinated by a lightweight **Finance Controller (Orchestrator)**:

| Agent | Core Responsibility | Autonomous Behavior |
| :--- | :--- | :--- |
| **1. Collector** | Extracts structured fields from receipt photos, PDFs, DuitNow slips, text, and EN/BM/Manglish voice notes (Web + Telegram). | Flags blurry/ambiguous values (*"Is this Mydin receipt RM 148.50 or RM 198.50?"*) and asks staff directly on Telegram. |
| **2. Auditor** | Parses bank statement CSVs and performs 3-way matching (`Quotation ↔ Invoice ↔ Bank slip`). | Catches duplicate bills across channels, flags price creep (`+18% vs quotation`), and identifies unmatched bank outflows. |
| **3. Chaser** | Runs stateful follow-ups for missing receipts (Telegram), overdue customer invoices (AR), and supplier disputes (e.g., credit note requests). | Drafts polite, context-aware reminders (always **Amber** for external messages until approved) and tracks conversation history + next nudges. |
| **4. Treasury Sentinel** | Models 14/30/60-day cash runway from confirmed balance + customer invoices (weighted by payment habits) − suppliers & recurring commitments. | Surfaces cash dips before payroll (*"RM 5,500 short of your RM 30k buffer"*) and recommends exact overdue invoices to collect to close the gap. |
| **5. Realtime Voice CFO** | Live conversational voice assistant (WebRTC, English / BM / Manglish) wired to the same backend tools. | Answers live cash/approval questions, logs cash expenses, and verbally approves queued reminders with inline visual confirmation cards. |

---

## 3. Trust & Governance (Simple, Transparent, Real)

Every agent write or external message passes through the **Policy Gate** (`backend/src/backend/core/policy.py`), matching the 6 ordered rules shown in `images/14 · Policy rules.png`:

1. **Red — Hold & Explain (`blocked`)**
   - `#1 Possible duplicate`: same supplier + same amount within 30 days (or same invoice number).
   - `#2 3-way totals disagree`: invoice total differs from bank or quotation by more than `RM 1`.
2. **Amber — Wait for Owner (`needs_approval`)**
   - `#3 Big amounts`: amount is over `RM 2,000`.
   - `#4 Talking to outsiders`: SusunAI wants to message a customer or supplier.
   - `#5 Price creep`: unit price is above quotation by `> 10%`.
3. **Green — Automatic (`auto_posted`)**
   - `#6 Confident & small`: extraction confidence `≥ 92%` and amount `< RM 200`.
4. **Fail-safe Fallback:** Anything else → **Wait for owner (`amber`)**.

All rules are editable from the **Policy rules** UI, alongside the **Cash Safety Buffer** (`RM 30,000` default). Every step writes an immutable `audit_events` record visible in **Audit trail** and streamed live via SSE.

---

## 4. Lean 8-Table Schema (Mapped 1:1 to the 9 UI Screens)

Postgres 16 (single workspace default *Kopi & Co Sdn Bhd*, ready for multi-tenant expansion via `workspace_id`). All money is stored in integer `amount_sen` (MYR).

1. **`documents`** — Raw uploaded/Telegram files (`id`, `workspace_id`, `kind`: `receipt|invoice|quotation|bank_slip|bank_csv|voice_note`, `channel`: `web|telegram|email|voice`, `filename`, `media_type`, `file_path`, `sha256`, `extracted_json`, `confidence`, `created_at`).
2. **`transactions`** — Ledger entries (`id`, `workspace_id`, `record_code` e.g. `SA-0412`, `type`: `expense|bill|invoice|income|claim`, `counterparty_name`, `description`, `category`, `date`, `amount_sen`, `direction`: `in|out`, `channel`, `reference_no`, `proof_status`: `quote_bill_bank|bill_bank|bank_only|missing_receipt|mismatch`, `approval_status`: `auto_posted|needs_approval|blocked|approved|rejected`, `due_date`, `paid_at`, `created_at`).
3. **`proof_links`** — Links a transaction to its 3-way proof artifacts (`id`, `transaction_id`, `role`: `quotation|invoice|bank_slip`, `document_id`, `bank_line_id`, `ref_no`, `doc_date`, `quantity`, `unit_price_sen`, `total_sen`, `status`). Powers the 3-card **Proof check** drawer.
4. **`bank_lines`** — Imported bank statement rows (`id`, `workspace_id`, `account_name`, `date`, `description`, `reference`, `amount_sen`, `direction`, `balance_sen`, `matched_transaction_id`, `document_id`).
5. **`approvals`** — Unified triage queue (`id`, `workspace_id`, `transaction_id`, `follow_up_id`, `agent_name`, `tier`: `red|amber|green`, `status`: `pending|blocked|approved|rejected|auto_posted`, `title`, `subtitle`, `rationale`, `action_type`: `post_transaction|send_reminder|confirm_duplicate|pick_amount|request_credit_note`, `payload_json`, `confidence`, `matched_rule_id`, `decided_by`, `decided_via`: `ui|voice|telegram`, `decided_at`, `created_at`).
6. **`follow_ups`** — Chaser loops (`id`, `workspace_id`, `tab`: `ar_overdue|missing_receipt|supplier_dispute`, `counterparty_name`, `invoice_ref`, `amount_sen`, `due_date`, `customer_habit`, `status`: `over_month|needs_ok|handling|paid|resolved`, `channel`, `recipient_contact`, `next_nudge_at`, `conversation_json`, `draft_json`, `created_at`).
7. **`policy_rules` & `workspace_settings`** — Editable ordered policy rules (`id`, `workspace_id`, `order_index`, `tier`, `name`, `rule_key`, `params_json`, `enabled`) + workspace settings (`company_name`, `owner_name`, `safety_buffer_sen`, `telegram_chat_id`).
8. **`commitments` & `audit_events`** —
   - `commitments`: Recurring cash items (`id`, `workspace_id`, `name`, `direction`, `amount_sen`, `due_day`, `category`) powering Treasury bars & markers.
   - `audit_events`: Append-only step timeline (`id`, `workspace_id`, `record_code`, `transaction_id`, `actor_type`, `actor_name`, `step_title`, `summary`, `details_json`, `tier`, `created_at`) powering **Audit trail** & **Agent activity** SSE feed.

---

## 5. Vertical Slice Build Order

Each slice delivers **Schema → Backend API → Agent → Matching UI Screen → E2E Verification**:

| Slice | Goal | Screens Lit Up | Agents Active |
| :--- | :--- | :--- | :--- |
| **Slice 0** | Monorepo walking skeleton + Postgres + branded React shell + navigation + seed health check | App Shell + Sidebar + `+ Add something` + `Ask Susun AI ⌘J` | — |
| **Slice 1** | Receipt / Invoice / DuitNow / Text / Voice-note capture → extraction → 6-rule Policy Gate → Approvals drawer + Audit trail + Policy rules | **Approvals**, **Audit & Policy** | **Collector** |
| **Slice 2** | Bank CSV import + 3-way matching (`Quotation ↔ Invoice ↔ Bank slip`), duplicate & price-creep detection, Ledger export | **Ledger & Proof check** | **Auditor** |
| **Slice 3** | Telegram bot (local long-polling) + AR/missing-receipt/dispute follow-ups + conversation timeline + 8s Undo toast + SSE Live Feed | **Follow-ups**, **Mission Control** (`Overview` + `Agent activity`) | **Chaser** + **Orchestrator** |
| **Slice 4** | 14/30/60-day Cash Runway forecast + commitment markers + *"With selected fixes"* simulator → *"Send both reminders"* | **Treasury** + Mission Control Hero Card | **Treasury Sentinel** |
| **Slice 5** | OpenAI Realtime Voice CFO (WebRTC) + tool endpoints + inline confirmation card (`or just say "yes, send it"`) + Demo Scenario Injector | **Voice CFO** floating live drawer | **Voice CFO** |

---

## 6. Flagship End-to-End Demo Story

1. **Morning Briefing (`Mission Control`):** Owner Chuan Zhe opens SusunAI — sees 89% auto-handled, a red **Heads up** card warning Friday's payroll drops cash RM 5,500 below the RM 30,000 buffer, and 3 items under **Needs you**.
2. **Messy Intake (`+ Add something` or Telegram):** Drop a faded Mydin thermal receipt, a DuitNow slip, a duplicate supplier invoice (`INV-204`), and a Manglish voice note. Watch **Collector → Auditor** auto-post small clean items (Green), block the duplicate (Red), flag the +18% Ayam Segar price jump against quotation `PO-118`, and ask about the faded Mydin amount.
3. **Closed-Loop Chasing (`Follow-ups` + Telegram):** Chaser pings staff on Telegram for a missing receipt → staff replies with a photo → reconciles live. Owner approves Kedai Maju's overdue RM 4,200 reminder → 8s Undo toast → item moves to *Susun AI is handling it*.
4. **Realtime Voice CFO + Audit Proof:** Owner clicks **`Ask Susun AI ⌘J`** and speaks: *"What's our cash situation before payroll, and approve the reminder to Kedai Maju."* Voice CFO answers from live ledger state, renders the inline confirmation card, sends on verbal *"Yes, send it"*, and reveals the full step-by-step **Audit trail** (`SA-0412`).
