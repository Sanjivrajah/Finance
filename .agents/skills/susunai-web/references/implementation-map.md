# Implementation map

## Current scaffold

| Path | Owns today | Use in future UI work |
| --- | --- | --- |
| `frontend/src/main.tsx` | React mount and global CSS imports | Import shared tokens and styles once. |
| `frontend/src/App.tsx` | Finance header and the local-service status view | Compose the first branded shell here. Keep the service check reachable until the ticket replaces that entry point. |
| `frontend/src/styles/tokens.css` | Provisional colors and system font | Apply approved brand values here with the first branded slice. Map the existing variables to their visual roles and reuse them where practical. |
| `frontend/src/styles/workspace.css` | Scaffold header, service panel, and global element styling | Scope scaffold styles that would otherwise spill into the new shell. Move shared patterns into a common stylesheet once they have multiple callers. |
| `frontend/vite.config.ts` | Same-origin `/api` proxy to the local backend | Use `/api/*` from the app. Read the backend contract for each feature before choosing data fields. |

The initial Finance scaffold has no feature router, screens directory, component library, or production agent endpoints wired into the UI. Paths and class names from SusunAI2 are useful as design precedent only. Check for subsequent repo changes before introducing equivalent abstractions.

## First UI slice

1. Match the logo, tokens, and typography to the brand reference. Build one reusable logo lockup with mark-only support.
2. Compose the app shell around a content slot. Keep navigation labels, icons, destinations, and badge eligibility together in one list so desktop and collapsed views share the same definitions.
3. Keep the existing service check usable. Wire only destinations requested by the ticket and backed by a view. For a design preview, use synthetic data and keep preview-only behavior out of business handlers.
4. Verify the logo, current destination, two eligible count badges, footer order, and keyboard behavior before moving on to feature screens.

## Screen ownership

Rows list the intended sidebar order. Settings sits below the live-agent card in the footer. Real route identifiers follow the repo's router once it exists.

| Screen | Lucide icon | Owns |
| --- | --- | --- |
| Overview | `layout-dashboard` | One dashboard with cash and attention summaries. Open the underlying records or Approvals from summary rows. |
| Approvals | `circle-check` | Web approval queue, selected-item actions, and evidence-first decision drawers. |
| Inbox | `mail` | Captured receipts, invoices, and messages. Show the source and what each item became. |
| Invoice Design | `file` | Reusable invoice templates, A4 layout preview, and customer drafts. The Finance preview keeps changes in the current tab. |
| Follow-ups | `send` | **Owed to you** and **Insights**. Show customer balances, reminder context, and links to pending approval. |
| Records | `file-text` | Finance records and matching proof, including **Missing receipts**. |
| Cashflow | `wallet` | Cash position, projected balances, and relevant commitments once the slice supports them. |
| Audit & History | `history` | One audit row per event, including former agent activity. Rows link to the underlying item when available. |
| Knowledge | `sparkles` | Company context and reference material. |
| Settings | `settings` | **Business**, **Bank accounts**, **Categories**, **Rules**, **Team**, and **Channels**, in that order. |

A policy shortcut opens **Settings › Rules**. Missing receipts opens under **Records**. Items from Follow-ups that need an owner decision link to **Approvals**. Suppliers & tax and a Close page are outside the current screen plan.

## Feature integration

- Use the current API contract for IDs, counts, policy status, permissions, and audit links. Keep loading, empty, unavailable, and ready states distinct.
- Model a drawer around the record or request ID. When an underlying view refreshes, keep a selection only if it still resolves to a valid item.
- After an approval succeeds, refresh the queue and its badge from backend state. Show errors on the decision view and preserve the owner's context so retrying does not create a second action.
- If the send flow supports an Undo window, use the server's pending-send state and expiry. Keep **Undo** available only while the backend can cancel the send.
- Keep fixtures synthetic and tied to the feature. Preserve the repo's local verification path in `README.md`.
