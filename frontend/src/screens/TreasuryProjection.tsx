import { useCallback, useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { AnimatedValue, SegmentPill } from '../components/MotionPrimitives.tsx'
import { EASE_EXPO } from '../components/motionCurves.ts'
import {
  ApiError,
  createCommitment,
  deleteCommitment,
  fetchCommitments,
  fetchRunway,
  formatDate,
  formatRM,
  parseRMToSen,
  sendGapReminders,
  updateCommitment,
  type BreakdownRow,
  type Commitment,
  type CommitmentCategory,
  type CommitmentInput,
  type CommitmentList,
  type FixCandidate,
  type Runway,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { TierDot } from '../components/Status.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'
import { pendingFromGap } from './followUpSend.ts'
import { RunwayChart } from './RunwayChart.tsx'

interface Props {
  refreshKey: number
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
  onOpenFollowUp: (followUpId: number) => void
  onGoPolicy: () => void
  onAddSomething: () => void
  onSeeActuals: () => void
}

const HORIZONS = [14, 30, 60] as const
type Horizon = (typeof HORIZONS)[number]

const CATEGORY_LABEL: Record<CommitmentCategory, string> = {
  payroll: 'Payroll',
  rent: 'Rent',
  statutory: 'EPF / SOCSO / tax',
  utilities: 'Utilities',
  loan: 'Loan',
  subscription: 'Subscription',
  other: 'Other',
}

export function TreasuryProjection(props: Props) {
  const { refreshKey, onChanged, onToast, onScheduled } = props
  const [days, setDays] = useState<Horizon>(30)
  const [selected, setSelected] = useState<number[] | null>(null) // null = Susun AI's suggested fixes
  const [data, setData] = useState<Runway | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loadedKey, setLoadedKey] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const requestKey = `${days}|${selected?.join(',') ?? 'suggested'}|${refreshKey}`
  const loading = loadedKey !== requestKey

  useEffect(() => {
    let cancelled = false
    fetchRunway(days, selected)
      .then((r) => {
        if (cancelled) return
        setData(r)
        setError(null)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        // a selected invoice was paid or closed meanwhile: fall back to the suggestion
        if (err instanceof ApiError && err.status === 422 && selected) setSelected(null)
        else setError(err instanceof Error ? err.message : 'Could not load the forecast')
      })
      .finally(() => !cancelled && setLoadedKey(`${days}|${selected?.join(',') ?? 'suggested'}|${refreshKey}`))
    return () => {
      cancelled = true
    }
  }, [days, selected, refreshKey])

  const selectedIds = data?.fixes.selected_ids ?? []
  const checkedIds = selected ?? selectedIds
  const toggle = (id: number) => {
    setSelected((current) => {
      const ids = current ?? selectedIds
      return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]
    })
  }

  const chasing = data?.fixes.chasing ?? {}
  const sendable = (data?.fixes.candidates ?? []).filter((c) => selectedIds.includes(c.follow_up_id) && c.can_send && !chasing[c.follow_up_id])

  const send = async () => {
    if (!sendable.length) return
    setSending(true)
    try {
      const res = await sendGapReminders(sendable.map((c) => c.follow_up_id), days)
      const pending = pendingFromGap(res)
      if (pending) onScheduled(pending)
      if (res.skipped.length) onToast(`Skipped ${res.skipped.map((s) => `${s.counterparty} (${s.reason})`).join(', ')}`)
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not send the reminders')
    } finally {
      setSending(false)
    }
  }

  const k = data?.kpis
  const maxBar = Math.max(1, ...(data ? [...data.breakdown.in.rows, ...data.breakdown.out.rows].map((r) => r.amount_sen) : [1]))
  const fmtRM = useCallback((n: number) => formatRM(n), [])
  const fmtRMRound = useCallback((n: number) => formatRM(n, { round: true }), [])
  const reduced = useReducedMotion()

  return (
    <div className="screen screen-canvas treasury-screen">
      <div className="canvas-topbar treasury-topbar">
        <header className="screen-header">
          <div>
            <div className="breadcrumb">Kopi &amp; Co · Cash</div>
            <h1 className="screen-title">Treasury</h1>
            <p className="screen-sub muted">Cash forecast weighted by how each customer actually pays, not just due dates.</p>
          </div>
          <div className="header-actions tr-header-controls">
            <div className="segmented tr-mode-toggle" role="group" aria-label="Treasury view mode">
              <button type="button" aria-pressed="false" onClick={props.onSeeActuals}>Treasury balance</button>
              <button type="button" className="active" aria-pressed="true">Projection</button>
            </div>
            <div className="segmented" role="group" aria-label="Forecast horizon">
              {HORIZONS.map((h) => (
                <button key={h} type="button" className={days === h ? 'active' : ''} aria-pressed={days === h} onClick={() => setDays(h)}>
                  {days === h && <SegmentPill layoutId="tr-horizon" />}
                  <span>{h} days</span>
                </button>
              ))}
            </div>
          </div>
        </header>
      </div>

      <div className="canvas-scroll">
        <div className="canvas-inner">
          {error && <div className="banner banner-danger">{error}</div>}
      {data && !data.cash_known && (
        <div className="banner banner-warning">
          Import a bank statement with balances (Add something → Bank statement) so Susun AI knows your cash today.
          <button type="button" className="link-btn" onClick={props.onAddSomething}>
            Import a statement
          </button>
        </div>
      )}

      {data && k && (
        <>
          <section className={`tr-kpis ${loading ? 'is-loading' : ''}`} aria-label="Cash runway key numbers">
            <div className="tr-kpi">
              <div className="tr-kpi-label">Cash today</div>
              <div className="tr-kpi-value mono-num"><AnimatedValue value={k.cash_today.amount_sen} format={fmtRM} /></div>
              <div className="tr-kpi-sub" title={data.as_of ? `Last bank line ${formatDate(data.as_of)}` : undefined}>
                {k.cash_today.sub}
              </div>
            </div>
            <div className="tr-kpi">
              <div className="tr-kpi-label">Lowest point</div>
              <div className={`tr-kpi-value mono-num ${k.lowest.below_buffer ? 'text-warning' : ''}`}>
                <AnimatedValue value={k.lowest.amount_sen} format={fmtRM} />
              </div>
              <div className={`tr-kpi-sub ${k.lowest.below_buffer ? 'text-warning' : ''}`}>
                {k.lowest.sub}
                {k.lowest.below_buffer && ` · ${formatRM(k.lowest.shortfall_sen)} short`}
              </div>
            </div>
            <div className="tr-kpi">
              <div className="tr-kpi-label">Safety buffer</div>
              <div className="tr-kpi-value mono-num"><AnimatedValue value={k.buffer.amount_sen} format={fmtRM} /></div>
              <button type="button" className="tr-kpi-sub link-plain" onClick={props.onGoPolicy}>
                {k.buffer.sub}
              </button>
            </div>
            <div className={`tr-kpi tr-kpi-fixes ${selectedIds.length > 0 ? (k.with_fixes.above_buffer ? 'is-recovered' : 'is-partial') : ''}`}>
              <div className="tr-kpi-label">
                <span>With selected fixes</span>
                {data.fixes.selected_total_sen > 0 && (
                  <span className="tr-kpi-delta mono-num">
                    +<AnimatedValue value={data.fixes.selected_total_sen} format={fmtRMRound} />
                  </span>
                )}
              </div>
              <div className={`tr-kpi-value mono-num ${k.with_fixes.above_buffer ? 'text-success' : 'text-warning'}`}>
                <AnimatedValue value={k.with_fixes.amount_sen} format={fmtRM} />
              </div>
              <div className={`tr-kpi-sub ${k.with_fixes.above_buffer ? 'text-success' : 'text-warning'}`}>
                {k.with_fixes.sub}
                {k.with_fixes.above_buffer && <Icon name="check" size={13} />}
              </div>
            </div>
          </section>

          <section className="tr-card">
            <div className="tr-card-head">
              <h2>Projected cash balance</h2>
              <ul className="tr-legend" aria-label="Legend">
                <li><span className="sw sw-confirmed" /> Confirmed</li>
                <li><span className="sw sw-projected" /> Projected</li>
                <li><span className="sw sw-below" /> Below buffer</li>
                <li><span className="sw sw-fix" /> With fixes</li>
                <li><span className="sw sw-buffer" /> Buffer {formatRM(data.buffer_sen, { round: true }).replace(/,000$/, 'k')}</li>
              </ul>
            </div>
            <RunwayChart bars={data.bars} bufferSen={data.buffer_sen} showFixes={selectedIds.length > 0} />
            <details className="tr-table-toggle">
              <summary>Show the daily numbers</summary>
              <DailyTable data={data} />
            </details>

            <div className="tr-breakdown">
              <Breakdown
                title={`Expected in · ${data.days} days`}
                total={data.breakdown.in.total_sen}
                rows={data.breakdown.in.rows}
                max={maxBar}
                tone="in"
                reduced={Boolean(reduced)}
                format={fmtRMRound}
              />
              <Breakdown
                title={`Going out · ${data.days} days`}
                total={data.breakdown.out.total_sen}
                rows={data.breakdown.out.rows}
                max={maxBar}
                tone="out"
                causeLabel={data.shortfall_sen > 0 ? data.cause?.label : undefined}
                reduced={Boolean(reduced)}
                format={fmtRMRound}
              />
            </div>
          </section>

          <div className="tr-grid">
            <section className="tr-card tr-fixes" aria-labelledby="fixes-title">
              <div className="tr-card-head">
                <h2 id="fixes-title">{data.shortfall_sen > 0 ? 'Close the gap' : 'Customers who owe you'}</h2>
                {data.shortfall_sen > 0 && (
                  <span className="sa-pill sa-pill--ask">
                    <TierDot tier="amber" /> {formatRM(data.shortfall_sen)} short
                  </span>
                )}
              </div>
              <p className="tr-note">
                <Icon name="sparkle" size={14} /> <span>{data.explanation.text}</span>
              </p>
              <p className="tr-note-by muted small">
                {data.explanation.by.startsWith('openai:')
                  ? `Written by Susun AI (${data.explanation.by.slice(7)}) and checked against the numbers above.`
                  : data.explanation.by === 'template (pending)'
                    ? 'Worked out from your bank lines, invoices and commitments · Susun AI is writing a plain-English note…'
                    : data.explanation.by === 'template'
                    ? 'Worked out by Susun AI from your bank lines, invoices and commitments.'
                    : `Worked out from your bank lines, invoices and commitments (${data.explanation.by.replace('template ', '')}).`}
              </p>
              {data.fixes.candidates.length === 0 ? (
                <div className="tr-empty">Nobody owes you anything overdue right now.</div>
              ) : (
                <ul className="tr-fix-list">
                  {data.fixes.candidates.map((c) => (
                    <FixRow
                      key={c.follow_up_id}
                      c={c}
                      checked={checkedIds.includes(c.follow_up_id)}
                      chasing={chasing[c.follow_up_id]}
                      onToggle={() => toggle(c.follow_up_id)}
                      onOpen={() => props.onOpenFollowUp(c.follow_up_id)}
                    />
                  ))}
                </ul>
              )}
              {data.fixes.candidates.length > 0 && (
                <div className="tr-fix-actions">
                  <button type="button" className="btn-primary" disabled={loading || !sendable.length || sending} onClick={send}>
                    <Icon name="send" size={14} /> {sending ? 'Approving…' : sendable.length === 2 ? 'Send both reminders' : sendable.length === 1 ? 'Send the reminder' : sendable.length ? `Send ${sendable.length} reminders` : 'Reminders sent'}
                  </button>
                  <span className="muted small">
                    Clicking approves the drafted reminders (they still go through your Amber rule) — you get 8 seconds to undo.
                  </span>
                </div>
              )}
            </section>

            <Commitments refreshKey={refreshKey} onChanged={onChanged} onToast={onToast} />
          </div>

          <details className="tr-assumptions">
            <summary>How Susun AI worked this out</summary>
            <ul>
              {data.assumptions.map((a) => (
                <li key={a}>{a}</li>
              ))}
            </ul>
          </details>
        </>
      )}
      {!data && !error && <div className="empty-state">Forecasting your cash…</div>}
        </div>
      </div>
    </div>
  )
}

