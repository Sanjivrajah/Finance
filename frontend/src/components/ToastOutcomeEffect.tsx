import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'

export type ToastOutcomeKind = 'confetti' | 'rain'

export interface ToastOutcomeEvent {
  kind: ToastOutcomeKind
  id: number
}

interface ConfettiPiece {
  id: number
  dx: number
  dy: number
  rot: number
  delay: number
  w: number
  h: number
  round: boolean
  color: string
}

const CONFETTI_COLORS = [
  'var(--color-accent)',
  'var(--color-accent-bright)',
  'var(--color-tier-auto)',
  'var(--color-tier-ask)',
]

// Deterministic fan of 18 brand-tinted confetti pieces bursting up from the toast
const CONFETTI_PIECES: ConfettiPiece[] = Array.from({ length: 18 }, (_, i) => {
  const spread = (i / 17) * 2 - 1 // -1..1
  const angle = spread * 1.18
  const power = 72 + ((i * 29) % 46)
  return {
    id: i,
    dx: Math.sin(angle) * power * 1.35,
    dy: -(Math.cos(angle) * power + 24),
    rot: (i % 2 === 0 ? 1 : -1) * (160 + ((i * 47) % 180)),
    delay: (i % 5) * 0.025,
    w: i % 3 === 0 ? 6 : 8,
    h: i % 3 === 0 ? 6 : 4,
    round: i % 3 === 0,
    color: CONFETTI_COLORS[i % CONFETTI_COLORS.length],
  }
})

// Deterministic 14 gentle raindrops drifting across a soft canopy above the toast
const RAIN_DROPS = Array.from({ length: 14 }, (_, i) => ({
  id: i,
  x: 34 + i * 16 + ((i * 7) % 9),
  delay: (i % 6) * 0.085,
  dur: 0.72 + (i % 3) * 0.14,
  len: 10 + (i % 3) * 4,
}))

/**
 * Celebratory confetti burst (on dispatched/sent) or gentle rain drizzle (on undone/failed),
 * anchored above the toast. Hot-swaps to `src/assets/rive/toast-outcome.riv` (`ToastOutcomeSM`).
 */
export function ToastOutcomeEffect({ event }: { event: ToastOutcomeEvent | null }) {
  const reduced = useReducedMotion()
  if (!event || reduced) return null

  const fallback =
    event.kind === 'confetti' ? (
      <div key={event.id} className="rv-outcome-layer rv-outcome-confetti" aria-hidden="true">
        <svg width="280" height="150" viewBox="0 0 280 150" fill="none">
          {CONFETTI_PIECES.map((p) => (
            <motion.rect
              key={p.id}
              x={140 - p.w / 2}
              y={132}
              width={p.w}
              height={p.h}
              rx={p.round ? p.w / 2 : 1.5}
              fill={p.color}
              initial={{ x: 0, y: 0, opacity: 0, scale: 0.5, rotate: 0 }}
              animate={{
                x: [0, p.dx * 0.75, p.dx],
                y: [0, p.dy, p.dy + 42],
                opacity: [0, 1, 1, 0],
                scale: [0.5, 1.05, 0.9],
                rotate: [0, p.rot],
              }}
              transition={{
                duration: 1.25,
                delay: p.delay,
                ease: [0.22, 1, 0.36, 1],
              }}
              style={{ transformOrigin: `140px 132px` }}
            />
          ))}
        </svg>
      </div>
    ) : (
      <div key={event.id} className="rv-outcome-layer rv-outcome-rain" aria-hidden="true">
        <svg width="280" height="120" viewBox="0 0 280 120" fill="none">
          {/* soft minimal cloud silhouette */}
          <motion.path
            d="M110 34C102 34 96 29 96 22.5C96 16.5 101 11.8 107.2 11.5C110 6.4 115.6 3 122 3C130.5 3 137.5 8.8 139.2 16.4C144.8 16.8 149 21 149 26.2C149 30.8 145 34 139.8 34H110Z"
            fill="var(--color-soft)"
            stroke="var(--color-line)"
            strokeWidth="1.3"
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: [0, 0.92, 0.92, 0], y: [-8, 0, 0, -4] }}
            transition={{ duration: 1.55, ease: 'easeInOut' }}
            transform="translate(16 4)"
          />
          {RAIN_DROPS.map((d) => (
            <motion.line
              key={d.id}
              x1={d.x}
              y1={28}
              x2={d.x - 4}
              y2={28 + d.len}
              stroke={d.id % 2 === 0 ? 'var(--color-accent-bright)' : 'var(--color-muted-2)'}
              strokeWidth="2"
              strokeLinecap="round"
              initial={{ y: 0, opacity: 0 }}
              animate={{ y: [0, 74], opacity: [0, 0.78, 0] }}
              transition={{
                duration: d.dur,
                delay: d.delay,
                repeat: 1,
                ease: 'easeIn',
              }}
            />
          ))}
        </svg>
      </div>
    )

  return (
    <RiveSlot
      name="toast-outcome"
      stateMachine="ToastOutcomeSM"
      width={280}
      height={150}
      className="rv-outcome-layer"
      inputs={{ kind: event.kind === 'confetti' ? 1 : 2 }}
      triggers={{ fire: event.id }}
      fallback={fallback}
    />
  )
}
