# SusunAI — Autonomous AI Finance Operations for Malaysian SMEs

**Event:** Sea x OpenAI Regional Codex Hackathon – Malaysia (5 Dec 2026)  
**Theme:** Solving Unmet Needs with AI  
**Role of this document:** The product pitch, problem statement, and full vision behind SusunAI2. For the active slice-by-slice build contract and schema, see [`docs/PLAN.md`](docs/PLAN.md) and [`specs/00-slice-roadmap.md`](specs/00-slice-roadmap.md). For deferred enterprise/regulatory/cloud capabilities (LHDN MyInvois/SST, RBAC, AWS Terraform), see [`docs/FUTURE-SCALING.md`](docs/FUTURE-SCALING.md).

---

## 1. Executive Summary

**SusunAI** (*susun* = organize/arrange) is an **autonomous, multi-agent AI Finance Back-Office** built for **Malaysian SMEs**. It is built for the owner or admin of a small business who has no finance team: clear policy controls and an immutable audit trail make it safe to let AI agents handle day-to-day finance operations.

Instead of forcing busy business owners to maintain yet another accounting dashboard, SusunAI orchestrates a team of specialized AI agents across the channels businesses already use (**Web Dropzone, Telegram, Bank Statements, Email drafts, and Realtime Voice**). The agents continuously extract financial artifacts, perform 3-way proof matching, catch duplicates and supplier price creep, **proactively chase missing receipts and overdue customer payments**, forecast cash runway against upcoming commitments, and log every decision into an **end-to-end audit trail**.

### The One Goal

> **Every ringgit that enters or leaves the bank has proof, a match, and a next step before month-end — without the owner chasing anyone.**

Two headline outcomes prove SusunAI is working, and the live demo is built around moving them in real time:
- **Proof Coverage & Automation Rate:** The share of transactions and bank lines matched to source proof and handled automatically (for example `89% handled for you this month`, saving ~14 hours).
- **Cash Runway vs. Safety Buffer:** Projected cash against upcoming commitments (Payroll, Rent, EPF/SOCSO) with actionable Chaser reminders that close any cash gap before it hits.

Every agent exists to move one of these two outcomes.

---

## 2. Problem Statement

MSMEs account for **over 96% of business establishments in Malaysia** and form the backbone of the economy, yet day-to-day financial operations remain trapped in fragile, reactive workflows:

1. **The "Chat-to-Spreadsheet" Trap:** Quotations, supplier invoices, staff claims, and **DuitNow QR / instant transfer screenshots** live scattered across WhatsApp, Telegram, and Email. Owners and admins manually re-key them into spreadsheets (`Accounts_Nov_FINAL_v3.xlsx`), causing formula errors, broken version control, and zero link between ledger numbers and source proof.
2. **Shoebox Receipts & Missing Proofs:** Paper thermal receipts fade or go missing before month-end, leaving unexplained bank outflows and chaotic quarterly handoffs to outsourced accountants.
3. **Cash Flow Leakage from Zero Follow-Up:** SMEs rarely fail from a lack of software — they suffer from unchased overdue customer invoices (AR), uncollected staff receipts, duplicate supplier bills submitted across channels, and unnoticed supplier unit-price creep (`+18% above quotation`).
4. **ERP & Accounting Tool Fatigue:** Traditional accounting platforms (Xero, AutoCount, SQL Accounting, Bukku, Zoho Books) are passive record-keepers — they still expect *humans* to chase staff, upload files, reconcile mismatches, and monitor cash crunches.

---

## 3. Solution Overview

SusunAI shifts SME finance from **passive record-keeping** to **autonomous, policy-governed execution**.

Rather than acting as a one-way OCR scanner, SusunAI runs a **5-agent finance workforce** coordinated by a central **Finance Controller (Orchestrator)** built in Python with the **OpenAI Agents SDK** and **OpenAI Realtime API**:

- **Meet users where they already work:** Drop receipt photos, supplier PDFs, DuitNow slips, bank CSVs, or English / Bahasa Melayu / Manglish text & voice notes via Web or Telegram — or speak hands-free to the **Realtime Voice CFO**.
- **Close loops autonomously:** When a receipt is blurry, a bank outflow lacks proof, a supplier overcharges vs. quotation, or a customer invoice turns overdue, SusunAI doesn't just leave a passive warning — it opens a tracked follow-up, asks staff directly on Telegram, and stages polite reminders or credit-note requests for 1-click approval.
- **Trust by design:** Every write or outbound message passes through a transparent **6-Rule Policy Gate** (**Red** Hold & explain / **Amber** Wait for owner / **Green** Automatic) and records every step in an **uneditable Audit Trail** linked back to the raw source file.

---

## 4. Multi-Agent Orchestration Architecture

