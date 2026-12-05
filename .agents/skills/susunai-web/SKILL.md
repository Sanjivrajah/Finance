---
name: susunai-web
description: Design, implement, or review the Finance web UI for Malaysian SME owners. Use for React screens, the Susun AI logo and sidebar, financial tables and drawers, approval and evidence flows, the Ask Susun AI island, UX copy, and visual review in frontend/.
---

# Susun AI web

The web app is a Malaysian business owner's finance workspace. Show what needs a decision, what happened to their money, and where the evidence lives.

## Start here

1. Read [design-guidelines.md](../../../design-guidelines.md) for the approved names, brand values, and component rules. Follow the ticket for scope. Finance is the repository's working title. Use the Susun AI lockup when the task calls for the reference branding.
2. Open [the implementation map](references/implementation-map.md) to find Finance's current entry points and the screen or workflow owner. Check the current files and API before assuming a route or interaction exists.
3. Load the references relevant to the change.

| Task | Reference |
| --- | --- |
| Logo, sidebar, page chrome, tabs, or responsive shell | [Layout and components](references/layout-and-components.md) |
| Stat cards, attention rows, tables, drawers, or Ask Susun AI | [Layout and components](references/layout-and-components.md) |
| Page labels, policy statuses, approval copy, or loading, empty, and error states | [Copy and states](references/copy-and-states.md) |
| Browser verification or design review | [Verification](references/verification.md) |

## Build decisions

- Use the revised app shell in [the V2 + V3 kit](assets/component-kit-v2-v3.png). For the mark and lockups, use [the logo reference](assets/logo-reference.png) and the SVG assets listed in the layout reference.
- Build on Finance's React and Vite entry points. Put brand values in `frontend/src/styles/tokens.css` and reuse shared styles. The current scaffold values are provisional. Apply the approved values when the ticket touches the branded UI.
- Keep surfaces neutral and use one Royal blue primary action per view. Pair policy color with a status label and agent color with an agent name.
- Web approvals happen in Approvals. Elsewhere, show the reason and evidence and link to the approval. Keep the backend's policy decision and pending-send state authoritative.
- Carry money as integer sen from the API to the display boundary. Use tabular figures for formatted RM amounts and monospace for visible record IDs.
- Use the repo's frontend lint and build checks for UI changes. Exercise one representative flow with local demo data and use the [verification reference](references/verification.md) to select cases for the components you touched.
