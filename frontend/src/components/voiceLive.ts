/** GPT-Live transcript handling. GPT-Live is full duplex and sends caption *fragments*
 *  (`session.input_transcript.delta` / `session.output_transcript.delta`) with timeline stamps — there is no
 *  "turn complete" event. The Voice CFO needs whole lines: the owner's latest line is what the backend checks
 *  before it runs a card ("yes, send it"), and the assistant's lines are checked for amounts and "it's sent" claims.
 *  So fragments are grouped per speaker and a line closes after a short quiet gap, or when the app needs it now
 *  (a delegation starts, a card decision is about to be checked, the call ends). */

export type Speaker = 'user' | 'assistant'

export interface TranscriptLine {
  role: Speaker
  text: string
  /** Session-timeline start of the line's first fragment (ms) — a stable id for the audit trail. */
  startMs: number
}

interface Buffer {
  text: string
  startMs: number
  timer: number | undefined
}

/** Close a line after this much quiet. The owner gets less, so their "yes" lands quickly; the voice model's captions
 *  arrive unevenly mid-sentence, so its lines wait longer. */
const QUIET_MS: Record<Speaker, number> = { user: 900, assistant: 2000 }
/** Non-speech tags the voice model's captions can carry ("[laugh]"). */
const NON_SPEECH = /\[(?:[a-z]+(?: [a-z]+)?)\]/gi

export class TranscriptGrouper {
  private readonly bufs: Record<Speaker, Buffer | null> = { user: null, assistant: null }
  private readonly lastAt: Record<Speaker, number> = { user: 0, assistant: 0 }
  private readonly onLine: (line: TranscriptLine) => void

  constructor(onLine: (line: TranscriptLine) => void) {
    this.onLine = onLine
  }

  /** Append one fragment exactly as received (fragments carry their own spacing). */
  add(role: Speaker, delta: string, startMs: number): void {
    if (!delta) return
    this.lastAt[role] = performance.now()
    const buf = (this.bufs[role] ??= { text: '', startMs: Number.isFinite(startMs) ? startMs : 0, timer: undefined })
    buf.text += delta
    window.clearTimeout(buf.timer)
    buf.timer = window.setTimeout(() => this.flush(role), QUIET_MS[role])
  }

  /** Close the speaker's open line now (no-op when there is none). */
  flush(role: Speaker): void {
    const buf = this.bufs[role]
    if (!buf) return
    window.clearTimeout(buf.timer)
    this.bufs[role] = null
    const text = buf.text.replace(NON_SPEECH, ' ').replace(/\s+/g, ' ').trim()
    if (text) this.onLine({ role, text, startMs: buf.startMs })
  }

  flushAll(): void {
    this.flush('user')
    this.flush('assistant')
  }

  /** Has this speaker been quiet for at least `ms`? */
  quietFor(role: Speaker, ms: number): boolean {
    return performance.now() - this.lastAt[role] >= ms
  }

  hasOpenLine(role: Speaker): boolean {
    return this.bufs[role] !== null
  }

  /** Drop everything without emitting (the call is gone). */
  dispose(): void {
    for (const role of ['user', 'assistant'] as const) {
      window.clearTimeout(this.bufs[role]?.timer)
      this.bufs[role] = null
    }
  }
}

/** A completed backend function call, read from a nested `response.output_item.done`. */
export interface FunctionCall {
  name: string
  arguments: string
  call_id: string
}

export function functionCallOf(item: unknown): FunctionCall | null {
  const it = (item ?? {}) as { type?: unknown; name?: unknown; arguments?: unknown; call_id?: unknown }
  if (it.type !== 'function_call' || typeof it.name !== 'string' || typeof it.call_id !== 'string' || !it.call_id) return null
  return { name: it.name, arguments: typeof it.arguments === 'string' ? it.arguments : '', call_id: it.call_id }
}

let seq = 0
/** Client event ids, so acknowledgements and errors can be matched to what we sent. */
export const eventId = (prefix: string): string => `${prefix}_${Date.now().toString(36)}_${(seq += 1)}`