```mermaid
flowchart TD
    subgraph Channels["Omnichannel Inputs & Interfaces"]
        WEB["Web Quick-Capture (+ Add something)"]
        TG["Telegram Bot (Photo / PDF / Voice / Text)"]
        CSV["Bank Statement CSV Upload"]
        VO["Realtime Voice CFO (WebRTC)"]
    end

    ORCH["SusunAI Finance Controller (Orchestrator — OpenAI Agents SDK)"]

    WEB --> ORCH
    TG --> ORCH
    CSV --> ORCH
    VO --> ORCH

    subgraph Agents["Specialist Agent Workforce (Python — agents/)"]
        A1["1. Collector Agent (Intake, Multimodal Extraction, Clarification)"]
        A2["2. Auditor Agent (3-Way Proof Match, Duplicates, Price Creep)"]
        A3["3. Chaser Agent (Missing Receipts, Overdue AR & Supplier Disputes)"]
        A4["4. Treasury Sentinel (14/30/60-Day Cash Runway & Gap Fixes)"]
        A5["5. Realtime Voice CFO (Live Briefings, Q&A, Verbal Approvals)"]
    end

    ORCH --> A1 & A2 & A3 & A4 & A5

    subgraph Governance["Trust, Governance & Persistence (backend/)"]
        POL["6-Rule Policy Gate (Red / Amber / Green)"]
        INBOX["Approvals Queue + Follow-ups"]
        AUDIT["Immutable Step-by-Step Audit Trail + SSE Stream"]
        DB["PostgreSQL (Lean 8-Table Schema)"]
        VAULT["Local File Vault (S3/Drive in Phase C)"]
    end

    A1 & A2 & A3 & A4 & A5 --> POL
    POL --> INBOX & DB & AUDIT
    A1 --> VAULT

    UI["React Mission Control Dashboard (6 Screens + Voice CFO Overlay)"]
    DB & AUDIT & INBOX --> UI
```

### Specialist Agent Roles (v1 Active Scope)

| Agent | Core Responsibilities | Differentiating Agentic Behavior |
| :--- | :--- | :--- |
| **Orchestrator (Finance Controller)** | Routes incoming uploads, bank statements, Telegram messages, and voice commands across specialist agents and streams live steps over SSE. | Coordinates multi-agent handoffs (`Telegram › Collector › Auditor › Your OK › Chaser › Books`) cleanly in real time. |
| **1. Collector** *(Omnichannel Intake)* | Extracts structured fields from receipt photos, supplier PDFs, DuitNow transfer slips, and EN/BM/Manglish text & voice notes; stores original proofs. | **Closed-loop clarification:** When a thermal receipt is faded (*"Is this Mydin receipt RM 148.50 or RM 198.50?"*), flags ambiguity and asks staff on Telegram to fix data at the source. |
| **2. Auditor** *(3-Way Match & Anomalies)* | Parses Malaysian bank CSVs and runs **3-way proof checks** (`Quotation ↔ Supplier Invoice ↔ Bank Slip`); detects duplicate bills and unit-price creep. | Catches financial leakage proactively (*"Duplicate invoice INV-204 already logged 12 Nov"* or *"Ayam Segar charged RM 71/kg, +18% above PO-118 — suggest asking for a RM 220 credit note"*). |
| **3. Chaser** *(Autonomous Follow-Up)* | Tracks missing receipts (staff Telegram pings), overdue customer receivables (AR aging & polite reminders), and supplier credit-note disputes. | Turns passive alerts into resolved loops — staging editable reminders with attachments (`INV-1042.pdf`, `DuitNow QR`) for 1-click owner approval (with an 8-second Undo safety window). |
| **4. Treasury Sentinel** *(Cash Runway)* | Forecasts **14/30/60-day cash balance** using confirmed bank balances, expected daily sales, customer invoices (weighted by actual payment habits), and commitments (Payroll, Shop rent, EPF/SOCSO). | Connects forecast directly to action: *"Payroll on Friday will leave you RM 5,500 short of your RM 30,000 safety buffer. Two customers owe RM 7,300 — Send both reminders?"* |
| **5. Realtime Voice CFO** *(Live Advisor)* | Hands-free conversational advisor powered by the OpenAI Realtime API (WebRTC) supporting **English, Bahasa Melayu, and Manglish**. | Founders ask cash status, log cash expenses, or verbally approve queued reminders (*"Yes, send it"*) with inline visual confirmation cards and full audit logging. |

*(Deferred to Post-MVP in [`docs/FUTURE-SCALING.md`](docs/FUTURE-SCALING.md): Compliance Guardian for LHDN MyInvois e-Invoice & SST validation, Enterprise RBAC multi-step approval chains, PDPA PII crypto-shredding, AWS S3/SES/Cognito/Terraform deployment.)*

---

## 5. Trust & Governance

Finance automation fails without verifiable trust. SusunAI builds calm, transparent governance into every workflow:

