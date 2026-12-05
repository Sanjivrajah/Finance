import { useCallback, useEffect, useRef, useState } from 'react'
import { motion } from 'motion/react'
import { AnimatedValue, SegmentPill, TabUnderline } from '../components/MotionPrimitives.tsx'
import { EASE_EXPO } from '../components/motionCurves.ts'
import {
  fetchActivity,
  fetchDashboard,
  fetchOverviewTotals,
  type OverviewTotals,
  formatDate,
  formatRM,
  formatTime,
  type ActivityItem,
  type DashboardSummary,
  type NeedsYouItem,
  type Tier,
} from '../api/client.ts'
import { fetchStudioAttention, type AttentionFinding } from '../api/studio.ts'
import { Icon, type IconName } from '../components/Icon.tsx'
import { HowItWorks } from '../components/HowItWorks.tsx'
import { TierDot } from '../components/Status.tsx'

export type MissionTab = 'overview' | 'activity'
type FeedFilter = 'all' | 'needs_me' | 'auto'

interface Props {
  refreshKey: number
  tab: MissionTab
  onTabChange: (tab: MissionTab) => void
  live: boolean
  onAddSomething: () => void
  onNavigate: (target: NeedsYouItem['target']) => void
  onOpenAudit: (recordCode: string) => void
  onSeeApprovals: () => void
  onSeeFollowUps: () => void
  onSeeForecast: () => void
  onSeeLedger: () => void
  onOpenStudio: (taskId: number, runId: number) => void
  onReset?: () => void
}

const KIND_ICON: Record<NeedsYouItem['kind'], IconName> = {
  duplicate: 'copy',
  amount: 'receipt',
  reminder: 'mail',
  receipt: 'chat',
  credit: 'mail',
  mismatch: 'fileSearch',
  big: 'coins',
  approve: 'checks',
}

/** Our Green/Amber/Red tiers onto Hans's auto/ask/block tile + pill tones. */
const TIER_TONE: Record<Tier, 'auto' | 'ask' | 'block'> = {
  green: 'auto',
  amber: 'ask',
  red: 'block',
}

const ACTOR_ICON: Record<ActivityItem['actor_type'], IconName> = {
  channel: 'upload',
  agent: 'bot',
  policy: 'shield',
  human: 'user',
  system: 'book',
}

const FEED_FILTERS: [FeedFilter, string][] = [
  ['all', 'All'],
  ['needs_me', 'Needs me'],
  ['auto', 'Automatic'],
]

function filterFeed(items: ActivityItem[], filter: FeedFilter): ActivityItem[] {
  if (filter === 'needs_me') return items.filter((i) => i.tier === 'amber' || i.tier === 'red')
  if (filter === 'auto') return items.filter((i) => i.tier === 'green')
  return items
}

