import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { formatDate, formatRM, type TreasuryBar } from '../api/client.ts'

export type TreasuryChartMetric = 'net_balance' | 'income' | 'expenses'

interface Props {
  bars: TreasuryBar[]
  metric: TreasuryChartMetric
}

const H = 300
const TOP = 24
const BOTTOM = 30
const LEFT = 48
const RIGHT = 10
const BAR_R = 4

function stepFor(span: number): number {
  if (span <= 0) return 100_000
  if (span <= 400_000) return Math.max(10_000, Math.ceil((span * 1.08) / 4 / 10_000) * 10_000)
  return Math.max(100_000, Math.ceil((span * 1.06) / 4 / 100_000) * 100_000)
}

function kLabel(sen: number): string {
  if (sen === 0) return '0'
  if (Math.abs(sen) < 100_000) return `${Math.round(sen / 100)}`
  const k = sen / 100_000
  return `${Number.isInteger(k) ? k : k.toFixed(1)}k`
}

function barPath(x: number, yTop: number, w: number, h: number, r: number, roundTop: boolean): string {
  const rr = Math.max(0, Math.min(r, w / 2, h))
  if (!rr) return `M${x},${yTop}h${w}v${h}h${-w}Z`
  if (roundTop)
    return `M${x},${yTop + h}V${yTop + rr}Q${x},${yTop} ${x + rr},${yTop}H${x + w - rr}Q${x + w},${yTop} ${x + w},${yTop + rr}V${yTop + h}Z`
  return `M${x},${yTop}H${x + w}V${yTop + h - rr}Q${x + w},${yTop + h} ${x + w - rr},${yTop + h}H${x + rr}Q${x},${yTop + h} ${x},${yTop + h - rr}Z`
}

function valueFor(bar: TreasuryBar, metric: TreasuryChartMetric): number {
  if (metric === 'income') return bar.inflow_sen
  if (metric === 'expenses') return bar.outflow_sen
  return bar.closing_balance_sen
}

const METRIC_LABEL: Record<TreasuryChartMetric, string> = {
  net_balance: 'Closing balance',
  income: 'Income',
  expenses: 'Expenses',
}

const BAR_CLASS: Record<TreasuryChartMetric, string> = {
  net_balance: 'tc-bar-balance',
  income: 'tc-bar-income',
  expenses: 'tc-bar-expenses',
}

