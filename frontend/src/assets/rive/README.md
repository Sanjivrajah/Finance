# let jer Rive Assets (`src/assets/rive/`)

Drop exported `.riv` files into this folder to automatically replace the built-in vector fallbacks. Vite discovers them at build time via `import.meta.glob`, and `@rive-app/react-canvas` is lazy-loaded only when a `.riv` asset is present.

## Brand Palette (match `src/styles/tokens.css`)
- Royal Blue (`--color-accent`): `#1B6FD0`
- Accent Bright (`--color-accent-bright`): `#05B3E4`
- Accent Dark (`--color-accent-dark`): `#0A3D91`
- Green / Auto (`--color-tier-auto`): `#0FA57E`
- Amber / Ask (`--color-tier-ask`): `#E8930C`
- Red / Block (`--color-tier-block`): `#E2483D`
- Ink (`--color-ink`): `#0E1020`

## Asset & State Machine Contract

| File | State Machine | Inputs |
| :--- | :--- | :--- |
| `kira.riv` | `KiraSM` | `state` (Number: `0=idle, 1=listening, 2=thinking, 3=working, 4=speaking, 5=done`), `gazeX` (Number `-1..1`), `gazeY` (Number `-1..1`), `volume` (Number `0..1`), `muted` (Boolean) |
| `capture-gate.riv` | `CaptureGateSM` | `phase` (Number: `0=idle, 1=hover, 2=scanning, 3=green, 4=amber, 5=red`) |
| `proof-match.riv` | `ProofMatchSM` | `hasQuote` (Boolean), `hasInvoice` (Boolean), `hasBank` (Boolean), `tone` (Number: `0=neutral, 1=green, 2=amber, 3=red`) |
| `all-clear.riv` | `AllClearSM` | `celebrate` (Trigger) |
| `let-jer-loader.riv` | `LoaderSM` | *(auto-plays default looping timeline)* |
| `workforce-dock.riv` | `WorkforceSM` | `activeAgent` (Number: `0=none, 1=collector, 2=auditor, 3=chaser, 4=treasury, 5=voice`), `live` (Boolean) |
| `cash-buffer.riv` | `CashBufferSM` | `ratio` (Number `0..1`), `belowBuffer` (Boolean) |
| `undo-dispatch.riv` | `UndoDispatchSM` | `progress` (Number `0..1`), `cancelled` (Trigger) |
| `audit-seal.riv` | `AuditSealSM` | *(auto-plays seal click on mount/change)* |
| `policy-shield.riv` | `PolicyShieldSM` | `autoPct` (Number `0..100`), `askPct` (Number `0..100`), `blockPct` (Number `0..100`) |
| `handled-ring.riv` | `HandledRingSM` | `percent` (Number `0..100`) |
| `toast-outcome.riv` | `ToastOutcomeSM` | `kind` (Number: `0=none, 1=confetti, 2=rain`), `fire` (Trigger) |
| `nav-icons.riv` | `NavIconSM` | `icon` (Number `0..9`), `active` (Boolean), `click` (Trigger) |
| `voice-orb.riv` | `VoiceOrbSM` | `recording` (Boolean), `busy` (Boolean) |
| `cmd-lens.riv` | `CmdLensSM` | `active` (Boolean), `type` (Trigger) |
| `memory-pulse.riv` | `MemoryPulseSM` | `active` (Boolean) |
