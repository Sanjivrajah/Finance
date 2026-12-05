# Vertical Slice Roadmap & Verification Checklist

Build **one slice at a time**, verifying Backend + Agents + Frontend together before moving on.

---

## Slice 0 — Walking Skeleton *(Done)*
- [x] Monorepo structure (`backend/`, `agents/`, `frontend/`, `deploy/`, `docs/`, `specs/`, `images/`)
- [x] `deploy/docker-compose.yml` for local Postgres 16
- [x] `backend/` FastAPI app factory, settings, SQLAlchemy async engine, Alembic setup, `GET /api/health`, `GET /api/events/stream` SSE heartbeat, `GET /api/workspace` seeded summary
- [x] `agents/` `susunai_agents` workspace package linked to `backend` + OpenAI Agents SDK boundary test
- [x] `frontend/` React 19 + TS + Vite + self-hosted Manrope/Inter/JetBrains Mono + `tokens.css` + brand SVG logos + full 6-section sidebar shell + `+ Add something` modal trigger + `Ask Susun AI ⌘J` pill
- [x] Offline tests & builds pass (`backend pytest`, `agents pytest`, `frontend lint & build`)

---

## Slice 1 — Capture, Collector Agent, Approvals & Audit/Policy *(Done)*
**Goal:** Drop a receipt/invoice/DuitNow slip/text/voice note → Collector extracts fields → 6-rule Policy Gate classifies Green/Amber/Red → review/edit/approve in **Approvals** → inspect full step timeline in **Audit & Policy**.

- [x] **Schema:** Migration `0001_core_intake` (`documents`, `transactions`, `approvals`, `policy_rules`, `workspace_settings`, `audit_events` with append-only trigger) + idempotent Kopi & Co seed (`backend.seed`, `POST /api/demo/reset`).
- [x] **Backend:**
  - `POST /api/capture/file` (JPEG/PNG/WebP/PDF, magic-byte check, SHA-256 dedupe), `POST /api/capture/text`, `POST /api/capture/voice`
  - `GET /api/documents/{id}/file`
  - `GET /api/approvals?tab=&q=`, `POST /api/approvals/{id}/decide` (`approve | edit_approve | pick_amount | reject | override`), `POST /api/approvals/batch-approve`
  - `GET /api/policy/rules` (+ last-month simulation), `PUT /api/policy/rules/{id}`, `PUT /api/workspace/settings`
  - `GET /api/audit`, `GET /api/audit/{record_code}`
- [x] **Agent:** `CollectorAgent` (`openai`: Agents SDK structured multimodal extraction + audio transcription; `fake`: deterministic offline extraction) → duplicate check → DB-driven `evaluate_policy`.
- [x] **UI:** **Approvals** (tabs, grouped rows, batch approve, inspector drawer with amount picker / edit / override / reject / document preview), **Audit & Policy** (record list, timeline + extraction table; editable rule cards, simulation, safety buffer), working **`+ Add something`** (files, text, voice record/upload).
- [x] **E2E Check:** Upload `samples/` (clean receipt, faded receipt, duplicate invoice) → Green auto-posts, Amber queues, Red blocks, Audit trail shows every step (verified in Chrome).

---

## Slice 2 — Bank CSV Import, 3-Way Match & Auditor Agent *(Done)*
**Goal:** Upload a bank statement CSV → Auditor matches lines to quotations & invoices (`Quotation ↔ Invoice ↔ Bank slip`), flags price jumps & duplicates → inspect in **Ledger & Proof check** + export CSV/ZIP.

- [x] **Schema:** Migration `0002_bank_matching` (`bank_lines` with a re-import fingerprint, `proof_links`). Seed extended: Ayam Segar `PO-118` / `INV-552` (+18%, RM 220 gap → Blocked), clean quote→invoice→bank matches, bank-only lines, one unmatched RM 1,250 outflow, bank lines for the Slice 1 items.
- [x] **Backend:**
  - `POST /api/bank/import` (Malaysian CSV parser: day-first dates, DR/CR / signed / parentheses, `RM` + commas, DuitNow refs, balance; bad files rejected with clear messages; re-import never duplicates)
  - `GET /api/transactions?filter=&month=&q=`, `GET /api/transactions/{id}` (3 proof cards, variance table, AI note)
  - `POST /api/transactions/{id}/request-credit-note` (queues an **Amber** approval with an editable draft — sends nothing), `POST /api/transactions/{id}/accept-price`
  - `GET /api/export/ledger?month=&format=csv|zip`
