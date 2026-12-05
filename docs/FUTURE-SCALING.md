# Future Scaling & Production Hardening Plan

> **Purpose:** This document preserves every production-grade, regulatory, and enterprise capability originally envisioned in `the original prototype` so we can layer them cleanly on top of `let jer` *after* Slices 0–5 work end-to-end locally. **Do not build these during initial vertical slices.**

---

## Phase A — Malaysian Tax & Regulatory Compliance (LHDN MyInvois & SST)

When expanding from general SME finance ops to Malaysian tax compliance (detailed rules preserved in `docs/malaysia-reference.md`):

- **Compliance Guardian Agent (`finance_agents.compliance`):**
  - Validate supplier/customer TIN (`MY-FMT-4/5`), 12-digit SSM BRN (`MY-FMT-1/2`), SST registration (`MY-EINV-8`), MSIC, and IRBM UID / validation QR links.
  - Respect the RM3M LHDN MyInvois exemption (from 1 Sep 2026) and Phase 4 relaxation (until 31 Dec 2027), plus 72-hour e-Invoice rejection/cancellation windows, consolidated e-Invoices, and self-billed e-Invoices for foreign SaaS suppliers.
  - Add SST tax fields (`8%` standard service tax, `6%` F&B/telecoms/logistics/rental, sales tax `0/5/10%`), arithmetic checks (`MY-SST-4`), and income-tax deductibility tagging (`50%` entertainment `MY-TAX-1`, non-deductible `MY-TAX-2`, capital-like `> RM 2,000` `MY-TAX-4`).
- **Compliance & Close Screen + Accountant Export Presets:**
  - Restore the `Compliance & Close` sidebar module with MyInvois readiness scorecard, automated month-end close checklist, and formatted exports for **Bukku, AutoCount, SQL Accounting, and Xero**.
- **Malaysian Calendar & Collections Rules:**
  - Respect federal + state public holidays and Friday–Saturday weekends for Kedah, Kelantan, and Terengganu (`state_code` `01`–`17`); enforce 09:00–18:00 MYT polite contact windows.

---

## Phase B — Production Governance, Security & PDPA Compliance

When onboarding real paying SMEs and external accountants:

- **Authentication & Multi-Tenancy:**
  - Replace the local seeded workspace with **Amazon Cognito** (managed login, Authorization Code + PKCE, JWKS JWT validation in FastAPI).
  - Enforce strict workspace membership checks (return HTTP 404 on cross-workspace access to prevent enumeration).
- **Enterprise RBAC & Approval Chains:**
  - Enable the locked **Enterprise Approval Chain** teaser in `Policy rules`: roles (`Owner`, `FinanceManager`, `CFO`, `Staff`, `Accountant` read-only/export), multi-step sequential approvals (e.g., `Staff → FinanceManager → CFO` above RM 5,000), and separation of duties (proposer cannot self-approve).
  - Support `groups` (parent organization) for multi-entity holding companies.
- **Cryptographic Audit Integrity & Immutability:**
  - Add dual Postgres roles (`susunai_owner` for Alembic migrations vs. `susunai_app` with `REVOKE UPDATE, DELETE, TRUNCATE` on `audit_events` and column-level `GRANT UPDATE` on `bank_lines` and `transactions`).
  - Add SHA-256 hash chaining (`prev_hash`, `hash`) across `audit_events` + `GET /api/audit/verify` integrity verifier.
- **PDPA 2010 (Amended 2024) & 7-Year Retention:**
  - Move personal data (contact names, phones, addresses, bank account numbers) to an encrypted `pii_records` vault keyed per subject (`pii_subject_keys`, AES-GCM) so post-retention crypto-shredding erases personal data without breaking the audit hash chain.
  - Mask NRIC numbers across all logs and live events; enforce 7-year document & audit retention.

---

## Phase C — Durable Async Infrastructure & Omnichannel Expansion

When scaling beyond single-laptop / single-workspace traffic:

- **Durable Worker & Job Queue:**
  - Split `api` and `worker` containers; back long-running multi-day follow-ups (48h missing-receipt nudges, 7/14/30-day AR escalations) with a durable Postgres `jobs` table (`run_at`, `FOR UPDATE SKIP LOCKED`, exponential backoff, dead-letter alerts) or **AWS SQS + EventBridge Scheduler**.
  - Fan out worker live events to `api` SSE streams via **Postgres LISTEN/NOTIFY** with `Last-Event-ID` replay and ≤15s heartbeats.
- **Omnichannel Production Adapters (Zero Agent Rewrites — Settings Swap Only):**
  - **Document Vault:** Swap local `uploads/` storage to **AWS S3** (versioning, Object Lock governance mode, SSE, 15-min presigned URLs) + **Google Drive API** structured folder sync (`Drive › Invoices › November`).
  - **Email (AWS SES):** Inbound `invoices@in.<domain>` → SES receipt rule → S3 raw `.eml` → SQS → worker (`Collector`); outbound DKIM-verified SES emails (`Chaser`).
  - **Telegram Business Connected Mode:** Upgrade from Bot Mode (long-polling) to Webhook + Telegram Bot API Business Connections (`business_message`, `observe | assist | autopilot` autonomy levels, 24-hour reply window guard, 2-hour owner-takeover pause).

---

## Phase D — Cloud Deployment & Scale-Up Path (AWS + Cloudflare)

### Stage 1: Cost-Optimized Single-Instance Cloud (~USD 20/month)
- **Region:** `ap-southeast-2` (Sydney) for hackathon/staging; **`ap-southeast-5` (Kuala Lumpur)** for Malaysian production (satisfies RMCD SST "records kept in Malaysia" requirement).
- **Compute:** 1× AWS EC2 `t4g.small` (Graviton, Amazon Linux 2023, IMDSv2, **zero inbound security-group ports**, shell access via SSM Session Manager only) running Docker Compose:
  - `cloudflared` (Cloudflare Tunnel — outbound only)
  - `caddy` (serves Vite static build + proxies `/api/*` → `api`)
  - `api` (FastAPI)
  - `worker` (OpenAI Agents SDK orchestrator + pollers)
  - `postgres` (PostgreSQL 16 on EBS with nightly `pg_dump` to S3)
- **Edge & Security:** Cloudflare free plan (DNS, TLS, CDN, Managed WAF, `/api/*` rate limit), AWS SSM Parameter Store (SecureString secrets), AWS Budgets alarm, Infrastructure-as-Code via **Terraform** (`infra/`).

### Stage 2: High-Availability Managed Scale-Up (Swap, Not Rewrite)
- Postgres container → **Amazon RDS for PostgreSQL (Multi-AZ)**
- EC2 Docker Compose → **Amazon ECS Fargate + ALB**
- Postgres job queue → **AWS SQS + EventBridge Scheduler**
- Static frontend → **S3 + CloudFront**

---

## Phase E — External Agent Interoperability (A2A)

Only after Phase B authentication exists. let jer's own agents keep talking in-process (see `specs/06-company-brain.md` §7).

- **A2A server facade** (`a2a-sdk`, pinned): publish an Agent Card at `/.well-known/agent-card.json` exposing **read-only** skills — proof coverage, cash runway, ledger export for a month, follow-up status — so an accountant's or bank's agent can query let jer.
- **Inbound A2A tasks** (e.g. a supplier's agent submitting an invoice) enter through the Collector like any other channel: treated as untrusted external content, never learned from, and every resulting mutation still passes the Policy Gate.
- Per-client credentials scoped to one workspace, rate limits, and every A2A request written to `audit_events` with `actor_type='channel'`.
