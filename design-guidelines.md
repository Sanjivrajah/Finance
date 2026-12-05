# Susun AI design guidelines

Susun AI helps business owners track what needs their attention, what customers owe, and what the finance team handled. The interface should feel calm, precise, and traceable. Start with the reusable logo and sidebar. The destination notes below define where future screens and actions belong.

## Design references

- The [logo reference](.agents/skills/susunai-web/assets/logo-reference.png) defines the logo and its light and dark variants.
- The [V2 + V3 component kit](.agents/skills/susunai-web/assets/component-kit-v2-v3.png) defines the visual treatment for the app shell and components. The **App shell** illustration at the bottom shows the current sidebar order, labels, and badges.

## Logo

- Use the three stacked white layers from `Logo Row.png` on a Royal blue rounded tile. Keep the layer shapes, spacing, and tile corners from that artwork.
- Pair the mark with the **Susun AI** wordmark. Use Ink on light surfaces and Paper on dark surfaces. The tile stays Royal blue in both versions.
- Keep the mark at least 24 px wide. The collapsed sidebar can show the mark alone, with **Susun AI home** as the accessible name for its link.
- Use `Logo Row.png` as the source of truth for the mark and its colors. It shows the finished logo in both variants.

## Color and typography

| Color | Hex | Use |
| --- | --- | --- |
| Royal | `#1B6FD0` | Logo tile, primary actions, and selection controls |
| Royal Deep | `#0A3D91` | Blue count badge labels |
| Sky Mist | `#E6F7FC` | Pale blue highlights and badge backgrounds |
| Ink | `#0E1020` | Primary text and selected tab underline |
| Ink 2 | `#171A30` | Secondary dark brand surfaces |
| Paper | `#FFFFFF` | Cards, controls, and reverse wordmark text |
| Soft | `#F2F8FC` | Quiet backgrounds and source tiles |
| Line | `#E2E8F2` | Borders and dividers |
| Muted | `#5B5F73` | Secondary text |
| Sky | `#05B3E4` | Cyan highlights |
| Pending | `#E8930C` | Items awaiting review |
| Flagged | `#E2483D` | Items held or flagged |

Use Manrope for headings and Inter for controls, body text, and data. Use lighter weights for app titles and large balances, as shown in V2. Reserve semibold for active navigation, selected labels, and amounts that need emphasis. The original brand sheet’s 64 px display, 44 px section heading, and 22 px subheading sizes are reference sizes for brand layouts.

Keep app surfaces neutral, with fine borders and muted secondary text. Use one Royal blue primary action per view. In status chips and table groups, show policy tier color as a small dot next to a text label. In V3 summary cards and attention rows, a pale icon tile or thin edge marker can carry the same color alongside a descriptive label.

| Policy tier | Color | Meaning |
| --- | --- | --- |
| Auto | Teal-green | Susun AI handled the item |
| Ask | Amber | The item is waiting for the user |
| Block | Coral red | Susun AI held the item and recorded why |

## Sidebar

Place the finished logo from `Logo Row.png` and the collapse control at the top. Group the workspace selector, search, and notifications above the main navigation. Anchor the live-agent card, Settings, and the signed-in profile at the bottom, in that order.

Use a pale neutral sidebar and a white rounded row with blue text and icon for the current destination. Use compact pale blue count badges for **Approvals** and **Follow-ups**. The mockup shows sample counts of 7 and 2. In the collapsed sidebar, keep the destination icons, accessible labels, and both counts available. Give keyboard focus a visible outline.

| Destination | Lucide icon | Page scope |
| --- | --- | --- |
| Overview | `layout-dashboard` | Main dashboard in a single view. |
| Approvals | `circle-check` | Pending approvals and all approval actions. |
| Inbox | `mail` | Incoming items. |
| Invoice Design | `file` | Invoice template layouts and customer drafts. The Finance preview keeps changes in the current tab. |
| Follow-ups | `send` | Tabs for **Owed to you** and **Insights**. |
| Records | `file-text` | Finance records, including a **Missing receipts** view. |
| Cashflow | `wallet` | Cash and balances. |
| Audit & History | `history` | Audit trail with one row per event. |
| Knowledge | `sparkles` | Knowledge workspace. |