function Breakdown(props: {
  title: string
  total: number
  rows: BreakdownRow[]
  max: number
  tone: 'in' | 'out'
  causeLabel?: string
  reduced: boolean
  format: (n: number) => string
}) {
  return (
    <div className="tr-bd">
      <div className="tr-bd-head">
        <span className="tr-bd-title">{props.title}</span>
        <span className={`tr-bd-total mono-num ${props.tone === 'in' ? 'text-success' : ''}`}>
          <AnimatedValue value={props.total} format={props.format} />
        </span>
      </div>
      {props.rows.map((r) => {
        const pct = Math.max(r.amount_sen ? 2 : 0, (r.amount_sen / props.max) * 100)
        return (
          <div key={r.key} className="tr-bd-row">
            <div className="tr-bd-label">
              <strong>{r.label}</strong>
              <span className="muted small">{r.sub}</span>
            </div>
            <div className="tr-bd-track" aria-hidden="true">
              <motion.span
                className={`tr-bd-fill fill-${props.tone === 'in' ? r.kind : props.causeLabel === r.label ? 'cause' : 'out'}`}
                initial={false}
                animate={{ width: `${pct}%` }}
                transition={props.reduced ? { duration: 0 } : { duration: 0.44, ease: EASE_EXPO }}
              />
            </div>
            <span className="tr-bd-amount mono-num">
              <AnimatedValue value={r.amount_sen} format={props.format} />
            </span>
          </div>
        )
      })}
    </div>
  )
}

