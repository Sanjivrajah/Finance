import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { formatDate, formatRM, type RunwayBar } from '../api/client.ts'
import { EASE_EXPO, SPRING_SNAPPY } from '../components/motionCurves.ts'

interface Props {
  bars: RunwayBar[]
  bufferSen: number
  showFixes: boolean
}

const H = 330
const TOP = 58 // room for two rows of commitment pills
const BOTTOM = 30
const LEFT = 46
const RIGHT = 10
const PILL_H = 18
const BAR_R = 4
const TIP_W = 240

/** RM 1k-granular step so four gridlines cover the data (like the mockup's 0 / 14k / 28k / 42k / 56k). */
function stepFor(span: number): number {
  return Math.max(100_000, Math.ceil((span * 1.06) / 4 / 100_000) * 100_000)
}

function kLabel(sen: number): string {
  if (sen === 0) return '0'
  const k = sen / 100_000
  return `${Number.isInteger(k) ? k : k.toFixed(1)}k`
}

const KIND_LABEL: Record<RunwayBar['kind'], string> = {
  confirmed: 'Confirmed',
  today: 'Today · bank balance',
  projected: 'Projected',
}

/** A bar rectangle with independently rounded top / bottom corners (V2 look: rounded end away from the axis).
 * Every bar — rounded or square, tall or zero-height — uses the same command sequence, so motion can morph
 * `d` between states (toggling fixes, switching 14/30/60 days) instead of snapping. */
function barPath(x: number, yTop: number, w: number, h: number, rTop: number, rBottom: number): string {
  const hh = Math.max(h, 0)
  const rt = Math.max(0, Math.min(rTop, w / 2, hh))
  const rb = Math.max(0, Math.min(rBottom, w / 2, hh - rt))
  const yB = yTop + hh
  return (
    `M${x},${yTop + rt}Q${x},${yTop} ${x + rt},${yTop}H${x + w - rt}Q${x + w},${yTop} ${x + w},${yTop + rt}` +
    `V${yB - rb}Q${x + w},${yB} ${x + w - rb},${yB}H${x + rb}Q${x},${yB} ${x},${yB - rb}Z`
  )
}

const BAR_MORPH = { duration: 0.48, ease: EASE_EXPO }
const INSTANT = { duration: 0 }

/** Stacked daily cash bars (SVG): confirmed history, today, projected days (amber below the buffer),
 * a green "with fixes" segment on top, the buffer line, a Today column, commitment markers,
 * and a spring-tracked floating crosshair + tooltip. */
