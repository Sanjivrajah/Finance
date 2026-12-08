import { useMemo, useRef, useState } from 'react'
import {
  activateVersion, dryRunTask, planTask, type ProcessPlan, readTools, saveVersion, studioError,
  type StudioTask, type TaskDefinition, type TaskPreview,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { StudioProposal } from './StudioProposal.tsx'
import { StudioResults } from './StudioResults.tsx'
import {
  buildGoogleCalendarUrl, buildTimeOptions, describeSchedule, formatNextRun, getNextOccurrence,
  matchesScheduleDate, parseCronToSchedule, scheduleToCron, skillToSteps, stepsToSkill,
  TASK_TEMPLATES, TIMEZONES, timezoneLabel, WEEKDAYS, type ScheduleFrequency, type VisualSchedule,
} from './studioSchedule.ts'

const defaultTemplate = TASK_TEMPLATES[0]
const maxSkillLength = 32_000
const TIME_OPTIONS = buildTimeOptions()

function initialDefinition(task: StudioTask | null): TaskDefinition {
  if (task) return task.definition
  return {
    name: defaultTemplate.name,
    timezone: 'Asia/Kuala_Lumpur',
    cron: defaultTemplate.cron,
    catch_up: 'latest',
    skill_file: stepsToSkill(defaultTemplate.name, defaultTemplate.steps),
    allowed_tools: [...defaultTemplate.allowed_tools],
    overdue_days: defaultTemplate.overdue_days,
  }
}

function exportSkill(contents: string) {
  const url = URL.createObjectURL(new Blob([contents], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'SKILL.md'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function sameDay(a: Date, b: Date): boolean {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
}

export function ScheduleMiniCalendar({ schedule, nextRun }: { schedule: VisualSchedule; nextRun: Date | null }) {
  const [today] = useState(() => new Date())
  const [cursor, setCursor] = useState(() => {
    const base = nextRun ?? today
    return new Date(base.getFullYear(), base.getMonth(), 1)
  })

  const year = cursor.getFullYear()
  const month = cursor.getMonth()
  const monthLabel = new Intl.DateTimeFormat('en-MY', { month: 'long', year: 'numeric' }).format(cursor)
  const firstWeekday = (new Date(year, month, 1).getDay() + 6) % 7 // Mon=0..Sun=6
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
          const isNext = nextRun !== null && sameDay(date, nextRun)
          const matches = matchesScheduleDate(schedule, date)
          const startOfToday = new Date(today.getFullYear(), today.getMonth(), today.getDate())
          const isPast = date.getTime() < startOfToday.getTime()
          const isScheduled = matches && !isPast && !isNext
          const isRan = matches && isPast

          const cls = [
            'studio-cal-day',
            isToday ? 'is-today' : '',
            isNext ? 'is-next' : '',
            isScheduled ? 'is-scheduled' : '',
            isRan ? 'is-ran' : '',
          ]
            .filter(Boolean)
            .join(' ')

          return (
            <span key={date.toISOString()} className={cls}>
              {date.getDate()}
            </span>
          )
        })}
      </div>

      <div className="studio-cal-legend">
        <span><i className="studio-dot is-next" />Next run</span>
        <span><i className="studio-dot is-scheduled" />Scheduled</span>
        <span><i className="studio-dot is-ran" />Ran</span>
      </div>
    </div>
  )
}