function FixRow(props: { c: FixCandidate; checked: boolean; chasing?: 'sending' | 'sent'; onToggle: () => void; onOpen: () => void }) {
  const { c } = props
  const id = `fix-${c.follow_up_id}`
  return (
    <li className={`tr-fix ${props.checked ? 'on' : ''}`}>
      <input id={id} type="checkbox" className="tr-check" checked={props.checked} onChange={props.onToggle} />
      <label htmlFor={id} className="tr-fix-main">
        <span className="tr-fix-title">
          <strong>{c.counterparty}</strong>
          <span className="mono-id muted">{c.invoice_ref ?? c.record_code}</span>
          {c.suggested && <span className="sa-pill sa-pill--compact sa-pill--accent">Suggested</span>}
          {c.disputed && <span className="sa-pill sa-pill--compact sa-pill--ask">Disputed an item</span>}
          {props.chasing && <span className="sa-pill sa-pill--compact sa-pill--auto">{props.chasing === 'sending' ? 'Going out' : 'Reminded'}</span>}
        </span>
        <span className="muted small">
          {c.days_late} days late · {c.habit_label} · {c.counted_note}
        </span>
        {c.status_title && (
          <span className="small tr-fix-status">
            {c.status_title}
            {c.status_detail ? ` · ${c.status_detail}` : ''}
          </span>
        )}
      </label>
      <span className="tr-fix-amount mono-num">{formatRM(c.amount_sen)}</span>
      <button type="button" className="icon-btn" aria-label={`Open the ${c.counterparty} follow-up`} onClick={props.onOpen}>
        <Icon name="chevronRight" />
      </button>
    </li>
  )
}