export function RunwayChart({ bars, bufferSen, showFixes }: Props) {
  const wrap = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(1000)
  const [hover, setHover] = useState<number | null>(null)
  const reduced = useReducedMotion()
  const morph = reduced ? INSTANT : BAR_MORPH
  const trackSpring = reduced ? INSTANT : SPRING_SNAPPY

  useEffect(() => {
    const el = wrap.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(480, Math.floor(entry.contentRect.width))))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const geo = useMemo(() => {
    const values = bars.flatMap((b) => [b.balance_sen, showFixes ? b.with_fixes_sen : b.balance_sen])
    const maxV = Math.max(bufferSen, ...values)
    const minV = Math.min(0, ...values)
    const step = stepFor(maxV - minV)
    const yMin = minV < 0 ? Math.floor(minV / step) * step : 0
    const yMax = yMin + step * Math.max(4, Math.ceil((maxV - yMin) / step))
    const ticks: number[] = []
    for (let v = yMin; v <= yMax; v += step) ticks.push(v)
    const plotBottom = H - BOTTOM
    const y = (v: number) => TOP + ((yMax - v) / (yMax - yMin)) * (plotBottom - TOP)
    const slot = (width - LEFT - RIGHT) / Math.max(bars.length, 1)
    const barW = Math.max(2, Math.min(18, slot * 0.72))
    const x = (i: number) => LEFT + i * slot
    return { ticks, y, slot, barW, x, plotBottom }
  }, [bars, bufferSen, showFixes, width])

  const todayIndex = bars.findIndex((b) => b.kind === 'today')
  const safeHover = hover != null && hover < bars.length ? hover : null

  // commitment pills: stack into a second row when they'd overlap
  const pills = useMemo(() => {
    const out: { key: string; i: number; label: string; cause: boolean; payroll: boolean; x: number; cx: number; w: number; row: number }[] = []
    const rowEnd = [-Infinity, -Infinity]
    bars.forEach((b, i) =>
      b.markers.forEach((m) => {
        const w = m.label.length * 6.1 + 16
        const cx = geo.x(i) + geo.slot / 2
        const left = Math.min(Math.max(cx - w / 2, LEFT), width - RIGHT - w)
        const row = left > rowEnd[0] + 4 ? 0 : 1
        rowEnd[row] = left + w
        out.push({
          key: `${b.date}-${m.label}`,
          i,
          label: m.label,
          cause: m.causes_dip,
          payroll: m.category === 'payroll' || m.causes_dip,
          x: left,
          cx,
          w,
          row,
        })
      }),
    )
    return out
  }, [bars, geo, width])

  // x labels: the first day, Today, then every 7 days
  const xLabels = useMemo(() => {
    const out: { i: number; date: string; text: string; today: boolean }[] = []
    bars.forEach((b, i) => {
      const isToday = i === todayIndex
      const weekly = todayIndex >= 0 && i > todayIndex && (i - todayIndex) % 7 === 0
      if (i === 0 || isToday || weekly) out.push({ i, date: b.date, text: isToday ? 'Today' : formatDate(b.date), today: isToday })
    })
    return out.filter(
      (l, k, all) =>
        k === 0 ||
        l.today ||
        (geo.x(l.i) - geo.x(all[k - 1].i) > 44 && !(all[k + 1]?.today && geo.x(all[k + 1].i) - geo.x(l.i) < 44)),
    )
  }, [bars, todayIndex, geo])

  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect()
    const i = Math.floor((e.clientX - rect.left - LEFT) / geo.slot)
    setHover(i >= 0 && i < bars.length ? i : null)
  }
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    setHover((h) => {
      const start = h ?? Math.max(todayIndex, 0)
      return Math.min(Math.max(start + (e.key === 'ArrowRight' ? 1 : -1), 0), bars.length - 1)
    })
  }

  const low = bars.find((b) => b.is_low)
  const summary = low
    ? `Projected cash balance. Lowest point ${formatRM(low.balance_sen)} on ${formatDate(low.date)}; safety buffer ${formatRM(bufferSen)}.`
    : 'Projected cash balance'
  const hb = safeHover != null ? bars[safeHover] : null
  const hoverCx = safeHover != null ? geo.x(safeHover) + geo.slot / 2 : 0
  const hoverBaseY = hb ? geo.y(Math.max(hb.balance_sen, 0)) : geo.plotBottom
  const hoverFixLift = Boolean(hb && showFixes && hb.with_fixes_sen > hb.balance_sen)
  const hoverFixY = hb ? geo.y(Math.max(hb.with_fixes_sen, 0)) : hoverBaseY
  const tipX = safeHover != null ? Math.min(Math.max(hoverCx - TIP_W / 2, 8), Math.max(8, width - TIP_W - 8)) : 8
  const tipDeltaSen = hb ? (hoverFixLift ? hb.with_fixes_sen : hb.balance_sen) - bufferSen : 0

  return (
    <div className="runway-chart" ref={wrap}>
      <svg
        width={width}
        height={H}
        role="img"
        aria-label={`${summary} Use the left and right arrow keys to read each day.`}
        tabIndex={0}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {geo.ticks.map((v) => (
          <g key={v}>
            <motion.line
              className={`rc-grid ${v === 0 ? 'rc-grid-zero' : ''}`}
              x1={LEFT}
              x2={width - RIGHT}
              initial={false}
              animate={{ y1: geo.y(v), y2: geo.y(v) }}
              transition={morph}
            />
            <motion.text
              className="rc-axis"
              x={LEFT - 10}
              initial={false}
              animate={{ y: geo.y(v) + 4 }}
              transition={morph}
              textAnchor="end"
            >
              {kLabel(v)}
            </motion.text>
          </g>
        ))}

        {todayIndex >= 0 && (
          <motion.rect
            className="rc-today"
            y={TOP - 4}
            height={geo.plotBottom - TOP + 4}
            rx={3}
            initial={false}
            animate={{ x: geo.x(todayIndex), width: geo.slot }}
            transition={morph}
          />
        )}

        <AnimatePresence>
          {safeHover != null && (
            <motion.rect
              key="rc-hover-col"
              className="rc-hover"
              y={TOP - 4}
              height={geo.plotBottom - TOP + 4}
              rx={4}
              initial={{ opacity: 0, x: geo.x(safeHover), width: geo.slot }}
              animate={{ opacity: 1, x: geo.x(safeHover), width: geo.slot }}
              exit={{ opacity: 0 }}
              transition={trackSpring}
            />
          )}
        </AnimatePresence>

        {pills.map((p) => (
          <motion.line
            key={`ml-${p.key}`}
            className={`rc-marker-line ${p.cause ? 'cause' : ''}`}
            y1={6 + p.row * (PILL_H + 4) + PILL_H}
            y2={geo.plotBottom}
            initial={false}
            animate={{ x1: p.cx, x2: p.cx }}
            transition={morph}
          />
        ))}

        {bars.map((b, i) => {
          const bx = geo.x(i) + (geo.slot - geo.barW) / 2
          const zero = geo.y(0)
          const top = geo.y(Math.max(b.balance_sen, 0))
          const bottom = b.balance_sen < 0 ? geo.y(b.balance_sen) : zero
          const showFix = showFixes && b.with_fixes_sen > b.balance_sen
          const liftedAbove = showFix && b.below_buffer && b.with_fixes_sen >= bufferSen
          const tone =
            b.kind === 'projected'
              ? b.below_buffer
                ? liftedAbove
                  ? 'rc-bar-recovered'
                  : 'rc-bar-below'
                : 'rc-bar-projected'
              : 'rc-bar-confirmed'
          const fixTop = geo.y(Math.max(b.with_fixes_sen, 0))
          const positive = b.balance_sen >= 0
          const isHovered = safeHover === i
          const isDimmed = safeHover != null && !isHovered
          // base bar: rounded top unless a fix segment sits on it; negative balances hang below zero, rounded at the bottom
          const baseD = barPath(
            bx,
            Math.min(top, bottom),
            geo.barW,
            Math.max(Math.abs(bottom - top), 1),
            positive && !showFix ? BAR_R : 0,
            positive ? 0 : BAR_R,
          )
          const flatD = barPath(bx, zero, geo.barW, 0, BAR_R, 0)
          // fix segment is always present: zero-height on top of the base when off, so it grows up out of the bar when on
          const fixD = barPath(bx, showFix ? fixTop : top, geo.barW, showFix ? Math.max(top - fixTop, 1) : 0, BAR_R, 0)
          return (
            <g key={b.date} className={`rc-bar-group ${isHovered ? 'is-hovered' : ''} ${isDimmed ? 'is-dimmed' : ''}`}>
              <title>
                {`${formatDate(b.date)} · ${KIND_LABEL[b.kind]} ${formatRM(b.balance_sen)}` +
                  (showFix ? ` · with fixes ${formatRM(b.with_fixes_sen)}` : '')}
              </title>
              <motion.path
                className={`rc-bar ${tone} ${b.is_low && !liftedAbove ? 'is-low' : ''}`}
                initial={reduced ? false : { d: flatD, opacity: 0.25 }}
                animate={{ d: baseD, opacity: isDimmed ? 0.72 : 1 }}
                transition={morph}
              />
              <motion.path
                className={`rc-bar rc-bar-fix ${liftedAbove ? 'is-lifted' : ''}`}
                initial={false}
                animate={{ d: fixD, opacity: showFix ? (isDimmed ? 0.78 : 1) : 0 }}
                transition={morph}
              />
            </g>
          )
        })}

        <motion.line
          className="rc-buffer"
          x1={LEFT}
          x2={width - RIGHT}
          initial={false}
          animate={{ y1: geo.y(bufferSen), y2: geo.y(bufferSen) }}
          transition={morph}
        />

        {/* Precision floating hover crosshair + target nodes */}
        <AnimatePresence>
          {safeHover != null && hb && (
            <motion.g
              key="rc-crosshair"
              className="rc-crosshair"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={reduced ? INSTANT : { duration: 0.14 }}
              pointerEvents="none"
            >
              <motion.line
                className="rc-crosshair-line"
                y1={TOP - 4}
                y2={geo.plotBottom}
                initial={{ x1: hoverCx, x2: hoverCx }}
                animate={{ x1: hoverCx, x2: hoverCx }}
                transition={trackSpring}
              />
              {hoverFixLift && (
                <motion.line
                  className="rc-crosshair-lift"
                  initial={{ x1: hoverCx, x2: hoverCx, y1: hoverBaseY, y2: hoverFixY }}
                  animate={{ x1: hoverCx, x2: hoverCx, y1: hoverBaseY, y2: hoverFixY }}
                  transition={trackSpring}
                />
              )}
              <motion.circle
                className={`rc-crosshair-dot ${hb.kind === 'projected' && hb.below_buffer ? 'is-below' : ''}`}
                r={4.5}
                initial={{ cx: hoverCx, cy: hoverBaseY }}
                animate={{ cx: hoverCx, cy: hoverBaseY }}
                transition={trackSpring}
              />
              {hoverFixLift && (
                <motion.circle
                  className="rc-crosshair-dot is-fix"
                  r={4.5}
                  initial={{ cx: hoverCx, cy: hoverFixY }}
                  animate={{ cx: hoverCx, cy: hoverFixY }}
                  transition={trackSpring}
                />
              )}
            </motion.g>
          )}
        </AnimatePresence>

        {pills.map((p) => (
          <motion.g
            key={`mp-${p.key}`}
            className={`rc-pill ${p.payroll ? 'payroll' : ''} ${p.cause ? 'cause' : ''}`}
            initial={false}
            animate={{ x: p.x, y: 6 + p.row * (PILL_H + 4) }}
            transition={morph}
          >
            <rect x={0} y={0} width={p.w} height={PILL_H} rx={PILL_H / 2} />
            <text x={p.w / 2} y={12.5} textAnchor="middle">
              {p.label}
            </text>
          </motion.g>
        ))}

        {xLabels.map((l) => (
          <motion.text
            key={l.date}
            className={`rc-axis ${l.today ? 'rc-axis-today' : ''}`}
            y={H - 8}
            textAnchor="middle"
            initial={false}
            animate={{ x: geo.x(l.i) + geo.slot / 2 }}
            transition={morph}
          >
            {l.text}
          </motion.text>
        ))}
      </svg>

      <AnimatePresence>
        {hb && safeHover != null && (
          <motion.div
            key="rc-tip"
            className="rc-tip"
            role="status"
            style={{ width: TIP_W }}
            initial={{ opacity: 0, y: 6, x: tipX, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, x: tipX, scale: 1 }}
            exit={{ opacity: 0, y: 4, scale: 0.97 }}
            transition={trackSpring}
          >
            <div className="rc-tip-head">
              <strong>{formatDate(hb.date)}</strong>
              <span className="muted">{KIND_LABEL[hb.kind]}</span>
            </div>
            <div className="rc-tip-main">
              <span className={`rc-tip-amount mono-num ${hb.kind === 'projected' && hb.below_buffer && !hoverFixLift ? 'text-warning' : ''}`}>
                {formatRM(hb.balance_sen)}
              </span>
              {hb.kind === 'projected' && (
                <span className={`rc-tip-buffer mono-num ${tipDeltaSen < 0 ? 'is-below' : 'is-above'}`}>
                  {tipDeltaSen < 0 ? `−${formatRM(Math.abs(tipDeltaSen), { round: true })}` : `+${formatRM(tipDeltaSen, { round: true })}`} vs buffer
                </span>
              )}
            </div>
            {hoverFixLift && (
              <div className="rc-tip-fix">
                <span>With selected fixes</span>
                <span className="mono-num">
                  {formatRM(hb.with_fixes_sen)} (+{formatRM(hb.with_fixes_sen - hb.balance_sen, { round: true })})
                </span>
              </div>
            )}
            {hb.sales_sen > 0 && (
              <div className="rc-tip-line">
                <span>Daily sales (projected)</span>
                <span className="mono-num">+{formatRM(hb.sales_sen)}</span>
              </div>
            )}
            {hb.flows.map((f, k) => (
              <div key={k} className="rc-tip-line">
                <span className="rc-tip-flow-label">
                  {f.label}
                  {f.ref ? ` · ${f.ref}` : ''}
                </span>
                <span className={`mono-num ${f.amount_sen < 0 ? '' : 'text-success'}`}>
                  {f.amount_sen < 0 ? '−' : '+'}
                  {formatRM(Math.abs(f.amount_sen))}
                </span>
              </div>
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
