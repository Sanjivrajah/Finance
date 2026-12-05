import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'

export type NavIconKind =
  | 'mission-control'
  | 'approvals'
  | 'follow-ups'
  | 'inbox'
  | 'invoice-design'
  | 'ledger'
  | 'treasury'
  | 'knowledge'
  | 'audit-policy'
  | 'bell'
  | 'settings'

const ICON_INDEX: Record<NavIconKind, number> = {
  'mission-control': 0,
  approvals: 1,
  'follow-ups': 2,
  inbox: 3,
  'invoice-design': 4,
  ledger: 4,
  treasury: 5,
  knowledge: 6,
  'audit-policy': 7,
  bell: 8,
  settings: 9,
}

interface Props {
  kind: NavIconKind
  active?: boolean
  /** Incremented each time this item is clicked so its expressive micro-animation replays. */
  pulse: number
  size?: number
}

/**
 * Expressive animated sidebar icons: each nav item performs its own bespoke
 * micro-choreography on click/activation. Hot-swaps to `src/assets/rive/nav-icons.riv` (`NavIconSM`).
 */
export function NavIconVisual({ kind, active = false, pulse, size = 16 }: Props) {
  const reduced = useReducedMotion()
  const animKey = reduced ? 'static' : `${kind}-${pulse}`

  const renderGlyph = () => {
    switch (kind) {
      case 'mission-control':
        return (
          <g key={animKey}>
            {[
              { x: 2.5, y: 2.5, delay: 0 },
              { x: 9.5, y: 2.5, delay: 0.04 },
              { x: 2.5, y: 9.5, delay: 0.08 },
              { x: 9.5, y: 9.5, delay: 0.12 },
            ].map((q) => (
              <motion.rect
                key={`${q.x}-${q.y}`}
                x={q.x}
                y={q.y}
                width="4.5"
                height="4.5"
                rx="1.2"
                stroke="currentColor"
                strokeWidth="1.5"
                initial={reduced || pulse === 0 ? false : { scale: 0.55, opacity: 0.4 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ type: 'spring', stiffness: 460, damping: 22, delay: q.delay }}
                style={{ transformOrigin: `${q.x + 2.25}px ${q.y + 2.25}px` }}
              />
            ))}
          </g>
        )

      case 'approvals':
        return (
          <g key={animKey}>
            <motion.circle
              cx="8.25"
              cy="8.25"
              r="6"
              stroke="currentColor"
              strokeWidth="1.5"
              initial={reduced || pulse === 0 ? false : { scale: 0.86 }}
              animate={{ scale: 1 }}
              transition={{ type: 'spring', stiffness: 420, damping: 20 }}
              style={{ transformOrigin: '8.25px 8.25px' }}
            />
            <motion.path
              d="M5.6 8.4L7.45 10.25L11.1 6.5"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { pathLength: 0 }}
              animate={{ pathLength: 1 }}
              transition={{ duration: 0.3, ease: [0.22, 1, 0.36, 1] }}
            />
          </g>
        )

      case 'follow-ups':
        return (
          <motion.g
            key={animKey}
            initial={reduced || pulse === 0 ? false : { x: -3, y: 2, rotate: -10 }}
            animate={{ x: [pulse ? -3 : 0, 1.5, 0], y: [pulse ? 2 : 0, -1.5, 0], rotate: [pulse ? -10 : 0, 5, 0] }}
            transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
            style={{ transformOrigin: '8px 8px' }}
          >
            <path
              d="M2.4 7.8L13.8 3.2L10.6 13.6L7.9 9.4L2.4 7.8Z"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinejoin="round"
            />
            <line x1="13.5" y1="3.5" x2="7.9" y2="9.4" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round" />
          </motion.g>
        )

      case 'inbox':
        return (
          <g key={animKey}>
            <rect x="2.2" y="3.5" width="12.1" height="9.4" rx="1.8" stroke="currentColor" strokeWidth="1.5" />
            <motion.path
              d="M2.6 4.4L8.25 8.6L13.9 4.4"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { scaleY: -0.4 }}
              animate={{ scaleY: 1 }}
              transition={{ type: 'spring', stiffness: 380, damping: 20 }}
              style={{ transformOrigin: '8.25px 4.4px' }}
            />
          </g>
        )

      case 'ledger':
        return (
          <g key={animKey}>
            <rect x="2.6" y="2.4" width="11.2" height="11.8" rx="1.8" stroke="currentColor" strokeWidth="1.5" />
            {[
              { y: 5.8, w: 5.6, from: -2.2, delay: 0 },
              { y: 8.4, w: 6.4, from: 2.2, delay: 0.05 },
              { y: 11, w: 4.4, from: -1.8, delay: 0.1 },
            ].map((line) => (
              <motion.line
                key={line.y}
                x1="5"
                y1={line.y}
                x2={5 + line.w}
                y2={line.y}
                stroke="currentColor"
                strokeWidth="1.4"
                strokeLinecap="round"
                initial={reduced || pulse === 0 ? false : { x: line.from, opacity: 0.35 }}
                animate={{ x: 0, opacity: 1 }}
                transition={{ type: 'spring', stiffness: 420, damping: 24, delay: line.delay }}
              />
            ))}
          </g>
        )

      case 'treasury':
        return (
          <g key={animKey}>
            <line x1="2.2" y1="13.5" x2="14.2" y2="13.5" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" />
            {[
              { x: 3.6, y: 8.6, h: 4.9, delay: 0 },
              { x: 7.1, y: 5.4, h: 8.1, delay: 0.06 },
              { x: 10.6, y: 3.2, h: 10.3, delay: 0.12 },
            ].map((b) => (
              <motion.rect
                key={b.x}
                x={b.x}
                y={b.y}
                width="2.2"
                height={b.h}
                rx="0.9"
                fill="currentColor"
                initial={reduced || pulse === 0 ? false : { scaleY: 0.25 }}
                animate={{ scaleY: 1 }}
                transition={{ type: 'spring', stiffness: 420, damping: 20, delay: b.delay }}
                style={{ transformOrigin: `${b.x + 1.1}px 13.5px` }}
              />
            ))}
          </g>
        )

      case 'knowledge':
        return (
          <motion.g
            key={animKey}
            initial={reduced || pulse === 0 ? false : { scale: 0.72, rotate: -25 }}
            animate={{ scale: 1, rotate: 0 }}
            transition={{ type: 'spring', stiffness: 380, damping: 18 }}
            style={{ transformOrigin: '8.25px 8.25px' }}
          >
            <path
              d="M8.25 2.4L9.7 6.3L13.8 7.75L9.7 9.2L8.25 13.4L6.8 9.2L2.7 7.75L6.8 6.3L8.25 2.4Z"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinejoin="round"
            />
            <circle cx="13" cy="3.5" r="1" fill="currentColor" />
          </motion.g>
        )

      case 'audit-policy':
        return (
          <g key={animKey}>
            <motion.path
              d="M8.25 2.2L13.4 4.2V8.2C13.4 11.2 11.2 13.5 8.25 14.5C5.3 13.5 3.1 11.2 3.1 8.2V4.2L8.25 2.2Z"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { scale: 0.85 }}
              animate={{ scale: 1 }}
              transition={{ type: 'spring', stiffness: 420, damping: 20 }}
              style={{ transformOrigin: '8.25px 8.25px' }}
            />
            <motion.path
              d="M6.2 8.4L7.6 9.8L10.5 6.8"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { pathLength: 0 }}
              animate={{ pathLength: 1 }}
              transition={{ duration: 0.28, delay: 0.06 }}
            />
          </g>
        )

      case 'invoice-design':
        return (
          <g key={animKey}>
            <motion.path
              d="M4.25 2.5H10L12.75 5.25V13.75H4.25V2.5Z"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { scale: 0.88 }}
              animate={{ scale: 1 }}
              transition={{ type: 'spring', stiffness: 400, damping: 22 }}
              style={{ transformOrigin: '8.25px 8.25px' }}
            />
            <path
              d="M6.25 8H10.75M6.25 10.6H9.5"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinecap="round"
            />
          </g>
        )

      case 'bell':
        return (
          <motion.g
            key={animKey}
            initial={false}
            animate={
              reduced || pulse === 0
                ? undefined
                : { rotate: [0, -18, 16, -10, 6, 0] }
            }
            transition={{ duration: 0.55, ease: 'easeInOut' }}
            style={{ transformOrigin: '8.25px 3px' }}
          >
            <path
              d="M8.25 2.5C5.9 2.5 4.2 4.3 4.2 6.7V9.4L3 11.2H13.5L12.3 9.4V6.7C12.3 4.3 10.6 2.5 8.25 2.5Z"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinejoin="round"
            />
            <path d="M6.8 13.2C7.2 13.8 9.3 13.8 9.7 13.2" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" />
          </motion.g>
        )

      case 'settings':
        return (
          <motion.g
            key={animKey}
            initial={false}
            animate={reduced || pulse === 0 ? undefined : { rotate: 60 }}
            transition={{ type: 'spring', stiffness: 320, damping: 22 }}
            style={{ transformOrigin: '8.25px 8.25px' }}
          >
            <circle cx="8.25" cy="8.25" r="2.3" stroke="currentColor" strokeWidth="1.45" />
            <path
              d="M8.25 2.4V4M8.25 12.5V14.1M2.4 8.25H4M12.5 8.25H14.1M4.1 4.1L5.2 5.2M11.3 11.3L12.4 12.4M12.4 4.1L11.3 5.2M5.2 11.3L4.1 12.4"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinecap="round"
            />
          </motion.g>
        )
    }
  }

  const fallback = (
    <span className={`rv-nav-icon ${active ? 'is-active' : ''}`} aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 16.5 16.5" fill="none">
        {renderGlyph()}
      </svg>
    </span>
  )

  return (
    <RiveSlot
      name="nav-icons"
      stateMachine="NavIconSM"
      width={size}
      height={size}
      inputs={{ icon: ICON_INDEX[kind], active }}
      triggers={pulse ? { click: pulse } : undefined}
      fallback={fallback}
    />
  )
}