export function MissionControl(props: Props) {
  const { refreshKey, tab } = props
  const [studioFindings, setStudioFindings] = useState<AttentionFinding[]>([])
  const [studioUnavailable, setStudioUnavailable] = useState(false)
  const [data, setData] = useState<DashboardSummary | null>(null)
  const [totals, setTotals] = useState<OverviewTotals | null>(null)
  useEffect(() => {
    let active = true
    fetchOverviewTotals().then((result) => {
      if (active) setTotals(result)
    }).catch(() => undefined) // The full summary also supplies these figures.
    return () => { active = false }
  }, [])
  const [feed, setFeed] = useState<ActivityItem[]>([])
  const [feedFilter, setFeedFilter] = useState<FeedFilter>('all')
  const [error, setError] = useState<string | null>(null)
  const seen = useRef<Set<number>>(new Set())
  const [fresh, setFresh] = useState<Set<number>>(new Set())

  useEffect(() => {
    let cancelled = false
    fetchDashboard()
      .then((d) => {
        if (cancelled) return
        setData(d)
        setError(null)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load Overview'))
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  useEffect(() => {
    if (tab !== 'overview') return
    let active = true
    fetchStudioAttention().then(({ findings }) => {
      if (active) { setStudioFindings(findings); setStudioUnavailable(false) }
    }).catch(() => { if (active) setStudioUnavailable(true) })
    return () => { active = false }
  }, [tab, refreshKey])

  useEffect(() => {
    if (tab !== 'activity') return
    let cancelled = false
    fetchActivity(80)
      .then(({ items }) => {
        if (cancelled) return
        // highlight steps that arrived live since the last load
        const first = seen.current.size === 0
        const added = new Set(items.filter((i) => !seen.current.has(i.id)).map((i) => i.id))
        items.forEach((i) => seen.current.add(i.id))
        setFresh(first ? new Set() : added)
        setFeed(items)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [tab, refreshKey])

  const fmtPct = useCallback((n: number) => `${n}%`, [])
  const fmtWholeRM = useCallback((n: number) => formatRM(n, { whole: true }), [])
  const shownFeed = filterFeed(feed, feedFilter)
  // PolicyGate decisions in the loaded window, for the "Policy decisions" breakdown.
  const decisions = feed.filter((i) => i.actor_type === 'policy' && i.tier)
  const decided = {
    green: decisions.filter((i) => i.tier === 'green').length,
    amber: decisions.filter((i) => i.tier === 'amber').length,
    red: decisions.filter((i) => i.tier === 'red').length,
  }
  const decidedTotal = Math.max(1, decisions.length)
  const hu = data?.heads_up
  const fin = data?.finances ?? totals
  const impact = data?.agent_impact

  return (
    <div className="screen screen-canvas mission-screen">
      <div className="canvas-topbar mission-topbar">
        <header className="sa-page-header">
          <div>
            <div className="sa-eyebrow sa-eyebrow--accent">{data?.date_label ?? ' '}</div>
            <h1 className="sa-page-title">{data?.greeting ?? 'Selamat pagi.'}</h1>
            <p className="sa-page-sub">{data?.headline ?? 'Loading your morning briefing…'}</p>
          </div>
          <div className="sa-page-actions">
            <button type="button" className="sa-btn sa-btn--dark" onClick={props.onAddSomething}>
              + Add something
            </button>
          </div>
        </header>

        <nav className="tabs tabs-flush" role="tablist" aria-label="Overview views">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'overview'}
            className={`tab ${tab === 'overview' ? 'active' : ''}`}
            onClick={() => props.onTabChange('overview')}
          >
            Overview
            {tab === 'overview' && <TabUnderline layoutId="mc-tabs" />}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'activity'}
            className={`tab ${tab === 'activity' ? 'active' : ''}`}
            onClick={() => props.onTabChange('activity')}
          >
            Agent activity <span className="tab-count">{data?.activity_count ?? 0}</span>
            {tab === 'activity' && <TabUnderline layoutId="mc-tabs" />}
          </button>
        </nav>
      </div>

      <div className="canvas-scroll">
        <div className="canvas-inner">
          {error && <div className="banner banner-danger">{error}</div>}

          {tab === 'overview' && (studioFindings.length > 0 || studioUnavailable) && (
            <section className="studio-card studio-mission">
              <h2>Scheduled tasks needing attention</h2>
              {studioUnavailable && <p className="studio-secondary" role="status">Scheduled findings could not be refreshed.</p>}
              <ul className="studio-task-list">{studioFindings.map(finding =>
                <li key={finding.run_id + '-' + finding.transaction_id}><button type="button" onClick={() => props.onOpenStudio(finding.task_id, finding.run_id)}>
                  <span className="studio-icon"><Icon name="calendar" size={16}/></span>
                  <span><strong>{finding.customer} · {finding.invoice_ref || finding.record_code}</strong><small>{finding.task_name} · {finding.reason}</small></span>
                  <span className="link-btn">Open run <Icon name="arrowRight" size={14}/></span>
                </button></li>)}</ul>
            </section>
          )}
      {tab === 'overview' && fin && (
          <section className="mc-finances-section" aria-label="Core finances">
            <div className="mc-band-header">
              <span className="mc-band-eyebrow">Core finances</span>
            </div>
            <div className="mc-finances-grid">
              <button type="button" className="mc-finance-card" onClick={props.onSeeForecast}>
                <span className="mc-finance-label">Cash on hand</span>
                <span className="mc-finance-value mono-num">
                  {data?.finances.cash_on_hand_sen != null ? formatRM(data.finances.cash_on_hand_sen, { whole: true }) : '—'}
                </span>
                <span className="mc-finance-sub">{data?.finances.cash_subline ?? 'Checking bank balance…'}</span>
              </button>

              <button type="button" className="mc-finance-card" onClick={props.onSeeLedger}>
                <span className="mc-finance-label">Money in · {fin.month_label}</span>
                <span className="mc-finance-value mono-num">
                  <AnimatedValue value={fin.money_in_sen} format={fmtWholeRM} />
                </span>
                <span className="mc-finance-sub">
                  {fin.money_in_count} {fin.money_in_count === 1 ? 'record' : 'records'}
                </span>
              </button>

              <button type="button" className="mc-finance-card" onClick={props.onSeeLedger}>
                <span className="mc-finance-label">Money out · {fin.month_label}</span>
                <span className="mc-finance-value mono-num">
                  <AnimatedValue value={fin.money_out_sen} format={fmtWholeRM} />
                </span>
                <span className="mc-finance-sub">
                  {fin.money_out_count} {fin.money_out_count === 1 ? 'record' : 'records'}
                </span>
              </button>

              <button type="button" className="mc-finance-card" onClick={props.onSeeFollowUps}>
                <span className="mc-finance-label">Owed to you</span>
                <span className="mc-finance-value mono-num mc-finance-value--accent">
                  <AnimatedValue value={fin.owed_sen} format={fmtWholeRM} />
                </span>
                <span className="mc-finance-sub">
                  {fin.owed_count > 0 ? `${fin.owed_count} overdue` : 'All settled'}
                </span>
              </button>
            </div>
          </section>

      )}
      {tab === 'overview' && data && impact && (
        <>
          <section className="mc-impact-section" aria-label="Agentic impact">
            <div className="mc-band-header">
              <span className="mc-band-eyebrow">Agentic impact</span>
            </div>
            <div className="mc-impact-grid">
              <button type="button" className="mc-impact-card mc-impact-card--accent" onClick={props.onSeeApprovals}>
                <div className="mc-impact-top">
                  <span className="mc-impact-badge">
                    <span className="sa-status-dot sa-status-dot--auto" aria-hidden="true" />
                    Auto-handled
                  </span>
                  <span className="mc-impact-pill">{impact.auto_handled.count} posted</span>
                </div>
                <div className="mc-impact-metric mono-num">
                  <AnimatedValue value={impact.auto_handled.pct} format={fmtPct} />
                </div>
                <div className="mc-impact-sub">{impact.auto_handled.subline}</div>
              </button>

              <button type="button" className="mc-impact-card" onClick={props.onSeeApprovals}>
                <div className="mc-impact-top">
                  <span className="mc-impact-badge">
                    <span className="sa-status-dot sa-status-dot--block" aria-hidden="true" />
                    Caught &amp; protected
                  </span>
                  {impact.caught.protected_sen > 0 && (
                    <span className="mc-impact-pill mc-impact-pill--muted mono-num">
                      {formatRM(impact.caught.protected_sen, { whole: true })}
                    </span>
                  )}
                </div>
                <div className="mc-impact-metric mono-num">
                  {impact.caught.count} {impact.caught.count === 1 ? 'issue' : 'issues'}
                </div>
                <div className="mc-impact-sub">{impact.caught.subline}</div>
              </button>

              <button type="button" className="mc-impact-card" onClick={props.onSeeFollowUps}>
                <div className="mc-impact-top">
                  <span className="mc-impact-badge">
                    <span className="sa-status-dot sa-status-dot--ask" aria-hidden="true" />
                    Chased for you
                  </span>
                </div>
                <div className="mc-impact-metric mono-num">
                  <AnimatedValue value={impact.chased.amount_sen} format={fmtWholeRM} />
                </div>
                <div className="mc-impact-sub">{impact.chased.subline}</div>
              </button>
            </div>
          </section>

          <section aria-label="Needs you">
            <div className="sa-needs-header">
              <h2 className="sa-section-title mc-section-title">Needs you</h2>
              {data.needs_you_total > 0 && (
                <button type="button" className="link-btn" onClick={props.onSeeApprovals}>
                  See all {data.needs_you_total}
                </button>
              )}
            </div>
            {data.needs_you.length === 0 ? (
              <div className="sa-needs-list--flat">
                <div className="sa-needs-row--flat mc-needs-empty">
                  <span className="sa-needs-icon sa-needs-icon--auto" aria-hidden="true">
                    <Icon name="party" size={16} />
                  </span>
                  <div className="sa-needs-content">
                    <div className="sa-needs-title">All clear</div>
                    <div className="sa-needs-detail">Nothing waiting for you.</div>
                  </div>
                </div>
              </div>
            ) : (
              <ul className="sa-needs-list--flat mc-needs-list">
                {data.needs_you.map((n) => (
                  <li key={n.approval_id} className="sa-needs-row--flat">
                    <span className={`sa-needs-icon sa-needs-icon--${TIER_TONE[n.tier]}`} aria-hidden="true">
                      <Icon name={KIND_ICON[n.kind]} size={16} />
                    </span>
                    <div className="sa-needs-content">
                      <div className="sa-needs-title">{n.title}</div>
                      <div className="sa-needs-detail">{n.subtitle}</div>
                    </div>
                    <button type="button" className="sa-btn sa-btn--sm mc-needs-btn" onClick={() => props.onNavigate(n.target)}>
                      {n.action_label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <button type="button" className="sa-mc-footer-link" onClick={() => props.onTabChange('activity')}>
              <span aria-hidden="true">✦</span>
              <span>See everything your finance team did in Agent activity</span>
              <span aria-hidden="true">›</span>
            </button>
          </section>

          <HowItWorks refreshKey={refreshKey} />

          {props.onReset && <section className="mc-reset">
            <span>Demo data: reset Kopi &amp; Co to the seeded state (removes anything you captured).</span>
            <button type="button" className="link-btn muted-link" onClick={props.onReset}>
              <Icon name="refresh" size={12} /> Reset demo data
            </button>
          </section>}
        </>
      )}

      {tab === 'activity' && (
        <>
          {data && hu && (
            <section className="sa-kpi-grid" aria-label="Key numbers">
              <div className="sa-kpi-card">
                <div className="sa-kpi-label">Cash today</div>
                <div className="sa-kpi-value-row">
                  <span className="sa-kpi-value mono-num">{hu.available ? formatRM(hu.cash_today_sen) : '—'}</span>
                </div>
                <div className="sa-kpi-sub">{hu.available ? hu.cash_label : 'Import a bank statement'}</div>
              </div>
              <div className="sa-kpi-card">
                <div className="sa-kpi-label">Lowest point · next {hu.days} days</div>
                <div className="sa-kpi-value-row">
                  <span className="sa-kpi-value mono-num">{hu.available ? formatRM(hu.lowest_sen, { round: true }) : '—'}</span>
                  {hu.available && (
                    <span className={`sa-pill ${hu.state === 'shortfall' ? 'sa-pill--ask' : 'sa-pill--auto'}`}>
                      {hu.state === 'shortfall' ? 'Below buffer' : 'Healthy'}
                    </span>
                  )}
                </div>
                <div className="sa-kpi-sub">
                  {hu.available
                    ? `${formatDate(hu.lowest_date)}${hu.cause ? ` · after ${hu.cause.label}` : ''}`
                    : 'Runway needs a bank balance'}
                </div>
              </div>
              <button type="button" className="sa-kpi-card mc-kpi-btn" onClick={props.onSeeApprovals}>
                <div className="sa-kpi-label">Waiting for you</div>
                <div className="sa-kpi-value-row">
                  <span className="sa-kpi-value mono-num">{data.needs_you_total}</span>
                </div>
                <div className="sa-kpi-sub">Items queued in Approvals</div>
              </button>
              <div className="sa-kpi-card">
                <div className="sa-kpi-label">Handled for you · last {data.handled.window_days} days</div>
                <div className="sa-kpi-value-row">
                  <span className="sa-kpi-value mono-num">{data.handled.pct}%</span>
                </div>
                <div className="sa-kpi-sub">{data.handled.subline}</div>
              </div>
            </section>
          )}

          <section className="sa-activity-grid">
            <div className="sa-card mc-feed-card">
              <div className="sa-feed-header">
                <div className="mc-feed-title">
                  <h2 className="sa-section-title mc-section-title">Live agent feed</h2>
                  <span className={`live-pill ${props.live ? 'on' : ''}`}>
                    <span className="tier-dot" /> {props.live ? 'Live · new steps appear as your agents work' : 'Reconnecting…'}
                  </span>
                </div>
                <div className="sa-filter-pills" role="group" aria-label="Filter agent feed">
                  {FEED_FILTERS.map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      aria-pressed={feedFilter === key}
                      className={`sa-filter-pill ${feedFilter === key ? 'sa-filter-pill--active' : ''}`}
                      onClick={() => setFeedFilter(key)}
                    >
                      {feedFilter === key && <SegmentPill layoutId="mc-feed-filter" className="filter-pill-bg" />}
                      <span>{label}</span>
                    </button>
                  ))}
                </div>
              </div>

              {shownFeed.length === 0 ? (
                <div className="empty-state">{feed.length === 0 ? 'No agent activity yet.' : 'Nothing in this view.'}</div>
              ) : (
                <ol className="mc-feed-list">
                  {shownFeed.map((ev) => (
                    <motion.li
                      key={ev.id}
                      layout="position"
                      initial={fresh.has(ev.id) ? { opacity: 0, y: -10 } : false}
                      animate={{ opacity: 1, y: 0 }}
                      transition={{ duration: 0.28, ease: EASE_EXPO }}
                      className={`mc-feed-row ${fresh.has(ev.id) ? 'fresh' : ''}`}
                    >
                      <span className={`mc-feed-icon actor-${ev.actor_type}`} aria-hidden="true">
                        <Icon name={ACTOR_ICON[ev.actor_type] ?? 'bot'} size={14} />
                      </span>
                      <div className="mc-feed-main">
                        <div className="mc-feed-top">
                          <span className="sa-chain-chip">
                            <span className="sa-chain-agent">{ev.actor_name}</span>
                          </span>
                          {ev.tier && <TierDot tier={ev.tier} />}
                          <span className="sa-feed-title">{ev.step_title}</span>
                        </div>
                        {ev.summary && <div className="sa-feed-summary mc-feed-summary">{ev.summary}</div>}
                      </div>
                      <div className="mc-feed-meta">
                        <span className="mc-feed-time mono-num">{formatTime(ev.at)}</span>
                        {ev.record_code && (
                          <button type="button" className="link-btn mono-id" onClick={() => props.onOpenAudit(ev.record_code!)}>
                            {ev.record_code}
                          </button>
                        )}
                      </div>
                    </motion.li>
                  ))}
                </ol>
              )}
            </div>

            <div className="sa-mc-side-stack mc-activity-side">
              <div className="sa-card">
                <h2 className="sa-section-title mc-section-title">Policy decisions</h2>
                <div className="sa-mc-card-sub">
                  {decisions.length} evaluated by your rules in the latest {feed.length} steps
                </div>
                <div className="sa-stacked-bar" role="img" aria-label={`${decided.green} automatic, ${decided.amber} waited for you, ${decided.red} held back`}>
                  <div className="sa-stacked-seg--auto" style={{ width: `${(decided.green / decidedTotal) * 100}%` }} />
                  <div className="sa-stacked-seg--ask" style={{ width: `${(decided.amber / decidedTotal) * 100}%` }} />
                  <div className="sa-stacked-seg--block" style={{ width: `${(decided.red / decidedTotal) * 100}%` }} />
                </div>
                <div className="sa-legend-list">
                  <div className="sa-legend-row">
                    <span className="mc-legend-label"><span className="sa-status-dot sa-status-dot--auto" /> Auto-posted</span>
                    <strong className="mono-num">{decided.green}</strong>
                  </div>
                  <div className="sa-legend-row">
                    <span className="mc-legend-label"><span className="sa-status-dot sa-status-dot--ask" /> Waited for you</span>
                    <strong className="mono-num">{decided.amber}</strong>
                  </div>
                  <div className="sa-legend-row">
                    <span className="mc-legend-label"><span className="sa-status-dot sa-status-dot--block" /> Held back</span>
                    <strong className="mono-num">{decided.red}</strong>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </>
      )}
        </div>
      </div>
    </div>
  )
}