Use `settings` for the **Settings** footer link. The bordered live-agent card above it shows a live count beside a green dot, a row of compact agent icons, and a short line naming the monitored sources.

### Where items move

- Merge the former **Agent activity** list into **Audit & History**. Show the audit trail there with one row per event.
- Move policy rules to **Settings › Rules**. Settings tabs are **Business**, **Bank accounts**, **Categories**, **Rules**, **Team**, and **Channels**, in that order.
- Move **Missing receipts** from Follow-ups to **Records › Missing receipts**.
- Remove **Suppliers & tax** from Follow-ups for now. A Close page is outside the current plan.
- Replace the Follow-ups **Needs your OK** group with a row-level link to Approvals. Use the link text “In Approvals · waiting for your OK ›”.

## Component reference

| Component | Design guidance |
| --- | --- |
| Buttons | Royal fill for the primary action, a Line border for secondary actions, and a plain text or icon action for utilities such as **Export**. |
| Status chips | Use outlined chips with neutral text. Pair a small colored dot with a label such as **Auto-posted**, **Needs approval**, or **Blocked**. |
| Count badges and avatars | Use compact pale blue count badges for Approvals and Follow-ups, and neutral initials tiles for records. |
| Tabs | Use muted labels for inactive tabs and an Ink underline under the current tab. |
| Balance summary | Stack a short label, a prominent amount, and muted account context. |
| Source tiles | Use a compact icon tile on Soft to identify where a record came from. |
| Page header | Place the page title and optional section label on the left. Align the primary action and any secondary action on the right. Any **Policy rules** shortcut opens **Settings › Rules**. |
| Toolbar | Place search, date range, and filters together. Align table utilities such as sort, columns, and export on the right. |
| Tables | Use a muted header, fine row dividers, and right-aligned amounts. Group rows under labeled headers with counts when needed. For bulk actions, pair checkboxes with a subtle selection tint and show the selected count in the action label. |
| Record rows | Keep the source, status, and amount visible together. Include the source or category and date beneath the record name when available. |
| Audit rows | Use one row per event. Show the timestamp, event name, and enough record context to identify the event. |
| Detail drawers | Put the record title and close control in the header. Keep content in the body and, when the flow has actions, place them in a separate footer. Approval actions in drawers belong to Approvals. |
| Onboarding popovers | Use a short heading and explanation, a step indicator, and **Back** and **Next** controls. |

## V3 component additions

| Component | Design guidance |
| --- | --- |
| Tinted icon tiles | Use a rounded square with a pale tint and a matching line icon. The kit shows blue for cash, teal for handled or verified work, amber for reminders, and coral for blocked or flagged work. |
| Agent avatars and tags | Use a circular avatar with the agent’s color and a white icon. Use a pale tag with the agent’s name where identity needs to appear inline. |
| Stat cards | Use a neutral card with a fine border. A cash card stacks a tile, label, prominent amount, and account or date context. A compact summary card pairs a tile with a short outcome and one supporting number or detail. |
| Attention rows | Use a bordered card for a standalone item or a compact row with a divider in a list. Show the issue and its supporting evidence together. Keep the agent, amount, and next action visible where relevant. If approval is required, the action opens Approvals. |

### Agent colors

| Agent | Hex |
| --- | --- |
| Kira | `#1B6FD0` |
| Collector | `#0FA57E` |
| Auditor | `#5856D6` |
| Chaser | `#E8930C` |
| Treasury | `#0A3D91` |
| You | `#0E1020` |

Agent colors identify who handled an item. Pair each color with the agent name or an accessible label. Use the separate policy tier label to communicate what happened to the item.

### Ask Susun AI island

Use the same rounded, outlined pill with the Susun avatar across states. The kit shows three states.

| State | Content |
| --- | --- |
| Ready | **Ask Susun AI** with the `⌘J` shortcut hint. |
| Working | A short description of the current task, such as “Checking 214 entries…” |
| Result | A specific outcome, such as “Reminder sent”, with **Undo** when the action can be reversed. |
