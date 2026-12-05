import { formatRM, type FollowUpDetail, type GapSendResult } from '../api/client.ts'
import type { PendingSend } from '../components/UndoToast.tsx'

export function sendMessageFor(d: { counterparty_name: string; amount_sen: number; tab: string }): string {
  const what = d.tab === 'missing_receipt' ? 'Nudge' : d.tab === 'supplier_dispute' ? 'Credit note request' : 'Reminder'
  return `${what} approved for ${d.counterparty_name} · ${formatRM(d.amount_sen)}`
}

/** Turn approve-send responses into the one Undo toast (deadline = the server's remaining undo window). */
export function pendingFrom(results: { follow_up: FollowUpDetail }[]): PendingSend | null {
  const scheduled = results.map((r) => r.follow_up).filter((f) => f.undo_ms_left > 0)
  if (!scheduled.length) return null
  const first = scheduled[0]
  const channels = new Set(scheduled.map((f) => f.channel))
  return {
    ids: scheduled.map((f) => f.id),
    message:
      scheduled.length === 1
        ? sendMessageFor(first)
        : `${scheduled.length} messages approved · ${formatRM(scheduled.reduce((s, f) => s + f.amount_sen, 0))}`,
    deadline: Date.now() + Math.max(...scheduled.map((f) => f.undo_ms_left)),
    channel: channels.size === 1 ? first.channel : 'mixed',
  }
}

function joinNames(names: string[]): string {
  return names.length <= 2 ? names.join(' and ') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** Treasury's "Send both reminders": the same Undo toast, worded for the cash gap. */
export function pendingFromGap(res: Pick<GapSendResult, 'follow_ups'>): PendingSend | null {
  const pending = pendingFrom(res.follow_ups.map((follow_up) => ({ follow_up })))
  if (!pending) return null
  const sent = res.follow_ups.filter((f) => pending.ids.includes(f.id))
  const total = sent.reduce((s, f) => s + f.amount_sen, 0)
  return {
    ...pending,
    message: `${sent.length === 1 ? 'Reminder' : 'Reminders'} approved for ${joinNames(sent.map((f) => f.counterparty_name))} · ${formatRM(total)}`,
  }
}
