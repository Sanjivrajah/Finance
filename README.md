# SusunAI — Autonomous AI Finance Operations for Malaysian SMEs

**SusunAI** (*susun* = organize/arrange) is a multi-agent AI finance back-office for small businesses with no finance team.

> **The one goal:** Every ringgit that enters or leaves the bank has proof, a match, and a next step before month-end — without the owner chasing anyone.

Built as a **lean, vertical-slice monorepo** so every feature connects **Database → Backend API → AI Agent → React UI** and can be tested end-to-end on a laptop at every step.

---

## Architecture (Monorepo)

```text
SusunAI2/
├── AGENTS.md                 # Shared rules for developers & AI coding agents
├── docs/
│   ├── PLAN.md               # Product vision, 5-agent design, 8-table schema & Slices 0–5
│   ├── DESIGN.md             # Visual tokens, typography, logo rules & 9 UI screens
│   ├── FUTURE-SCALING.md     # Production & enterprise scaling roadmap (LHDN, AWS, RBAC, PII)
│   └── malaysia-reference.md # Malaysian rules reference (for future compliance phases)
├── specs/                    # Compact vertical-slice specs (one per feature slice)
├── images/                   # Reference UI mockups (9 screens)
├── backend/                  # FastAPI REST + SSE API, SQLAlchemy/Alembic, Policy Gate, Services
├── agents/                   # OpenAI Agents SDK (Collector, Auditor, Chaser, Treasury, Voice CFO)
├── frontend/                 # React 19 + TypeScript + Vite Mission Control UI
└── deploy/                   # Local Postgres Docker Compose
```

### The 5 Specialist Agents
1. **Collector** — Extracts receipts, supplier invoices, DuitNow slips, text, and EN/BM/Manglish voice notes (Web + Telegram).
2. **Auditor** — Imports bank CSVs, performs 3-way matching (`Quotation ↔ Invoice ↔ Bank slip`), catches duplicates and vendor price creep.
3. **Chaser** — Tracks missing receipts on Telegram and drafts polite overdue customer reminders (queued for 1-click owner approval).
4. **Treasury Sentinel** — Models 14/30/60-day cash runway against commitments (Payroll, Rent, EPF/SOCSO) and recommends AR collections to close cash dips.
5. **Realtime Voice CFO** — Live hands-free advisor over OpenAI Realtime API (WebRTC) with verbal approvals and inline confirmation cards.

---

## Local Quickstart (Slice 1)

### 1. Start local Postgres
```bash
docker compose -f deploy/docker-compose.yml up -d
```

### 2. Configure environment, install, migrate & seed
```bash
cp backend/.env.example backend/.env   # MODEL_PROVIDER=fake works offline with no API keys
uv sync
cd backend
uv run alembic upgrade head
uv run python -m backend.seed          # idempotent: wipes & re-seeds Kopi & Co (same as POST /api/demo/reset)
```
For live extraction set `MODEL_PROVIDER=openai` and `OPENAI_API_KEY=...` in `backend/.env`.

### 3. Run Backend API
```bash
cd backend
uv run uvicorn backend.app:app --reload
# Health check: http://localhost:8000/api/health · API docs: http://localhost:8000/docs
```

### 4. Run Frontend Dashboard
```bash
cd frontend
npm install
npm run dev
# Dashboard: http://localhost:5173  (deep links: #approvals, #audit/SA-0412, #policy)
```

### 5. Sample uploads
`samples/` holds demo PDFs for **+ Add something**: a clean 99 Speed Mart receipt (auto-posts), a faded
Econsave receipt (asks which total), an aircond bill over RM 2,000 (waits for you), and a re-sent
Syarikat Maju `INV-204` (blocked as a duplicate). Regenerate with `uv run python -m backend.demo_docs ../samples`.

### 6. Slice 3 · Follow-ups & Telegram
`#follow-ups` shows the Chaser's loops (customers who owe you, missing receipts, supplier disputes). Every outbound
message is an Amber approval; after you approve it there is an 8-second **Undo** window, then the in-process
dispatcher sends it. **Email is never really sent in v1** — it is recorded in the conversation (outbox) and the Audit
trail. With `TELEGRAM_PROVIDER=fake` the bot is in-memory: use **Simulate Aisyah's reply** in the Lim Chong
Hardware drawer, or `POST /api/telegram/simulate/message`. For a real bot set `TELEGRAM_PROVIDER=telegram`,
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_OWNER_CHAT_ID` and `TELEGRAM_STAFF_CHAT_IDS` in `backend/.env` (long-polling,
no webhook); `samples/lim-chong-hardware-receipt.pdf` is the receipt the Chaser asks for.

### 7. Run Verification Checks
```bash
cd backend && uv run pytest      # uses an isolated susunai2_test database (skips if Postgres is down)
cd agents && uv run pytest
cd frontend && npm run lint && npm run build
```

---

## Key Docs
- **Build plan & schema:** [`docs/PLAN.md`](docs/PLAN.md)
- **Vertical slice checklist:** [`specs/00-slice-roadmap.md`](specs/00-slice-roadmap.md)
- **Visual design system & UI screens:** [`docs/DESIGN.md`](docs/DESIGN.md)
- **Post-MVP & enterprise scaling:** [`docs/FUTURE-SCALING.md`](docs/FUTURE-SCALING.md)
