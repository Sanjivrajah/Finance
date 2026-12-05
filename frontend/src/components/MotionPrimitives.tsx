import { animate, motion, useMotionValue, useReducedMotion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'
import { EASE_EXPO, SPRING_SMOOTH, SPRING_SNAPPY } from './motionCurves.ts'

/** Gliding Royal Cobalt underline shared across a tab group. */
export function TabUnderline({ layoutId }: { layoutId: string }) {
  return (
    <motion.span
      layoutId={layoutId}
      className="tab-underline"
      transition={SPRING_SNAPPY}
      aria-hidden="true"
    />
  )
}

/** Gliding pill indicator shared inside a segmented control (14/30/60d, feed filter, etc.). */
export function SegmentPill({ layoutId, className = 'segment-pill' }: { layoutId: string; className?: string }) {
  return (
    <motion.span
      layoutId={layoutId}
      className={className}
      transition={SPRING_SNAPPY}
      aria-hidden="true"
    />
  )
}

/** Smoothly rolls a numeric value (e.g. sen amount or percentage) when data updates. */
export function AnimatedValue({
  value,
  format,
  className,
}: {
  value: number
  format: (n: number) => string
  className?: string
}) {
  const reduced = useReducedMotion()
  const mv = useMotionValue(value)
  const [display, setDisplay] = useState(() => format(value))

  useEffect(() => {
    if (reduced) {
      mv.set(value)
      return
    }
    const controls = animate(mv, value, {
      duration: 0.45,
      ease: EASE_EXPO,
      onUpdate: (latest) => setDisplay(format(Math.round(latest))),
      onComplete: () => setDisplay(format(value)),
    })
    return () => controls.stop()
  }, [value, format, mv, reduced])

  return <span className={className}>{reduced ? format(value) : display}</span>
}

/** Wraps one triage table row with layout position physics + directional resolve glide on exit.
 *  Use inside <AnimatePresence initial={false}> and <LayoutGroup>. */
export function RowPresence({ children }: { children: ReactNode }) {
  const reduced = useReducedMotion()
  return (
    <motion.div
      layout={reduced ? false : 'position'}
      className="row-presence"
      role="presentation"
      initial={reduced ? { opacity: 0 } : { opacity: 0, height: 0, y: -4 }}
      animate={{ opacity: 1, height: 'auto', y: 0 }}
      exit={reduced ? { opacity: 0, height: 0 } : { opacity: 0, x: 18, height: 0 }}
      transition={
        reduced
          ? { duration: 0 }
          : {
              layout: SPRING_SMOOTH,
              height: { duration: 0.3, ease: EASE_EXPO },
              x: { duration: 0.22, ease: EASE_EXPO },
              y: { duration: 0.24, ease: EASE_EXPO },
              opacity: { duration: 0.2, ease: 'easeOut' },
            }
      }
    >
      {children}
    </motion.div>
  )
}

/** Gliding left focus accent rail for keyboard-triaged list rows. */
export function RowFocusRail({ layoutId }: { layoutId: string }) {
  const reduced = useReducedMotion()
  return (
    <motion.span
      layoutId={layoutId}
      className="triage-focus-rail"
      transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
      aria-hidden="true"
    />
  )
}

/** Calm optical transition wrapper for an inline inspector drawer. */
export function DrawerMotion({
  className,
  ariaLabel,
  children,
}: {
  className: string
  ariaLabel: string
  children: ReactNode
}) {
  return (
    <motion.aside
      className={className}
      aria-label={ariaLabel}
      initial={{ opacity: 0, x: 24 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: 20 }}
      transition={{ duration: 0.22, ease: EASE_EXPO }}
    >
      {children}
    </motion.aside>
  )
}
