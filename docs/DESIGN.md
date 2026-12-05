# Design System & UI Screen Reference — let jer

> **Visual Reference:** The original screen mockups live in `images/` as historical layout references. Current product names and artwork follow [the let jer design guidelines](../design-guidelines.md). Always match their calm, spacious, high-trust aesthetic.
>
> **V2 look (Dec 2026):** the screens were restyled to match the the original `ui/hans-ui-2` redesign (PR #10): Sky-tinted sidebar with search + bell + Settings, Kira mascot on the `Ask Jer` pill, grey canvas with white cards for Mission Control & Treasury, flush white list screens, underline tabs with a Royal underline, dot + words statuses, Inter tabular amounts. His `sa-*` classes live in `frontend/src/styles/app-shell.css` / `app-views.css` (trimmed to what we use); our per-screen overrides live in `frontend/src/screens/<screen>.css`.

---

## 1. Design Principles
- **Calm, precise, traceable:** Money is stressful, so the interface shouldn't be. Generous whitespace, subtle 1px borders, plain-English explanations (*"Your finance team handled 112 things overnight. Only 3 need you."*).
- **Light theme only:** Do not follow OS dark mode.
- **Direction D (TNG-inspired Malaysian fintech):** Royal Blue (`#1B6FD0`) primary accent with Sky Mist (`#E6F7FC`) highlights, deep Ink (`#0E1020`) primary text & dark CTAs, semantic Green / Amber / Red status indicators.
- **Zero hard-coded colors:** Always reference CSS variables from `frontend/src/styles/tokens.css`.
- **Financial typography:** RM amounts use Inter with `font-variant-numeric: tabular-nums` (class `.mono-num`, weight 600). Record IDs (`SA-0412`), audit step IDs and other machine IDs use `--font-mono` (`JetBrains Mono`, class `.mono-id`).

---

## 2. Brand Assets & Tokens

- Use the [paper handoff mark](../frontend/src/assets/logo/let-jer-mark.svg) for the logo and favicon. Use the standalone wordmark on [light](../frontend/src/assets/logo/let-jer-lockup.svg) or [dark](../frontend/src/assets/logo/let-jer-lockup-reverse.svg) surfaces. Pair the mark with the **let jer** wordmark as specified in the [web design guidelines](../design-guidelines.md).
- **Fonts (self-hosted via `@fontsource`):**
  - Headings / Display: `Manrope` (700)
  - Body / UI: `Inter` (400 / 500 / 600)
  - Body / UI also covers RM amounts (Inter 600 + tabular-nums); weights 400 / 500 / 600 / 700
  - Record IDs / audit IDs / keyboard hints: `JetBrains Mono` (400 / 500 / 600)

| Token | Hex | Usage |
| :--- | :--- | :--- |
| `--color-accent` | `#1B6FD0` | Primary buttons, active badges, hero card gradient start |
| `--color-accent-dark` | `#0A3D91` | Hover states, hero card gradient end, confirmed cash bars |
| `--color-accent-soft` | `#E6F7FC` | Soft blue tiles, badges, selected states |
| `--color-accent-bright` | `#05B3E4` | Highlights, projected bars |
| `--color-ink` | `#0E1020` | Primary text, dark primary CTA (`+ Add something`, `Ask Jer ⌘J`) |
| `--color-ink-2` | `#171A30` | Dark toast & dark surfaces |
| `--color-bg` | `#FFFFFF` | Card surface & flush list screens |
| `--color-soft` | `#F2F8FC` | Sidebar & light tinted panels, monogram tiles, open row |
| `--color-surface-2` | `#F6F7F9` | Grey page canvas (Mission Control, Treasury), hover, neutral panels |
| `--color-line` | `#E2E8F2` | 1px borders & dividers |
| `--color-line-2` | `#ECEFF3` | Hairline row dividers |
| `--color-muted` | `#5B5F73` | Secondary text & subtitles |
| `--color-muted-2` | `#8C93A1` | Table headers, counts, tertiary labels |
| `--color-tier-auto` (`--color-success`) | `#0FA57E` | Automatic / Verified / Positive inflows / With fixes — dots & fills (`-text` `#0B6E58`, `-soft` `#E2F6F1`) |
| `--color-tier-ask` (`--color-warning`) | `#E8930C` | Needs approval / Buffer line / Caution — dots & fills (`-text` `#8A5806`, `-soft` `#FFF3DD`) |
| `--color-tier-block` (`--color-danger`) | `#E2483D` | Blocked / Duplicate / Mismatch / Overdue >30d — dots & fills (`-text` `#A3271E`, `-soft` `#FDECEA`) |

Use the base tier colour for dots, bars and borders, the `-text` variant for words, and `-soft` for tinted backgrounds.

---

## 3. Screen-by-Screen Reference (`images/`)

Note: `Compliance & Close` and LHDN/TIN rows are intentionally omitted in v1 (see `docs/PLAN.md` §1).

| File | Screen | Key UI Elements |
| :--- | :--- | :--- |
| `images/05 · Mission Control.png` | **Overview** | Greeting (`Selamat pagi, Chuan Zhe.`), `Overview` / `Agent activity` tabs, `+ Add something` CTA, Blue gradient **Heads up** cash buffer hero card, `Handled for you` (89%) + `Owed to you` KPIs, `Needs you` action list, `Ask Jer ⌘J` pill |
| `images/07 · Approvals.png` | **Approvals** | Tabs (`All / Needs approval / Blocked / Auto-posted`), batch `Approve N selected`, grouped rows (`Blocked`, `Needs approval`, `Auto-posted today`), right slide-over inspector with confidence, AI note, source doc preview, editable draft/fields, `Ask staff` + `Approve & send` |
| `images/08 · Follow-ups.png` | **Follow-ups** | Tabs (`Customers owe you / Missing receipts / Supplier disputes`), aging bar, grouped rows (`Over a month late / Needs your OK / let jer is handling it`), right slide-over with payment habit, conversation timeline, editable reminder draft + attachments |
| `images/09 · Follow-ups · after approve.png` | **Follow-ups (After Approve)** | Empty-state `All clear. Nothing waiting for you.` under `Needs your OK`, item highlighted green under `let jer is handling it`, bottom dark toast with `Undo · 8s` |
| `images/10 · Treasury.png` | **Cashflow** | `14 / 30 / 60 days` toggle, 4 KPI cards (`Cash today / Lowest point / Safety buffer / With selected fixes`), stacked daily bar chart (`Confirmed / Projected / With fixes / Buffer line`) with commitment markers (`Rent`, `Payroll`, `EPF/SOCSO`), Expected In vs Going Out breakdown |
| `images/11 · Ledger & proof check.png` | **Records** | `All / All proof found` filter, `Export` button, source-icon rows with Proof dot & tabular RM amount, right slide-over **Proof check** with 3 side-by-side cards (`Quotation ↔ Invoice ↔ Bank slip`), variance table, AI note, `Ask for credit note / Accept new price / Open file` |
| `images/13 · Audit trail.png` | **Audit & History → Audit trail** | Left record list (`SA-0412`, steps count, filters), right detail with `Can't be edited` badge, `Export trail`, horizontal agent pipeline breadcrumb, vertical timestamped timeline with expandable extraction table |
| `images/14 · Policy rules.png` | **Audit & History → Policy rules** | Top-to-bottom editable rule cards grouped by `Held back / Waits for you / Automatic`, toggle switches, right sidebar with *"If these rules ran last month"* simulation bar, editable `Cash Safety Buffer (RM 30,000)`, locked Enterprise teaser |
| `images/15 · Voice CFO · live.png` | **Voice CFO (Overlay)** | *Updated Dec 2026:* centered at the bottom of the workspace (re-centers beside an open drawer). Three states: **Talk to Kira dock** (Kira follows the cursor with her eyes, blinks, and shows the latest agent event) → **two-zone stage** (dark left panel with Kira and an audio-reactive canvas ring, which spins while tools run and turns green on confirm; right panel shows the newest line large, compact earlier turns, and tool pills) with a full-width inline approval card (`Approve & send` / `Not now` / `or just say "yes, send it"`), waveform, type / mute / hang-up → **minimized live capsule** (browse while Kira keeps listening; a new pending card reopens the stage). Toasts move to top-center while the stage is open. |
