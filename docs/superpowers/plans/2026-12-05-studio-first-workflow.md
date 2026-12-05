# Scheduled Tasks Studio implementation plan

Build the first live workflow in the [approved design](../specs/2026-12-05-scheduled-tasks-studio-design.md). Use FastAPI, PostgreSQL, React and the existing approval, audit and SSE services. The backend owns version activation and execution. The client edits the same definition for both authoring paths.

- [x] Persist task, immutable version and run models with Alembic. Implement preview, save, activate, manual and scheduled execution in the Studio service. Exercise restart, missed runs, pinning, concurrent claims and replay in Postgres.
- [x] Implement read-only overdue lookup and conditional drafting as callable operations. Verify one approval per invoice, repeat runs, holds, partial-payment evidence and final dispatch revalidation.
- [x] Add an offline interpreter, validated definition schema, and /api/studio routes. Verify that unsupported instructions and ambiguous schedules cannot accidentally activate work and that preview cannot stage a draft.
- [x] Build both authoring paths in the Studio screen. Connect preview, activation, lifecycle controls, run history, approvals and Mission Control. Verify a complete walkthrough with live transport and synthetic records.
- [x] Run backend, agent and frontend checks, record demo instructions, and open a draft PR. Period net income and independent invoice posting belong to the subsequent monthly workflow in the approved design.
