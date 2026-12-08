import { useEffect, useMemo, useRef, useState } from 'react'
import {
  activateVersion, changeTaskStatus, dryRunTask, fetchRuns, fetchTasks, planTask, runTask,
  studioError, taskCounts, versionSkillUrl, type StudioRun, type StudioTask,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { ScheduleMiniCalendar, StudioEditor } from './StudioEditor.tsx'
import { StudioResults } from './StudioResults.tsx'
import {
  buildGoogleCalendarUrl, buildUpcomingAgenda, describeSchedule, formatNextRun, formatShortRunDate,
  getNextOccurrence, matchesScheduleDate, parseCronToSchedule, skillToSteps, taskAccent,
} from './studioSchedule.ts'
import './studio.css'

export interface StudioLocation { taskId: number | null; runId: number | null }
type Navigate = (taskId: number | null, runId?: number | null) => void
type FilterTab = 'all' | 'active' | 'paused' | 'draft'

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

function statusPillLabel(status: string): string {
  if (status === 'active') return 'Running'
  if (status === 'paused') return 'Paused'
  if (status === 'draft') return 'Draft · not on yet'
  return status
}

function MultiTaskCalendar({ tasks }: { tasks: StudioTask[] }) {
  const [today] = useState(() => new Date())
  const [cursor, setCursor] = useState(() => new Date(today.getFullYear(), today.getMonth(), 1))

  const activeParsed = useMemo(
    () =>
      tasks
        .filter(t => t.status === 'active')
        .map(t => ({
          id: t.id,
          color: taskAccent(t.id, t.status),
          schedule: parseCronToSchedule((t.active_definition ?? t.definition).cron),
        })),
    [tasks],
  )

  const year = cursor.getFullYear()
  const month = cursor.getMonth()
  const monthLabel = new Intl.DateTimeFormat('en-MY', { month: 'long', year: 'numeric' }).format(cursor)
  const firstWeekday = (new Date(year, month, 1).getDay() + 6) % 7
  const daysInMonth = new Date(year, month + 1, 0).getDate()

  const cells: (Date | null)[] = []
  for (let i = 0; i < firstWeekday; i++) cells.push(null)
  for (let d = 1; d <= daysInMonth; d++) cells.push(new Date(year, month, d))

  return (
    <div className="studio-cal">
      <div className="studio-cal-head">
        <strong>{monthLabel}</strong>
        <div className="studio-cal-nav">
          <button
            type="button"
            className="studio-cal-nav-btn"
            aria-label="Previous month"
            onClick={() => setCursor(new Date(year, month - 1, 1))}
          >
            <Icon name="chevronRight" size={14} className="studio-flip-x" />
          </button>
          <button
            type="button"
            className="studio-cal-nav-btn"
            aria-label="Next month"
            onClick={() => setCursor(new Date(year, month + 1, 1))}
          >
            <Icon name="chevronRight" size={14} />
          </button>
        </div>
      </div>

      <div className="studio-cal-grid studio-cal-dow" aria-hidden="true">
        {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((d, idx) => (
          <span key={idx}>{d}</span>
        ))}
      </div>

      <div className="studio-cal-grid">
        {cells.map((date, idx) => {
          if (!date) return <span key={`empty-${idx}`} className="studio-cal-day is-empty" />
          const isToday = sameDay(date, today)
          const dots = activeParsed.filter(p => matchesScheduleDate(p.schedule, date)).slice(0, 3)

          return (
            <span key={date.toISOString()} className={`studio-cal-day studio-cal-day--multi ${isToday ? 'is-today-solid' : ''}`}>
              <span>{date.getDate()}</span>
              {dots.length > 0 && (
                <span className="studio-cal-dots" aria-hidden="true">
                  {dots.map(d => (
                    <i key={d.id} style={{ background: d.color }} />
                  ))}
                </span>
              )}
            </span>
          )
        })}
      </div>
    </div>
  )
}

function formatMyr(sen: number): string {
  const ringgit = sen / 100
  const hasCents = sen % 100 !== 0
  return 'RM ' + ringgit.toLocaleString('en-MY', {
    minimumFractionDigits: hasCents ? 2 : 0,
    maximumFractionDigits: 2,
  })
}

function findingStatusLabel(status: string): { label: string; tone: 'ask' | 'auto' | 'muted' } {
  if (status === 'pending' || status === 'draft') return { label: 'Reminder waiting for OK', tone: 'ask' }
  if (status === 'approved') return { label: 'Reminder approved', tone: 'auto' }
  if (status === 'held') return { label: 'On hold', tone: 'muted' }
  if (status === 'review') return { label: 'Needs review', tone: 'ask' }
  if (status === 'deferred') return { label: 'Deferred', tone: 'muted' }
  return { label: 'Overdue', tone: 'ask' }
}

function formatRunWhen(iso: string, tz: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const now = new Date()
  const time = new Intl.DateTimeFormat('en-MY', {
    hour: 'numeric', minute: '2-digit', hour12: true, timeZone: tz,
  }).format(d)
  if (sameDay(d, now)) return `Today, ${time}`
  const day = new Intl.DateTimeFormat('en-MY', {
    weekday: 'short', day: 'numeric', month: 'short', timeZone: tz,
  }).format(d)
  return `${day} · ${time}`
}

function summarizeRun(run: StudioRun): string {
  if (run.result?.summary) return run.result.summary
  const findings = run.result?.findings ?? []
  if (findings.length === 0) return run.outcome === 'completed' ? 'Nobody was overdue' : run.reason || run.error || run.outcome
  return `Checked ${findings.length} overdue invoice${findings.length === 1 ? '' : 's'}`
}

function TaskDetail({ task, focusRun, refreshKey, navigate, onEdit, onRefresh, onApproval }: {
  task: StudioTask; focusRun: number | null; refreshKey: number; navigate: Navigate
  onEdit: () => void; onRefresh: () => void; onApproval: (id: number) => void
}) {
  const [holds, setHolds] = useState<Record<string, string>>({})
  const [runs, setRuns] = useState<StudioRun[] | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const [confirm, setConfirm] = useState<'pause' | 'disable' | null>(null)
  const [counts, setCounts] = useState<{ pending_drafts: number; approved_sends: number } | null>(null)
  const [revision, setRevision] = useState(0)
  const [notice, setNotice] = useState('')
  const [dryResult, setDryResult] = useState<StudioRun['result'] | null>(null)
  const [traceOpen, setTraceOpen] = useState(false)
  const [showAllRuns, setShowAllRuns] = useState(false)
  const [devOpen, setDevOpen] = useState(false)
  const key = useRef<string | null>(null)
  const history = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let active = true
    fetchRuns(task.id).then(({ runs: items, invoice_holds }) => {
      if (active) { setRuns(items); setHolds(invoice_holds ?? {}); setHistoryError('') }
    }).catch(e => { if (active) setHistoryError(studioError(e)) })
    return () => { active = false }
  }, [task.id, refreshKey, revision])

  useEffect(() => {
    if (focusRun && runs?.some(r => r.id === focusRun)) {
      history.current?.querySelector('#studio-run-' + focusRun)?.scrollIntoView({ block: 'nearest' })
    }
  }, [focusRun, runs])

  async function perform(label: string, fn: () => Promise<void>) {
    setBusy(label)
    setError('')
    setNotice('')
    try { await fn() } catch (e) { setError(studioError(e)) } finally { setBusy('') }
  }

  async function change(action: 'resume' | 'pause' | 'disable') {
    await changeTaskStatus(task.id, action)
    setConfirm(null)
    setNotice(action === 'resume' ? 'Schedule turned on.' : action === 'pause' ? 'Future runs paused.' : 'Schedule disabled.')
    onRefresh()
  }

  function manual() {
    void perform('Running task…', async () => {
      key.current ??= crypto.randomUUID()
      const run = await runTask(task.id, key.current)
      key.current = null
      setRevision(n => n + 1)
      onRefresh()
      navigate(task.id, run.id)
      setNotice('Run recorded.')
    })
  }

  function tryDraftNow() {
    void perform('Running a safe test (nothing gets sent)…', async () => {
      const matched = await planTask(task.definition, task.id)
      if (!matched.plan_token) {
        setError(matched.gaps[0] ?? 'Edit the task steps before running a preview.')
        return
      }
      const preview = await dryRunTask(matched, task.id)
      setDryResult(preview.result)
      setNotice('Test run finished — nothing was sent.')
    })
  }

  function turnOnDraft() {
    void perform('Turning on schedule…', async () => {
      if (task.status === 'paused') {
        await change('resume')
        return
      }
      const matched = await planTask(task.definition, task.id)
      if (!matched.plan_token) {
        setError(matched.gaps[0] ?? 'Edit the task to resolve setup gaps before turning on.')
        return
      }
      const preview = await dryRunTask(matched, task.id)
      if (!preview.can_activate) {
        setDryResult(preview.result)
        setError('Preview could not be activated yet. Check the dry-run result below.')
        return
      }
      await activateVersion(task.id, task.version, preview.preview_token)
      setNotice('Schedule turned on.')
      onRefresh()
    })
  }

  const def = task.active_definition ?? task.definition
  const steps = useMemo(() => skillToSteps(def.skill_file), [def.skill_file])
  const schedule = useMemo(() => parseCronToSchedule(def.cron), [def.cron])
  const nextRun = useMemo(
    () => (task.next_run_at ? new Date(task.next_run_at) : getNextOccurrence(schedule)),
    [task.next_run_at, schedule],
  )
  const scheduleTitle = useMemo(() => describeSchedule(schedule), [schedule])
  const googleCalendarUrl = useMemo(() => buildGoogleCalendarUrl(def, schedule, steps), [def, schedule, steps])
  const allowsRead = def.allowed_tools.includes('list_overdue_invoices')
  const allowsDraft = def.allowed_tools.includes('draft_reminder')
  const isNotRunning = task.status === 'draft' || task.status === 'paused'

  const latestRun = runs?.[0] ?? null
  const earlierRuns = runs ? runs.slice(1) : []
  const visibleEarlier = showAllRuns ? earlierRuns : earlierRuns.slice(0, 3)

  const latestFindings = latestRun?.result?.findings ?? []
  const latestTotalSen = latestFindings.reduce((sum, f) => sum + (f.balance_sen ?? 0), 0)
  const latestCustomers = new Set(latestFindings.map(f => f.customer)).size
  const latestApprovalIds = Array.from(
    new Set([
      ...(latestRun?.result?.approval_ids ?? []),
      ...latestFindings.map(f => f.approval_id).filter((id): id is number => id != null),
    ]),
  )
  const latestStepsCount = latestRun?.result?.steps?.length ?? 0

  return (
    <div className="studio-detail-page">
      <header className="studio-setup-header">
        <div>
          <div className="studio-breadcrumb">
            <button type="button" className="studio-crumb-link" onClick={() => navigate(null)}>Scheduled tasks</button>
            <span>/</span>
            <span>{task.name}</span>
          </div>
          <h1 className="sa-page-title">{task.name}</h1>
        </div>
        <fieldset className="studio-header-actions" disabled={!!busy}>
          {task.status === 'active' ? (
            <>
              <button
                type="button"
                className="sa-btn"
                onClick={() => void perform('Checking reminders…', async () => {
                  setCounts(await taskCounts(task.id)); setConfirm('pause')
                })}
              >
                Pause
              </button>
              <button type="button" className="sa-btn sa-btn--primary" onClick={manual}>Run now</button>
            </>
          ) : (
            <>
              <button type="button" className="sa-btn" onClick={onEdit}>Edit task</button>
              {task.status !== 'disabled' && (
                <button type="button" className="sa-btn sa-btn--primary" onClick={turnOnDraft}>
                  Turn on
                </button>
              )}
            </>
          )}
        </fieldset>
      </header>

      {isNotRunning && (
        <div className="studio-draft-banner">
          <div className="studio-draft-banner-left">
            <Icon name="alert" size={18} />
            <div>
              <strong>{task.status === 'paused' ? 'Paused — not running right now' : 'Saved, but not running yet'}</strong>
              <p>Try it once to see what Jer would prepare. When you&apos;re happy, turn it on.</p>
            </div>
          </div>
          <button
            type="button"
            className="sa-btn"
            disabled={!!busy}
            onClick={task.active_version != null ? manual : tryDraftNow}
          >
            <Icon name="arrowRight" size={14} /> Try it now
          </button>
        </div>
      )}

      {confirm && (
        <section className="studio-confirm">
          <h3>{confirm === 'pause' ? 'Pause future runs?' : 'Disable this schedule?'}</h3>
          {confirm === 'pause' && counts && (
            <p>{counts.pending_drafts} drafts will stay in review. {counts.approved_sends} approved reminders can still send after a balance check. Paused dates are skipped.</p>
          )}
          {confirm === 'disable' && <p>Future starts stop. Run history stays available.</p>}
          <div className="studio-actions">
            <button type="button" className="sa-btn" disabled={!!busy} onClick={() => void perform('Updating schedule…', () => change(confirm))}>
              {confirm === 'pause' ? 'Confirm pause' : 'Confirm disable'}
            </button>
            <button type="button" className="link-btn" disabled={!!busy} onClick={() => setConfirm(null)}>Cancel</button>
          </div>
        </section>
      )}

      {error && <p className="banner banner-danger" role="alert">{error}</p>}
      {(busy || notice) && <p className="studio-secondary" role="status">{busy || notice}</p>}

      <div className="studio-setup-layout">
        <div className="studio-detail-main">
          {/* Latest run hero card */}
          {latestRun && (
            <section className="studio-latest-section" id={'studio-run-' + latestRun.id}>
              <div className="studio-latest-kicker">
                <strong>Latest run</strong>
                <span>
                  {formatRunWhen(latestRun.scheduled_at, latestRun.timezone)} ·{' '}
                  {latestRun.trigger === 'manual' ? 'you ran it manually' : latestRun.trigger.replaceAll('_', ' ')}
                </span>
              </div>

              <div className="studio-latest-card">
                <div className="studio-latest-head">
                  <div className="studio-latest-head-left">
                    <span className={`studio-latest-icon ${latestFindings.length > 0 ? 'is-ask' : 'is-auto'}`}>
                      <Icon name={latestFindings.length > 0 ? 'alert' : 'check'} size={18} />
                    </span>
                    <div>
                      <h3>
                        {latestFindings.length > 0
                          ? `${latestCustomers} customer${latestCustomers === 1 ? '' : 's'} owe you ${formatMyr(latestTotalSen)}`
                          : latestRun.outcome === 'completed'
                            ? 'All caught up — nobody is overdue'
                            : `Run ${latestRun.outcome}`}
                      </h3>
                      <p>
                        {latestRun.result?.summary ||
                          latestRun.reason ||
                          latestRun.error ||
                          (latestFindings.length > 0
                            ? 'Each overdue invoice was checked against your bank feed and approvals.'
                            : 'Jer checked your open invoices and found nothing requiring follow-up.')}
                      </p>
                    </div>
                  </div>
                  {latestApprovalIds.length > 0 && (
                    <button
                      type="button"
                      className="sa-btn sa-btn--primary"
                      onClick={() => onApproval(latestApprovalIds[0])}
                    >
                      Review {latestApprovalIds.length} reminder{latestApprovalIds.length === 1 ? '' : 's'}
                      <Icon name="arrowRight" size={14} />
                    </button>
                  )}
                </div>

                {latestFindings.length > 0 && (
                  <ul className="studio-latest-rows">
                    {latestFindings.map(finding => {
                      const st = findingStatusLabel(finding.status)
                      const isSevere = finding.days_overdue >= 30
                      const clickable = finding.approval_id != null
                      return (
                        <li key={finding.transaction_id} className="studio-latest-row">
                          <div className="studio-latest-cust">
                            <strong>{finding.customer}</strong>
                            <small className="mono-id">
                              Invoice {finding.invoice_ref || finding.record_code}
                            </small>
                          </div>
                          <span className={`studio-days-pill ${isSevere ? 'is-severe' : ''}`}>
                            {finding.days_overdue} days late
                          </span>
                          <span className={`studio-finding-status is-${st.tone}`}>
                            <i />{st.label}
                          </span>
                          <div className="studio-latest-amt">
                            <strong>{finding.balance_sen != null ? formatMyr(finding.balance_sen) : '—'}</strong>
                            {clickable ? (
                              <button
                                type="button"
                                className="studio-row-chevron"
                                aria-label={`Review reminder for ${finding.customer}`}
                                onClick={() => onApproval(finding.approval_id!)}
                              >
                                <Icon name="chevronRight" size={15} />
                              </button>
                            ) : (
                              <span className="studio-row-chevron is-muted"><Icon name="chevronRight" size={15} /></span>
                            )}
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                )}

                <div className="studio-latest-foot">
                  <button
                    type="button"
                    className="studio-trace-toggle"
                    aria-expanded={traceOpen}
                    onClick={() => setTraceOpen(v => !v)}
                  >
                    <Icon name={traceOpen ? 'chevronDown' : 'chevronRight'} size={14} />
                    <strong>How Jer got here</strong>
                    <span>
                      Checked {latestFindings.length} invoice{latestFindings.length === 1 ? '' : 's'}
                      {latestStepsCount > 0 ? ` · ${latestStepsCount} tool step${latestStepsCount === 1 ? '' : 's'}` : ''}
                    </span>
                  </button>

                  {traceOpen && latestRun.result?.steps && (
                    <div className="studio-trace-drawer">
                      <StudioResults
                        result={latestRun.result}
                        outcome={latestRun.outcome}
                        onApproval={onApproval}
                        holds={{
                          reasons: holds,
                          onChange: (invoiceId, reason) => setHolds(before => {
                            const next = { ...before }
                            if (reason) next[invoiceId] = reason
                            else delete next[invoiceId]
                            return next
                          }),
                        }}
                      />
                    </div>
                  )}
                </div>
              </div>
            </section>
          )}

          {/* What Jer will do */}
          <section className="studio-detail-section">
            <div className="studio-section-heading">
              <h2>What Jer will do</h2>
              <button type="button" className="studio-inline-link" onClick={onEdit}>Edit</button>
            </div>
            <ol className="studio-readonly-steps">
              {steps.map((step, i) => (
                <li key={i}>
                  <span className="studio-readonly-num">{i + 1}</span>
                  <span>{step}</span>
                </li>
              ))}
            </ol>
          </section>

          {/* What Jer is allowed to do */}
          <section className="studio-detail-section">
            <div className="studio-section-heading">
              <h2>What Jer is allowed to do</h2>
              <button type="button" className="studio-inline-link" onClick={onEdit}>Change</button>
            </div>
            <div className="studio-perm-chips">
              {allowsRead && (
                <span className="studio-perm-chip is-auto">
                  <Icon name="check" size={13} /> Read invoices &amp; bank feed
                </span>
              )}
              {allowsDraft && (
                <span className="studio-perm-chip is-auto">
                  <Icon name="check" size={13} /> Write reminders
                </span>
              )}
              {allowsDraft && (
                <span className="studio-perm-chip is-ask">
                  <Icon name="shield" size={13} /> Send reminders · asks you first
                </span>
              )}
              <span className="studio-perm-chip is-never">
                <Icon name="x" size={13} /> Move money · never
              </span>
            </div>
          </section>

          {dryResult && (
            <section className="studio-preview">
              <h3>Test run preview</h3>
              <StudioResults result={dryResult} onApproval={onApproval} />
            </section>
          )}

          {/* Earlier runs / Past runs */}
          <section className="studio-detail-section" ref={history}>
            <div className="studio-section-heading">
              <h2>{latestRun ? 'Earlier runs' : 'Past runs'}</h2>
              <button type="button" className="link-btn" onClick={() => setRevision(n => n + 1)}>
                <Icon name="refresh" size={14} />Refresh
              </button>
            </div>

            {historyError && <p className="banner banner-danger" role="alert">{historyError}</p>}
            {!historyError && !runs && <p role="status" className="studio-secondary">Loading runs…</p>}

            {runs && runs.length === 0 && (
              <div className="studio-runs-empty">
                <span className="studio-runs-empty-icon"><Icon name="refresh" size={16} /></span>
                <div>
                  <strong>No runs yet</strong>
                  <p>After each run you&apos;ll see what Jer found and which reminders are waiting for you.</p>
                </div>
              </div>
            )}

            {latestRun && earlierRuns.length === 0 && (
              <p className="studio-secondary">No earlier runs yet — previous runs will appear here.</p>
            )}

            {visibleEarlier.length > 0 && (
              <div className="studio-earlier-list">
                {visibleEarlier.map(run => {
                  const isOpen = focusRun === run.id
                  const ok = run.outcome === 'completed'
                  return (
                    <div className="studio-earlier-item" id={'studio-run-' + run.id} key={run.id}>
                      <button
                        type="button"
                        className="studio-earlier-row"
                        aria-expanded={isOpen}
                        onClick={() => navigate(task.id, isOpen ? null : run.id)}
                      >
                        <span className="studio-earlier-when">{formatRunWhen(run.scheduled_at, run.timezone)}</span>
                        <span className={`studio-earlier-status ${ok ? 'is-ok' : 'is-warn'}`}>
                          <Icon name={ok ? 'check' : 'refresh'} size={14} />
                          <span>{summarizeRun(run)}</span>
                        </span>
                        <Icon name={isOpen ? 'chevronDown' : 'chevronRight'} size={15} className="studio-earlier-chev" />
                      </button>
                      {isOpen && (
                        <div className="studio-run-body">
                          {!run.result?.steps && (run.error || run.result?.error) && (
                            <p role="alert" className="banner banner-danger">{run.error || run.result?.error}</p>
                          )}
                          {(run.reason || run.result?.reason) && <p>{run.reason || run.result?.reason}</p>}
                          {run.result?.steps && (
                            <StudioResults result={run.result} outcome={run.outcome} onApproval={onApproval} />
                          )}
                        </div>
                      )}
                    </div>
                  )
                })}
                {earlierRuns.length > 3 && (
                  <button
                    type="button"
                    className="studio-inline-link studio-see-all"
                    onClick={() => setShowAllRuns(v => !v)}
                  >
                    {showAllRuns ? 'Show fewer runs' : `See all ${earlierRuns.length} runs`}
                  </button>
                )}
              </div>
            )}
          </section>

          {/* Bottom developer & danger footer */}
          <div className="studio-detail-footer">
            <button type="button" className="studio-dev-toggle" onClick={() => setDevOpen(v => !v)}>
              <span className="mono-id">&lt;&gt;</span>
              <span>For developers: run log &amp; SKILL.md</span>
              <Icon name={devOpen ? 'chevronDown' : 'chevronRight'} size={14} />
            </button>
            {task.status !== 'disabled' && (
              <button type="button" className="studio-danger-link" onClick={() => setConfirm('disable')}>
                Disable task
              </button>
            )}
          </div>

          {devOpen && (
            <div className="studio-dev-body">
              <div className="studio-section-heading">
                <strong>SKILL.md · v{task.version}</strong>
                <a className="link-btn" href={versionSkillUrl(task.id, task.version)} download="SKILL.md">
                  <Icon name="download" size={14} />Download SKILL.md
                </a>
              </div>
              <pre className="studio-skill-source">{def.skill_file}</pre>
              <p className="studio-secondary">
                Cron: <code>{def.cron}</code> · Timezone: {def.timezone} · Latest run:{' '}
                {latestRun ? `${latestRun.outcome} (Run #${latestRun.id})` : 'none'}
              </p>
            </div>
          )}
        </div>

        {/* Right column: STATUS card */}
        <aside className="studio-summary-col">
          <div className="studio-summary-card">
            <span className="studio-summary-kicker">STATUS</span>
            <span className={`studio-status-pill is-${task.status}`}>
              <i />{task.status === 'active' ? 'Running' : task.status === 'paused' ? 'Paused · turn on to resume' : 'Not running · turn on to start'}
            </span>
            <h3 className="studio-summary-title">{scheduleTitle}</h3>
            <p className="studio-summary-desc">
              {steps[0] ? `Jer runs: ${steps[0]}.` : 'Jer runs this schedule automatically.'}
            </p>

            <ScheduleMiniCalendar schedule={schedule} nextRun={nextRun} />

            <div className="studio-summary-meta">
              <div className="studio-next-line">
                <Icon name="calendar" size={15} />
                <span>{task.status === 'active' ? 'Next run:' : 'First run:'} <strong>{formatNextRun(nextRun)}</strong></span>
              </div>
              <a
                href={googleCalendarUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="studio-gcal-link"
              >
                <Icon name="calendar" size={15} />
                <span>Add to Google Calendar</span>
                <Icon name="external" size={12} />
              </a>
            </div>

            <div className="studio-safety-note">
              <Icon name="shield" size={16} />
              <span>Nothing is sent to customers until you approve it.</span>
            </div>
          </div>
        </aside>
      </div>
    </div>
  )
}

export function ScheduledTasksStudio({ location, navigate, refreshKey, onApproval }: {
  location: StudioLocation; navigate: Navigate; refreshKey: number; onApproval: (id: number) => void
}) {
  const [tasks, setTasks] = useState<StudioTask[] | null>(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState<'new' | number | null>(null)
  const [filter, setFilter] = useState<FilterTab>('all')
  const [togglingId, setTogglingId] = useState<number | null>(null)
  const [revision, setRevision] = useState(0)
  const [notice, setNotice] = useState('')
  const refresh = () => setRevision(n => n + 1)

  useEffect(() => {
    let active = true
    fetchTasks().then(({ tasks: items }) => {
      if (active) { setTasks(items); setError('') }
    }).catch(e => { if (active) setError(studioError(e)) })
    return () => { active = false }
  }, [refreshKey, revision])

  const selected = tasks?.find(t => t.id === location.taskId)
  function open(id: number | null, run?: number | null) { setEditing(null); setNotice(''); navigate(id, run) }
  const editorVisible = editing === 'new' || (selected != null && editing === selected.id)
  const detailVisible = !editorVisible && selected != null

  async function toggleTask(task: StudioTask) {
    if (task.status === 'draft' || task.status === 'disabled') {
      open(task.id)
      return
    }
    setTogglingId(task.id)
    setError('')
    try {
      const action = task.status === 'active' ? 'pause' : 'resume'
      await changeTaskStatus(task.id, action)
      setNotice(action === 'resume' ? `${task.name} turned on.` : `${task.name} paused.`)
      refresh()
    } catch (e) {
      setError(studioError(e))
    } finally {
      setTogglingId(null)
    }
  }

  const allTasks = useMemo(() => tasks ?? [], [tasks])
  const counts = useMemo(() => ({
    all: allTasks.length,
    active: allTasks.filter(t => t.status === 'active').length,
    paused: allTasks.filter(t => t.status === 'paused').length,
    draft: allTasks.filter(t => t.status === 'draft').length,
  }), [allTasks])

  const filteredTasks = useMemo(
    () => (filter === 'all' ? allTasks : allTasks.filter(t => t.status === filter)),
    [allTasks, filter],
  )

  const agenda = useMemo(() => buildUpcomingAgenda(allTasks, 14, 8), [allTasks])
  const agendaGroups = useMemo(() => {
    const groups: { dateKey: string; dateLabel: string; items: typeof agenda }[] = []
    for (const item of agenda) {
      const last = groups[groups.length - 1]
      if (last && last.dateKey === item.dateKey) last.items.push(item)
      else groups.push({ dateKey: item.dateKey, dateLabel: item.dateLabel, items: [item] })
    }
    return groups
  }, [agenda])

  return (
    <div className="screen screen-canvas studio-screen">
      {!editorVisible && !detailVisible && (
        <header className="canvas-topbar">
          <div className="sa-page-header">
            <div>
              <div className="studio-breadcrumb">Automations</div>
              <h1 className="sa-page-title">Scheduled tasks</h1>
            </div>
            <button
              className="sa-btn sa-btn--primary"
              type="button"
              disabled={!tasks}
              onClick={() => { navigate(null); setEditing('new'); setNotice('') }}
            >
              New task
            </button>
          </div>
        </header>
      )}

      <div className="canvas-scroll">
        <div className={editorVisible || detailVisible ? 'studio-content studio-content--editor' : 'studio-content studio-content--list'}>
          {error && (
            <div className="banner banner-danger" role="alert">
              {error} <button type="button" className="link-btn" onClick={refresh}>Retry</button>
            </div>
          )}
          {notice && <div role="status" className="banner banner-success">{notice}</div>}
          {!tasks && !error && !editorVisible && <p role="status">Loading tasks…</p>}

          {editorVisible ? (
            <StudioEditor
              key={editing}
              task={editing === 'new' ? null : selected ?? null}
              onApproval={onApproval}
              onCancel={() => setEditing(null)}
              onDone={(task, message) => {
                setTasks(previous => [task, ...(previous ?? []).filter(t => t.id !== task.id)])
                setEditing(null); setNotice(message); navigate(task.id); refresh()
              }}
            />
          ) : detailVisible ? (
            <TaskDetail
              key={selected.id}
              task={selected}
              refreshKey={refreshKey}
              focusRun={location.runId}
              navigate={navigate}
              onEdit={() => { setEditing(selected.id); setNotice('') }}
              onRefresh={refresh}
              onApproval={onApproval}
            />
          ) : location.taskId && tasks ? (
            <p className="studio-card">Task unavailable in this workspace.</p>
          ) : tasks && (
            <div className="studio-list-layout">
              <div className="studio-list-main">
                {/* Filter tabs */}
                <div className="studio-filter-tabs" role="tablist" aria-label="Filter scheduled tasks">
                  {([
                    ['all', 'All', counts.all],
                    ['active', 'Running', counts.active],
                    ['paused', 'Paused', counts.paused],
                    ['draft', 'Drafts', counts.draft],
                  ] as [FilterTab, string, number][]).map(([key, label, count]) => (
                    <button
                      key={key}
                      type="button"
                      role="tab"
                      aria-selected={filter === key}
                      className={`studio-filter-tab ${filter === key ? 'is-active' : ''}`}
                      onClick={() => setFilter(key)}
                    >
                      <span>{label}</span>
                      <span className="studio-filter-count">{count}</span>
                    </button>
                  ))}
                </div>

                {/* Tasks table */}
                {filteredTasks.length === 0 ? (
                  <section className="studio-card studio-empty">
                    <span className="studio-icon"><Icon name="calendar" size={24} /></span>
                    <h3>{allTasks.length === 0 ? 'No scheduled tasks yet' : 'No tasks in this view'}</h3>
                    <p>
                      {allTasks.length === 0
                        ? 'Create a task to check overdue invoices and prepare reminders for approval.'
                        : 'Switch filter tabs or create a new scheduled task.'}
                    </p>
                    <button
                      type="button"
                      className="sa-btn sa-btn--primary"
                      onClick={() => { navigate(null); setEditing('new'); setNotice('') }}
                    >
                      <Icon name="plus" size={15} /> New task
                    </button>
                  </section>
                ) : (
                  <div className="studio-table-card">
                    <div className="studio-table-head">
                      <span>Task</span>
                      <span>Next run</span>
                      <span>Last result</span>
                      <span>On</span>
                    </div>
                    <ul className="studio-table-rows">
                      {filteredTasks.map(task => {
                        const def = task.active_definition ?? task.definition
                        const sched = describeSchedule(parseCronToSchedule(def.cron))
                        const color = taskAccent(task.id, task.status)
                        const isOn = task.status === 'active'
                        return (
                          <li key={task.id} className="studio-table-row">
                            <button type="button" className="studio-row-task" onClick={() => open(task.id)}>
                              <span className="studio-row-bar" style={{ background: color }} aria-hidden="true" />
                              <span className="studio-row-info">
                                <span className="studio-row-title-line">
                                  <strong>{task.name}</strong>
                                  <span className={`studio-status-pill is-${task.status}`}>
                                    <i />{statusPillLabel(task.status)}
                                  </span>
                                </span>
                                <small>{sched}</small>
                              </span>
                            </button>
                            <span className="studio-row-next">
                              {isOn ? formatShortRunDate(task.next_run_at, def.timezone) : '—'}
                            </span>
                            <span className="studio-row-result">
                              {task.status === 'active'
                                ? 'Scheduled · waiting for next run'
                                : task.status === 'paused'
                                  ? 'Paused by you'
                                  : 'Not turned on yet'}
                            </span>
                            <span className="studio-row-toggle">
                              <input
                                type="checkbox"
                                className="studio-switch"
                                aria-label={`Turn ${task.name} ${isOn ? 'off' : 'on'}`}
                                checked={isOn}
                                disabled={togglingId === task.id || task.status === 'disabled'}
                                onChange={() => void toggleTask(task)}
                              />
                            </span>
                          </li>
                        )
                      })}
                    </ul>
                  </div>
                )}

                {/* Ideas banner */}
                <div className="studio-ideas-bar">
                  <span className="studio-ideas-text">
                    <Icon name="sparkle" size={15} />
                    <span>Ideas: Remind customers before invoices are due · Weekly cash summary · Match bank payments</span>
                  </span>
                  <button
                    type="button"
                    className="studio-inline-link"
                    onClick={() => { navigate(null); setEditing('new'); setNotice('') }}
                  >
                    Browse templates
                  </button>
                </div>
              </div>

              {/* Right column: COMING UP */}
              <aside className="studio-summary-col">
                <div className="studio-summary-card">
                  <span className="studio-summary-kicker">COMING UP</span>
                  <MultiTaskCalendar tasks={allTasks} />

                  {agendaGroups.length === 0 ? (
                    <p className="studio-secondary">Turn on a scheduled task to see upcoming runs here.</p>
                  ) : (
                    <div className="studio-agenda">
                      {agendaGroups.map(group => (
                        <div key={group.dateKey} className="studio-agenda-day">
                          <div className="studio-agenda-date">{group.dateLabel}</div>
                          <ul>
                            {group.items.map(item => (
                              <li key={`${item.dateKey}-${item.taskId}-${item.timeLabel}`}>
                                <button type="button" className="studio-agenda-item" onClick={() => open(item.taskId)}>
                                  <span className="studio-agenda-bar" style={{ background: item.color }} aria-hidden="true" />
                                  <span className="studio-agenda-time">{item.timeLabel}</span>
                                  <span className="studio-agenda-name">{item.taskName}</span>
                                </button>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </aside>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
