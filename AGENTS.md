# Repository Agent Contract — SusunAI2

This repository is built **feature-by-feature using vertical slices** so every capability is runnable and testable end-to-end (DB → Backend API → AI Agent → React UI) on a laptop before moving to the next slice.

## 1. Read First
Before planning or editing code, read:
- `docs/PLAN.md` — Product goal, 5-agent design, 8-table schema, and Slices 0–5.
- `docs/DESIGN.md` — Visual tokens, typography, logo rules, and screen reference (`images/`).
- `specs/00-slice-roadmap.md` — Current slice status and acceptance criteria.
- `docs/FUTURE-SCALING.md` — What is **intentionally deferred** (do NOT build these in v1 unless explicitly requested).

## 2. Core Engineering Rules

### Vertical Slices, Not Horizontal Waterfalls
- Build **one slice end-to-end** (schema + service + API + agent + UI + tests) and verify it in the browser before starting the next slice.
- **Keep v1 lean:** Do NOT add LHDN/MyInvois tax compliance, RBAC multi-step approval chains, PII crypto-shredding vaults, custom `SKIP LOCKED` job queues, plugin registries, or AWS Terraform until the local vertical slices work. Those live in `docs/FUTURE-SCALING.md`.

### Clean Monorepo Boundaries
- `backend/` owns: FastAPI routes (`/api/*`), SQLAlchemy models & Alembic migrations, domain services (`ledger`, `matcher`, `chaser`, `treasury`), the `PolicyGate` (Green/Amber/Red), `audit_events`, and SSE streaming.
- `agents/` (`susunai_agents`) owns: OpenAI Agents SDK prompts, orchestrator, specialist agents (`collector`, `auditor`, `chaser`, `treasury`, `voice_cfo`), and tool wrappers.
  - `agents` imports `backend` services directly (no plugin registry ceremony).
  - `backend` never imports `susunai_agents` at module import time except at thin dispatch entrypoints (or dependency injection) to avoid circular imports.
  - Note: package import name is `susunai_agents` because the OpenAI Agents SDK owns the module name `agents`.
- `ios/` owns: the SwiftUI companion app (iOS 26+, Liquid Glass) calling `/api/*` only. Design rules: `.agents/skills/susunai-ios/`.
- `frontend/` owns: React 19 + TypeScript + Vite UI calling `/api/*` only (Vite proxies `/api` → `http://localhost:8000`).
  - Always use CSS variables from `frontend/src/styles/tokens.css` — never hard-code random hex colors.
  - Light theme only; RM amounts use Inter with `font-variant-numeric: tabular-nums` (`.mono-num`), record IDs (`SA-0412`) use JetBrains Mono (`.mono-id`).
  - V2 look (from SusunAI1 `ui/hans-ui-2`): shared primitives in `screens/screens.css`, per-screen overrides in `screens/<screen>.css` (imported after it in `App.tsx`), Hans's `sa-*` classes in `styles/app-shell.css` + `styles/app-views.css`.

### Domain Invariants (Non-Negotiable Even in v1)
1. **Money in integer sen:** Store MYR amounts as integer `amount_sen` (never float).
2. **Policy Gate for mutations & external messages:** Agents read freely, but business mutations and external messages pass through `PolicyGate` (`red` = hold & explain, `amber` = wait for owner approval, `green` = auto-post).
3. **Audit trail on every step:** Every capture, agent step, policy decision, and human/voice approval writes an append-only row to `audit_events` and emits an SSE live event.
4. **Offline-testable:** Every agent & external integration (OpenAI, Telegram) must have a deterministic fake/mock mode so `pytest` passes offline with no API keys.

## 3. Verification Gates (Run Before Reporting Done)
Run checks for every touched package before finishing a task:

```bash
# Backend
cd backend && uv run pytest

# Agents
cd agents && uv run pytest

# Frontend
cd frontend && npm run lint && npm run build

# iOS (when ios/ is touched) — load the `susunai-ios` + `liquid-glass` skills first
cd ios && python3 ../.agents/skills/liquid-glass/scripts/check_glass.py SusunAI --target 26.0 \
  && xcodebuild -project SusunAI.xcodeproj -scheme SusunAI -destination 'platform=iOS Simulator,name=iPhone 17' test
```

Never report checks as passing without running them after your final edit.
