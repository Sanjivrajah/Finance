import { useCallback, useEffect, useState } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { AnimatedValue, SegmentPill } from '../components/MotionPrimitives.tsx'
import { EASE_EXPO } from '../components/motionCurves.ts'
import {
  fetchTreasurySummary,
  formatDate,
  formatRM,
  type TreasuryBar,
  type TreasuryBreakdownRow,
  type TreasurySummary,
} from '../api/client.ts'
import type { PendingSend } from '../components/UndoToast.tsx'
import { TreasuryChart, type TreasuryChartMetric } from './TreasuryChart.tsx'

interface Props {
  refreshKey: number
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
  onOpenFollowUp: (followUpId: number) => void
  onGoPolicy: () => void
  onAddSomething: () => void
}

const HORIZONS = [14, 30, 60] as const
type Horizon = (typeof HORIZONS)[number]

const METRICS: { key: TreasuryChartMetric; label: string; title: string }[] = [
  { key: 'net_balance', label: 'Net balance', title: 'Daily net balance' },
  { key: 'income', label: 'Income', title: 'Daily income' },
  { key: 'expenses', label: 'Expenses', title: 'Daily expenses' },
]

export function TreasuryScreen(props: Props) {
  const { refreshKey } = props
  const [days, setDays] = useState<Horizon>(30)
  const [customRange, setCustomRange] = useState<{ start: string; end: string } | null>(null)
  const [startInput, setStartInput] = useState('')
  const [endInput, setEndInput] = useState('')
  const [metric, setMetric] = useState<TreasuryChartMetric>('net_balance')
  const [data, setData] = useState<TreasurySummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loadedKey, setLoadedKey] = useState<string | null>(null)

  const requestKey = customRange ? `custom:${customRange.start}:${customRange.end}|${refreshKey}` : `days:${days}|${refreshKey}`
  const loading = loadedKey !== requestKey

  useEffect(() => {
    let cancelled = false
    fetchTreasurySummary(customRange ? { startDate: customRange.start, endDate: customRange.end } : { days })
      .then((res) => {
        if (cancelled) return
        setData(res)
        setError(null)
        if (!customRange) {
          setStartInput(res.range.start_date)
          setEndInput(res.range.end_date)
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Could not load the treasury summary')
      })
      .finally(() => !cancelled && setLoadedKey(requestKey))
    return () => {
      cancelled = true
    }
  }, [days, customRange, refreshKey, requestKey])

  const selectPreset = (h: Horizon) => {
    setDays(h)
    setCustomRange(null)
  }

  const applyCustomDate = (nextStart: string, nextEnd: string) => {
    setStartInput(nextStart)
    setEndInput(nextEnd)
    if (nextStart && nextEnd && nextStart <= nextEnd) {
      setCustomRange({ start: nextStart, end: nextEnd })
    }
  }

  const k = data?.kpis
  const activeMetric = METRICS.find((m) => m.key === metric) ?? METRICS[0]
  const maxBar = Math.max(1, ...(data ? [...data.breakdown.in.rows, ...data.breakdown.out.rows].map((r) => r.amount_sen) : [1]))
  const fmtRM = useCallback((n: number) => formatRM(n), [])
  const fmtRMRound = useCallback((n: number) => formatRM(n, { round: true }), [])
  const reduced = useReducedMotion()
  const netChange = k?.net_change_sen ?? 0

  return (
    <div className="screen screen-canvas treasury-screen">
      <div className="canvas-topbar treasury-topbar">
        <header className="screen-header">
          <div>
            <div className="breadcrumb">Kopi &amp; Co · Cash</div>
            <h1 className="screen-title">Treasury</h1>
            <p className="screen-sub muted">Actual cash inflows, outflows, and daily closing balance from your bank records.</p>
          </div>
          <div className="header-actions tr-header-controls">
            <div className="segmented tr-mode-toggle" role="group" aria-label="Treasury view mode">
              <button type="button" className="active" aria-pressed="true">
                Treasury balance
              </button>
              <button
                type="button"
                className="tr-mode-disabled"
                aria-disabled="true"
                title="Future updates"
                aria-label="Projection (Future updates)"
                onClick={(e) => e.preventDefault()}
              >
                Projection
                <span className="tr-tooltip" role="tooltip">
                  Future updates
                </span>
              </button>
            </div>

            <div className="tr-range-bar">
              <div className="segmented" role="group" aria-label="Date range presets">
                {HORIZONS.map((h) => (
                  <button
                    key={h}
                    type="button"
                    className={!customRange && days === h ? 'active' : ''}
                    aria-pressed={!customRange && days === h}
                    onClick={() => selectPreset(h)}
                  >
                    {!customRange && days === h && <SegmentPill layoutId="tr-horizon" />}
                    <span>{h} days</span>
                  </button>
                ))}
              </div>
              <div className="tr-date-inputs" aria-label="Custom date range">
                <label className="tr-date-field">
                  <span className="muted small">From</span>
                  <input
                    type="date"
                    className="tr-date-input mono-num"
                    aria-label="Start date"
                    value={startInput}
                    max={endInput || data?.range.today}
                    onChange={(e) => applyCustomDate(e.target.value, endInput || e.target.value)}
                  />
                </label>
                <label className="tr-date-field">
                  <span className="muted small">To</span>
                  <input
                    type="date"
                    className="tr-date-input mono-num"
                    aria-label="End date"
                    value={endInput}
                    min={startInput || undefined}
                    max={data?.range.today}
                    onChange={(e) => applyCustomDate(startInput || e.target.value, e.target.value)}
                  />
                </label>
              </div>
            </div>
          </div>
        </header>
      </div>

      <div className="canvas-scroll">
        <div className="canvas-inner">
          {error && <div className="banner banner-danger">{error}</div>}
      {data && !data.cash_known && (
        <div className="banner banner-warning">
          Import a bank statement with balances (Add something → Bank statement) so Susun AI can chart your actual cash balance.
          <button type="button" className="link-btn" onClick={props.onAddSomething}>
            Import a statement
          </button>
        </div>
      )}

      {data && k && (
        <>
          <section className={`tr-kpis tr-kpis-3 ${loading ? 'is-loading' : ''}`} aria-label="Treasury actuals key numbers">
            <div className="tr-kpi">
              <div className="tr-kpi-label">Inflow</div>
              <div className="tr-kpi-value mono-num text-success"><AnimatedValue value={k.inflow_sen} format={fmtRM} /></div>
              <div className="tr-kpi-sub">
                {data.range.days} days · {formatDate(data.range.start_date)} – {formatDate(data.range.end_date)}
              </div>
            </div>
            <div className="tr-kpi">
              <div className="tr-kpi-label">Outflow</div>
              <div className="tr-kpi-value mono-num"><AnimatedValue value={k.outflow_sen} format={fmtRM} /></div>
              <div className="tr-kpi-sub" title={data.as_of ? `Last bank line ${formatDate(data.as_of)}` : undefined}>
                {data.account_label}
              </div>
            </div>
            <div className="tr-kpi">
              <div className="tr-kpi-label">Net Balance</div>
              <div className="tr-kpi-value mono-num"><AnimatedValue value={k.closing_balance_sen} format={fmtRM} /></div>
              <div className={`tr-kpi-sub ${netChange > 0 ? 'text-success' : netChange < 0 ? 'text-warning' : ''}`}>
                {k.as_of_label} · Net {netChange >= 0 ? '+' : '−'}
                {formatRM(Math.abs(netChange))}
              </div>
            </div>
          </section>

          <section className="tr-card">
            <div className="tr-card-head">
              <h2>{activeMetric.title}</h2>
              <div className="segmented" role="group" aria-label="Chart metric">
                {METRICS.map((m) => (
                  <button
                    key={m.key}
                    type="button"
                    className={metric === m.key ? 'active' : ''}
                    aria-pressed={metric === m.key}
                    onClick={() => setMetric(m.key)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            </div>
            <TreasuryChart bars={data.bars} metric={metric} />
            <details className="tr-table-toggle">
              <summary>Show the daily numbers</summary>
              <DailyTable bars={data.bars} />
            </details>

            <div className="tr-breakdown">
              <Breakdown
                title={`Inflow · ${data.range.days} days`}
                total={data.breakdown.in.total_sen}
                rows={data.breakdown.in.rows}
                max={maxBar}
                tone="in"
                emptyText="No bank inflows in this range."
                reduced={Boolean(reduced)}
                format={fmtRMRound}
              />
              <Breakdown
                title={`Outflow · ${data.range.days} days`}
                total={data.breakdown.out.total_sen}
                rows={data.breakdown.out.rows}
                max={maxBar}
                tone="out"
                emptyText="No bank outflows in this range."
                reduced={Boolean(reduced)}
                format={fmtRMRound}
              />
            </div>
          </section>
        </>
      )}
      {!data && !error && <div className="empty-state">Loading treasury records…</div>}
        </div>
      </div>
    </div>
  )
}

function Breakdown(props: {
  title: string
  total: number
  rows: TreasuryBreakdownRow[]
  max: number
  tone: 'in' | 'out'
  emptyText: string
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
      {props.rows.length === 0 ? (
        <div className="muted small">{props.emptyText}</div>
      ) : (
        props.rows.map((r) => {
          const pct = Math.max(r.amount_sen ? 2 : 0, (r.amount_sen / props.max) * 100)
          return (
            <div key={r.key} className="tr-bd-row">
              <div className="tr-bd-label">
                <strong>{r.label}</strong>
                <span className="muted small">{r.sub}</span>
              </div>
              <div className="tr-bd-track" aria-hidden="true">
                <motion.span
                  className={`tr-bd-fill ${props.tone === 'in' ? 'fill-projected' : 'fill-out'}`}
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
        })
      )}
    </div>
  )
}

function DailyTable({ bars }: { bars: TreasuryBar[] }) {
  return (
    <div className="tr-table-wrap">
      <table className="tr-table">
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col" className="right">Inflow</th>
            <th scope="col" className="right">Outflow</th>
            <th scope="col" className="right">Net change</th>
            <th scope="col" className="right">Closing balance</th>
          </tr>
        </thead>
        <tbody>
          {bars.map((b) => (
            <tr key={b.date}>
              <td>{formatDate(b.date)}</td>
              <td className="right mono-num text-success">{b.inflow_sen ? `+${formatRM(b.inflow_sen)}` : '—'}</td>
              <td className="right mono-num">{b.outflow_sen ? `−${formatRM(b.outflow_sen)}` : '—'}</td>
              <td className={`right mono-num ${b.net_flow_sen > 0 ? 'text-success' : b.net_flow_sen < 0 ? 'text-warning' : ''}`}>
                {b.net_flow_sen === 0 ? '—' : `${b.net_flow_sen > 0 ? '+' : '−'}${formatRM(Math.abs(b.net_flow_sen))}`}
              </td>
              <td className="right mono-num">{formatRM(b.closing_balance_sen)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
