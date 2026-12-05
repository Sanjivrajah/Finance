import { invoiceApiEnabled, decideInvoiceVoice, endInvoiceVoice, invoicePdfUrl, startInvoiceVoice, turnInvoiceVoice } from '../api/liveInvoices.ts'
import {
  useCallback,
  useEffect,
  useImperativeHandle,
  useRef,
  useState,
  type FormEvent,
  type PointerEvent,
  type Ref,
} from 'react'
import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { SPRING_SNAPPY } from './motionCurves.ts'
import {
  answerVoiceCard,
  postVoiceTranscript,
  runVoiceTool,
  startVoiceSession,
  voiceTurn,
  endVoiceSession,
  type FollowUpDetail,
  type VoiceCard,
  type VoiceControl,
  type VoiceSession,
  type VoiceToolResult,
} from '../api/client.ts'
import { pendingFromGap, pendingFrom } from '../screens/followUpSend.ts'
import type { AgentPulse } from './AgentWorkforceDock.tsx'
import { Icon } from './Icon.tsx'
import { KiraAvatar } from './KiraAvatar.tsx'
import { SourcePills } from './SourcePill.tsx'
import type { PendingSend } from './UndoToast.tsx'
import {
  addBackendUsage,
  addUsage,
  connectLive,
  connectRealtime,
  emptyLiveUsage,
  emptyUsage,
  MicrophoneError,
  opened,
  type LiveUsage,
  type RealtimeCall,
  type Usage,
} from './voiceRealtime.ts'
import { eventId, functionCallOf, TranscriptGrouper, type FunctionCall, type TranscriptLine } from './voiceLive.ts'
import { kiraStateFor, type KiraMotionState, type VoiceActivity, type VoicePhase, type VoiceStatus } from './voiceStatus.ts'

export type { VoiceActivity, VoicePhase, VoiceStatus } from './voiceStatus.ts'

export interface VoiceHandle {
  toggle: () => void
  open: () => void
  close: () => void
}

export type IslandNavScreen = 'approvals' | 'follow-ups' | 'inbox' | 'ledger' | 'treasury'

interface Props {
  ref?: Ref<VoiceHandle>
  agentPulse?: AgentPulse | null
  onStatus: (status: VoiceStatus) => void
  onScheduled: (pending: PendingSend) => void
  onUndone: (followUpIds: number[]) => void
  onChanged: () => void
  onToast: (message: string) => void
  onNavigate?: (target: { screen: IslandNavScreen; id?: number | null }) => void
}

interface ChartBar {
  date: string
  label: string
  balance_sen: number
  kind: string
  below_buffer: boolean
}

interface ListRow {
  id: number | null
  label: string
  sub?: string
  amount?: string | null
  tone?: 'warn' | 'bad' | 'ok'
  screen?: IslandNavScreen
}

type IslandAnswer =
  | {
      kind: 'list'
      title: string
      rows: ListRow[]
      footerAction?: { label: string; screen: IslandNavScreen }
      emptyNote?: string
    }
  | {
      kind: 'chart'
      title: string
      cashToday: string
      lowestPoint: string
      lowestDate: string
      buffer: string
      bufferSen: number
      belowBuffer: boolean
      bars: ChartBar[]
      suggestion: string
      ctaLabel?: string
      ctaPrompt?: string
    }
  | {
      kind: 'text'
      title: string
      body: string
      tone?: 'bad' | 'normal'
      sources?: string[]
    }

function sourcesOf(results: VoiceToolResult[]): string[] {
  return [...new Set(results.flatMap((r) => (r.ui.sources ?? []).map((s) => s.source)))]
}

interface DoneBanner {
  text: string
  canUndo: boolean
}

const WAVE_BARS = 5

const sleep = (ms: number) => new Promise<void>((r) => window.setTimeout(r, ms))

const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

function withTimeout<T>(p: Promise<T>, ms: number, message: string): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const t = window.setTimeout(() => reject(new Error(message)), ms)
    p.then(
      (v) => {
        window.clearTimeout(t)
        resolve(v)
      },
      (e: unknown) => {
        window.clearTimeout(t)
        reject(e instanceof Error ? e : new Error(String(e)))
      },
    )
  })
}

/** How the voice model's function calls are answered: Realtime (one model) or GPT-Live (delegated backend). */
type CallChannel = 'realtime' | 'live'
/** A backend call for the same control within this window of the app running it is the same request. */
const CONTROL_DEDUPE_MS = 15_000

/** Why GPT-Live ended a call on its own (`session.closed.reason`), in the owner's words. */
const LIVE_CLOSE_REASONS: Record<string, string> = {
  expired: 'The voice call reached its time limit. Tap the mic to start again.',
  content: 'The voice call was ended by a safety filter. Tap the mic to start again.',
}

function targetNameFrom(args: Record<string, unknown>, card?: VoiceCard | null): string | null {
  for (const key of ['counterparty', 'customer', 'supplier', 'name', 'query', 'who']) {
    const v = args[key]
    if (typeof v === 'string' && v.trim()) return v.trim()
  }
  if (card?.title) {
    const clean = card.title.replace(/^(Send reminder to|Approve reminder to|Remind|Approve|Credit note to)\s+/i, '').trim()
    if (clean && clean.length <= 28) return clean
  }
  return null
}

function runningToolLabel(tool: string, args: Record<string, unknown> = {}, card?: VoiceCard | null): string {
  const who = targetNameFrom(args, card)
  switch (tool) {
    case 'get_cash_runway': {
      const d = Number(args.days)
      return `Checking ${Number.isFinite(d) && d > 0 ? d : 30}-day runway…`
    }
    case 'get_summary':
      return 'Checking your books and summary…'
    case 'list_approvals':
      return 'Checking pending approvals…'
    case 'check_emails':
      return 'Checking recent replies…'
    case 'search_company_knowledge':
      return 'Searching company knowledge…'
    case 'remember_fact':
      return 'Preparing a memory card…'
    case 'stage_chaser_reminder':
      return who ? `Drafting ${who} reminder…` : 'Drafting customer reminder…'
    case 'approve_and_send':
      return who ? `Preparing ${who} reminder…` : 'Preparing approval card…'
    case 'send_gap_reminders':
      return 'Drafting cash-gap reminders…'
    case 'log_cash_expense':
      return 'Checking expense against policy…'
    case 'confirm_action':
      return 'Sending confirmed action…'
    case 'cancel_action':
      return 'Closing card…'
    case 'undo_last_send':
      return 'Undoing scheduled send…'
    default:
      return `Checking ${tool.replace(/_/g, ' ')}…`
  }
}

function inferTypedActivity(text: string): string {
  const lower = text.toLowerCase()
  if (/payroll|runway|cash|buffer|short|forecast|14|30|60/.test(lower)) return 'Checking 30-day cash runway…'
  if (/kedai maju/.test(lower)) return 'Drafting Kedai Maju reminder…'
  if (/cafe bunga/.test(lower)) return 'Drafting Cafe Bunga reminder…'
  if (/apex/.test(lower)) return 'Drafting Apex Trading reminder…'
  if (/remind|chase|follow|overdue/.test(lower)) return 'Drafting customer reminder…'
  if (/approv|waiting|ok|pending|bill|due/.test(lower)) return 'Checking pending approvals and bills…'
  if (/spent|paid|expense|rm\s*\d/.test(lower)) return 'Checking expense against policy…'
  if (/undo|cancel|stop/.test(lower)) return 'Undoing scheduled send…'
  if (/yes|send it|confirm|go ahead|ok send/.test(lower)) return 'Sending confirmed action…'
  return 'Checking your live ledger…'
}

function pendingFromVoice(res: VoiceToolResult): PendingSend | null {
  const followUps: FollowUpDetail[] = res.ui.pending_send ?? []
  if (!followUps.length) return null
  return res.output.action === 'send_gap_reminders'
    ? pendingFromGap({ follow_ups: followUps })
    : pendingFrom(followUps.map((follow_up) => ({ follow_up })))
}

const INVOICE_INTENT = /^(?:please[, ]+)?(?:(?:draft|create|send) (?:an? )?)?(?:invoice|bill|charge)\s+.*\b(?:RM|MYR)\s*\d/i
const CONFIRM_INVOICE = /^(?:yes(?:,? (?:send|schedule) it)?|send it|confirm)[.!]?$/i
const DECLINE_INVOICE = /^(?:no|cancel|decline)[.!]?$/i

function agentLabelForCard(card: VoiceCard): string {
  switch (card.kind) {
    case 'message':
    case 'gap':
      return 'Chaser'
    case 'invoice':
      return 'Kira'
    case 'expense':
      return 'Collector'
    case 'approval':
      return 'Auditor'
    default:
      return 'Finance'
  }
}

