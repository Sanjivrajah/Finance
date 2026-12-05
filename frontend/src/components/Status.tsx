import type { ApprovalStatus, Clarity, Tier } from '../api/client.ts'
import { Icon } from './Icon.tsx'

const STATUS_LABEL: Record<ApprovalStatus, string> = {
  pending: 'Needs approval',
  blocked: 'Blocked',
  approved: 'Approved',
  rejected: 'Rejected',
  auto_posted: 'Auto-posted',
}

const STATUS_TONE: Record<ApprovalStatus, Tier | 'neutral'> = {
  pending: 'amber',
  blocked: 'red',
  approved: 'green',
  rejected: 'neutral',
  auto_posted: 'green',
}

export function TierDot({ tier }: { tier: Tier | null | 'neutral' }) {
  return <span className={`tier-dot tier-${tier ?? 'neutral'}`} aria-hidden="true" />
}

export function StatusPill({ status, label }: { status: ApprovalStatus; label?: string }) {
  const tone = STATUS_TONE[status]
  return (
    <span className={`status-pill tone-${tone}`}>
      <TierDot tier={tone} />
      <span className="status-pill-label">{label ?? STATUS_LABEL[status]}</span>
    </span>
  )
}

export function OutcomePill({ tier, label }: { tier: Tier; label: string }) {
  return (
    <span className={`outcome-pill tone-${tier}`}>
      <TierDot tier={tier} />
      {label}
    </span>
  )
}

export function ClarityTag({ clarity }: { clarity: Clarity }) {
  const icon = clarity === 'Clear' ? 'check' : clarity === 'Missing' ? 'minus' : 'alert'
  return (
    <span className={`clarity clarity-${clarity.toLowerCase()}`}>
      <Icon name={icon} size={12} />
      {clarity}
    </span>
  )
}