export function StudioEditor({ task, onApproval, onDone, onCancel }: {
  task: StudioTask | null; onApproval: (id: number) => void
  onDone: (task: StudioTask, notice: string) => void; onCancel: () => void
}) {
  const [definition, setDefinition] = useState<TaskDefinition>(() => initialDefinition(task))
  const [steps, setSteps] = useState<string[]>(() =>
    task ? skillToSteps(task.definition.skill_file) : [...defaultTemplate.steps],
  )
  const [activeTemplate, setActiveTemplate] = useState<string>(task ? '' : defaultTemplate.id)
  const [schedule, setSchedule] = useState<VisualSchedule>(() =>
    parseCronToSchedule(task?.definition.cron ?? defaultTemplate.cron),
  )
  const [tzOpen, setTzOpen] = useState(false)
  const [devOpen, setDevOpen] = useState(false)
  const [sendRemindersToggle, setSendRemindersToggle] = useState<boolean>(() =>
    (task?.definition.allowed_tools ?? defaultTemplate.allowed_tools).includes('draft_reminder'),
  )

  const [instruction, setInstruction] = useState('')
  const [proposalOpen, setProposalOpen] = useState(false)
  const [question, setQuestion] = useState('')
  const [plan, setPlan] = useState<ProcessPlan | null>(null)
  const [preview, setPreview] = useState<TaskPreview | null>(null)
  const [persisted, setPersisted] = useState<StudioTask | null>(task)
  const [dirty, setDirty] = useState(!task)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)

  function change(next: TaskDefinition) {
    setDefinition(next)
    setDirty(true)
    setPlan(null)
    setPreview(null)
    setQuestion('')
    setError('')
  }

  function updateSteps(nextSteps: string[], nextName = definition.name) {
    setSteps(nextSteps)
    change({ ...definition, name: nextName, skill_file: stepsToSkill(nextName, nextSteps) })
  }

  function updateSchedule(next: VisualSchedule) {
    setSchedule(next)
    change({ ...definition, cron: scheduleToCron(next) })
  }

  function applyTemplate(templateId: string) {
    const tpl = TASK_TEMPLATES.find(t => t.id === templateId)
    if (!tpl) return
    setActiveTemplate(tpl.id)
    const nextSteps = [...tpl.steps]
    const nextSchedule = parseCronToSchedule(tpl.cron)
    setSteps(nextSteps)
    setSchedule(nextSchedule)
    setSendRemindersToggle(tpl.allowed_tools.includes('draft_reminder'))
    change({
      ...definition,
      name: tpl.name,
      cron: tpl.cron,
      overdue_days: tpl.overdue_days,
      allowed_tools: [...tpl.allowed_tools],
      skill_file: stepsToSkill(tpl.name, nextSteps),
    })
  }

  async function runAction(label: string, fn: () => Promise<void>) {
    setBusy(label)
    setError('')
    try {
      await fn()
    } catch (e) {
      setError(studioError(e))
    } finally {
      setBusy('')
    }
  }

  async function importSkill(file: File) {
    setError('')
    if (!/\.md$/i.test(file.name)) {
      setError('Choose a Markdown file with the .md extension.')
      return
    }
    if (file.size > maxSkillLength * 4) {
      setError('Choose a skill file with up to 32,000 characters.')
      return
    }
    setBusy('Reading skill file…')
    try {
      const contents = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await file.arrayBuffer())
      if (Array.from(contents).length > maxSkillLength) {
        setError('Choose a skill file with up to 32,000 characters.')
        return
      }
      if (!contents.trim() || contents.includes('\u0000')) {
        setError('Choose a Markdown file containing skill instructions.')
        return
      }
      setActiveTemplate('')
      setSteps(skillToSteps(contents))
      change({ ...definition, skill_file: contents })
    } catch {
      setError('Could not read the skill file. Save it as UTF-8 Markdown and try again.')
    } finally {
      setBusy('')
    }
  }

  function handleTryNow() {
    void runAction('Running a safe test (nothing gets sent)…', async () => {
      const matched = await planTask(definition, persisted?.id)
      setPlan(matched)
      if (!matched.plan_token) {
        setPreview(null)
        return
      }
      const dry = await dryRunTask(matched, persisted?.id)
      setPreview(dry)
    })
  }

  function handleSaveAndTurnOn() {
    void runAction('Saving and turning on schedule…', async () => {
      const matched = plan ?? (await planTask(definition, persisted?.id))
      setPlan(matched)

      let currentPreview = preview
      if (!currentPreview && matched.plan_token) {
        currentPreview = await dryRunTask(matched, persisted?.id)
        setPreview(currentPreview)
      }

      const token = currentPreview?.preview_token ?? matched.draft_token
      if (!token) {
        setError('Could not verify this schedule. Review the steps and try again.')
        return
      }

      let saved = persisted
      if (
        dirty ||
        !saved ||
        JSON.stringify(matched.definition.allowed_tools) !== JSON.stringify(saved.definition.allowed_tools)
      ) {
        saved = await saveVersion({ definition: matched.definition, preview_token: token }, persisted?.id)
        setPersisted(saved)
        setDirty(false)
      }

      if (currentPreview?.can_activate) {
        saved = await activateVersion(saved.id, saved.version, token)
        onDone(saved, 'Schedule saved and turned on.')
      } else {
        setError(
          matched.gaps.length > 0
            ? 'Saved as draft — resolve the items under Test preview on the right before turning on.'
            : 'Saved as draft — review the Test preview on the right before turning on.',
        )
      }
    })
  }

  const allowsRead = definition.allowed_tools.includes('list_overdue_invoices')
  const allowsDraft = definition.allowed_tools.includes('draft_reminder')
  const valid =
    !!definition.name.trim() &&
    !!definition.skill_file.trim() &&
    Array.from(definition.skill_file).length <= maxSkillLength &&
    !!definition.cron.trim() &&
    !!definition.timezone.trim() &&
    Number.isInteger(definition.overdue_days) &&
    definition.overdue_days >= 0 &&
    definition.overdue_days <= 3650

  const nextRun = useMemo(() => getNextOccurrence(schedule), [schedule])
  const scheduleTitle = useMemo(() => describeSchedule(schedule), [schedule])
  const googleCalendarUrl = useMemo(
    () => buildGoogleCalendarUrl(definition, schedule, steps),
    [definition, schedule, steps],
  )
  const summaryLine = useMemo(() => {
    const tpl = TASK_TEMPLATES.find(t => t.id === activeTemplate)
    if (tpl && tpl.id !== 'blank') return tpl.summary
    const first = steps.find(s => s.trim())
    return first ? `Jer runs: ${first.trim()}.` : 'Jer runs the steps you configure on this schedule.'
  }, [activeTemplate, steps])

  const timeValue = `${String(schedule.hour).padStart(2, '0')}:${String(schedule.minute).padStart(2, '0')}`

  return (
    <fieldset className="studio-setup" disabled={!!busy}>
      <header className="studio-setup-header">
        <div>
          <div className="studio-breadcrumb">
            <button type="button" className="studio-crumb-link" onClick={onCancel}>Scheduled tasks</button>
            <span>/</span>
            <span>{task ? 'Edit task' : 'New task'}</span>
          </div>
          <h1 className="sa-page-title">{task ? `Edit ${task.name}` : 'Set up a scheduled task'}</h1>
        </div>
        <div className="studio-header-actions">
          <button type="button" className="sa-btn" onClick={onCancel}>Cancel</button>
          <button
            type="button"
            className="sa-btn sa-btn--primary"
            disabled={!valid}
            onClick={handleSaveAndTurnOn}
          >
            Save &amp; turn on
          </button>
        </div>
      </header>

      {error && <div role="alert" className="banner banner-danger">{error}</div>}
      {busy && <p role="status" className="studio-secondary">{busy}</p>}

      <div className="studio-setup-layout">
        <div className="studio-setup-main">
          {/* Step 1: What should Jer do? */}
          <section className="studio-num-section">
            <div className="studio-num-head">
              <span className="studio-num-badge">1</span>
              <div>
                <h2>What should Jer do?</h2>
                <p className="studio-secondary">Pick a starting point, then adjust the steps in your own words.</p>
              </div>
            </div>

            <div className="studio-templates" role="group" aria-label="Task templates">
              {TASK_TEMPLATES.map(tpl => (
                <button
                  key={tpl.id}
                  type="button"
                  className={`studio-tpl-btn ${activeTemplate === tpl.id ? 'is-active' : ''}`}
                  onClick={() => applyTemplate(tpl.id)}
                >
                  <Icon name={tpl.icon} size={14} />
                  <span>{tpl.label}</span>
                </button>
              ))}
            </div>

            <label className="studio-field">
              <span>Task name</span>
              <input
                value={definition.name}
                maxLength={120}
                placeholder="Monday overdue invoice check"
                onChange={e => {
                  const nextName = e.target.value
                  change({ ...definition, name: nextName, skill_file: stepsToSkill(nextName, steps) })
                }}
              />
            </label>

            <div className="studio-steps-box">
              <ul className="studio-steps-list">
                {steps.map((step, idx) => (
                  <li key={idx} className="studio-step-row">
                    <span className="studio-step-grip" aria-hidden="true"><Icon name="grip" size={14} /></span>
                    <span className="studio-step-num">{idx + 1}.</span>
                    <input
                      value={step}
                      placeholder="Describe what Jer should check or prepare…"
                      aria-label={`Step ${idx + 1}`}
                      onChange={e => {
                        const next = [...steps]
                        next[idx] = e.target.value
                        updateSteps(next)
                      }}
                    />
                    <button
                      type="button"
                      className="studio-step-remove"
                      aria-label={`Remove step ${idx + 1}`}
                      disabled={steps.length <= 1}
                      onClick={() => updateSteps(steps.filter((_, i) => i !== idx))}
                    >
                      <Icon name="x" size={14} />
                    </button>
                  </li>
                ))}
              </ul>
              <div className="studio-steps-foot">
                <button
                  type="button"
                  className="studio-inline-link"
                  onClick={() => setSteps(prev => [...prev, ''])}
                >
                  <Icon name="plus" size={14} /> Add a step
                </button>
                <button
                  type="button"
                  className="studio-inline-muted"
                  onClick={() => setProposalOpen(v => !v)}
                >
                  <Icon name="sparkle" size={14} /> Or describe it to Jer
                </button>
              </div>
            </div>

            {proposalOpen && (
              <StudioProposal
                instruction={instruction}
                onInstruction={setInstruction}
                open={proposalOpen}
                onOpen={setProposalOpen}
                clarification={question}
                onClarification={setQuestion}
                canAutofill={true}
                generate={fn => { void runAction('Checking available processes…', fn) }}
                apply={proposal => {
                  const next = proposal.definition ?? (proposal.draft && { ...definition, ...proposal.draft })
                  if (next) {
                    setActiveTemplate('')
                    setSteps(skillToSteps(next.skill_file))
                    setSchedule(parseCronToSchedule(next.cron))
                    setSendRemindersToggle(next.allowed_tools.includes('draft_reminder'))
                    change(next)
                    setProposalOpen(false)
                  }
                }}
              />
            )}
          </section>

          {/* Step 2: When should it run? */}
          <section className="studio-num-section">
            <div className="studio-num-head">
              <span className="studio-num-badge">2</span>
              <div>
                <h2>When should it run?</h2>
              </div>
            </div>

            <div className="studio-seg" role="group" aria-label="Frequency">
              {([
                ['once', 'Once'],
                ['daily', 'Every day'],
                ['weekly', 'Every week'],
                ['monthly', 'Every month'],
              ] as [ScheduleFrequency, string][]).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className={`studio-seg-btn ${schedule.frequency === key ? 'is-active' : ''}`}
                  onClick={() => updateSchedule({ ...schedule, frequency: key })}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="studio-when-row">
              {schedule.frequency === 'weekly' && (
                <div className="studio-when-col">
                  <span className="studio-field-label">On</span>
                  <div className="studio-day-pills">
                    {WEEKDAYS.map(day => {
                      const active = schedule.weekdays.includes(day.cron)
                      return (
                        <button
                          key={day.cron}
                          type="button"
                          className={`studio-day-pill ${active ? 'is-active' : ''}`}
                          onClick={() => {
                            const nextDays = active
                              ? schedule.weekdays.filter(d => d !== day.cron)
                              : [...schedule.weekdays, day.cron]
                            if (nextDays.length) updateSchedule({ ...schedule, weekdays: nextDays })
                          }}
                        >
                          {day.short}
                        </button>
                      )
                    })}
                  </div>
                </div>
              )}

              {schedule.frequency === 'monthly' && (
                <label className="studio-when-col studio-field-compact">
                  <span>Day of month</span>
                  <select
                    value={schedule.monthDay}
                    onChange={e => updateSchedule({ ...schedule, monthDay: Number(e.target.value) })}
                  >
                    {Array.from({ length: 28 }, (_, i) => i + 1).map(d => (
                      <option key={d} value={d}>Day {d}</option>
                    ))}
                  </select>
                </label>
              )}

              {schedule.frequency === 'once' && (
                <label className="studio-when-col studio-field-compact">
                  <span>Date</span>
                  <input
                    type="date"
                    value={schedule.onceDate}
                    onChange={e => updateSchedule({ ...schedule, onceDate: e.target.value })}
                  />
                </label>
              )}

              <label className="studio-when-col studio-field-compact">
                <span>At</span>
                <select
                  value={timeValue}
                  onChange={e => {
                    const [h, m] = e.target.value.split(':').map(Number)
                    updateSchedule({ ...schedule, hour: h, minute: m })
                  }}
                >
                  {TIME_OPTIONS.map(opt => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              </label>
            </div>

            <div className="studio-tz-line">
              <span>{timezoneLabel(definition.timezone)}</span>
              <span>·</span>
              <button type="button" className="studio-tz-btn" onClick={() => setTzOpen(v => !v)}>
                {tzOpen ? 'Done' : 'Change'}
              </button>
            </div>

            {tzOpen && (
              <label className="studio-field studio-tz-select">
                <span>Time zone</span>
                <select
                  value={definition.timezone}
                  onChange={e => change({ ...definition, timezone: e.target.value })}
                >
                  {TIMEZONES.map(tz => (
                    <option key={tz.value} value={tz.value}>{tz.label}</option>
                  ))}
                  {!TIMEZONES.some(tz => tz.value === definition.timezone) && (
                    <option value={definition.timezone}>{definition.timezone}</option>
                  )}
                </select>
              </label>
            )}
          </section>

          {/* Step 3: What Jer is allowed to do */}
          <section className="studio-num-section">
            <div className="studio-num-head">
              <span className="studio-num-badge">3</span>
              <div>
                <h2>What Jer is allowed to do</h2>
                <p className="studio-secondary">Jer only uses what you switch on here.</p>
              </div>
            </div>

            <div className="studio-perms">
              <label className="studio-perm-row">
                <span className="studio-perm-left">
                  <Icon name="file" size={16} />
                  <span>Read your invoices and bank feed</span>
                </span>
                <span className="studio-perm-right">
                  <span className="studio-tier-pill is-auto">On its own</span>
                  <input
                    type="checkbox"
                    className="studio-switch"
                    checked={allowsRead}
                    onChange={e => {
                      const nextTools = e.target.checked
                        ? Array.from(new Set([...definition.allowed_tools, ...readTools]))
                        : definition.allowed_tools.filter(t => !readTools.includes(t))
                      change({ ...definition, allowed_tools: nextTools })
                    }}
                  />
                </span>
              </label>

              <label className="studio-perm-row">
                <span className="studio-perm-left">
                  <Icon name="pencil" size={16} />
                  <span>Write reminder messages</span>
                </span>
                <span className="studio-perm-right">
                  <span className="studio-tier-pill is-auto">On its own</span>
                  <input
                    type="checkbox"
                    className="studio-switch"
                    checked={allowsDraft}
                    onChange={e => {
                      const nextTools = e.target.checked
                        ? Array.from(new Set([...definition.allowed_tools, 'draft_reminder' as const]))
                        : definition.allowed_tools.filter(t => t !== 'draft_reminder')
                      setSendRemindersToggle(e.target.checked)
                      change({ ...definition, allowed_tools: nextTools })
                    }}
                  />
                </span>
              </label>

              <label className="studio-perm-row">
                <span className="studio-perm-left">
                  <Icon name="send" size={16} />
                  <span>Send reminders on WhatsApp or email</span>
                </span>
                <span className="studio-perm-right">
                  <span className="studio-tier-pill is-ask">Asks you first</span>
                  <input
                    type="checkbox"
                    className="studio-switch"
                    checked={allowsDraft && sendRemindersToggle}
                    onChange={e => {
                      const checked = e.target.checked
                      setSendRemindersToggle(checked)
                      if (checked && !allowsDraft) {
                        change({
                          ...definition,
                          allowed_tools: Array.from(new Set([...definition.allowed_tools, 'draft_reminder' as const])),
                        })
                      }
                    }}
                  />
                </span>
              </label>

              <div className="studio-perm-row is-disabled">
                <span className="studio-perm-left">
                  <Icon name="coins" size={16} />
                  <span>Change records or move money</span>
                </span>
                <span className="studio-perm-right">
                  <span className="studio-tier-pill is-never">Never</span>
                  <input type="checkbox" className="studio-switch" checked={false} disabled readOnly />
                </span>
              </div>
            </div>
          </section>

          {/* Step 4: If Jer misses a run */}
          <section className="studio-num-section">
            <div className="studio-num-head">
              <span className="studio-num-badge">4</span>
              <div>
                <h2>If Jer misses a run</h2>
                <p className="studio-secondary">For example, when your server was offline at {formatClockSafe(schedule)}.</p>
              </div>
            </div>

            <div className="studio-radio-grid">
              <label className={`studio-radio-card ${definition.catch_up === 'latest' ? 'is-selected' : ''}`}>
                <input
                  type="radio"
                  name="studio-catch-up"
                  checked={definition.catch_up === 'latest'}
                  onChange={() => change({ ...definition, catch_up: 'latest' })}
                />
                <span>
                  <strong>Catch up once</strong>
                  <small>Run as soon as Jer is back, using today&apos;s numbers.</small>
                </span>
              </label>

              <label className={`studio-radio-card ${definition.catch_up === 'each' ? 'is-selected' : ''}`}>
                <input
                  type="radio"
                  name="studio-catch-up"
                  checked={definition.catch_up === 'each'}
                  onChange={() => change({ ...definition, catch_up: 'each' })}
                />
                <span>
                  <strong>Run every missed slot</strong>
                  <small>Evaluate each missed schedule occurrence in order.</small>
                </span>
              </label>
            </div>
          </section>

          {/* Developer disclosure */}
          <section className="studio-dev-section">
            <button type="button" className="studio-dev-toggle" onClick={() => setDevOpen(v => !v)}>
              <span className="mono-id">&lt;&gt;</span>
              <span>For developers: view or import as SKILL.md</span>
              <Icon name={devOpen ? 'chevronDown' : 'chevronRight'} size={14} />
            </button>

            {devOpen && (
              <div className="studio-dev-body">
                <div className="studio-section-heading">
                  <strong>SKILL.md &amp; schedule details</strong>
                  <div className="studio-actions">
                    <input
                      hidden
                      ref={fileInput}
                      type="file"
                      accept=".md,text/markdown"
                      aria-label="Import skill file"
                      onChange={e => {
                        const file = e.currentTarget.files?.[0]
                        e.currentTarget.value = ''
                        if (file) void importSkill(file)
                      }}
                    />
                    <button type="button" className="link-btn" onClick={() => fileInput.current?.click()}>
                      <Icon name="upload" size={14} />Import .md
                    </button>
                    <button
                      type="button"
                      className="link-btn"
                      disabled={!definition.skill_file}
                      onClick={() => exportSkill(definition.skill_file)}
                    >
                      <Icon name="download" size={14} />Export .md
                    </button>
                  </div>
                </div>

                <div className="studio-grid">
                  <label>
                    Cron expression
                    <input
                      className="mono-id"
                      value={definition.cron}
                      maxLength={100}
                      onChange={e => {
                        const nextCron = e.target.value
                        setSchedule(parseCronToSchedule(nextCron))
                        change({ ...definition, cron: nextCron })
                      }}
                    />
                  </label>
                  <label>
                    Overdue by more than (days)
                    <input
                      type="number"
                      min={0}
                      max={3650}
                      value={Number.isFinite(definition.overdue_days) ? definition.overdue_days : ''}
                      onChange={e => change({ ...definition, overdue_days: e.target.valueAsNumber || 0 })}
                    />
                  </label>
                </div>

                <label>
                  SKILL.md
                  <textarea
                    className="studio-skill-source"
                    rows={8}
                    spellCheck={false}
                    value={definition.skill_file}
                    onChange={e => {
                      const val = e.target.value
                      setSteps(skillToSteps(val))
                      change({ ...definition, skill_file: val })
                    }}
                  />
                </label>
              </div>
            )}
          </section>
        </div>

        {/* Right column: Summary card */}
        <aside className="studio-summary-col">
          <div className="studio-summary-card">
            <span className="studio-summary-kicker">SUMMARY</span>
            <h3 className="studio-summary-title">{scheduleTitle}</h3>
            <p className="studio-summary-desc">{summaryLine}</p>

            <ScheduleMiniCalendar schedule={schedule} nextRun={nextRun} />

            <div className="studio-summary-meta">
              <div className="studio-next-line">
                <Icon name="calendar" size={15} />
                <span>Next run: <strong>{formatNextRun(nextRun)}</strong></span>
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

            <button
              type="button"
              className="sa-btn studio-try-btn"
              disabled={!valid}
              onClick={handleTryNow}
            >
              <Icon name="arrowRight" size={15} />
              <span>Try it now (nothing gets sent)</span>
            </button>
          </div>

          {plan && (
            <section className="studio-preview">
              <h3>Test preview</h3>
              {plan.gaps.length > 0 && (
                <div className="banner banner-warning">
                  <strong>Needs adjustment before turning on</strong>
                  <ul>{plan.gaps.map(gap => <li key={gap}>{gap}</li>)}</ul>
                </div>
              )}
              {preview && (
                <>
                  <h4>Dry run result</h4>
                  <StudioResults result={preview.result} onApproval={onApproval} />
                </>
              )}
            </section>
          )}
        </aside>
      </div>
    </fieldset>
  )
}

function formatClockSafe(s: VisualSchedule): string {
  const suffix = s.hour >= 12 ? 'PM' : 'AM'
  const h12 = s.hour % 12 === 0 ? 12 : s.hour % 12
  return `${h12}:${String(s.minute).padStart(2, '0')} ${suffix}`
}