function answerFromToolResult(res: VoiceToolResult): IslandAnswer | null {
  if (res.card) return null
  if (res.status === 'error' || res.status === 'refused') {
    return { kind: 'text', title: 'Could not complete that', body: res.say, tone: 'bad' }
  }
  const out = res.output ?? {}

  if (res.tool === 'get_cash_runway' && out.available !== false) {
    const rawBars = Array.isArray(out.bars) ? (out.bars as ChartBar[]) : []
    const customers = Array.isArray(out.customers_to_chase)
      ? (out.customers_to_chase as { customer?: string; amount?: string; days_late?: number }[])
      : []
    const belowBuffer = Boolean(out.below_buffer)
    const closesGap = Boolean(out.closes_gap)
    const lowestDate = String(out.lowest_point_date ?? '')
    const safetyBuffer = String(out.safety_buffer ?? 'RM 30,000')
    const cashToday = String(out.cash_today ?? '—')
    const lowestPoint = String(out.lowest_point ?? '—')
    const bufferSen = Number(out.buffer_sen ?? 3_000_000)

    const title = belowBuffer
      ? closesGap
        ? customers.length === 1
          ? 'Yes, if one customer pays soon'
          : 'Yes, if overdue customers pay'
        : `Cash dips below buffer on ${lowestDate}`
      : `Cash stays above ${safetyBuffer}`

    const firstCustomer = customers[0]?.customer
    const suggestion = belowBuffer && firstCustomer
      ? `${firstCustomer} owes ${customers[0]?.amount ?? 'an overdue balance'}. Sending a reminder helps lift ${lowestDate} back toward your ${safetyBuffer} buffer.`
      : res.say

    return {
      kind: 'chart',
      title,
      cashToday,
      lowestPoint,
      lowestDate,
      buffer: safetyBuffer,
      bufferSen,
      belowBuffer,
      bars: rawBars,
      suggestion,
      ctaLabel: belowBuffer && firstCustomer ? 'Send reminder' : undefined,
      ctaPrompt: belowBuffer && firstCustomer ? `Remind ${firstCustomer} to pay` : undefined,
    }
  }

  if (res.tool === 'check_emails') {
    const rawThreads = Array.isArray(out.inbox_threads)
      ? (out.inbox_threads as {
          counterparty?: string
          invoice_ref?: string | null
          amount?: string | null
          subject?: string | null
          snippet?: string | null
          has_pending_draft?: boolean
          approval_id?: number | null
          classification?: string | null
        }[])
      : []
    if (rawThreads.length > 0) {
      const counts = (out.inbox_counts ?? {}) as { all?: number; needs_ok?: number }
      const total = Number(counts.all ?? rawThreads.length)
      const needsOk = Number(counts.needs_ok ?? 0)
      const rows: ListRow[] = rawThreads.slice(0, 5).map((t) => ({
        id: t.has_pending_draft && typeof t.approval_id === 'number' ? t.approval_id : null,
        label: t.invoice_ref ? `${t.counterparty ?? 'Email'} · ${t.invoice_ref}` : String(t.counterparty ?? 'Email'),
        sub: t.has_pending_draft ? 'Needs your OK · draft ready' : (t.subject || t.snippet || 'Email thread'),
        amount: t.amount ?? null,
        tone: t.has_pending_draft ? 'warn' : t.classification === 'dispute' ? 'bad' : undefined,
        screen: t.has_pending_draft && t.approval_id ? 'approvals' : 'inbox',
      }))
      return {
        kind: 'list',
        title: needsOk > 0 ? `${total} threads in Inbox · ${needsOk} needs OK` : `${total} thread${total === 1 ? '' : 's'} in Inbox`,
        rows,
        footerAction: { label: 'Open in Inbox', screen: 'inbox' },
      }
    }

    const rawEmails = Array.isArray(out.emails)
      ? (out.emails as {
          counterparty?: string
          invoice_ref?: string | null
          amount?: string | null
          summary?: string | null
          reply_draft_waiting?: boolean
          approval_id?: number | null
        }[])
      : []
    const count = Number(out.count ?? rawEmails.length)
    const rows: ListRow[] = rawEmails.slice(0, 5).map((em) => ({
      id: em.reply_draft_waiting && typeof em.approval_id === 'number' ? em.approval_id : null,
      label: em.invoice_ref ? `${em.counterparty ?? 'Email'} · ${em.invoice_ref}` : String(em.counterparty ?? 'Email'),
      sub: em.reply_draft_waiting ? 'Reply draft waiting for your OK' : (em.summary ?? 'Recent email'),
      amount: em.amount ?? null,
      tone: em.reply_draft_waiting ? 'warn' : undefined,
      screen: em.reply_draft_waiting && em.approval_id ? 'approvals' : 'inbox',
    }))
    return {
      kind: 'list',
      title: count > 0 ? `${count} recent email${count === 1 ? '' : 's'} in Inbox` : 'Inbox is quiet',
      rows,
      footerAction: { label: 'Open in Inbox', screen: 'inbox' },
      emptyNote: 'No new emails in the last 24 hours.',
    }
  }

  if (res.tool === 'list_approvals') {
    const rawItems = Array.isArray(out.items)
      ? (out.items as { approval_id?: number; what?: string; amount?: string | null; status?: string }[])
      : []
    const needsCount = Number(out.needs_your_ok ?? rawItems.length)
    const heldCount = Number(out.held_back ?? 0)
    const total = needsCount + heldCount
    const rows: ListRow[] = rawItems.slice(0, 5).map((item) => ({
      id: typeof item.approval_id === 'number' ? item.approval_id : null,
      label: String(item.what ?? 'Pending item'),
      sub: item.status === 'held back' ? 'Held back by policy' : 'Needs your OK',
      amount: item.amount ?? null,
      tone: item.status === 'held back' ? 'bad' : 'warn',
      screen: 'approvals',
    }))
    return {
      kind: 'list',
      title: total > 0 ? `${total} item${total === 1 ? '' : 's'} waiting for you` : 'All clear · nothing waiting',
      rows,
      footerAction: { label: 'Open in Approvals', screen: 'approvals' },
      emptyNote: 'Everything is caught up right now.',
    }
  }

  if (res.tool === 'get_summary') {
    const rows: ListRow[] = []
    if (typeof out.cash_today === 'string') {
      rows.push({ id: null, label: 'Cash on hand', sub: 'Treasury snapshot', amount: out.cash_today, screen: 'treasury' })
    }
    if (typeof out.owed_to_you === 'string') {
      rows.push({ id: null, label: 'Customers owe you', sub: 'Open follow-ups', amount: out.owed_to_you, screen: 'follow-ups' })
    }
    if (typeof out.needs_you === 'number' || typeof out.needs_your_ok === 'number') {
      const n = Number(out.needs_you ?? out.needs_your_ok ?? 0)
      rows.push({
        id: null,
        label: 'Waiting for your OK',
        sub: n > 0 ? 'Tap to review in Approvals' : 'All clear',
        amount: `${n} item${n === 1 ? '' : 's'}`,
        tone: n > 0 ? 'warn' : 'ok',
        screen: 'approvals',
      })
    }
    if (rows.length > 0) {
      return {
        kind: 'list',
        title: 'Morning briefing',
        rows,
        footerAction: { label: 'Open in Books', screen: 'ledger' },
      }
    }
  }

  if (res.say) {
    const sources = sourcesOf([res])
    return { kind: 'text', title: 'Finance', body: res.say, sources: sources.length ? sources : undefined }
  }
  return null
}