- [x] **Agent:** `AuditorAgent` — deterministic reference → amount ± date → name matching; `fake` reasoner (fuzzy + split, offline) or `openai` reasoner (Agents SDK structured output, validated, falls back to exact rules); variance feeds `three_way_diff_sen` / `unit_price_variance_pct` into the Policy Gate (rule #2 fires before rule #5). Collector captures trigger it.
- [x] **UI:** **Ledger** (month picker, `All` / `All proof found`, proof dots, **Proof check** drawer, Export, "Upload bank statement (CSV)" also under **+ Add something**); Approvals drawer edits the credit-note draft.
- [x] **E2E Check:** Upload `samples/maybank-statement-nov-2026.csv` → open Ayam Segar's Proof check (+18%, RM 220) → `Ask for RM 220 credit note` → Amber draft in Approvals + steps on the same record in the Audit trail (verified in Chrome).

## Slice 3 — Chaser Agent, Telegram Bot & Mission Control Live Feed *(Done)*
**Goal:** Close loops autonomously across Telegram & Email drafts with live SSE streaming on Mission Control.

- [x] **Schema:** Migration `0003_follow_ups` (`follow_ups` + FK `approvals.follow_up_id`). Seed: 4 overdue customer invoices (RM 9,850 — Cafe Bunga 32 days late with a disputed item, Kedai Maju `INV-1042` waiting for your OK, Apex Trading, Restoran Selera in BM), 5 paid this month (RM 6,200), the Lim Chong Hardware RM 1,250 missing-receipt nudge to Aisyah on Telegram, the Ayam Segar RM 220 credit-note dispute — all with conversation history written through the real services.
- [x] **Backend:**
  - `GET /api/follow-ups?tab=ar_overdue|missing_receipt|supplier_dispute`, `GET /api/follow-ups/{id}`, `POST …/approve-send` (8s Undo via `send_after`), `POST …/undo-send`, `POST …/nudge`, `POST …/mark-paid`
  - `backend/channels/telegram_poll.py` (long-polling) + `telegram_bot.py` (photos/PDFs/voice → Orchestrator, inline Approve / Not now / Undo, unknown chats refused) + `dispatcher.py` (in-process send loop, no job queue). `TELEGRAM_PROVIDER=fake` is an in-memory bot with `/api/telegram/simulate/*`.
  - `GET /api/dashboard/summary`, `GET /api/dashboard/activity`, `chaser.*` / `telegram.*` SSE events. Email is never sent in v1: it is recorded in the conversation (outbox) + Audit trail.
- [x] **Agents:** `ChaserAgent` (EN/BM templates with escalation by attempt + payment habit; `openai` drafter with verified template fallback; every message an Amber `send_reminder` approval, never automatic even with rule #4 off; idempotent) + `Orchestrator` running `Collector → Auditor → Chaser` for web and Telegram captures.
- [x] **UI:** **Follow-ups** (3 tabs, aging bar, grouped rows, drawer with habit / timeline / editable draft / attachments, dark `Undo · 8s` toast, empty state) + **Mission Control** (`Overview` KPIs + Needs you deep links, calm Heads-up placeholder until Slice 4, live `Agent activity`). Sidebar Follow-ups badge.
- [x] **E2E Check:** approve Kedai Maju → Undo toast → sent → "Susun AI is handling it"; undo Cafe Bunga inside 8s; simulated Telegram receipt from Aisyah → SA-0428 merged into SA-0430, Agent activity + Ledger update live (verified in headless Chrome).

---

## Slice 4 — Treasury Sentinel & Cash Runway Simulator *(Done)*
**Goal:** Forecast 14/30/60-day cash runway against commitments and turn cash dips into 1-click Chaser actions.

- [x] **Schema:** Migration `0004_treasury` (`commitments`: name, direction, amount_sen, due_day 1–31 (29–31 = month end), category, note). Seed (`seed_treasury.py`): Payroll RM 28,000 (9 staff, 4th), Shop rent RM 6,500 (1st), EPF / SOCSO RM 4,180 (15th) + the Sentinel's morning check (one "Heads up" in Agent activity).
- [x] **Backend:** `services/treasury.py` (deterministic integer-sen forecast: bank running balance + invoices marked paid since the statement, trailing-average daily sales (projected), habit-weighted customer invoices (due + avg days late; already later than usual = not counted), unpaid supplier bills (7-day terms if no due date), commitments; lowest point, shortfall, cause, smallest set of fixes).
  - `GET /api/treasury/runway?days=14|30|60&include_fixes=3,4`, `POST /api/treasury/send-gap-reminders` (Chaser nudge/approve-send → Amber → 8s Undo), `GET/POST/PUT/DELETE /api/commitments` (validated + audited), `heads_up` in `GET /api/dashboard/summary`, `treasury.*` SSE events.
- [x] **Agent:** `TreasurySentinel` (`fake` template / `openai` explanation + chase ranking, verified against the computed amounts and refs, cached, never blocks the screen), idempotent Heads up / All clear (once per dip), run by the Orchestrator after captures, bank imports and the periodic scan.
- [x] **UI:** **Treasury** (14/30/60 toggle, 4 KPIs, SVG stacked bar chart with buffer line, Today column, commitment markers, amber dips, green "with fixes", daily table, Expected in / Going out, Close the gap list + Send both reminders, commitments editor) + **Mission Control** blue Heads up hero (shortfall / reminders sent / all clear).
- [x] **E2E Check:** Lowest point RM 24,628.56 (amber, 4 Dec after payroll) → select Kedai Maju + Apex Trading → RM 31,928.56 above buffer ✓ → `Send both reminders` → Undo toast → logged in the email outbox → Mission Control shows "Reminders went to…" → mark Kedai Maju paid → forecast updates live (verified in headless Chrome, openai mode).

---

## Slice 5 — Realtime Voice CFO & Demo Scenario Injector *(Done)*
**Goal:** Live hands-free English/BM/Manglish Voice CFO over WebRTC + 1-click Demo Injector for bulletproof demos.

**Voice API choice (checked against developers.openai.com, Dec 2026):** the **Realtime API (GA)** speech-to-speech model `gpt-realtime-2.1`, over browser **WebRTC with a short-lived client secret**. The backend mints a 60-second `ek_…` secret at `POST /v1/realtime/client_secrets` (the whole session — instructions, tools, voice, transcription — is baked into it); the browser posts its SDP offer to `/v1/realtime/calls` with that secret and exchanges audio directly with OpenAI. The old `gpt-4o-realtime-preview` / `OPENAI_REALTIME_MODEL` beta setting is gone (pinned: `OPENAI_VOICE_MODEL=gpt-realtime-2.1`; `gpt-realtime-2.1-mini` is a one-line switch, ~3× cheaper). **Not chosen:** `v1/live/sessions` (GPT-Live) is a separate full-duplex product whose *session is created by our server* (it receives the browser's SDP, so our server sits in the audio-setup path and holds the API key per call) and which delegates reasoning to a second backend model; `gpt-realtime-2.1` doesn't support that endpoint. Our tools are plain function calls we already own, so Realtime function calling is the simpler, cheaper fit.

- [x] **Schema:** none — a voice session is the run of `audit_events` sharing its `session_id` (`details.kind`: `voice_session`, `voice_line`, `voice_tool`, `voice_confirmation`, `voice_decision`, `voice_session_end`); transcripts live in `details`/`summary`, not a new table. Transcript lines are hidden from Agent activity (read them at `GET /api/voice/session/{id}`).
- [x] **Backend:**
  - `POST /api/voice/session` (ephemeral secret + instructions + tool defs; `fake` mode = deterministic simulated session, no credential), `POST /api/voice/session/{id}/end` (duration, token usage, estimated cost), `GET /api/voice/session/{id}`
  - `POST /api/voice/tools/{tool}`: `get_summary`, `get_cash_runway`, `list_approvals`, `approve_and_send`, `send_gap_reminders`, `stage_chaser_reminder`, `log_cash_expense` (each change tool only **prepares a confirmation card**), plus `confirm_action`, `cancel_action`, `undo_last_send`
  - `POST /api/voice/confirmations/{id}` (a click on Approve & send / Not now), `POST /api/voice/transcript` (audited; any RM amount the Voice CFO says that no tool gave it is flagged amber), `POST /api/voice/turn` (typed turn through the offline brain)
  - `GET /api/demo/scenarios`, `POST /api/demo/inject/{faded_receipt|duplicate_invoice|customer_payment|bank_statement}` (idempotent via an audit marker; real Orchestrator pipeline), `POST /api/demo/reset`
  - Guardrails in code, not prompts: a spoken "yes" only counts if it is the owner's **latest** transcript line, said **after** the card, and is a short explicit yes (EN / BM / Manglish — "approve the reminder to Kedai Maju" is not a yes); cards expire after 3 min, are replaced by newer ones, and run once (advisory lock); red items and pick-the-amount items are refused by voice; reminders go Chaser → Amber approval (`decided_via="voice"`) → 8 s Undo ("undo" works by voice); cash expenses go through `Orchestrator.capture_text` so the Policy Gate applies.
- [x] **Agent:** `susunai_agents/voice_cfo.py` — EN/BM/Manglish instructions ("never state a number a tool didn't give you"), tool registry, session config for `gpt-realtime-2.1`, cost estimate, and `FakeVoiceCFO` (typed/transcribed sentence → tool calls). Chaser gained `preview()` / `nudge(prepared=…)` so the card shows exactly the text that is saved.
- [x] **UI:** `Ask Susun AI ⌘J` → floating **Voice CFO** card (WebRTC mic + remote audio, live timer, waveform from mic/remote level, transcript, inline confirmation card with *Approve & send / Not now / or just say "yes, send it"*, mute, hang up, typing fallback, "Listening… ● LIVE" pill) over any screen; Undo toast and screens update live; subtle top-bar **Demo** injector with Reset.
- [x] **E2E Check (headless Chrome, `MODEL_PROVIDER=openai`, real `gpt-realtime-2.1` session with synthesized speech as the microphone):** *"What's our cash situation before payroll, and approve the reminder to Kedai Maju?"* → answered from the forecast (RM 53,643.40 → lowest RM 24,628.56, RM 5,371.44 short, RM 31,928.56 if Kedai Maju + Apex pay) → card → *"Yes, send it."* → Undo toast → Follow-ups / Approvals update → Audit trail SA-0387 shows **"You approved it by voice"**. Also verified in fake mode (typed), mic-denied fallback, and each injector scenario.
- **Local-v1 caveat:** these endpoints have no authentication (like the rest of v1). Anyone who can reach `:8000` could mint voice sessions on your OpenAI key and approve messages — keep it on localhost.
- **Cost (measured):** a 32 s session with ~20 s of spoken answers cost ≈ US$0.077 (≈ US$0.14 per minute of this chatty usage; list prices $32 / $64 per 1M audio in / out tokens). Most of the text input is cached instructions + tool definitions.
- [x] **GPT-Live option (`VOICE_PROVIDER=live`, Dec 2026):** `gpt-live-1.1` (full duplex) only talks and delegates every question about the books to a Responses backend (`OPENAI_LIVE_BACKEND_MODEL=gpt-6-luna`, reasoning `low`) that has the same tools and rules. The browser posts its SDP offer to `POST /api/voice/session/{id}/connect`; our backend creates the call at `POST /v1/live/sessions` (no browser credential; the data channel may not send `session.update`). Captions arrive as fragments and are grouped into lines in `voiceLive.ts`. A short spoken yes / not now / undo is run by the app from the owner's own words (`control_intent` from `/api/voice/transcript`), because the voice model sometimes says "sending that now" without handing the yes over. The server re-checks every yes. The Voice CFO's lines are also checked for "sent / done" claims when nothing ran (`unconfirmed_claim`); on GPT-Live these get a spoken correction. Realtime stays the default.
  - **E2E (headless Chrome, real GPT-Live, synthetic speech):** cash question → forecast answer; "approve the reminder to Kedai Maju" → card; "yes, send it" → `You said yes` + Undo (≈4 s); "undo" → undone (≈3 s); a typed question was delegated too. Connect took 1.5–3.8 s. 44–56 s sessions cost US$0.037–0.047 (US$0.05/min of voice + backend tokens, mostly cached).

---

## Slice 6 — Company Brain: Knowledge Base, Memory, Learning Loop & Graph Orchestration *(6a–6c done · 6d planned)*
**Goal:** Susun AI knows the company and improves with every owner decision — full spec in [`06-company-brain.md`](06-company-brain.md).

- [x] **6a Memory + Learner:** pgvector, `memories` / `memory_evidence`, deterministic Learner over human `audit_events`, `ContextBuilder`, Collector/Chaser apply memories, **Knowledge** screen (What Susun AI knows). Memory never makes the Policy Gate greener. Verified in headless Chrome (fake mode): seeded Econsave lesson (1 of 2) → edit the faded Econsave receipt's category → "Susun AI learned…" toast → `econsave-receipt-dec.pdf` auto-posts under *Kopi ingredients* with a "Susun AI remembered" callout → Knowledge shows both decisions → Teach a fact → Forget.
- [x] **6b Company Knowledge Base:** `kb_documents` / `kb_chunks` (migration `0008_knowledge`), heading-aware chunking, hybrid search (vector + `ts_rank` + coverage, RRF), uploads (.md / .txt / text-layer PDF; scans refused), company profile, citations in the Auditor note, credit-note request and Chaser notes, grounded verifiers, Voice CFO `search_company_knowledge` + `remember_fact` (confirmation card), **Knowledge → Company knowledge / Ask** tabs, source pill on Voice answers. Verified in headless Chrome (fake mode): Ayam Segar terms answered with source → "Remember that Kedai Maju pays on the 15th" → yes → Active memory + "You confirmed it by voice" → edit the Ayam Segar price → next credit-note draft quotes the new terms. OpenAI mode verified too (Realtime + gpt-6-luna + text-embedding-3-small): live verifier rejections 2/112 Chaser drafts, 0/10 Auditor notes. Source pills in the Approvals / Proof check drawers and on iOS.
- [x] **6c LangGraph Finance Controller:** capture graph (`collect → route → audit → chase → treasury`) + follow-up graph (`draft → gate → wait_for_owner ⏸ → schedule_send | pause`) with `interrupt()` for the owner's OK, checkpointed by `AsyncPostgresSaver` (tables created at startup). `approvals.decide` (app, Telegram, voice) resumes the thread; Undo re-opens it. `ORCHESTRATOR_ENGINE=langgraph|python`: the parity gate (orchestrator, Chaser, Telegram, voice, demo-inject, mail, treasury tests on both engines) passed, so the default is now `langgraph`. `GET /api/agents/graph` (Mermaid + nodes/edges) and Mission Control's **How Susun AI works** panel with the running node lit from `agent.step` SSE. Verified in headless Chrome (fake mode, 28 checks): Telegram receipt → SA-0428, Kedai Maju approve → Undo → sent, voice "yes, send it", and a pending approval resumed from its Postgres checkpoint after a backend restart.
- [ ] **6d (optional) Policy suggestions:** Learner proposes threshold changes as Amber approvals — never applies them itself.

---

## Slice 7 — iOS Companion (SwiftUI + Liquid Glass) *(7a done)*
**Goal:** the owner supervises the agent team from a phone: briefing, approvals with evidence, cash runway, live activity / audit trail, Kira by voice, capture.

- [x] **7a:** `ios/` app (iOS 26 target, iOS 27 chrome gated): Today, Approvals (why-before-button detail sheet, pick amount, draft edit, override with reason), Cash (Swift Charts runway, close-the-gap reminders), Activity (SSE live feed + record timeline), Kira (on-device speech → `/voice/turn`, confirmation cards), Capture (camera / photos / files / text → pipeline result), agent strip accessory with 8 s Undo. Project skills `susunai-ios` + `liquid-glass`. Glass linter clean; 17 offline tests; checked against the live backend in the iOS simulator.
- [ ] **7b:** Realtime voice over WebRTC on iOS, push via APNs (needs a paid team), Follow-ups and Ledger screens.