/** Daily actuals SVG bar chart: Closing net balance, Income, or Expenses from bank_lines. */
export function TreasuryChart({ bars, metric }: Props) {
  const wrap = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(960)
  const [hover, setHover] = useState<number | null>(null)

  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(280, Math.floor(entry.contentRect.width))))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const geo = useMemo(() => {
    const values = bars.map((b) => valueFor(b, metric))
    const maxV = Math.max(0, ...values)
    const minV = Math.min(0, ...values)
    const step = stepFor(maxV - minV)
    const yMin = minV < 0 ? Math.floor(minV / step) * step : 0
    const yMax = yMin + step * Math.max(4, Math.ceil((maxV - yMin) / step))
    const ticks: number[] = []
    for (let v = yMin; v <= yMax; v += step) ticks.push(v)
    const plotBottom = H - BOTTOM
    const y = (v: number) => TOP + ((yMax - v) / (yMax - yMin)) * (plotBottom - TOP)
    const slot = (width - LEFT - RIGHT) / Math.max(bars.length, 1)
    const barW = Math.max(2, Math.min(20, slot * 0.72))
    const x = (i: number) => LEFT + i * slot
    return { ticks, y, slot, barW, x, plotBottom }
  }, [bars, metric, width])

  const xLabels = useMemo(() => {
    if (!bars.length) return []
    const step = Math.max(1, Math.ceil(bars.length / 7))
    const out: { i: number; text: string }[] = []
    bars.forEach((b, i) => {
      if (i === 0 || i === bars.length - 1 || i % step === 0) out.push({ i, text: formatDate(b.date) })
    })
    return out.filter((l, k, all) => k === 0 || (geo.x(l.i) - geo.x(all[k - 1].i) > 48 && !(k === all.length - 2 && geo.x(all[k + 1].i) - geo.x(l.i) < 48)))
  }, [bars, geo])

  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const i = Math.floor((e.clientX - rect.left - LEFT) / geo.slot)
    setHover(i >= 0 && i < bars.length ? i : null)
  }

  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if ((e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') || !bars.length) return
    e.preventDefault()
    setHover((h) => {
      const start = h ?? bars.length - 1
      return Math.min(Math.max(start + (e.key === 'ArrowRight' ? 1 : -1), 0), bars.length - 1)
    })
  }

  const hb = hover != null ? bars[hover] : null

  return (
    <div className="runway-chart" ref={wrap}>
      <svg
        width={width}
        height={H}
        role="img"
        aria-label={`Daily ${METRIC_LABEL[metric].toLowerCase()}. Use the left and right arrow keys to read each day.`}
        tabIndex={0}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {geo.ticks.map((v) => (
          <g key={v}>
            <line className={`rc-grid ${v === 0 ? 'rc-grid-zero' : ''}`} x1={LEFT} x2={width - RIGHT} y1={geo.y(v)} y2={geo.y(v)} />
            <text className="rc-axis" x={LEFT - 10} y={geo.y(v) + 4} textAnchor="end">
              {kLabel(v)}
            </text>
          </g>
        ))}

        {hover != null && <rect className="rc-hover" x={geo.x(hover)} y={TOP - 4} width={geo.slot} height={geo.plotBottom - TOP + 4} rx={3} />}

        {bars.map((b, i) => {
          const val = valueFor(b, metric)
          const bx = geo.x(i) + (geo.slot - geo.barW) / 2
          const zero = geo.y(0)
          const top = geo.y(Math.max(val, 0))
          const bottom = val < 0 ? geo.y(val) : zero
          return (
            <g key={b.date}>
              <title>{`${formatDate(b.date)} · ${METRIC_LABEL[metric]} ${formatRM(val)}`}</title>
              <path
                className={`rc-bar ${BAR_CLASS[metric]}`}
                d={barPath(bx, Math.min(top, bottom), geo.barW, Math.max(Math.abs(bottom - top), 1), BAR_R, val >= 0)}
              />
            </g>
          )
        })}

        {xLabels.map((l) => (
          <text key={l.i} className="rc-axis" x={geo.x(l.i) + geo.slot / 2} y={H - 8} textAnchor="middle">
            {l.text}
          </text>
        ))}
      </svg>

      {hb && hover != null && (
        <div
          className="rc-tip"
          role="status"
          style={{ left: Math.min(Math.max(geo.x(hover) + geo.slot / 2, 120), width - 120) }}
        >
          <div className="rc-tip-head">
            <strong>{formatDate(hb.date)}</strong>
            <span className="muted">{hb.tx_count ? `${hb.tx_count} txn${hb.tx_count === 1 ? '' : 's'}` : 'No activity'}</span>
          </div>
          <div className="rc-tip-amount mono-num">{formatRM(valueFor(hb, metric))}</div>
          <div className="rc-tip-line">
            Closing balance <span className="mono-num">{formatRM(hb.closing_balance_sen)}</span>
          </div>
          <div className="rc-tip-line">
            Inflow <span className="mono-num text-success">+{formatRM(hb.inflow_sen)}</span>
          </div>
          <div className="rc-tip-line">
            Outflow <span className="mono-num">−{formatRM(hb.outflow_sen)}</span>
          </div>
          <div className="rc-tip-line">
            Net change{' '}
            <span className={`mono-num ${hb.net_flow_sen > 0 ? 'text-success' : ''}`}>
              {hb.net_flow_sen >= 0 ? '+' : '−'}
              {formatRM(Math.abs(hb.net_flow_sen))}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
