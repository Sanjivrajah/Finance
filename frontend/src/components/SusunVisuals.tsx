import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'

/**
 * Calm "All Clear" celebration visual for empty Approval / Follow-up queues.
 * Hot-swaps to `src/assets/rive/all-clear.riv` (`AllClearSM`) when present.
 */
export function AllClearVisual({ compact = false }: { compact?: boolean }) {
  const reduced = useReducedMotion()
  const size = compact ? 26 : 48

  const fallback = (
    <span className={`rv-all-clear ${compact ? 'is-compact' : ''}`} aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 48 48" fill="none">
        <motion.rect
          x="4"
          y="4"
          width="40"
          height="40"
          rx="12"
          fill="var(--color-tier-auto-soft)"
          stroke="var(--color-tier-auto)"
          strokeOpacity="0.28"
          strokeWidth="1.5"
          initial={reduced ? false : { scale: 0.85, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          transition={{ type: 'spring', stiffness: 320, damping: 22 }}
          style={{ transformOrigin: '24px 24px' }}
        />
        {/* 3 Finance bars gently snapping into neat alignment */}
        {[
          { y: 15, fromX: -4, w: 18, delay: 0.04 },
          { y: 22, fromX: 4, w: 14, delay: 0.1 },
          { y: 29, fromX: -3, w: 10, delay: 0.16 },
        ].map((bar) => (
          <motion.rect
            key={bar.y}
            x="12"
            y={bar.y}
            width={bar.w}
            height="3.6"
            rx="1.8"
            fill="var(--color-tier-auto)"
            initial={reduced ? false : { x: bar.fromX, opacity: 0.3 }}
            animate={{ x: 0, opacity: 1 }}
            transition={{ type: 'spring', stiffness: 360, damping: 24, delay: bar.delay }}
          />
        ))}
        {/* crisp drawn check */}
        <motion.path
          d="M28.5 29.2L31.4 32L37 26.2"
          stroke="var(--color-tier-auto)"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
          initial={reduced ? false : { pathLength: 0 }}
          animate={{ pathLength: 1 }}
          transition={{ duration: 0.32, delay: 0.22, ease: [0.22, 1, 0.36, 1] }}
        />
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="all-clear"
      stateMachine="AllClearSM"
      width={size}
      height={size}
      fallback={fallback}
    />
  )
}

/**
 * Animated Finance 3-bar mark loader (*susun* = arrange/stack).
 * Hot-swaps to `src/assets/rive/susun-loader.riv` (`LoaderSM`) when present.
 */
export function SusunMarkLoader({ size = 20 }: { size?: number }) {
  const reduced = useReducedMotion()

  const fallback = (
    <span className="rv-mark-loader" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 28 28" fill="none">
        <rect x="1" y="1" width="26" height="26" rx="7" fill="var(--color-accent)" />
        {[
          { y: 7.5, w: 14, dx: [0, 2, 0], delay: 0 },
          { y: 12.5, w: 11, dx: [0, -2, 0], delay: 0.14 },
          { y: 17.5, w: 8, dx: [0, 2, 0], delay: 0.28 },
        ].map((bar) => (
          <motion.rect
            key={bar.y}
            x="7"
            y={bar.y}
            width={bar.w}
            height="2.8"
            rx="1.4"
            fill="var(--color-bg)"
            animate={reduced ? undefined : { x: bar.dx, opacity: [0.75, 1, 0.75] }}
            transition={{
              duration: 1.2,
              repeat: Infinity,
              delay: bar.delay,
              ease: 'easeInOut',
            }}
          />
        ))}
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="susun-loader"
      stateMachine="LoaderSM"
      width={size}
      height={size}
      fallback={fallback}
    />
  )
}