1. **Top-to-Bottom 6-Rule Policy Gate:**
   - **Red — Held back (Hold & explain):** Possible duplicate (same supplier & amount within 30 days) or 3-way totals disagree by `> RM 1`.
   - **Amber — Waits for you (Wait for owner):** Big amounts (`> RM 2,000`), any outbound message to a customer or supplier, or supplier unit-price creep (`> 10%` above quotation).
   - **Green — Automatic (Post & archive):** High confidence (`≥ 92%`) and small amount (`< RM 200`).
   - **Fail-safe fallback:** Anything else waits for the owner — never silently auto-posted.
2. **End-to-End Uneditable Audit Trail:**
   - Every received file, extraction field table (`Clear` / `Missing`), agent handoff, policy rule match, voice transcript, and owner approval (`You approved it by voice`) is recorded chronologically and linked to the original proof.

---

## 6. UI & Experience Blueprint (Finance Mission Control)

Designed around a calm, high-trust fintech aesthetic (Direction D: TNG-inspired Royal Blue `#1B6FD0`, Ink `#0E1020`, Manrope + Inter + JetBrains Mono `tabular-nums`, see [`docs/DESIGN.md`](docs/DESIGN.md) and [`images/`](images/)):

1. **Mission Control (`05 · Mission Control.png`):** Morning greeting (*"Selamat pagi, Chuan Zhe"*), `Overview` + live `Agent activity` SSE feed, blue gradient **Heads up** cash-gap hero card with 1-click *"Send both reminders"*, automation rate (`89% handled`), and top **Needs you** items.
2. **Approvals (`07 · Approvals.png`):** Severity-grouped triage queue (`Blocked`, `Needs approval`, `Auto-posted`), batch approve, and right slide-over inspector with confidence, plain-English AI note, source doc preview, and editable draft/fields.
3. **Follow-ups (`08` & `09 · Follow-ups.png`):** `Customers owe you`, `Missing receipts`, and `Supplier disputes` tabs, aging bar, customer payment habits, full conversation timeline, editable reminder draft, and an **8s Undo toast** after sending.
4. **Ledger & Proof check (`11 · Ledger & proof check.png`):** Reconciled money in/out table with source icons, proof dots, 1-click Export, and a visual 3-card **Proof check** drawer (`Quotation ↔ Invoice ↔ Bank slip`) with variance highlighting and *"Ask for credit note"* CTA.
5. **Treasury (`10 · Treasury.png`):** 14/30/60-day stacked cash bar chart (`Confirmed`, `Projected`, `With fixes`, `Buffer RM 30k` line), commitment markers (`Rent`, `Payroll`, `EPF/SOCSO`), and Expected In vs. Going Out breakdown.
6. **Audit & Policy (`13 · Audit trail.png` & `14 · Policy rules.png`):** Uneditable step-by-step audit timeline with pipeline breadcrumbs + editable top-to-bottom natural-language policy rules, last-month simulation bar, and Cash Safety Buffer setting.
7. **Floating Realtime Voice CFO (`15 · Voice CFO · live.png`):** Bottom-right **`Ask Susun AI ⌘J`** pill opening a live WebRTC voice card with waveform, inline actionable approval card (*"or just say 'yes, send it'"*), and verbal confirmation.

---

## 7. End-to-End Flagship Demo Scenario (*Kopi & Co Sdn Bhd*)

1. **Morning Briefing:** Chuan Zhe opens **Mission Control** and sees 89% handled overnight, plus a **Heads up** card warning Friday's payroll leaves cash RM 5,500 below the RM 30,000 safety buffer — solvable by collecting RM 7,300 from two overdue customers.
2. **Messy Real-World Drop (`+ Add something` / Telegram):** Feed in a faded Mydin thermal receipt (`RM 148.50 or RM 198.50?`), a DuitNow slip, a duplicate Syarikat Maju invoice (`INV-204`), an Ayam Segar invoice priced `+18%` above quotation (`PO-118`), and a Manglish voice note.
   - Clean low-value receipts auto-post immediately (**Green**).
   - Duplicate `INV-204` and mismatched totals are blocked automatically (**Red**).
   - Blurry receipt & big/external items land cleanly in **Approvals** (**Amber**).
3. **Proactive Closed-Loop Action:** Chaser pings Telegram for a missing receipt (replying with a photo reconciles it live!) and drafts polite AR reminders for Kedai Maju (`RM 4,200`) and Apex Trading (`RM 3,100`) — approving closes the Treasury cash dip above the RM 30,000 buffer.
4. **Realtime Voice CFO + Audit Proof:** Chuan Zhe taps **`Ask Susun AI ⌘J`** and speaks: *"What's our cash situation before payroll, and approve the reminder to Kedai Maju."* SusunAI answers from live ledger data, shows the inline draft card, sends on *"Yes, send it"*, and displays the complete step-by-step **Audit trail** linking every agent action and voice approval.