function DailyTable({ data }: { data: Runway }) {
  return (
    <div className="tr-table-wrap">
      <table className="tr-table">
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Kind</th>
            <th scope="col" className="right">Balance</th>
            <th scope="col" className="right">With fixes</th>
            <th scope="col">What moves</th>
          </tr>
        </thead>
        <tbody>
          {data.bars.map((b) => (
            <tr key={b.date} className={b.kind === 'projected' && b.below_buffer ? 'below' : ''}>
              <td>{formatDate(b.date)}</td>
              <td>{b.kind === 'projected' ? 'Projected' : b.kind === 'today' ? 'Today' : 'Confirmed'}</td>
              <td className="right mono-num">{formatRM(b.balance_sen)}</td>
              <td className="right mono-num">{formatRM(b.with_fixes_sen)}</td>
              <td className="small">
                {[
                  b.sales_sen ? `Sales +${formatRM(b.sales_sen)}` : null,
                  ...b.flows.map((f) => `${f.label} ${f.amount_sen < 0 ? '−' : '+'}${formatRM(Math.abs(f.amount_sen))}`),
                  b.fixes_in_sen ? `Fixes +${formatRM(b.fixes_in_sen)}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// ---------------------------------------------------------------- commitments editor

interface Draft {
  name: string
  amount: string
  due_day: string
  direction: 'in' | 'out'
  category: CommitmentCategory
  note: string
}

const EMPTY: Draft = { name: '', amount: '', due_day: '', direction: 'out', category: 'other', note: '' }

function toDraft(c: Commitment): Draft {
  return { name: c.name, amount: (c.amount_sen / 100).toFixed(2), due_day: String(c.due_day), direction: c.direction, category: c.category, note: c.note ?? '' }
}

function validate(d: Draft): { body?: CommitmentInput; error?: string } {
  const amount = parseRMToSen(d.amount)
  const day = Number(d.due_day)
  if (!d.name.trim()) return { error: 'Give it a name.' }
  if (amount == null || amount <= 0) return { error: 'Enter an amount like 6,500.00.' }
  if (!Number.isInteger(day) || day < 1 || day > 31) return { error: 'The day of the month is 1 to 31.' }
  return {
    body: { name: d.name.trim(), amount_sen: amount, due_day: day, direction: d.direction, category: d.category, note: d.note.trim() || null },
  }
}

function Commitments({ refreshKey, onChanged, onToast }: { refreshKey: number; onChanged: () => void; onToast: (m: string) => void }) {
  const [list, setList] = useState<CommitmentList | null>(null)
  const [editing, setEditing] = useState<number | 'new' | null>(null)
  const [draft, setDraft] = useState<Draft>(EMPTY)
  const [formError, setFormError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    fetchCommitments()
      .then(setList)
      .catch(() => undefined)
  }, [])
  useEffect(load, [load, refreshKey])

  const start = (target: number | 'new', c?: Commitment) => {
    setEditing(target)
    setDraft(c ? toDraft(c) : EMPTY)
    setFormError(null)
  }

  const save = async () => {
    const { body, error } = validate(draft)
    if (!body) return setFormError(error ?? 'Check the fields')
    setBusy(true)
    try {
      const res = editing === 'new' ? await createCommitment(body) : await updateCommitment(editing as number, body)
      setList(res)
      setEditing(null)
      onToast(`${editing === 'new' ? 'Added' : 'Saved'} ${res.commitment.name} — the forecast is updated.`)
      onChanged()
    } catch (err) {
      setFormError(err instanceof Error ? err.message : 'Could not save')
    } finally {
      setBusy(false)
    }
  }

  const remove = async (c: Commitment) => {
    if (!window.confirm(`Remove ${c.name} from the cash forecast?`)) return
    try {
      setList(await deleteCommitment(c.id))
      onToast(`Removed ${c.name}.`)
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not remove it')
    }
  }

  const form = (
    <form
      className="tr-cm-form"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <label>
        <span className="field-label">Name</span>
        <input className="text-input" value={draft.name} maxLength={80} onChange={(e) => setDraft({ ...draft, name: e.target.value })} autoFocus />
      </label>
      <label>
        <span className="field-label">Amount (RM)</span>
        <input className="text-input mono-num" inputMode="decimal" value={draft.amount} placeholder="6,500.00" onChange={(e) => setDraft({ ...draft, amount: e.target.value })} />
      </label>
      <label>
        <span className="field-label">Day of month</span>
        <input className="text-input mono-num" type="number" min={1} max={31} value={draft.due_day} onChange={(e) => setDraft({ ...draft, due_day: e.target.value })} />
      </label>
      <label>
        <span className="field-label">Money</span>
        <select className="text-input" value={draft.direction} onChange={(e) => setDraft({ ...draft, direction: e.target.value as 'in' | 'out' })}>
          <option value="out">Goes out</option>
          <option value="in">Comes in</option>
        </select>
      </label>
      <label>
        <span className="field-label">Type</span>
        <select className="text-input" value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value as CommitmentCategory })}>
          {(list?.categories ?? (Object.keys(CATEGORY_LABEL) as CommitmentCategory[])).map((c) => (
            <option key={c} value={c}>
              {CATEGORY_LABEL[c]}
            </option>
          ))}
        </select>
      </label>
      <label className="tr-cm-note">
        <span className="field-label">Note</span>
        <input className="text-input" value={draft.note} maxLength={120} placeholder="e.g. 9 staff" onChange={(e) => setDraft({ ...draft, note: e.target.value })} />
      </label>
      {formError && <p className="form-error" role="alert">{formError}</p>}
      <div className="tr-cm-actions">
        <button type="button" className="btn-secondary" onClick={() => setEditing(null)}>
          Cancel
        </button>
        <button type="submit" className="btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save'}
        </button>
      </div>
    </form>
  )

  return (
    <section className="tr-card tr-commitments" aria-labelledby="cm-title">
      <div className="tr-card-head">
        <h2 id="cm-title">Recurring commitments</h2>
        {editing === null && (
          <button type="button" className="btn-secondary" onClick={() => start('new')}>
            <Icon name="plus" size={13} /> Add
          </button>
        )}
      </div>
      <p className="muted small tr-cm-sub">
        {list ? `${formatRM(list.monthly_out_sen, { round: true })} goes out every month` : ' '}
        {list?.monthly_in_sen ? ` · ${formatRM(list.monthly_in_sen, { round: true })} comes in` : ''}. Each one is a marker on the chart.
      </p>
      {editing === 'new' && form}
      <ul className="tr-cm-list">
        {list?.items.map((c) =>
          editing === c.id ? (
            <li key={c.id} className="tr-cm-editing">
              {form}
            </li>
          ) : (
            <li key={c.id} className="tr-cm">
              <div className="tr-cm-main">
                <strong>{c.name}</strong>
                <span className="muted small">
                  {c.due_label}
                  {c.next_date ? ` · next ${formatDate(c.next_date)}` : ''}
                  {c.note ? ` · ${c.note}` : ''}
                </span>
              </div>
              <span className={`mono-num tr-cm-amount ${c.direction === 'in' ? 'text-success' : ''}`}>
                {c.direction === 'in' ? '+' : '−'}
                {formatRM(c.amount_sen)}
              </span>
              <button type="button" className="icon-btn" aria-label={`Edit ${c.name}`} onClick={() => start(c.id, c)}>
                <Icon name="pencil" size={14} />
              </button>
              <button type="button" className="icon-btn" aria-label={`Remove ${c.name}`} onClick={() => void remove(c)}>
                <Icon name="x" size={14} />
              </button>
            </li>
          ),
        )}
      </ul>
    </section>
  )
}
