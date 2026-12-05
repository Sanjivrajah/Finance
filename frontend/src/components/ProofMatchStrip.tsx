import { motion, useReducedMotion } from 'motion/react'
import type { ProofCard, ProofTone } from '../api/client.ts'
import { RiveSlot } from './RiveSlot.tsx'

const TONE_INDEX: Record<ProofTone, number> = {
  neutral: 0,
  green: 1,
  amber: 2,
  red: 3,
}

const TONE_STROKE: Record<ProofTone, string> = {
  neutral: 'var(--color-muted-2)',
  green: 'var(--color-tier-auto)',
  amber: 'var(--color-tier-ask)',
  red: 'var(--color-tier-block)',
}

interface Props {
  cards: ProofCard[]
  tone: ProofTone
}

/**
 * Compact 3-way proof schematic (`Quotation ↔ Invoice ↔ Bank slip`) for ProofDrawer.
 * Hot-swaps to `src/assets/rive/proof-match.riv` (`ProofMatchSM`) when present.
 */
export function ProofMatchStrip({ cards, tone }: Props) {
  const reduced = useReducedMotion()
  const quote = cards.find((c) => c.role === 'quotation')
  const invoice = cards.find((c) => c.role === 'invoice')
  const bank = cards.find((c) => c.role === 'bank_slip')

  const hasQuote = Boolean(quote?.present)
  const hasInvoice = Boolean(invoice?.present)
  const hasBank = Boolean(bank?.present)

  const link1Active = hasQuote && hasInvoice
  const link2Active = hasInvoice && hasBank
  const link1Flagged = Boolean(quote?.flagged || invoice?.flagged)
  const link2Flagged = Boolean(invoice?.flagged || bank?.flagged)

  const nodeColor = (card?: ProofCard) => {
    if (!card?.present) return 'var(--color-line)'
    if (card.flagged) return tone === 'red' ? 'var(--color-tier-block)' : 'var(--color-tier-ask)'
    return 'var(--color-tier-auto)'
  }

  const linkColor = (active: boolean, flagged: boolean) => {
    if (!active) return 'var(--color-line)'
    if (flagged) return TONE_STROKE[tone]
    return 'var(--color-tier-auto)'
  }

  const nodes = [
    { key: 'quote', label: 'Quote', cx: 34, card: quote },
    { key: 'invoice', label: 'Invoice', cx: 136, card: invoice },
    { key: 'bank', label: 'Bank', cx: 238, card: bank },
  ]

  const fallback = (
    <div className={`rv-proof-strip rv-proof-strip--${tone}`} aria-hidden="true">
      <svg width="272" height="44" viewBox="0 0 272 44" fill="none">
        {/* Connector 1: Quote <-> Invoice */}
        <line
          x1="48"
          y1="16"
          x2="122"
          y2="16"
          stroke="var(--color-line)"
          strokeWidth="2"
          strokeDasharray={link1Active ? undefined : '4 4'}
          strokeLinecap="round"
        />
        {link1Active && (
          <motion.line
            x1="48"
            y1="16"
            x2="122"
            y2="16"
            stroke={linkColor(link1Active, link1Flagged)}
            strokeWidth="2.2"
            strokeLinecap="round"
            initial={reduced ? false : { pathLength: 0 }}
            animate={{ pathLength: 1 }}
            transition={{ duration: 0.42, ease: [0.22, 1, 0.36, 1] }}
          />
        )}

        {/* Connector 2: Invoice <-> Bank */}
        <line
          x1="150"
          y1="16"
          x2="224"
          y2="16"
          stroke="var(--color-line)"
          strokeWidth="2"
          strokeDasharray={link2Active ? undefined : '4 4'}
          strokeLinecap="round"
        />
        {link2Active && (
          <motion.line
            x1="150"
            y1="16"
            x2="224"
            y2="16"
            stroke={linkColor(link2Active, link2Flagged)}
            strokeWidth="2.2"
            strokeLinecap="round"
            initial={reduced ? false : { pathLength: 0 }}
            animate={{ pathLength: 1 }}
            transition={{ duration: 0.42, delay: 0.14, ease: [0.22, 1, 0.36, 1] }}
          />
        )}

        {/* 3 Proof Nodes */}
        {nodes.map((n, idx) => {
          const present = Boolean(n.card?.present)
          const flagged = Boolean(n.card?.flagged)
          const color = nodeColor(n.card)
          return (
            <g key={n.key}>
              {present && flagged && !reduced && (
                <motion.circle
                  cx={n.cx}
                  cy="16"
                  r="11"
                  stroke={color}
                  strokeWidth="1.5"
                  initial={{ scale: 0.9, opacity: 0.55 }}
                  animate={{ scale: [0.95, 1.25, 0.95], opacity: [0.5, 0, 0.5] }}
                  transition={{ duration: 2, repeat: Infinity, ease: 'easeInOut' }}
                  style={{ transformOrigin: `${n.cx}px 16px` }}
                />
              )}
              <motion.circle
                cx={n.cx}
                cy="16"
                r="10"
                fill={present ? color : 'var(--color-bg)'}
                stroke={color}
                strokeWidth="1.75"
                initial={reduced ? false : { scale: 0.7, opacity: 0 }}
                animate={{ scale: 1, opacity: 1 }}
                transition={{ type: 'spring', stiffness: 360, damping: 24, delay: idx * 0.08 }}
                style={{ transformOrigin: `${n.cx}px 16px` }}
              />
              {present && !flagged && (
                <path
                  d={`M${n.cx - 3.6} 16.2L${n.cx - 1} 18.7L${n.cx + 4} 13.7`}
                  stroke="var(--color-bg)"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              )}
              {present && flagged && (
                <g stroke="var(--color-bg)" strokeWidth="1.9" strokeLinecap="round">
                  <line x1={n.cx} y1="12.2" x2={n.cx} y2="16.8" />
                  <circle cx={n.cx} cy="19.6" r="0.95" fill="var(--color-bg)" stroke="none" />
                </g>
              )}
              <text
                x={n.cx}
                y="39"
                textAnchor="middle"
                className="rv-proof-label"
              >
                {n.label}
              </text>
            </g>
          )
        })}
      </svg>
    </div>
  )

  return (
    <RiveSlot
      name="proof-match"
      stateMachine="ProofMatchSM"
      width={272}
      height={44}
      inputs={{
        hasQuote,
        hasInvoice,
        hasBank,
        tone: TONE_INDEX[tone],
      }}
      fallback={fallback}
    />
  )
}
