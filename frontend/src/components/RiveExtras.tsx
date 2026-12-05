import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'
import type { SpecialistKey } from './AgentWorkforceDock.tsx'

const AGENT_INDEX: Record<SpecialistKey, number> = {
  collector: 1,
  auditor: 2,
  chaser: 3,
  treasury: 4,
  voice: 5,
}

const AGENTS: { key: SpecialistKey; name: string; cx: number }[] = [
  { key: 'collector', name: 'Collector', cx: 18 },
  { key: 'auditor', name: 'Auditor', cx: 52 },
  { key: 'chaser', name: 'Chaser', cx: 86 },
  { key: 'treasury', name: 'Treasury', cx: 120 },
  { key: 'voice', name: 'Voice CFO', cx: 154 },
]

/**
 * 1. Sidebar 5-Agent Workforce presence bar (`workforce-dock.riv` · `WorkforceSM`).
 * Each specialist wakes up with a subtle pulse when active on SSE or Voice CFO.
 */
export function WorkforcePipsVisual({
  activeKey,
  live,
}: {
  activeKey: SpecialistKey | null
  live: boolean
}) {
  const reduced = useReducedMotion()

  const fallback = (
    <div className="rv-wf-bar" aria-label="Active finance agents">
      <svg width="172" height="28" viewBox="0 0 172 28" fill="none">
        {AGENTS.map((a) => {
          const busy = activeKey === a.key
          const stroke = busy ? 'var(--color-bg)' : live ? 'var(--color-accent)' : 'var(--color-muted-2)'
          return (
            <g key={a.key}>
              <title>{`${a.name}${busy ? ' — working now' : ' — standing by'}`}</title>
              {busy && !reduced && (
                <motion.circle
                  cx={a.cx}
                  cy="14"
                  r="11.5"
                  stroke="var(--color-accent-bright)"
                  strokeWidth="1.5"
                  initial={{ scale: 0.9, opacity: 0.7 }}
                  animate={{ scale: [0.95, 1.24, 0.95], opacity: [0.65, 0, 0.65] }}
                  transition={{ duration: 1.5, repeat: Infinity, ease: 'easeInOut' }}
                  style={{ transformOrigin: `${a.cx}px 14px` }}
                />
              )}
              <motion.rect
                x={a.cx - 11}
                y="3"
                width="22"
                height="22"
                rx="7"
                fill={busy ? 'var(--color-accent)' : 'var(--color-bg)'}
                stroke={busy ? 'var(--color-accent)' : 'var(--color-line)'}
                strokeWidth="1.25"
                animate={reduced ? undefined : { scale: busy ? 1.07 : 1 }}
                transition={{ type: 'spring', stiffness: 360, damping: 24 }}
                style={{ transformOrigin: `${a.cx}px 14px` }}
              />
              {/* Distinct micro-glyph per specialist */}
              {a.key === 'collector' && (
                <g stroke={stroke} strokeWidth="1.45" strokeLinecap="round">
                  <rect x={a.cx - 4.5} y="9.5" width="9" height="9" rx="1.8" />
                  <line x1={a.cx - 2.5} y1="14" x2={a.cx + 2.5} y2="14" />
                </g>
              )}
              {a.key === 'auditor' && (
                <path
                  d={`M${a.cx - 3.8} 14.2L${a.cx - 1} 16.9L${a.cx + 4} 11.4`}
                  stroke={stroke}
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              )}
              {a.key === 'chaser' && (
                <path
                  d={`M${a.cx - 4.5} 14L${a.cx + 4.5} 10L${a.cx + 2} 18L${a.cx - 0.5} 15L${a.cx - 4.5} 14Z`}
                  stroke={stroke}
                  strokeWidth="1.35"
                  strokeLinejoin="round"
                />
              )}
              {a.key === 'treasury' && (
                <path
                  d={`M${a.cx - 5} 16.5C${a.cx - 2.5} 12.5 ${a.cx} 12.5 ${a.cx + 2} 14.5C${a.cx + 3.2} 15.7 ${a.cx + 4.2} 13 ${a.cx + 5} 11.5`}
                  stroke={stroke}
                  strokeWidth="1.5"
                  strokeLinecap="round"
                />
              )}
              {a.key === 'voice' && (
                <g stroke={stroke} strokeWidth="1.5" strokeLinecap="round">
                  <line x1={a.cx - 3.5} y1="12.5" x2={a.cx - 3.5} y2="15.5" />
                  <line x1={a.cx} y1="10" x2={a.cx} y2="18" />
                  <line x1={a.cx + 3.5} y1="12.5" x2={a.cx + 3.5} y2="15.5" />
                </g>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )

  return (
    <RiveSlot
      name="workforce-dock"
      stateMachine="WorkforceSM"
      width={172}
      height={28}
      inputs={{ activeAgent: activeKey ? AGENT_INDEX[activeKey] : 0, live }}
      fallback={fallback}
    />
  )
}

/**
 * 2. Cash Safety Buffer Waterline (`cash-buffer.riv` · `CashBufferSM`).
 * Shows projected lowest cash relative to the safety buffer line.
 */
export function CashBufferGauge({
  lowestSen,
  bufferSen,
  belowBuffer,
}: {
  lowestSen: number
  bufferSen: number
  belowBuffer: boolean
}) {
  const reduced = useReducedMotion()
  const safeBuffer = Math.max(1, bufferSen)
  // Map 0..1.4x buffer onto 0.12..0.95 height so the waterline is always readable
  const rawRatio = lowestSen / (safeBuffer * 1.35)
  const ratio = Math.max(0.12, Math.min(0.95, rawRatio))
  const bufferY = 48 - (1 / 1.35) * 40 // ~18.4px from top
  const fillTop = 48 - ratio * 40

  const fallback = (
    <div className={`rv-buffer-gauge ${belowBuffer ? 'is-short' : 'is-safe'}`} aria-hidden="true">
      <svg width="74" height="54" viewBox="0 0 74 54" fill="none">
        <defs>
          <clipPath id="rv-buf-clip">
            <rect x="4" y="4" width="66" height="46" rx="10" />
          </clipPath>
        </defs>
        <rect
          x="4"
          y="4"
          width="66"
          height="46"
          rx="10"
          fill="var(--color-bg)"
          fillOpacity="0.12"
          stroke="var(--color-bg)"
          strokeOpacity="0.28"
          strokeWidth="1.25"
        />
        <g clipPath="url(#rv-buf-clip)">
          <motion.g
            initial={reduced ? false : { y: 46 }}
            animate={{ y: fillTop }}
            transition={{ type: 'spring', stiffness: 120, damping: 20 }}
          >
            <motion.path
              d="M0 4 Q 18 -1 37 4 T 74 4 T 111 4 L 111 54 L 0 54 Z"
              fill={belowBuffer ? 'var(--color-tier-ask)' : 'var(--color-tier-auto)'}
              fillOpacity="0.65"
              animate={reduced ? undefined : { x: [0, -37, 0] }}
              transition={{ duration: 5.5, repeat: Infinity, ease: 'easeInOut' }}
            />
          </motion.g>
        </g>
        {/* Dashed safety buffer threshold */}
        <line
          x1="7"
          y1={bufferY}
          x2="67"
          y2={bufferY}
          stroke="var(--color-bg)"
          strokeOpacity="0.85"
          strokeWidth="1.35"
          strokeDasharray="3 3"
          strokeLinecap="round"
        />
        <circle cx="64" cy={bufferY} r="2.2" fill="var(--color-bg)" />
      </svg>
    </div>
  )

  return (
    <RiveSlot
      name="cash-buffer"
      stateMachine="CashBufferSM"
      width={74}
      height={54}
      inputs={{ ratio, belowBuffer }}
      fallback={fallback}
    />
  )
}

/**
 * 3. 8-Second Undo Send Ring (`undo-dispatch.riv` · `UndoDispatchSM`).
 * Circular countdown ring around a paper plane that zips on send or cancels on Undo.
 */
export function UndoDispatchRing({
  progress,
  cancelling,
}: {
  /** Remaining fraction 1 -> 0. */
  progress: number
  cancelling: boolean
}) {
  const reduced = useReducedMotion()
  const clamped = Math.max(0, Math.min(1, progress))
  const r = 9.5
  const circ = 2 * Math.PI * r

  const fallback = (
    <span className="rv-undo-ring" aria-hidden="true">
      <svg width="24" height="24" viewBox="0 0 24 24" fill="none">
        <circle
          cx="12"
          cy="12"
          r={r}
          stroke="var(--color-bg)"
          strokeOpacity="0.2"
          strokeWidth="2"
        />
        <circle
          cx="12"
          cy="12"
          r={r}
          stroke={cancelling ? 'var(--color-tier-ask)' : 'var(--color-tier-auto)'}
          strokeWidth="2"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={circ * (1 - clamped)}
          transform="rotate(-90 12 12)"
        />
        <motion.path
          d="M8.4 12.1L15.4 9.1L13.3 15.6L11.4 13.1L8.4 12.1Z"
          fill="var(--color-bg)"
          animate={
            reduced
              ? undefined
              : cancelling
                ? { x: -2, opacity: 0.5, scale: 0.85 }
                : clamped < 0.08
                  ? { x: 4, y: -3, opacity: 0 }
                  : { x: 0, y: 0, opacity: 1, scale: 1 }
          }
          transition={{ duration: 0.22 }}
          style={{ transformOrigin: '12px 12px' }}
        />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="undo-dispatch"
      stateMachine="UndoDispatchSM"
      width={24}
      height={24}
      inputs={{ progress: clamped }}
      triggers={cancelling ? { cancelled: 1 } : undefined}
      fallback={fallback}
    />
  )
}

/**
 * 4a. Audit Trail Immutable Seal (`audit-seal.riv` · `AuditSealSM`).
 * Padlock shackle clicks shut smoothly whenever a record is opened.
 */
export function AuditSealVisual({ recordKey }: { recordKey: string }) {
  const reduced = useReducedMotion()

  const fallback = (
    <span className="rv-audit-seal" aria-hidden="true">
      <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
        <motion.path
          key={recordKey}
          d="M5 7V5.2C5 3.55 6.34 2.2 8 2.2C9.66 2.2 11 3.55 11 5.2V7"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          initial={reduced ? false : { y: -2.2 }}
          animate={{ y: 0 }}
          transition={{ type: 'spring', stiffness: 420, damping: 20 }}
        />
        <rect x="3.5" y="7" width="9" height="6.8" rx="2" stroke="currentColor" strokeWidth="1.5" />
        <circle cx="8" cy="10.4" r="1" fill="currentColor" />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="audit-seal"
      stateMachine="AuditSealSM"
      width={14}
      height={14}
      fallback={fallback}
    />
  )
}

/**
 * 4b. Policy Rules 3-Tier Shield (`policy-shield.riv` · `PolicyShieldSM`).
 * Live animated ring showing Green / Amber / Red distribution as rules are toggled.
 */
export function PolicyShieldVisual({
  autoPct,
  askPct,
  blockPct,
}: {
  autoPct: number
  askPct: number
  blockPct: number
}) {
  const reduced = useReducedMotion()
  const total = Math.max(1, autoPct + askPct + blockPct)
  const r = 17
  const circ = 2 * Math.PI * r
  const autoLen = (autoPct / total) * circ
  const askLen = (askPct / total) * circ
  const blockLen = (blockPct / total) * circ

  const fallback = (
    <span className="rv-policy-shield" aria-hidden="true">
      <svg width="44" height="44" viewBox="0 0 44 44" fill="none">
        <circle cx="22" cy="22" r={r} stroke="var(--color-line)" strokeWidth="4" />
        <motion.circle
          cx="22"
          cy="22"
          r={r}
          stroke="var(--color-tier-auto)"
          strokeWidth="4"
          strokeLinecap="butt"
          transform="rotate(-90 22 22)"
          initial={false}
          animate={{ strokeDasharray: `${autoLen} ${circ}`, strokeDashoffset: 0 }}
          transition={reduced ? { duration: 0 } : { type: 'spring', stiffness: 220, damping: 26 }}
        />
        <motion.circle
          cx="22"
          cy="22"
          r={r}
          stroke="var(--color-tier-ask)"
          strokeWidth="4"
          strokeLinecap="butt"
          transform="rotate(-90 22 22)"
          initial={false}
          animate={{ strokeDasharray: `${askLen} ${circ}`, strokeDashoffset: -autoLen }}
          transition={reduced ? { duration: 0 } : { type: 'spring', stiffness: 220, damping: 26 }}
        />
        <motion.circle
          cx="22"
          cy="22"
          r={r}
          stroke="var(--color-tier-block)"
          strokeWidth="4"
          strokeLinecap="butt"
          transform="rotate(-90 22 22)"
          initial={false}
          animate={{ strokeDasharray: `${blockLen} ${circ}`, strokeDashoffset: -(autoLen + askLen) }}
          transition={reduced ? { duration: 0 } : { type: 'spring', stiffness: 220, damping: 26 }}
        />
        {/* inner shield emblem */}
        <path
          d="M22 14.5L27.5 16.8V21.5C27.5 25.1 25.1 28 22 29.2C18.9 28 16.5 25.1 16.5 21.5V16.8L22 14.5Z"
          fill="var(--color-soft)"
          stroke="var(--color-accent)"
          strokeWidth="1.4"
          strokeLinejoin="round"
        />
        <path
          d="M19.8 21.8L21.3 23.3L24.5 20.1"
          stroke="var(--color-accent)"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="policy-shield"
      stateMachine="PolicyShieldSM"
      width={44}
      height={44}
      inputs={{ autoPct, askPct, blockPct }}
      fallback={fallback}
    />
  )
}

/**
 * 5. Mission Control "Handled for you" Autonomy Ring (`handled-ring.riv` · `HandledRingSM`).
 */
export function HandledAutonomyRing({ percent }: { percent: number }) {
  const reduced = useReducedMotion()
  const clamped = Math.max(0, Math.min(100, percent))
  const r = 19
  const circ = 2 * Math.PI * r

  const fallback = (
    <span className="rv-handled-ring" aria-hidden="true">
      <svg width="48" height="48" viewBox="0 0 48 48" fill="none">
        <circle cx="24" cy="24" r={r} stroke="var(--color-line)" strokeWidth="4.2" />
        <motion.circle
          cx="24"
          cy="24"
          r={r}
          stroke="var(--color-accent)"
          strokeWidth="4.2"
          strokeLinecap="round"
          strokeDasharray={circ}
          transform="rotate(-90 24 24)"
          initial={reduced ? false : { strokeDashoffset: circ }}
          animate={{ strokeDashoffset: circ * (1 - clamped / 100) }}
          transition={reduced ? { duration: 0 } : { duration: 0.7, ease: [0.22, 1, 0.36, 1] }}
        />
        <path
          d="M19.5 24.3L22.5 27.2L28.8 20.8"
          stroke="var(--color-tier-auto)"
          strokeWidth="2.1"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="handled-ring"
      stateMachine="HandledRingSM"
      width={48}
      height={48}
      inputs={{ percent: clamped }}
      fallback={fallback}
    />
  )
}

/**
 * 6. Voice Note Recorder Orb (`voice-orb.riv` · `VoiceOrbSM`).
 * Breathing concentric sound rings while recording a Manglish/BM voice note.
 */
export function VoiceRecorderOrb({ recording, busy }: { recording: boolean; busy: boolean }) {
  const reduced = useReducedMotion()

  const fallback = (
    <span className={`rv-voice-orb ${recording ? 'is-recording' : ''}`} aria-hidden="true">
      <svg width="56" height="56" viewBox="0 0 56 56" fill="none">
        {recording && !reduced && (
          <>
            <motion.circle
              cx="28"
              cy="28"
              r="18"
              stroke="var(--color-tier-block)"
              strokeWidth="1.5"
              initial={{ scale: 0.9, opacity: 0.55 }}
              animate={{ scale: [0.95, 1.42], opacity: [0.55, 0] }}
              transition={{ duration: 1.4, repeat: Infinity, ease: 'easeOut' }}
              style={{ transformOrigin: '28px 28px' }}
            />
            <motion.circle
              cx="28"
              cy="28"
              r="18"
              stroke="var(--color-tier-block)"
              strokeWidth="1.5"
              initial={{ scale: 0.9, opacity: 0.55 }}
              animate={{ scale: [0.95, 1.42], opacity: [0.55, 0] }}
              transition={{ duration: 1.4, delay: 0.7, repeat: Infinity, ease: 'easeOut' }}
              style={{ transformOrigin: '28px 28px' }}
            />
          </>
        )}
        <motion.circle
          cx="28"
          cy="28"
          r="17"
          fill={recording ? 'var(--color-tier-block)' : 'var(--color-accent-soft)'}
          stroke={recording ? 'var(--color-tier-block)' : 'var(--color-accent)'}
          strokeWidth="1.5"
          animate={
            reduced
              ? undefined
              : recording
                ? { scale: [1, 1.06, 1] }
                : busy
                  ? { opacity: [0.7, 1, 0.7] }
                  : { scale: 1 }
          }
          transition={{ duration: 1.1, repeat: recording || busy ? Infinity : 0, ease: 'easeInOut' }}
          style={{ transformOrigin: '28px 28px' }}
        />
        {recording ? (
          <g stroke="var(--color-bg)" strokeWidth="2.2" strokeLinecap="round">
            {[
              { x: 22, h: [6, 14, 6], delay: 0 },
              { x: 28, h: [10, 18, 10], delay: 0.14 },
              { x: 34, h: [6, 13, 6], delay: 0.28 },
            ].map((bar) => (
              <motion.line
                key={bar.x}
                x1={bar.x}
                x2={bar.x}
                y1="28"
                y2="28"
                animate={
                  reduced
                    ? { y1: 23, y2: 33 }
                    : {
                        y1: bar.h.map((v) => 28 - v / 2),
                        y2: bar.h.map((v) => 28 + v / 2),
                      }
                }
                transition={{ duration: 0.65, repeat: Infinity, delay: bar.delay, ease: 'easeInOut' }}
              />
            ))}
          </g>
        ) : (
          <g stroke="var(--color-accent)" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round">
            <rect x="24.5" y="19.5" width="7" height="11" rx="3.5" />
            <path d="M21.5 28.5C21.5 32.1 24.4 35 28 35C31.6 35 34.5 32.1 34.5 28.5" />
            <line x1="28" y1="35" x2="28" y2="38.2" />
          </g>
        )}
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="voice-orb"
      stateMachine="VoiceOrbSM"
      width={56}
      height={56}
      inputs={{ recording, busy }}
      fallback={fallback}
    />
  )
}

/**
 * 7. Command Palette Search Lens (`cmd-lens.riv` · `CmdLensSM`).
 * Subtly tilts and scans as you type in the ⌘K Spotlight palette.
 */
export function CommandLensVisual({ hasQuery, pulse }: { hasQuery: boolean; pulse: number }) {
  const reduced = useReducedMotion()

  const fallback = (
    <span className="rv-cmd-lens" aria-hidden="true">
      <svg width="18" height="18" viewBox="0 0 18 18" fill="none">
        <motion.g
          key={reduced ? 'static' : pulse}
          initial={reduced || pulse === 0 ? false : { rotate: -14, scale: 0.9 }}
          animate={{ rotate: 0, scale: 1 }}
          transition={{ type: 'spring', stiffness: 420, damping: 20 }}
          style={{ transformOrigin: '8px 8px' }}
        >
          <circle
            cx="8"
            cy="8"
            r="5.2"
            stroke={hasQuery ? 'var(--color-accent)' : 'var(--color-muted)'}
            strokeWidth="1.65"
          />
          <line
            x1="12"
            y1="12"
            x2="15.5"
            y2="15.5"
            stroke={hasQuery ? 'var(--color-accent)' : 'var(--color-muted)'}
            strokeWidth="1.65"
            strokeLinecap="round"
          />
        </motion.g>
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="cmd-lens"
      stateMachine="CmdLensSM"
      width={18}
      height={18}
      inputs={{ active: hasQuery }}
      triggers={pulse ? { type: pulse } : undefined}
      fallback={fallback}
    />
  )
}

/**
 * 8. "Memory Used" Synapse Sparkle (`memory-pulse.riv` · `MemoryPulseSM`).
 * Twinkling star emblem when Susun AI cites a rule it learned from you.
 */
export function MemorySynapseVisual() {
  const reduced = useReducedMotion()

  const fallback = (
    <span className="rv-memory-pulse" aria-hidden="true">
      <svg width="15" height="15" viewBox="0 0 16 16" fill="none">
        <motion.path
          d="M8 1.8L9.5 6L13.8 7.5L9.5 9L8 13.4L6.5 9L2.2 7.5L6.5 6L8 1.8Z"
          fill="var(--color-accent-soft)"
          stroke="var(--color-accent)"
          strokeWidth="1.35"
          strokeLinejoin="round"
          animate={reduced ? undefined : { scale: [1, 1.12, 1], rotate: [0, 8, 0] }}
          transition={{ duration: 2.8, repeat: Infinity, ease: 'easeInOut' }}
          style={{ transformOrigin: '8px 7.6px' }}
        />
        <motion.circle
          cx="13.2"
          cy="3.2"
          r="1.15"
          fill="var(--color-accent-bright)"
          animate={reduced ? undefined : { opacity: [0.35, 1, 0.35], scale: [0.8, 1.15, 0.8] }}
          transition={{ duration: 2.2, repeat: Infinity, ease: 'easeInOut' }}
          style={{ transformOrigin: '13.2px 3.2px' }}
        />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="memory-pulse"
      stateMachine="MemoryPulseSM"
      width={15}
      height={15}
      inputs={{ active: true }}
      fallback={fallback}
    />
  )
}
