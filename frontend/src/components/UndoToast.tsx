import { motion } from 'motion/react'
import { useEffect, useState } from 'react'
import { EASE_EXPO } from './motionCurves.ts'
import { UndoDispatchRing } from './RiveExtras.tsx'

export interface PendingSend {
  /** Follow-up IDs (default), standalone mail approval IDs, or invoice IDs waiting out their Undo window. */
  ids: number[]
  kind?: 'follow_up' | 'mail' | 'invoice'
  message: string
  /** `Date.now()` when the server's `send_after` passes. */
  deadline: number
  channel: 'email' | 'telegram' | 'mixed'
}

interface Props {
  pending: PendingSend
  onUndo: () => void
  onExpired: () => void
}

/** Dark bottom toast with live depleting 8s safety bar: "Reminder … · RM 4,200.00   Undo · 8s". */
export function UndoToast({ pending, onUndo, onExpired }: Props) {
  const [startedAt] = useState(() => Date.now())
  const [now, setNow] = useState(() => Date.now())
  const [busy, setBusy] = useState(false)
  const totalMs = Math.max(1000, pending.deadline - startedAt)
  const leftMs = Math.max(0, pending.deadline - now)
  const left = Math.max(0, Math.ceil(leftMs / 1000))
  const pct = Math.max(0, Math.min(100, (leftMs / totalMs) * 100))

  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 120)
    return () => window.clearInterval(t)
  }, [])

  useEffect(() => {
    if (left === 0 && !busy) onExpired()
  }, [left, busy, onExpired])

  return (
    <motion.div
      className="undo-toast"
      role="status"
      aria-live="polite"
      initial={{ opacity: 0, y: 16, x: '-50%', scale: 0.97 }}
      animate={{ opacity: 1, y: 0, x: '-50%', scale: 1 }}
      exit={{ opacity: 0, y: 12, x: '-50%', scale: 0.97 }}
      transition={{ duration: 0.22, ease: EASE_EXPO }}
    >
      <UndoDispatchRing progress={pct / 100} cancelling={busy} />
      <span className="undo-message">{pending.message}</span>
      <button
        type="button"
        className="undo-btn"
        disabled={busy || left === 0}
        onClick={() => {
          setBusy(true)
          onUndo()
        }}
        aria-label={`Undo, ${left} seconds left`}
      >
        {busy ? 'Undoing…' : `Undo · ${left}s`}
      </button>
      <span className="undo-progress-track" aria-hidden="true">
        <span className="undo-progress-fill" style={{ width: `${pct}%` }} />
      </span>
    </motion.div>
  )
}
