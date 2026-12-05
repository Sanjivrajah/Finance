# Layout and components

Use [the component kit](../assets/component-kit-v2-v3.png) for visual details and the root [design guidelines](../../../../design-guidelines.md) for the approved palette and naming. The kit's **App shell** panel is the current navigation reference. The navigation examples higher up illustrate component styling.

## Logo and tokens

- [Mark](../assets/susunai-mark.svg), [light lockup](../assets/susunai-lockup.svg), and [reverse lockup](../assets/susunai-lockup-reverse.svg) are reusable SVG masters from the related SusunAI2 project. Import a copy into the frontend's normal assets directory when a ticket implements the brand. Keep the master paths intact and render the mark at 24 px or larger.
- Use the light lockup on neutral surfaces and the reverse lockup on dark surfaces. Give a linked mark an accessible home label. A decorative mark beside visible brand text can have empty alternative text.
- Use the approved Royal, Ink, Sky Mist, Paper, and Line values in `tokens.css`. Use Manrope for headings and Inter for UI and data. Dark logo support is an asset variant. Any app-wide dark theme needs its own design scope.
- Use one Royal blue action per view. Inactive tabs use muted text. The selected tab uses Ink text and an Ink underline. Status color appears as a dot and label in chips or table groups. A tinted tile or thin edge can carry the same tier in summary cards and attention rows.

## Shell recipe

On desktop, a sidebar around the reference's 232 px width is a starting point. Let narrow widths and text wrapping determine where to collapse it.

| Region | Content and behavior |
| --- | --- |
| Top | Logo link and collapse control, followed by workspace selector, search, and notifications. Show command hints only when wired. |
| Navigation | Current screen's destination order comes from the implementation map. Use a white rounded active row with a blue label and icon. Set `aria-current="page"` on the current link. |
| Counts | Compact pale blue badges are for Approvals and Follow-ups. The kit's 7 and 2 are examples. Read counts from the active workspace, keep both available in collapsed mode, and give them an accessible description. |
| Footer | Live-agent card, Settings, signed-in profile. The card shows a live count with a dot, compact icons, and the monitored sources. Use actual availability or label demo values as sample data. |
| Main | Page title, optional supporting copy, one primary action, then filters and content. Add tabs only for distinct views. Keep Overview a single view. |

Give icon-only controls accessible names and tab-focus outlines. In collapsed mode, retain the navigation labels for assistive technology. If a small-screen navigation drawer covers the content, support Escape and restore focus to the control that opened it. Allow sidebars with tall content to scroll independently. Use the sidebar's available width to truncate or wrap long workspace names without shifting controls.

## Cards and rows

| Pattern | Recipe |
| --- | --- |
| Cash stat card | Rounded neutral card with a fine border. Stack a tinted icon tile, quiet label, prominent tabular RM value, and account or date context. |
| Compact stat card | One tinted tile, one outcome, and one useful supporting number. Use a single row of summaries when the content fits, with wrap at narrower widths. |
| Tinted icon tile | About 34–40 px square with rounded corners and a line icon. Use a blue tint for neutral cash information, teal for handled items, amber for waiting items, and coral for held work. |
| Attention row | Show the issue, source or evidence, agent when relevant, amount, and next action. Use a quiet outline for a standalone row or a divider and optional thin tier edge in a list. |
| Audit row | Timestamp, actor, action in plain words, and link to the record. Keep one row per event and distinguish agent identity from outcome. |

Use the agent color table from the root guidelines for avatars and tags. Add the agent's visible name or accessible label and retain the policy status when it conveys a different fact.

## Tables and drawers

- Put search, date range, and relevant filters together. Align table utilities on the opposite side when space allows. A toolbar action should have a name even when displayed as an icon.
- Use a muted header, fine dividers, and right-aligned tabular amounts. Approvals can group rows by status and display the group count. For selectable rows, pair checkboxes with a subtle selection tint and reflect the number selected in the bulk action label. Keep filter changes and selected items consistent.
- Open record details in a shared drawer where the view needs one. Order the content as title and status, summary and key facts, evidence and agent reason, then actions. Show the complete outgoing draft before the approval action when a message will be sent.
- Fit the drawer to the available width on small screens. Give it a clear close control, keyboard dismissal, and focus return. On lists, preserve access to amounts, status, and the primary action when columns wrap or scroll.
- Onboarding popovers have one brief explanation, a step indicator, and navigation controls. Open them as part of the relevant flow.

## Ask Susun AI

Use the outlined pill with the Susun avatar. Reserve enough layout space for it to clear the last row and avoid covering drawer controls.

| State | UI |
| --- | --- |
| Ready | **Ask Susun AI** with the shortcut hint once wired. |
| Working | Specific progress, such as “Checking 214 entries…” |
| Result | The actual outcome. Place **Undo** beside a result when the backend still allows it. |

If the voice slice adds listening or an answer panel, reuse existing primitives and keep its actions consistent with the backend's confirmation rules. Respect reduced-motion preferences.