/** 7-state Dynamic Island ("Ask Finance"): Resting → Prompt/Listening → Thinking → List/Approval/Chart → Done. */
export function VoiceCFO(props: Props) {
  const { ref, agentPulse, onStatus, onNavigate } = props
  const reduced = Boolean(useReducedMotion())
  const [open, setOpen] = useState(false)
  const [phase, setPhase] = useState<VoicePhase>('idle')
  const [activity, setActivity] = useState<VoiceActivity>('idle')
  const [mode, setMode] = useState<'live' | 'typed'>('typed')
  const [thinkingLabel, setThinkingLabel] = useState<string | null>(null)
  const [answer, setAnswer] = useState<IslandAnswer | null>(null)
  const [card, setCard] = useState<VoiceCard | null>(null)
  const [doneBanner, setDoneBanner] = useState<DoneBanner | null>(null)
  const [muted, setMuted] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [draft, setDraft] = useState('')
  const [mouthVol, setMouthVol] = useState(0)
  const [dockGaze, setDockGaze] = useState<{ x: number; y: number }>({ x: 0, y: 0 })

  const propsRef = useRef(props)
  const sessionRef = useRef<Pick<VoiceSession, 'session_id'> | null>(null)
  const callRef = useRef<RealtimeCall | null>(null)
  const audioRef = useRef<HTMLAudioElement | null>(null)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const waveBarRefs = useRef<(HTMLSpanElement | null)[]>([])
  const startedAt = useRef(0)
  const ending = useRef(false)
  const openRef = useRef(false)
  const phaseRef = useRef<VoicePhase>('idle')
  const activityRef = useRef<VoiceActivity>('idle')
  const mutedRef = useRef(false)
  const reducedRef = useRef(reduced)
  const handled = useRef(new Set<string>())
  const pendingSources = useRef<string[]>([])
  const waiting = useRef(new Map<string, { promise: Promise<void>; done: () => void }>())
  const usage = useRef<Usage>(emptyUsage())
  const audioCtx = useRef<AudioContext | null>(null)
  const analysers = useRef<{ local: AnalyserNode | null; remote: AnalyserNode | null }>({ local: null, remote: null })
  const doneTimerRef = useRef<number | null>(null)
  const finishRef = useRef<(reason: 'hangup' | 'close' | 'lost') => Promise<void>>(async () => undefined)
  const cardRef = useRef<VoiceCard | null>(null)
  // GPT-Live: transcript grouping, backend calls per delegation, voice + backend usage, session start / close
  const liveRef = useRef(false)
  const grouper = useRef<TranscriptGrouper | null>(null)
  const liveLineRef = useRef<(line: TranscriptLine) => void>(() => undefined)
  const pendingPosts = useRef(new Set<Promise<unknown>>())
  const backendCalls = useRef(new Map<string, FunctionCall[]>())
  const seenResponses = useRef(new Set<string>())
  const liveUsage = useRef<LiveUsage>(emptyLiveUsage())
  const liveStarted = useRef<(() => void) | null>(null)
  const liveClosed = useRef<(() => void) | null>(null)
  const liveCloseReason = useRef<string | null>(null)
  // the last card / undo control the app ran from the owner's words (so the backend handing it over too is a no-op)
  const lastControl = useRef<{ name: string; at: number; cardId: string | null; output: Record<string, unknown> } | null>(null)

  useEffect(() => {
    propsRef.current = props
    openRef.current = open
    phaseRef.current = phase
    activityRef.current = activity
    mutedRef.current = muted
    reducedRef.current = reduced
    cardRef.current = card
  }, [props, open, phase, activity, muted, reduced, card])

  const clearDoneTimer = useCallback(() => {
    if (doneTimerRef.current) {
      window.clearTimeout(doneTimerRef.current)
      doneTimerRef.current = null
    }
  }, [])

  const showDoneBanner = useCallback(
    (text: string, canUndo: boolean, duration = 6500) => {
      clearDoneTimer()
      setCard(null)
      setAnswer(null)
      setThinkingLabel(null)
      setDoneBanner({ text, canUndo })
      doneTimerRef.current = window.setTimeout(() => {
        setDoneBanner(null)
        setOpen(false)
        // a live call stays online in the background (the owner can still say "undo"); a typed session ends
        if (!callRef.current) void finishRef.current('close')
        doneTimerRef.current = null
      }, duration)
    },
    [clearDoneTimer],
  )

  useEffect(() => clearDoneTimer, [clearDoneTimer])

  useEffect(() => {
    onStatus({ open, phase, activity })
  }, [open, phase, activity, onStatus])

  const lastInvoiceSend = useRef(false)
  const invoicePreviewId = useRef<number | null>(null)
  // Audio analyser setup for live voice waveform & Kira lip-sync
  const attachAudio = useCallback((stream: MediaStream, which: 'local' | 'remote') => {
    try {
      const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
      if (!Ctx) return
      const ctx = audioCtx.current ?? new Ctx()
      audioCtx.current = ctx
      void ctx.resume()
      const node = ctx.createAnalyser()
      node.fftSize = 64
      node.smoothingTimeConstant = 0.72
      ctx.createMediaStreamSource(stream).connect(node)
      analysers.current[which] = node
    } catch {
      // waveform falls back to gentle ambient motion
    }
  }, [])

  // Live audio level loop for waveform bars + Kira lip-sync
  useEffect(() => {
    if (!open) return
    const local = new Uint8Array(32)
    const remote = new Uint8Array(32)
    let raf = 0
    let lastMouthAt = 0

    const frame = (t: number) => {
      const loc = analysers.current.local
      const rem = analysers.current.remote
      if (loc) loc.getByteFrequencyData(local)
      if (rem) rem.getByteFrequencyData(remote)

      let sum = 0
      let remSum = 0
      for (let i = 2; i < 24; i += 1) {
        const lv = mutedRef.current ? 0 : (local[i] ?? 0)
        const rv = remote[i] ?? 0
        sum += Math.max(lv, rv)
        remSum += rv
      }
      const act = activityRef.current
      const raw = Math.min(1, sum / (22 * 170))
      const rawRemote = Math.min(1, remSum / (22 * 165))
      const synthetic =
        act === 'speaking'
          ? 0.42 + Math.sin(t * 0.011) * 0.24
          : act === 'listening'
            ? 0.22 + Math.sin(t * 0.005) * 0.1
            : 0.12
      const level = Math.max(raw, synthetic)

      if (t - lastMouthAt > 56) {
        lastMouthAt = t
        setMouthVol(act === 'speaking' ? Math.max(rawRemote, 0.35 + Math.sin(t * 0.014) * 0.28) : 0)
      }

      for (let i = 0; i < WAVE_BARS; i += 1) {
        const el = waveBarRefs.current[i]
        if (!el) continue
        const centerWeight = 1 - Math.abs(i - 2) * 0.22
        const wave = mutedRef.current
          ? 0.2
          : Math.min(1, Math.max(0.22, level * centerWeight * (0.75 + Math.sin(t * 0.009 + i * 1.1) * 0.35)))
        el.style.transform = `scaleY(${wave.toFixed(2)})`
      }

      raf = window.requestAnimationFrame(frame)
    }
    raf = window.requestAnimationFrame(frame)
    return () => window.cancelAnimationFrame(raf)
  }, [open])

  // ------------------------------------------------------------------ applying tool results

  const applyResult = useCallback(
    (res: VoiceToolResult) => {
      if (res.card?.kind === 'invoice' && typeof res.output.invoice_id === 'number') invoicePreviewId.current = res.output.invoice_id
      const invoice = res.ui.pending_invoice_send
      if (invoice) {
        const deadline = Date.now() + invoice.undo_ms_left
        propsRef.current.onScheduled({
          ids: [invoice.id], kind: 'invoice', channel: 'email', deadline,
          message: `Sending ${invoice.invoice_number} to ${invoice.customer_name}`,
        })
        lastInvoiceSend.current = true
        showDoneBanner('Invoice scheduled', true, invoice.undo_ms_left)
        return
      }
      if (res.ui.undone_invoices?.length) {
        lastInvoiceSend.current = false
        propsRef.current.onUndone(res.ui.undone_invoices)
        showDoneBanner('Delivery undone. Invoice back in drafts.', false)
        return
      }
      if (res.card) {
        setDoneBanner(null)
        setAnswer(null)
        setCard(res.card)
        if (res.card.state === 'pending') setOpen(true) // a card needs the owner: re-expand from the collapsed pill
      }
      const pending = pendingFromVoice(res)
      if (pending) {
        lastInvoiceSend.current = false
        propsRef.current.onScheduled(pending)
      }
      if (res.ui.undone?.length) {
        propsRef.current.onUndone(res.ui.undone)
        propsRef.current.onChanged()
        showDoneBanner('Undid scheduled send', false)
        return
      }
      if (res.status === 'done') {
        propsRef.current.onChanged()
        const label = res.card?.title ? res.card.title.replace(/^Send\s+/i, 'Sent ') : res.say
        showDoneBanner(label.length > 68 ? `${label.slice(0, 65)}…` : label, Boolean(pending))
        return
      }
      if (res.status === 'cancelled') {
        setCard(null)
        setAnswer(null)
        return
      }
      if (!res.card) {
        const built = answerFromToolResult(res)
        if (built) setAnswer(built)
      }
    },
    [showDoneBanner],
  )

  // ------------------------------------------------------------------ realtime events

  const waitForTranscripts = useCallback(async (ms: number) => {
    const all = [...waiting.current.values()].map((w) => w.promise)
    if (all.length) await Promise.race([Promise.all(all), sleep(ms)])
  }, [])

  /** GPT-Live: before a card decision is checked, let the owner finish their sentence, close it as a line and
   *  wait until it is stored — the backend accepts "yes" only from the owner's latest stored line. */
  const settleOwnerSpeech = useCallback(async () => {
    const g = grouper.current
    if (g) {
      const until = performance.now() + 1500
      while (g.hasOpenLine('user') && !g.quietFor('user', 350) && performance.now() < until) await sleep(80)
      g.flush('user')
    }
    const posts = [...pendingPosts.current]
    if (posts.length) await Promise.race([Promise.allSettled(posts), sleep(3000)])
  }, [])

  const runCalls = useCallback(
    async (calls: FunctionCall[], channel: CallChannel = 'realtime') => {
      const sid = sessionRef.current?.session_id
      const call = callRef.current
      if (!sid || !call) return
      let submitted = 0
      for (const c of calls) {
        if (handled.current.has(c.call_id)) continue
        handled.current.add(c.call_id)
        // GPT-Live: the voice model may also hand over a yes / undo the app already ran from the owner's words —
        // answer with that result instead of running it twice (a second undo would report "nothing to undo")
        const ran = lastControl.current
        const sameCard = c.name === 'undo_last_send' || (ran?.cardId != null && ran.cardId === cardRef.current?.id)
        if (channel === 'live' && ran && ran.name === c.name && sameCard && performance.now() - ran.at < CONTROL_DEDUPE_MS) {
          const output = { ...ran.output, note: "Already done by the application from the owner's words." }
          call.send({ type: 'response.item.create', event_id: eventId('tool_result'), item: { type: 'function_call_output', call_id: c.call_id, output: JSON.stringify(output) } })
          submitted += 1
          continue
        }
        let args: Record<string, unknown> = {}
        try {
          args = c.arguments ? (JSON.parse(c.arguments) as Record<string, unknown>) : {}
        } catch {
          args = {}
        }
        setThinkingLabel(runningToolLabel(c.name, args))
        const started = performance.now()
        // the owner's words are transcribed a little after they are spoken: let the "yes" land before it is checked
        if (c.name === 'confirm_action' || c.name === 'cancel_action') {
          if (channel === 'live') await settleOwnerSpeech()
          else await waitForTranscripts(3500)
        }
        let output: Record<string, unknown>
        try {
          const res = await runVoiceTool(sid, c.name, args, c.call_id)
          if (res.ui.sources?.length) {
            pendingSources.current = [...new Set([...pendingSources.current, ...sourcesOf([res])])]
          }
          const elapsedTool = performance.now() - started
          if (!reducedRef.current && elapsedTool < 220) await sleep(220 - elapsedTool)
          // GPT-Live: the app may have run the owner's yes from their words first — nothing more to show
          const alreadyDone = channel === 'live' && res.status === 'error' && res.output.card_state === 'confirmed'
          if (res.status === 'done' && c.name === 'confirm_action') lastControl.current = null // a new send: a later undo is new too
          if (!alreadyDone) applyResult(res)
          output = res.output
        } catch (err) {
          const message = err instanceof Error ? err.message : 'That tool failed.'
          setAnswer({ kind: 'text', title: 'Something went wrong', body: message, tone: 'bad' })
          output = { status: 'error', say: `${message} Nothing was changed.` }
        } finally {
          setThinkingLabel(null)
        }
        const result = { type: 'function_call_output', call_id: c.call_id, output: JSON.stringify(output) }
        if (channel === 'live') call.send({ type: 'response.item.create', event_id: eventId('tool_result'), item: result })
        else call.send({ type: 'conversation.item.create', item: result })
        submitted += 1
      }
      // GPT-Live: continue the backend once every result is in (an extra response.create with nothing new is an error)
      if (channel === 'live') {
        if (submitted) call.send({ type: 'response.create', event_id: eventId('continue') })
      } else {
        call.send({ type: 'response.create' })
      }
    },
    [applyResult, settleOwnerSpeech, waitForTranscripts],
  )

  const onRealtimeEvent = useCallback(
    (ev: Record<string, unknown>) => {
      const type = String(ev.type ?? '')
      const sid = sessionRef.current?.session_id
      switch (type) {
        case 'input_audio_buffer.speech_started':
          setActivity('listening')
          break
        case 'input_audio_buffer.committed': {
          const id = String(ev.item_id ?? '')
          if (id && !waiting.current.has(id)) {
            let done: () => void = () => undefined
            const promise = new Promise<void>((resolve) => (done = resolve))
            waiting.current.set(id, { promise, done })
          }
          setAnswer(null)
          setActivity('thinking')
          setThinkingLabel('Thinking…')
          break
        }
        case 'conversation.item.input_audio_transcription.completed':
        case 'conversation.item.input_audio_transcription.failed': {
          const id = String(ev.item_id ?? '')
          const text = String(ev.transcript ?? '').trim()
          const release = () => {
            waiting.current.get(id)?.done()
            waiting.current.delete(id)
          }
          if (type.endsWith('completed') && text && sid) {
            postVoiceTranscript(sid, 'user', text, 'speech', id).catch(() => undefined).finally(release)
          } else release()
          break
        }
        case 'response.created':
          setActivity('thinking')
          break
        case 'response.output_item.added': {
          const item = (ev.item ?? {}) as { type?: string; name?: string; call_id?: string }
          if (item.type === 'function_call' && item.name && item.call_id) {
            setThinkingLabel(runningToolLabel(item.name))
            setActivity('thinking')
          }
          break
        }
        case 'output_audio_buffer.started':
          setThinkingLabel(null)
          setActivity('speaking')
          break
        case 'output_audio_buffer.stopped':
        case 'output_audio_buffer.cleared':
          setActivity('listening')
          break
        case 'response.output_audio_transcript.done':
        case 'response.audio_transcript.done': {
          const text = String(ev.transcript ?? '').trim()
          if (text && sid) {
            const sources = pendingSources.current
            pendingSources.current = []
            setAnswer((prev) =>
              prev && (prev.kind === 'chart' || prev.kind === 'list')
                ? prev
                : { kind: 'text', title: 'Finance', body: text, sources: sources.length ? sources : undefined },
            )
            postVoiceTranscript(sid, 'assistant', text, 'speech', String(ev.item_id ?? '')).catch(() => undefined)
          }
          break
        }
        case 'response.done': {
          const response = (ev.response ?? {}) as { output?: Record<string, unknown>[]; usage?: unknown }
          usage.current = addUsage(usage.current, response.usage)
          const calls = (response.output ?? [])
            .filter((o) => o.type === 'function_call')
            .map((o) => ({ name: String(o.name), arguments: String(o.arguments ?? ''), call_id: String(o.call_id) }))
          if (calls.length) void runCalls(calls)
          else {
            setThinkingLabel(null)
            if (activityRef.current === 'thinking') setActivity('listening')
          }
          break
        }
        case 'error': {
          const err = (ev.error ?? {}) as { message?: string; code?: string }
          if (err.code === 'response_cancel_not_active') break
          setThinkingLabel(null)
          setAnswer({ kind: 'text', title: 'Voice error', body: err.message ?? 'The voice model reported an error.', tone: 'bad' })
          break
        }
        default:
          break
      }
    },
    [runCalls],
  )

  // ------------------------------------------------------------------ GPT-Live events

  /** Keep a transcript POST in flight visible to `settleOwnerSpeech` / `finish`. */
  const track = useCallback(<T,>(p: Promise<T>): Promise<T | undefined> => {
    const guarded = p.catch(() => undefined)
    pendingPosts.current.add(guarded)
    void guarded.finally(() => pendingPosts.current.delete(guarded))
    return guarded
  }, [])

  /** GPT-Live: run the card / undo control the owner's own words asked for (the server re-checks the yes), then
   *  tell the voice model the outcome to say. Not left to the voice model: it sometimes answers "sending that now"
   *  without handing the yes over. */
  const runControl = useCallback(
    async (name: VoiceControl, spoken: string) => {
      const sid = sessionRef.current?.session_id
      if (!sid) return
      const c = cardRef.current
      const args: Record<string, unknown> = name !== 'undo_last_send' && c?.state === 'pending' ? { confirmation_id: c.id } : {}
      setThinkingLabel(runningToolLabel(name, args, c))
      let res: VoiceToolResult
      try {
        res = await runVoiceTool(sid, name, args, eventId('control'))
      } catch (err) {
        setAnswer({ kind: 'text', title: 'Could not complete that', body: err instanceof Error ? err.message : 'That did not go through.', tone: 'bad' })
        return
      } finally {
        setThinkingLabel(null)
      }
      const nothingToUndo = name === 'undo_last_send' && res.status !== 'done'
      const alreadyDone = res.status === 'error' && res.output.card_state === 'confirmed' // the backend ran it first
      if (nothingToUndo || alreadyDone) return
      applyResult(res)
      if (res.status === 'done' || res.status === 'cancelled') {
        lastControl.current = { name, at: performance.now(), cardId: name === 'undo_last_send' ? null : (c?.id ?? null), output: res.output }
      }
      callRef.current?.send({
        type: 'session.commentary.append',
        event_id: eventId('control'),
        delegation_id: null,
        content: `The owner said "${spoken.slice(0, 200)}". The application ran it. Result: ${res.say} Tell the owner in one short sentence.`,
      })
    },
    [applyResult],
  )

  const handleInvoiceTranscript = useCallback(async (text: string, current: VoiceCard | null) => {
    if (!invoiceApiEnabled) return false
    const invoiceCommand = INVOICE_INTENT.test(text)
    const invoiceDecision = current?.kind === 'invoice' && (CONFIRM_INVOICE.test(text) || DECLINE_INVOICE.test(text))
    const invoiceUndo = /^undo[.!]?$/i.test(text) && lastInvoiceSend.current
    if (!invoiceCommand && !invoiceDecision && !invoiceUndo) return false
    const sid = sessionRef.current?.session_id
    if (!sid) return false
    const result = await turnInvoiceVoice(sid, text)
    for (const tool of result.results) applyResult(tool)
    if (!result.results.length && result.reply) setAnswer({ kind: 'text', title: 'Finance', body: result.reply })
    return true
  }, [applyResult])

  /** A whole line from the grouped GPT-Live captions: audit it, show the Voice CFO's words, and correct the voice
   *  model when the server flags an amount no tool gave it or a "sent / done" claim when nothing ran. */
  const onLiveLine = useCallback(
    (line: TranscriptLine) => {
      const sid = sessionRef.current?.session_id
      if (!sid) return
      if (line.role === 'user') {
        void handleInvoiceTranscript(line.text.trim(), cardRef.current).then((handled) => {
          if (handled) return
          return track(postVoiceTranscript(sid, 'user', line.text, 'speech', `live:${line.startMs}`)).then((res) => {
            if (res?.control_intent) void runControl(res.control_intent, line.text)
          })
        }).catch((err: unknown) => propsRef.current.onToast(err instanceof Error ? err.message : 'Could not prepare invoice.'))
        return
      }
      const sources = pendingSources.current
      pendingSources.current = []
      setAnswer((prev) =>
        prev && (prev.kind === 'chart' || prev.kind === 'list')
          ? prev
          : { kind: 'text', title: 'Finance', body: line.text, sources: sources.length ? sources : undefined },
      )
      if (activityRef.current === 'speaking') setActivity('listening')
      void track(postVoiceTranscript(sid, 'assistant', line.text, 'speech', `live:${line.startMs}`)).then((res) => {
        if (!res) return
        const fixes: string[] = []
        if (res.unconfirmed_claim) {
          fixes.push('Correction: nothing has been sent, approved, logged or saved yet. Tell the owner that plainly in one short sentence.')
        }
        if (res.unverified_amounts.length) {
          fixes.push(
            `Correction: you said ${res.unverified_amounts.join(', ')}, which the backend did not give you. Say you misspoke and use only amounts from the backend's result.`,
          )
        }
        if (fixes.length) {
          setAnswer({ kind: 'text', title: 'Correcting that', body: res.unconfirmed_claim ? 'Not done yet — nothing was sent, approved or saved.' : `Unverified amount: ${res.unverified_amounts.join(', ')}`, tone: 'bad' })
          callRef.current?.send({ type: 'session.instructions.append', event_id: eventId('fix'), delegation_id: null, content: fixes.join(' ') })
        }
      })
    },
    [handleInvoiceTranscript, runControl, track],
  )

  useEffect(() => {
    liveLineRef.current = onLiveLine
  }, [onLiveLine])

  /** Nested Responses events of the delegated backend model (one `response.event` envelope each). */
  const onBackendEvent = useCallback(
    (delegationId: string, inner: unknown) => {
      const e = (inner ?? {}) as { type?: unknown; item?: unknown; response?: { id?: unknown; usage?: unknown; error?: { message?: unknown } } }
      switch (e.type) {
        case 'response.output_item.added': {
          const item = (e.item ?? {}) as { type?: unknown; name?: unknown }
          if (item.type === 'function_call' && typeof item.name === 'string') {
            setThinkingLabel(runningToolLabel(item.name))
            setActivity('thinking')
          }
          break
        }
        case 'response.output_item.done': {
          // the finished item carries name + arguments + call_id (the forwarded lifecycle snapshots don't)
          const fc = functionCallOf(e.item)
          if (fc) backendCalls.current.set(delegationId, [...(backendCalls.current.get(delegationId) ?? []), fc])
          break
        }
        case 'response.completed':
        case 'response.incomplete':
        case 'response.failed': {
          const rid = typeof e.response?.id === 'string' ? e.response.id : ''
          if (rid && !seenResponses.current.has(rid)) {
            seenResponses.current.add(rid)
            liveUsage.current = addBackendUsage(liveUsage.current, e.response?.usage)
          }
          const calls = backendCalls.current.get(delegationId) ?? []
          backendCalls.current.delete(delegationId)
          if (e.type === 'response.failed') {
            setThinkingLabel(null)
            const why = typeof e.response?.error?.message === 'string' ? e.response.error.message : 'The backend could not finish that.'
            setAnswer({ kind: 'text', title: 'Could not complete that', body: `${why} Nothing was changed.`, tone: 'bad' })
          } else if (calls.length) {
            void runCalls(calls, 'live')
          } else {
            setThinkingLabel(null)
          }
          break
        }
        default:
          break
      }
    },
    [runCalls],
  )

  const onLiveEvent = useCallback(
    (ev: Record<string, unknown>) => {
      const type = String(ev.type ?? '')
      const g = grouper.current
      switch (type) {
        case 'session.started':
          liveStarted.current?.()
          break
        case 'session.input_transcript.delta':
          g?.add('user', String(ev.delta ?? ''), num(ev.start_ms))
          if (activityRef.current !== 'thinking') setActivity('listening')
          break
        case 'session.output_transcript.delta':
          g?.add('assistant', String(ev.delta ?? ''), num(ev.start_ms))
          setThinkingLabel(null)
          setActivity('speaking')
          break
        case 'session.delegation.created':
          // the owner's request is complete enough to hand over: close their line so the backend can check it
          g?.flush('user')
          setAnswer(null)
          setActivity('thinking')
          setThinkingLabel('Thinking…')
          break
        case 'response.event':
          onBackendEvent(String(ev.delegation_id ?? ''), ev.event)
          break
        case 'session.usage.updated':
        case 'session.closed': {
          const seconds = num(((ev.usage ?? {}) as { seconds?: unknown }).seconds)
          if (seconds) liveUsage.current = { ...liveUsage.current, live_seconds: seconds } // cumulative: replace, never add
          if (type === 'session.closed') {
            liveCloseReason.current = String(ev.reason ?? 'close_requested')
            liveClosed.current?.()
          }
          break
        }
        case 'error': {
          const err = (ev.error ?? {}) as { message?: string }
          setThinkingLabel(null)
          setAnswer({ kind: 'text', title: 'Voice error', body: err.message ?? 'The voice model reported an error.', tone: 'bad' })
          break
        }
        default:
          break
      }
    },
    [onBackendEvent],
  )

  // ------------------------------------------------------------------ session lifecycle

  const teardownAudio = useCallback(() => {
    analysers.current = { local: null, remote: null }
    const ctx = audioCtx.current
    audioCtx.current = null
    if (ctx) void ctx.close().catch(() => undefined)
  }, [])

  const finish = useCallback(
    async (reason: 'hangup' | 'close' | 'lost') => {
      if (ending.current) return
      ending.current = true
      const sid = sessionRef.current?.session_id
      const duration = startedAt.current ? Date.now() - startedAt.current : 0
      const call = callRef.current
      const live = liveRef.current
      callRef.current = null
      setPhase('ended')
      setActivity('ended')
      setThinkingLabel(null)
      if (reason === 'lost') {
        setError(LIVE_CLOSE_REASONS[liveCloseReason.current ?? ''] ?? 'Voice connection was lost. Type below or tap the mic to reconnect.')
      }
      if (live) {
        grouper.current?.flushAll() // the last words are part of the trail
        // graceful close: keep the transport up until session.closed brings the final voice usage
        if (call && reason !== 'lost' && liveCloseReason.current === null) {
          const closed = new Promise<void>((resolve) => (liveClosed.current = resolve))
          call.send({ type: 'session.close', event_id: eventId('close') })
          await Promise.race([closed, sleep(4000)])
        }
        const posts = [...pendingPosts.current]
        if (posts.length) await Promise.race([Promise.allSettled(posts), sleep(2000)])
        grouper.current?.dispose()
        grouper.current = null
      }
      call?.close()
      if (audioRef.current) {
        audioRef.current.pause()
        audioRef.current.srcObject = null
      }
      teardownAudio()
      if (sid) {
        const u: Record<string, number> = live ? { ...liveUsage.current } : { ...usage.current }
        const hasUsage = Object.values(u).some((v) => v > 0)
        try {
          if (invoiceApiEnabled) await endInvoiceVoice(sid, duration)
          else await endVoiceSession(sid, duration, hasUsage ? u : null)
        } catch {
          // ignore
        }
      }
    },
    [teardownAudio],
  )

  const begin = useCallback(async () => {
    ending.current = false
    handled.current.clear()
    waiting.current.clear()
    usage.current = emptyUsage()
    liveRef.current = false
    grouper.current?.dispose()
    grouper.current = null
    pendingPosts.current.clear()
    backendCalls.current.clear()
    seenResponses.current.clear()
    liveUsage.current = emptyLiveUsage()
    liveStarted.current = null
    liveClosed.current = null
    liveCloseReason.current = null
    lastControl.current = null
    clearDoneTimer()
    setDoneBanner(null)
    setError(null)
    setThinkingLabel(null)
    setAnswer(null)
    setCard(null)
    setMuted(false)
    setDraft('')
    sessionRef.current = null
    setPhase('connecting')
    setActivity('connecting')
    let s: VoiceSession | Awaited<ReturnType<typeof startInvoiceVoice>>
    try {
      s = invoiceApiEnabled ? await startInvoiceVoice() : await startVoiceSession()
      lastInvoiceSend.current = false
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start session.')
      setPhase('ended')
      setActivity('ended')
      return
    }
    if (!openRef.current) {
      void (invoiceApiEnabled ? endInvoiceVoice(s.session_id, 0) : endVoiceSession(s.session_id, 0, null)).catch(() => undefined)
      return
    }
    sessionRef.current = s
    startedAt.current = Date.now()

    const isLive = s.provider === 'live'
    if ('client_secret' in s && (isLive || (s.provider === 'openai' && s.client_secret)) && audioRef.current) {
      let started: Promise<void> = Promise.resolve()
      if (isLive) {
        liveRef.current = true
        grouper.current = new TranscriptGrouper((line) => liveLineRef.current(line))
        started = new Promise<void>((resolve) => (liveStarted.current = resolve))
      }
      try {
        const call = await (isLive ? connectLive : connectRealtime)(s, audioRef.current, {
          onEvent: isLive ? onLiveEvent : onRealtimeEvent,
          onRemoteStream: (stream) => attachAudio(stream, 'remote'),
          onClosed: () => {
            if (!ending.current) void finish('lost')
          },
        })
        if (!openRef.current) {
          call.close()
          void endVoiceSession(s.session_id, 0, null).catch(() => undefined)
          return
        }
        attachAudio(call.mic, 'local')
        callRef.current = call
        await opened(call)
        if (isLive) {
          // the HTTP request started the Live session; commands are accepted once session.started arrives
          await withTimeout(started, 10_000, 'The voice call did not start. Check your connection and try again.')
        }
        setMode('live')
        setPhase('live')
        setActivity('listening')
        return
      } catch (err) {
        callRef.current?.close()
        callRef.current = null
        liveRef.current = false
        grouper.current?.dispose()
        grouper.current = null
        if (err instanceof MicrophoneError) {
          setError(`${err.message} You can type below instead.`)
        } else {
          setError('Live mic unavailable right now — type your question below.')
        }
      }
    }

    setMode('typed')
    setPhase('live')
    setActivity('typing')
    window.setTimeout(() => inputRef.current?.focus(), 60)
  }, [attachAudio, clearDoneTimer, finish, onLiveEvent, onRealtimeEvent])

  const openCard = useCallback(() => {
    clearDoneTimer()
    setDoneBanner(null)
    setOpen(true)
    if (phaseRef.current !== 'live' && phaseRef.current !== 'connecting') {
      void begin()
    } else {
      window.setTimeout(() => inputRef.current?.focus(), 50)
    }
  }, [begin, clearDoneTimer])

  const closeCard = useCallback(() => {
    setOpen(false)
    setAnswer(null)
    setCard(null)
    setThinkingLabel(null)
    void finish('close')
  }, [finish])

  /** Tuck the island away but keep the session (and a live call) online — e.g. after jumping to a screen from an
   *  answer. Tapping the pill (or ⌘J) brings it back where it was; an open card stays for when it does. */
  const collapseCard = useCallback(() => {
    setOpen(false)
    setAnswer(null)
    setThinkingLabel(null)
  }, [])

  useImperativeHandle(
    ref,
    () => ({
      toggle: () => (openRef.current ? closeCard() : openCard()),
      open: openCard,
      close: closeCard,
    }),
    [closeCard, openCard],
  )

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && openRef.current) {
        e.preventDefault()
        closeCard()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [closeCard])

  // ------------------------------------------------------------------ controls

  const toggleMute = () => {
    if (mode !== 'live') {
      inputRef.current?.focus()
      return
    }
    const next = !muted
    callRef.current?.setMuted(next)
    setMuted(next)
  }

  const onDockPointerMove = (e: PointerEvent<HTMLElement>) => {
    if (reduced) return
    const rect = e.currentTarget.getBoundingClientRect()
    const relX = e.clientX - rect.left
    const relY = e.clientY - rect.top
    e.currentTarget.style.setProperty('--mx', `${relX.toFixed(1)}px`)
    e.currentTarget.style.setProperty('--my', `${relY.toFixed(1)}px`)
    const x = (relX / rect.width) * 2 - 1
    const y = (relY / rect.height) * 2 - 1
    setDockGaze({ x: x * 0.85, y: y * 0.7 })
  }

  const resetDockGaze = (e: PointerEvent<HTMLElement>) => {
    e.currentTarget.style.setProperty('--mx', '50%')
    e.currentTarget.style.setProperty('--my', '50%')
    setDockGaze({ x: 0, y: 0 })
  }

  const sendText = async (e?: FormEvent, preset?: string) => {
    e?.preventDefault()
    const text = (preset ?? draft).trim()
    const s = sessionRef.current
    if (!text || !s || phase !== 'live' || busy) return
    if (preset === undefined) setDraft('')
    setError(null)
    setDoneBanner(null)
    setAnswer(null)
    setBusy(true)
    setThinkingLabel(inferTypedActivity(text))
    try {
      if (await handleInvoiceTranscript(text, card)) return
      setCard(null)
      if (mode === 'live' && callRef.current) {
        const call = callRef.current
        const posted = await postVoiceTranscript(s.session_id, 'user', text, 'typed').catch(() => undefined)
        const message = { type: 'message', role: 'user', content: [{ type: 'input_text', text }] }
        if (liveRef.current && posted?.control_intent) {
          await runControl(posted.control_intent, text) // a typed "yes" / "undo" runs the same way as a spoken one
        } else if (liveRef.current) {
          // GPT-Live: typed words go straight to the backend model as the owner's exact text, then run it
          call.send({ type: 'response.item.create', event_id: eventId('typed'), item: message })
          call.send({ type: 'response.create', event_id: eventId('typed_run') })
        } else {
          call.send({ type: 'conversation.item.create', item: message })
          call.send({ type: 'response.create' })
        }
      } else {
        setActivity('thinking')
        const started = performance.now()
        const res = await voiceTurn(s.session_id, text)
        const elapsedMs = performance.now() - started
        if (!reduced && elapsedMs < 320) await sleep(320 - elapsedMs)

        let handledResult = false
        for (const r of res.results) {
          applyResult(r)
          handledResult = true
        }
        if (res.card) {
          setCard(res.card)
          setAnswer(null)
        } else if (!handledResult && res.reply) {
          const sources = sourcesOf(res.results)
          setAnswer({ kind: 'text', title: 'Finance', body: res.reply, sources: sources.length ? sources : undefined })
        } else if (res.reply) {
          const sources = sourcesOf(res.results)
          // If tool returned text-only or no rich view, ensure reply is visible
          setAnswer((prev) => prev ?? { kind: 'text', title: 'Finance', body: res.reply, sources: sources.length ? sources : undefined })
        }
        setActivity('typing')
      }
    } catch (err) {
      setAnswer({
        kind: 'text',
        title: 'Could not reach Finance',
        body: err instanceof Error ? err.message : 'Something went wrong. Please try again.',
        tone: 'bad',
      })
    } finally {
      setBusy(false)
      if (mode !== 'live') setThinkingLabel(null)
    }
  }

  const answerCardDecision = async (decision: 'confirm' | 'decline') => {
    const s = sessionRef.current
    const c = card
    if (!s || !c || c.state !== 'pending' || busy) return
    if (c.kind === 'invoice' && invoiceApiEnabled) {
      setBusy(true)
      try {
        applyResult(await decideInvoiceVoice(s.session_id, c.id, decision))
      } catch (err) {
        propsRef.current.onToast(err instanceof Error ? err.message : 'Could not update invoice approval.')
      } finally {
        setBusy(false)
      }
      return
    }
    if (decision === 'decline') {
      setBusy(true)
      try {
        await answerVoiceCard(s.session_id, c.id, 'decline')
        setCard(null)
        setAnswer(null)
      } catch (err) {
        propsRef.current.onToast(err instanceof Error ? err.message : 'Could not close card.')
      } finally {
        setBusy(false)
      }
      return
    }

    setBusy(true)
    setCard(null)
    setThinkingLabel(runningToolLabel('confirm_action', {}, c))
    try {
      const res = await answerVoiceCard(s.session_id, c.id, 'confirm')
      lastControl.current = null // a click is its own decision: a later spoken yes / undo is a new request
      applyResult(res)
      const call = callRef.current
      if (mode === 'live' && call && liveRef.current) {
        // GPT-Live: tell the voice model what happened so it says it (in its own words) — nothing to delegate
        call.send({
          type: 'session.commentary.append',
          event_id: eventId('card'),
          delegation_id: null,
          content: `The owner just tapped "${c.confirm_label}" on the card. Result: ${res.say}`,
        })
      } else if (mode === 'live' && call) {
        call.send({
          type: 'conversation.item.create',
          item: {
            type: 'message',
            role: 'system',
            content: [{ type: 'input_text', text: `The owner just tapped "${c.confirm_label}" on the card. Result: ${res.say} Say it in one short sentence.` }],
          },
        })
        call.send({ type: 'response.create' })
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'That did not go through.'
      setAnswer({ kind: 'text', title: 'Could not send', body: message, tone: 'bad' })
      propsRef.current.onToast(message)
    } finally {
      setBusy(false)
      setThinkingLabel(null)
    }
  }

  const handleDoneUndo = async () => {
    const s = sessionRef.current
    if (!s) return
    clearDoneTimer()
    setThinkingLabel('Undoing scheduled send…')
    setDoneBanner(null)
    try {
      if (lastInvoiceSend.current) {
        await handleInvoiceTranscript('undo', null)
        return
      }
      const res = await runVoiceTool(s.session_id, 'undo_last_send', {})
      lastControl.current = res.status === 'done' ? { name: 'undo_last_send', at: performance.now(), cardId: null, output: res.output } : null
      applyResult(res)
      if (liveRef.current && res.status === 'done') {
        callRef.current?.send({
          type: 'session.commentary.append',
          event_id: eventId('undo'),
          delegation_id: null,
          content: `The owner just tapped Undo. Result: ${res.say}`,
        })
      }
    } catch (err) {
      propsRef.current.onToast(err instanceof Error ? err.message : 'Could not undo.')
    } finally {
      setThinkingLabel(null)
    }
  }

  useEffect(() => {
    finishRef.current = finish
  }, [finish])

  useEffect(
    () => () => {
      callRef.current?.close()
      callRef.current = null
      grouper.current?.dispose() // no caption timers outlive the component
      teardownAudio()
    },
    [teardownAudio],
  )

  const navigateAndCollapse = (screen: IslandNavScreen, id?: number | null) => {
    onNavigate?.({ screen, id })
    collapseCard() // opening a screen must not end the call
  }

  const live = phase === 'live'
  /** The island is tucked away but the session (a live call) is still running. */
  const backgroundLive = !open && live && mode === 'live'
  const isThinking = open && !card && (busy || Boolean(thinkingLabel) || phase === 'connecting')
  const hasApproval = open && Boolean(card && card.state === 'pending')
  const hasAnswer = open && !hasApproval && !isThinking && Boolean(answer)
  const kiraState: KiraMotionState = doneBanner ? 'done' : isThinking ? 'thinking' : kiraStateFor(activity)

  const islandKey = doneBanner
    ? 'done'
    : !open
      ? 'resting'
      : isThinking
        ? 'thinking'
        : hasApproval
          ? `approval-${card?.id}`
          : hasAnswer
            ? `answer-${answer?.kind}`
            : 'prompt'

  return (
    <>
      <audio ref={audioRef} autoPlay hidden />

      <div className={`voice-dock-host ${hasApproval || hasAnswer ? 'is-stage-open' : ''}`}>
        <AnimatePresence mode="wait">
          {/* State 7 · Done (compact confirmation pill with inline Undo) */}
          {doneBanner ? (
            <motion.div
              key={islandKey}
              className="island island--done"
              role="status"
              aria-live="polite"
              initial={reduced ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.96 }}
              transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
            >
              <span className="island-done-check" aria-hidden="true">
                <Icon name="check" size={13} />
              </span>
              <span className="island-done-text">{doneBanner.text}</span>
              {doneBanner.canUndo && (
                <button type="button" className="island-undo-btn" onClick={() => void handleDoneUndo()}>
                  Undo
                </button>
              )}
            </motion.div>
          ) : !open ? (
            /* State 1 · Resting (quiet white pill; when live in background, always shows Mute + End) */
            backgroundLive ? (
              <motion.div
                key={islandKey}
                className={`island island--resting is-live ${agentPulse ? 'has-pulse' : ''}`}
                onPointerMove={onDockPointerMove}
                onPointerLeave={resetDockGaze}
                initial={reduced ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={reduced ? { opacity: 0 } : { opacity: 0, y: 6, scale: 0.96 }}
                transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
              >
                <button
                  type="button"
                  className="island-resting-main"
                  onClick={openCard}
                  aria-expanded={false}
                  aria-label={`Finance is ${muted ? 'muted' : 'listening'} — open (Command J)`}
                >
                  <span className="island-kira">
                    <KiraAvatar state={!muted ? 'listening' : 'idle'} size="mini" gaze={dockGaze} muted={muted} />
                  </span>
                  <span className="island-resting-label">{muted ? 'Muted · live' : 'Listening…'}</span>
                  <span className="island-live-dot" aria-hidden="true" />
                </button>
                <span className="island-call-controls">
                  <button
                    type="button"
                    className={`island-ctrl-btn island-mute-btn ${muted ? 'is-muted' : ''}`}
                    onClick={toggleMute}
                    aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                    title={muted ? 'Unmute mic' : 'Mute mic'}
                  >
                    <Icon name={muted ? 'micOff' : 'mic'} size={13} />
                  </button>
                  <button
                    type="button"
                    className="island-ctrl-btn island-end-btn"
                    onClick={closeCard}
                    aria-label="End voice session"
                    title="End call"
                  >
                    <Icon name="phoneOff" size={13} />
                  </button>
                </span>
              </motion.div>
            ) : (
              <motion.button
                key={islandKey}
                type="button"
                className={`island island--resting ${agentPulse ? 'has-pulse' : ''}`}
                onClick={openCard}
                onPointerMove={onDockPointerMove}
                onPointerLeave={resetDockGaze}
                aria-expanded={false}
                aria-label="Ask Finance (Command J)"
                initial={reduced ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.96 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={reduced ? { opacity: 0 } : { opacity: 0, y: 6, scale: 0.96 }}
                whileHover={reduced ? undefined : { y: -1.5, scale: 1.015 }}
                whileTap={reduced ? undefined : { y: 0, scale: 0.98 }}
                transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
              >
                <span className="island-kira">
                  <KiraAvatar state={agentPulse ? 'listening' : 'idle'} size="mini" gaze={dockGaze} />
                </span>
                <span className="island-resting-label">Ask Finance</span>
                <kbd className="island-kbd">⌘J</kbd>
              </motion.button>
            )
          ) : isThinking ? (
            /* State 3 · Thinking (compact pill with sweeping blue edge glow) */
            <motion.div
              key={islandKey}
              className="island island--thinking"
              role="status"
              aria-live="polite"
              initial={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, scale: 0.96 }}
              transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
            >
              <span className="island-kira">
                <KiraAvatar state="thinking" size="mini" />
              </span>
              <span className="island-thinking-text">
                {phase === 'connecting' ? 'Connecting to Finance…' : (thinkingLabel ?? 'Thinking…')}
              </span>
              <span className="island-call-controls">
                <button
                  type="button"
                  className={`island-ctrl-btn island-mute-btn ${muted ? 'is-muted' : ''}`}
                  onClick={toggleMute}
                  aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                  title={muted ? 'Unmute mic' : 'Mute mic'}
                >
                  <Icon name={muted ? 'micOff' : 'mic'} size={13} />
                </button>
                <button
                  type="button"
                  className="island-ctrl-btn island-end-btn"
                  onClick={closeCard}
                  aria-label={mode === 'live' ? 'End call (Esc)' : 'End session (Esc)'}
                  title={mode === 'live' ? 'End call (Esc)' : 'End session (Esc)'}
                >
                  <Icon name="phoneOff" size={13} />
                </button>
              </span>
            </motion.div>
          ) : hasApproval && card ? (
            /* State 5 · Answer: an approval */
            <motion.section
              key={islandKey}
              className="island island--card island--approval"
              role="region"
              aria-label={`Approval: ${card.title}`}
              initial={reduced ? { opacity: 0 } : { opacity: 0, y: 14, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.97 }}
              transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
            >
              <header className="island-card-head">
                <div className="island-card-title-wrap">
                  <span className="island-kira">
                    <KiraAvatar state={kiraState} size="mini" outputVolume={mouthVol} />
                  </span>
                  <h3 className="island-card-title">{card.title}</h3>
                </div>
                <div className="island-card-head-actions">
                  <button
                    type="button"
                    className={`island-ctrl-btn island-mute-btn ${muted ? 'is-muted' : ''}`}
                    onClick={toggleMute}
                    aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                    title={muted ? 'Unmute mic' : 'Mute mic'}
                  >
                    <Icon name={muted ? 'micOff' : 'mic'} size={13} />
                  </button>
                  <button
                    type="button"
                    className="island-ctrl-btn island-end-btn"
                    onClick={closeCard}
                    aria-label="End voice session"
                    title="End call"
                  >
                    <Icon name="phoneOff" size={13} />
                  </button>
                  <button
                    type="button"
                    className="island-collapse"
                    onClick={collapseCard}
                    aria-label="Collapse Ask Finance"
                    title="Collapse · stays online"
                  >
                    <Icon name="chevronDown" size={15} />
                  </button>
                </div>
              </header>

              <div className="island-approval-meta-row">
                <span className="sa-pill sa-pill--ask">
                  <span className="voice-pill-dot" aria-hidden="true" /> {card.badge}
                </span>
                <span className="island-agent-tag">{agentLabelForCard(card)}</span>
              </div>

              {(card.amount || card.subtitle || (card.lines && card.lines.length > 0)) && (
                <div className="island-kv-strip">
                  {card.lines && card.lines.length > 0 ? (
                    card.lines.slice(0, 3).map((line) => (
                      <div key={line.label} className="island-kv-cell">
                        <span className="island-kv-label">{line.label}</span>
                        <span className="island-kv-value mono-num">{line.value}</span>
                      </div>
                    ))
                  ) : (
                    <>
                      {card.subtitle && (
                        <div className="island-kv-cell">
                          <span className="island-kv-label">Details</span>
                          <span className="island-kv-value">{card.subtitle}</span>
                        </div>
                      )}
                      {card.amount && (
                        <div className="island-kv-cell">
                          <span className="island-kv-label">Amount</span>
                          <span className="island-kv-value mono-num">{card.amount}</span>
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}

              {card.draft && (
                <div className="island-draft-box">
                  <div className="island-draft-head">
                    <span>To {card.draft.to}</span>
                    {card.draft.subject && <span> · {card.draft.subject}</span>}
                  </div>
                  <p className="island-draft-body">{card.draft.body}</p>
                </div>
              )}

              {card.kind === 'invoice' && invoicePreviewId.current !== null && (
                <a href={invoicePdfUrl(invoicePreviewId.current)} target="_blank" rel="noreferrer">Review invoice PDF</a>
              )}
              <footer className="island-card-foot">
                <form className="island-followup-form" onSubmit={sendText}>
                  <input
                    ref={inputRef}
                    className="island-followup-input"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    placeholder="Ask a follow-up…"
                    aria-label="Ask a follow-up"
                    disabled={busy}
                  />
                </form>
                <div className="island-foot-actions">
                  <button
                    type="button"
                    className="island-btn-secondary"
                    disabled={busy}
                    onClick={() => void answerCardDecision('decline')}
                  >
                    {card.decline_label || 'Not now'}
                  </button>
                  <button
                    type="button"
                    className="island-btn-primary"
                    disabled={busy}
                    onClick={() => void answerCardDecision('confirm')}
                  >
                    {card.confirm_label || 'Approve & send'}
                  </button>
                </div>
              </footer>
            </motion.section>
          ) : hasAnswer && answer ? (
            /* States 4 & 6 · Answer: List, Chart, or Text */
            <motion.section
              key={islandKey}
              className={`island island--card island--${answer.kind}`}
              role="region"
              aria-label={answer.title}
              initial={reduced ? { opacity: 0 } : { opacity: 0, y: 14, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, y: 10, scale: 0.97 }}
              transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
            >
              <header className="island-card-head">
                <div className="island-card-title-wrap">
                  <span className="island-kira">
                    <KiraAvatar state={kiraState} size="mini" outputVolume={mouthVol} />
                  </span>
                  <h3 className="island-card-title">{answer.title}</h3>
                </div>
                <div className="island-card-head-actions">
                  <button
                    type="button"
                    className={`island-ctrl-btn island-mute-btn ${muted ? 'is-muted' : ''}`}
                    onClick={toggleMute}
                    aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                    title={muted ? 'Unmute mic' : 'Mute mic'}
                  >
                    <Icon name={muted ? 'micOff' : 'mic'} size={13} />
                  </button>
                  <button
                    type="button"
                    className="island-ctrl-btn island-end-btn"
                    onClick={closeCard}
                    aria-label="End voice session"
                    title="End call"
                  >
                    <Icon name="phoneOff" size={13} />
                  </button>
                  <button
                    type="button"
                    className="island-collapse"
                    onClick={collapseCard}
                    aria-label="Collapse Ask Finance"
                    title="Collapse · stays online"
                  >
                    <Icon name="chevronDown" size={15} />
                  </button>
                </div>
              </header>

              {answer.kind === 'list' && (
                <div className="island-list-body">
                  {answer.rows.length > 0 ? (
                    <ul className="island-list">
                      {answer.rows.map((row, idx) => (
                        <li key={`${row.label}-${idx}`}>
                          <button
                            type="button"
                            className="island-list-row"
                            onClick={() => row.screen && navigateAndCollapse(row.screen, row.id)}
                          >
                            <span className={`island-row-icon ${row.tone ? `is-${row.tone}` : ''}`} aria-hidden="true">
                              <Icon
                                name={
                                  row.tone === 'bad'
                                    ? 'alert'
                                    : row.screen === 'inbox'
                                      ? 'mail'
                                      : row.screen === 'treasury'
                                        ? 'trending'
                                        : 'receipt'
                                }
                                size={13}
                              />
                            </span>
                            <span className="island-row-copy">
                              <span className="island-row-title">{row.label}</span>
                              {row.sub && <span className="island-row-sub">{row.sub}</span>}
                            </span>
                            {row.amount && <span className="island-row-amount mono-num">{row.amount}</span>}
                            <Icon name="chevronRight" size={14} className="island-row-chev" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="island-empty-note">{answer.emptyNote ?? 'Nothing waiting right now.'}</p>
                  )}
                </div>
              )}

              {answer.kind === 'chart' && (
                <div className="island-chart-body">
                  <div className="island-kpi-row">
                    <div className="island-kpi">
                      <span className="island-kpi-label">Cash today</span>
                      <span className="island-kpi-value mono-num">{answer.cashToday}</span>
                    </div>
                    <div className="island-kpi">
                      <span className="island-kpi-label">Lowest · {answer.lowestDate}</span>
                      <span className={`island-kpi-value mono-num ${answer.belowBuffer ? 'is-danger' : ''}`}>
                        {answer.lowestPoint}
                      </span>
                    </div>
                    <div className="island-kpi">
                      <span className="island-kpi-label">Buffer</span>
                      <span className="island-kpi-value mono-num">{answer.buffer}</span>
                    </div>
                  </div>

                  {answer.bars.length > 0 && <IslandMiniChart bars={answer.bars} bufferSen={answer.bufferSen} />}

                  <div className="island-suggestion">
                    <Icon name="trending" size={14} className="island-suggestion-icon" />
                    <p>{answer.suggestion}</p>
                  </div>
                </div>
              )}

              {answer.kind === 'text' && (
                <div className={`island-text-body ${answer.tone === 'bad' ? 'is-bad' : ''}`}>
                  <p>{answer.body}</p>
                  <SourcePills sources={answer.sources} />
                </div>
              )}

              <footer className="island-card-foot">
                <form className="island-followup-form" onSubmit={sendText}>
                  <input
                    ref={inputRef}
                    className="island-followup-input"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    placeholder="Ask a follow-up…"
                    aria-label="Ask a follow-up"
                    disabled={busy}
                  />
                </form>
                <div className="island-foot-actions">
                  {mode === 'live' && (
                    <button
                      type="button"
                      className={`island-wave-btn ${!muted ? 'is-live' : ''} ${muted ? 'is-muted' : ''}`}
                      onClick={toggleMute}
                      aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                      title={muted ? 'Unmute mic to speak' : 'Mute mic'}
                    >
                      <span className="island-wave-bars" aria-hidden="true">
                        {Array.from({ length: WAVE_BARS }, (_, i) => (
                          <span key={i} ref={(el) => void (waveBarRefs.current[i] = el)} />
                        ))}
                      </span>
                    </button>
                  )}
                  {answer.kind === 'list' && answer.footerAction && (
                    <button
                      type="button"
                      className="island-btn-secondary"
                      onClick={() => navigateAndCollapse(answer.footerAction!.screen)}
                    >
                      {answer.footerAction.label}
                    </button>
                  )}
                  {answer.kind === 'chart' && answer.ctaLabel && answer.ctaPrompt && (
                    <button
                      type="button"
                      className="island-btn-primary"
                      disabled={busy}
                      onClick={() => void sendText(undefined, answer.ctaPrompt)}
                    >
                      {answer.ctaLabel}
                    </button>
                  )}
                  {draft.trim() && (
                    <button
                      type="button"
                      className="island-send-circle"
                      disabled={busy}
                      onClick={() => void sendText()}
                      aria-label="Send follow-up"
                    >
                      <Icon name="chevronUp" size={14} />
                    </button>
                  )}
                </div>
              </footer>
            </motion.section>
          ) : (
            /* State 2 · Listening / Prompt bar (grows into glowing white prompt bar) */
            <motion.form
              key={islandKey}
              className={`island island--prompt ${mode === 'live' && !muted ? 'is-listening' : ''}`}
              onSubmit={sendText}
              role="search"
              aria-label="Ask Finance"
              initial={reduced ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.96 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={reduced ? { opacity: 0 } : { opacity: 0, y: 6, scale: 0.96 }}
              transition={reduced ? { duration: 0 } : SPRING_SNAPPY}
            >
              <span className="island-kira">
                <KiraAvatar state={kiraState} size="mini" outputVolume={mouthVol} muted={muted} />
              </span>
              <input
                ref={inputRef}
                className="island-prompt-input"
                value={draft}
                onChange={(e) => {
                  setDraft(e.target.value)
                  if (mode === 'live' && !muted && e.target.value.trim()) {
                    callRef.current?.setMuted(true)
                    setMuted(true)
                  }
                }}
                placeholder={
                  error
                    ? error
                    : mode === 'live' && !muted
                      ? 'Listening… or type a question'
                      : 'Ask anything — e.g. “Can we make payroll?”'
                }
                aria-label="Ask Finance"
                maxLength={500}
                autoComplete="off"
                autoFocus
              />
              <button
                type="button"
                className={`island-wave-btn ${mode === 'live' && !muted ? 'is-live' : ''} ${muted ? 'is-muted' : ''}`}
                onClick={toggleMute}
                aria-label={mode === 'live' ? (muted ? 'Unmute microphone' : 'Mute microphone') : 'Voice status'}
                title={mode === 'live' ? (muted ? 'Unmute mic' : 'Mute mic') : 'Offline demo · type your question'}
              >
                <span className="island-wave-bars" aria-hidden="true">
                  {Array.from({ length: WAVE_BARS }, (_, i) => (
                    <span key={i} ref={(el) => void (waveBarRefs.current[i] = el)} />
                  ))}
                </span>
              </button>
              {draft.trim() && (
                <button
                  type="submit"
                  className="island-send-circle"
                  disabled={!live || busy}
                  aria-label="Send question"
                  title="Send (Enter)"
                >
                  <Icon name="chevronUp" size={15} />
                </button>
              )}
              <span className="island-call-controls">
                <button
                  type="button"
                  className={`island-ctrl-btn island-mute-btn ${muted ? 'is-muted' : ''}`}
                  onClick={toggleMute}
                  aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
                  title={muted ? 'Unmute mic' : 'Mute mic'}
                >
                  <Icon name={muted ? 'micOff' : 'mic'} size={13} />
                </button>
                <button
                  type="button"
                  className="island-ctrl-btn island-end-btn"
                  onClick={closeCard}
                  aria-label={mode === 'live' ? 'End call (Esc)' : 'End session (Esc)'}
                  title={mode === 'live' ? 'End call (Esc)' : 'End session (Esc)'}
                >
                  <Icon name="phoneOff" size={13} />
                </button>
              </span>
            </motion.form>
          )}
        </AnimatePresence>
      </div>
    </>
  )
}

function IslandMiniChart({ bars, bufferSen }: { bars: ChartBar[]; bufferSen: number }) {
  const maxVal = Math.max(bufferSen * 1.25, ...bars.map((b) => Math.max(0, b.balance_sen)), 1)
  const bufferPct = Math.min(92, Math.max(12, (bufferSen / maxVal) * 100))

  return (
    <div className="island-mini-chart" aria-label="Cash runway mini chart">
      <div className="island-buffer-line" style={{ bottom: `${bufferPct}%` }} aria-hidden="true" />
      <div className="island-bars-track">
        {bars.map((b) => {
          const h = Math.max(10, Math.min(100, (Math.max(0, b.balance_sen) / maxVal) * 100))
          const cls = b.kind === 'today' || b.kind === 'confirmed'
            ? 'is-confirmed'
            : b.below_buffer
              ? 'is-danger'
              : 'is-projected'
          return (
            <div
              key={b.date}
              className={`island-bar ${cls}`}
              style={{ height: `${h}%` }}
              title={`${b.label}: RM ${(b.balance_sen / 100).toLocaleString('en-MY', { maximumFractionDigits: 0 })}`}
            />
          )
        })}
      </div>
    </div>
  )
}
