import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'

export type CaptureGatePhase = 'idle' | 'hover' | 'scanning' | 'green' | 'amber' | 'red'

const PHASE_INDEX: Record<CaptureGatePhase, number> = {
  idle: 0,
  hover: 1,
  scanning: 2,
  green: 3,
  amber: 4,
  red: 5,
}

const BADGE_COLOR: Record<'green' | 'amber' | 'red', string> = {
  green: 'var(--color-tier-auto)',
  amber: 'var(--color-tier-ask)',
  red: 'var(--color-tier-block)',
}

interface Props {
  phase: CaptureGatePhase
}

/**
 * Interactive receipt-to-Policy-Gate visual for CaptureModal.
 * Hot-swaps to `src/assets/rive/capture-gate.riv` (`CaptureGateSM`) when present.
 */
export function CapturePolicyVisual({ phase }: Props) {
  const reduced = useReducedMotion()
  const isResult = phase === 'green' || phase === 'amber' || phase === 'red'

  const fallback = (
    <div className={`rv-capture rv-capture--${phase}`} aria-hidden="true">
      <svg width="116" height="68" viewBox="0 0 116 68" fill="none">
        {/* subtle background receipt shadow card */}
        <motion.rect
          x="22"
          y="14"
          width="46"
          height="48"
          rx="7"
          fill="var(--color-soft)"
          stroke="var(--color-line)"
          strokeWidth="1.25"
          animate={
            reduced
              ? undefined
              : phase === 'hover'
                ? { x: 18, rotate: -6 }
                : { x: 22, rotate: -3 }
          }
          transition={{ type: 'spring', stiffness: 300, damping: 24 }}
          style={{ transformOrigin: '45px 38px' }}
        />

        {/* primary receipt card */}
        <motion.g
          style={{ transformOrigin: '58px 36px' }}
          animate={
            reduced
              ? undefined
              : phase === 'hover'
                ? { y: -4, rotate: 2, scale: 1.03 }
                : phase === 'scanning'
                  ? { y: 0, rotate: 0, scale: 1 }
                  : { y: 0, rotate: 0, scale: 1 }
          }
          transition={{ type: 'spring', stiffness: 320, damping: 24 }}
        >
          <rect
            x="33"
            y="8"
            width="50"
            height="54"
            rx="8"
            fill="var(--color-bg)"
            stroke={phase === 'hover' || phase === 'scanning' ? 'var(--color-accent)' : 'var(--color-line)'}
            strokeWidth="1.5"
          />
          {/* header bar */}
          <rect x="41" y="17" width="18" height="4" rx="2" fill="var(--color-accent)" fillOpacity="0.85" />
          <rect x="65" y="17" width="10" height="4" rx="2" fill="var(--color-line)" />
          {/* receipt lines */}
          <rect x="41" y="27" width="34" height="3" rx="1.5" fill="var(--color-line)" />
          <rect x="41" y="34" width="26" height="3" rx="1.5" fill="var(--color-line)" />
          <rect x="41" y="41" width="30" height="3" rx="1.5" fill="var(--color-line)" />
          {/* total row */}
          <line x1="41" y1="49" x2="75" y2="49" stroke="var(--color-line-2)" strokeWidth="1" />
          <rect x="41" y="53" width="14" height="3.5" rx="1.75" fill="var(--color-muted-2)" fillOpacity="0.6" />
          <rect x="61" y="53" width="14" height="3.5" rx="1.75" fill="var(--color-ink)" fillOpacity="0.7" />

          {/* scanning laser beam */}
          {phase === 'scanning' && !reduced && (
            <motion.g
              initial={{ y: 0 }}
              animate={{ y: [0, 42, 0] }}
              transition={{ duration: 1.5, repeat: Infinity, ease: 'easeInOut' }}
            >
              <rect x="31" y="12" width="54" height="8" rx="4" fill="var(--color-accent-bright)" fillOpacity="0.18" />
              <line
                x1="31"
                y1="16"
                x2="85"
                y2="16"
                stroke="var(--color-accent-bright)"
                strokeWidth="2"
                strokeLinecap="round"
              />
            </motion.g>
          )}
        </motion.g>

        {/* Policy Gate outcome stamp */}
        {isResult && (
          <motion.g
            style={{ transformOrigin: '83px 49px' }}
            initial={reduced ? false : { scale: 0.4, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            transition={{ type: 'spring', stiffness: 420, damping: 22 }}
          >
            <circle cx="83" cy="49" r="13" fill="var(--color-bg)" />
            <circle cx="83" cy="49" r="11" fill={BADGE_COLOR[phase]} />
            {phase === 'green' && (
              <motion.path
                d="M78 49.2L81.4 52.5L88.2 45.8"
                stroke="var(--color-bg)"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
                initial={reduced ? false : { pathLength: 0 }}
                animate={{ pathLength: 1 }}
                transition={{ duration: 0.28, delay: 0.08 }}
              />
            )}
            {phase === 'amber' && (
              <g stroke="var(--color-bg)" strokeWidth="2.2" strokeLinecap="round">
                <line x1="83" y1="44.2" x2="83" y2="50" />
                <circle cx="83" cy="53.6" r="1.1" fill="var(--color-bg)" stroke="none" />
              </g>
            )}
            {phase === 'red' && (
              <g stroke="var(--color-bg)" strokeWidth="2.2" strokeLinecap="round">
                <line x1="79.2" y1="45.2" x2="86.8" y2="52.8" />
                <line x1="86.8" y1="45.2" x2="79.2" y2="52.8" />
              </g>
            )}
          </motion.g>
        )}
      </svg>
    </div>
  )

  return (
    <RiveSlot
      name="capture-gate"
      stateMachine="CaptureGateSM"
      width={116}
      height={68}
      inputs={{ phase: PHASE_INDEX[phase] }}
      fallback={fallback}
    />
  )
}
