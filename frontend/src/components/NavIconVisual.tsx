import { motion, useReducedMotion } from 'motion/react'
import { Icon } from './Icon.tsx'
import { RiveSlot } from './RiveSlot.tsx'

export type NavIconKind =
  | 'mission-control'
  | 'approvals'
  | 'follow-ups'
  | 'inbox'
  | 'scheduled-tasks'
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
  ledger: 4,
  treasury: 5,
  knowledge: 6,
  'audit-policy': 7,
  bell: 8,
  settings: 9,
  'invoice-design': 10,
  'scheduled-tasks': 11,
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

  if (kind === 'scheduled-tasks') return <Icon name="calendar" size={size}/>

  const renderGlyph = () => {
    switch (kind) {
      case 'mission-control':
        return (
          <g key={animKey}>
            {[
              { x: 2.5, y: 2.5, h: 6.5, delay: 0 },
              { x: 9.5, y: 2.5, h: 3.5, delay: 0.04 },
              { x: 2.5, y: 11, h: 3, delay: 0.08 },
              { x: 9.5, y: 8, h: 6, delay: 0.12 },
            ].map((q) => (
              <motion.rect
                key={`${q.x}-${q.y}`}
                x={q.x}
                y={q.y}
                width="4.5"
                height={q.h}
                rx="1"
                stroke="currentColor"
                strokeWidth="1.5"
                initial={reduced || pulse === 0 ? false : { scale: 0.55, opacity: 0.4 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ type: 'spring', stiffness: 460, damping: 22, delay: q.delay }}
                style={{ transformOrigin: `${q.x + 2.25}px ${q.y + q.h / 2}px` }}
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

      case 'invoice-design':
        return (
          <motion.path
            key={animKey}
            d="M4.25 2.5H10L12.75 5.25V13.75H4.25V2.5ZM6.25 8H10.75M6.25 10.6H9.5"
            stroke="currentColor"
            strokeWidth="1.45"
            strokeLinejoin="round"
            strokeLinecap="round"
            initial={reduced || pulse === 0 ? false : { scale: 0.88 }}
            animate={{ scale: 1 }}
            transition={{ type: 'spring', stiffness: 400, damping: 22 }}
            style={{ transformOrigin: '8.25px 8.25px' }}
          />
        )

      case 'ledger':
        return (
          <g key={animKey}>
            <path
              d="M9.4 2.2H4.6A1.4 1.4 0 0 0 3.2 3.6V13A1.4 1.4 0 0 0 4.6 14.4H12A1.4 1.4 0 0 0 13.4 13V6.2L9.4 2.2ZM9.4 2.2V6.2H13.4"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinejoin="round"
            />
            {[
              { y: 8.9, w: 5.2, from: -1, delay: 0 },
              { y: 11.5, w: 3.8, from: 1, delay: 0.05 },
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
          <motion.g
            key={animKey}
            initial={reduced || pulse === 0 ? false : { scale: 0.85 }}
            animate={{ scale: 1 }}
            transition={{ type: 'spring', stiffness: 420, damping: 24 }}
            style={{ transformOrigin: '8.25px 8.25px' }}
          >
            <path
              d="M13.8 6.3V4.1A1.4 1.4 0 0 0 12.4 2.7H4.1A1.8 1.8 0 0 0 4.1 6.3H13.8A1 1 0 0 1 14.8 7.3V12.8A1 1 0 0 1 13.8 13.8H4.1A1.8 1.8 0 0 1 2.3 12V4.5M14.8 8.6H11.8A1.4 1.4 0 0 0 11.8 11.4H14.8"
              stroke="currentColor"
              strokeWidth="1.45"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </motion.g>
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
              d="M2.3 8.3A6 6 0 1 1 4 12.5M2.3 5.1V8.3H5.5"
              stroke="currentColor"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
              initial={reduced || pulse === 0 ? false : { scale: 0.85 }}
              animate={{ scale: 1 }}
              transition={{ type: 'spring', stiffness: 420, damping: 20 }}
              style={{ transformOrigin: '8.25px 8.25px' }}
            />
            <motion.path
              d="M8.3 5.3V8.3L10.4 9.6"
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
