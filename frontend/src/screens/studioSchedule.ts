import { readTools, type StudioTool, type TaskDefinition } from '../api/studio.ts'

export type ScheduleFrequency = 'once' | 'daily' | 'weekly' | 'monthly'

export interface VisualSchedule {
  frequency: ScheduleFrequency
  weekdays: number[] // 1=Mon .. 6=Sat, 0=Sun
  monthDay: number // 1..28
  onceDate: string // YYYY-MM-DD
  hour: number // 0..23
  minute: number // 0..59
}

export interface TaskTemplate {
  id: string
  label: string
  icon: 'receipt' | 'calendar' | 'bank' | 'plus'
  name: string
  summary: string
  steps: string[]
  cron: string
  overdue_days: number
  allowed_tools: StudioTool[]
}

export const TASK_TEMPLATES: TaskTemplate[] = [
  {
    id: 'overdue',
    label: 'Chase overdue invoices',
    icon: 'receipt',
    name: 'Monday overdue invoice check',
    summary: 'Jer checks for overdue invoices and prepares reminders for you to approve.',
    steps: [
      'List overdue customer invoices',
      'Inspect each invoice and its existing approval',
      'Draft reminders for eligible invoices',
    ],
    cron: '0 9 * * 1',
    overdue_days: 0,
    allowed_tools: [...readTools, 'draft_reminder'],
  },
  {
    id: 'cash',
    label: 'Weekly cash summary',
    icon: 'calendar',
    name: 'Weekly cash summary',
    summary: 'Jer reviews open invoices and recent bank movements to summarize your cash position.',
    steps: [
      'Review unpaid customer invoices and upcoming due dates',
      'Check the latest bank feed balance and recent inflows',
      'Summarize expected cash in and overdue receivables for the week',
    ],
    cron: '0 9 * * 1',
    overdue_days: 0,
    allowed_tools: [...readTools],
  },
  {
    id: 'match',
    label: 'Match bank payments',
    icon: 'bank',
    name: 'Match bank payments',
    summary: 'Jer checks incoming bank transfers against unpaid customer invoices.',
    steps: [
      'List open and overdue customer invoices',
      'Inspect recent bank deposits for matching invoice references or amounts',
      'Flag any settled or partially paid invoices for review',
    ],
    cron: '0 9 * * 1',
    overdue_days: 0,
    allowed_tools: [...readTools],
  },
  {
    id: 'blank',
    label: 'Start blank',
    icon: 'plus',
    name: '',
    summary: 'Describe what Jer should check on this schedule.',
    steps: [''],
    cron: '0 9 * * 1',
    overdue_days: 0,
    allowed_tools: [...readTools],
  },
]

export const WEEKDAYS: { cron: number; short: string; full: string; rrule: string }[] = [
  { cron: 1, short: 'Mon', full: 'Monday', rrule: 'MO' },
  { cron: 2, short: 'Tue', full: 'Tuesday', rrule: 'TU' },
  { cron: 3, short: 'Wed', full: 'Wednesday', rrule: 'WE' },
  { cron: 4, short: 'Thu', full: 'Thursday', rrule: 'TH' },
  { cron: 5, short: 'Fri', full: 'Friday', rrule: 'FR' },
  { cron: 6, short: 'Sat', full: 'Saturday', rrule: 'SA' },
  { cron: 0, short: 'Sun', full: 'Sunday', rrule: 'SU' },
]

export const TIMEZONES: { value: string; label: string }[] = [
  { value: 'Asia/Kuala_Lumpur', label: 'Malaysia time (GMT+8)' },
  { value: 'Asia/Singapore', label: 'Singapore time (GMT+8)' },
  { value: 'Asia/Jakarta', label: 'Jakarta time (GMT+7)' },
  { value: 'Asia/Bangkok', label: 'Bangkok time (GMT+7)' },
  { value: 'Australia/Sydney', label: 'Sydney time (AEST/AEDT)' },
  { value: 'UTC', label: 'UTC (GMT+0)' },
]

export function timezoneLabel(tz: string): string {
  return TIMEZONES.find(item => item.value === tz)?.label ?? tz
}

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

export function todayIsoDate(): string {
  const now = new Date()
  return `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`
}

export function formatClock(hour: number, minute: number): string {
  const suffix = hour >= 12 ? 'PM' : 'AM'
  const h12 = hour % 12 === 0 ? 12 : hour % 12
  return `${h12}:${pad2(minute)} ${suffix}`
}

export function stepsToSkill(name: string, steps: string[]): string {
  const clean = steps.map(s => s.trim()).filter(Boolean)
  if (!clean.length) return ''
  const title = name.trim() || 'Scheduled task'
  return `# ${title}\n\n${clean.map(step => `- ${step}`).join('\n')}`
}

export function skillToSteps(skillFile: string): string[] {
  const beforeOpenReqs = skillFile.split(/^##\s+Open requirements\s*$/im)[0] ?? skillFile
  const lines = beforeOpenReqs
    .split(/\r?\n/)
    .map(line => line.trim())
    .filter(line => line && !line.startsWith('#'))
    .map(line => line.replace(/^(?:\d+[.)]|[-*])\s+/, '').trim())
    .filter(Boolean)
  return lines.length ? lines : ['']
}

export function scheduleToCron(s: VisualSchedule): string {
  const m = Math.max(0, Math.min(59, s.minute))
  const h = Math.max(0, Math.min(23, s.hour))
  if (s.frequency === 'daily') return `${m} ${h} * * *`
  if (s.frequency === 'monthly') return `${m} ${h} ${Math.max(1, Math.min(28, s.monthDay))} * *`
  if (s.frequency === 'once') {
    const [, mo, d] = s.onceDate.split('-').map(Number)
    if (mo >= 1 && mo <= 12 && d >= 1 && d <= 31) return `${m} ${h} ${d} ${mo} *`
    return `${m} ${h} * * 1`
  }
  const days = s.weekdays.length ? [...s.weekdays].sort((a, b) => a - b) : [1]
  return `${m} ${h} * * ${days.join(',')}`
}

export function parseCronToSchedule(cron: string): VisualSchedule {
  const fallback: VisualSchedule = {
    frequency: 'weekly',
    weekdays: [1],
    monthDay: 1,
    onceDate: todayIsoDate(),
    hour: 9,
    minute: 0,
  }
  const parts = cron.trim().split(/\s+/)
  if (parts.length !== 5) return fallback
  const [minPart, hourPart, domPart, monPart, dowPart] = parts
  const minute = /^\d+$/.test(minPart) ? Number(minPart) : 0
  const hour = /^\d+$/.test(hourPart) ? Number(hourPart) : 9
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return fallback

  if (domPart === '*' && monPart === '*' && dowPart === '*') {
    return { ...fallback, frequency: 'daily', hour, minute }
  }
  if (/^\d+$/.test(domPart) && /^\d+$/.test(monPart) && dowPart === '*') {
    const year = new Date().getFullYear()
    return {
      ...fallback,
      frequency: 'once',
      onceDate: `${year}-${pad2(Number(monPart))}-${pad2(Number(domPart))}`,
      hour,
      minute,
    }
  }
  if (/^\d+$/.test(domPart) && monPart === '*' && dowPart === '*') {
    return { ...fallback, frequency: 'monthly', monthDay: Math.max(1, Math.min(28, Number(domPart))), hour, minute }
  }
  if (domPart === '*' && monPart === '*' && /^[\d,]+$/.test(dowPart)) {
    const days = dowPart
      .split(',')
      .map(n => (Number(n) === 7 ? 0 : Number(n)))
      .filter(n => n >= 0 && n <= 6)
    if (days.length) return { ...fallback, frequency: 'weekly', weekdays: Array.from(new Set(days)), hour, minute }
  }
  return { ...fallback, hour, minute }
}

function ordinal(n: number): string {
  const mod100 = n % 100
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`
  const last = n % 10
  return `${n}${last === 1 ? 'st' : last === 2 ? 'nd' : last === 3 ? 'rd' : 'th'}`
}

export function describeSchedule(s: VisualSchedule): string {
  const time = formatClock(s.hour, s.minute)
  if (s.frequency === 'daily') return `Every day at ${time}`
  if (s.frequency === 'monthly') return `Monthly on the ${ordinal(s.monthDay)} at ${time}`
  if (s.frequency === 'once') {
    const [y, m, d] = s.onceDate.split('-').map(Number)
    if (y && m && d) {
      const date = new Date(y, m - 1, d)
      const formatted = new Intl.DateTimeFormat('en-MY', { weekday: 'short', day: 'numeric', month: 'short' }).format(date)
      return `Once on ${formatted} at ${time}`
    }
    return `Once at ${time}`
  }
  const ordered = WEEKDAYS.filter(w => s.weekdays.includes(w.cron))
  if (ordered.length === 1) return `Every ${ordered[0].full} at ${time}`
  if (ordered.length === 5 && !s.weekdays.includes(0) && !s.weekdays.includes(6)) return `Every weekday at ${time}`
  if (ordered.length === 7) return `Every day at ${time}`
  if (ordered.length > 1) return `Every ${ordered.map(w => w.short).join(', ')} at ${time}`
  return `Every Monday at ${time}`
}

export function matchesScheduleDate(s: VisualSchedule, date: Date): boolean {
  if (s.frequency === 'daily') return true
  if (s.frequency === 'monthly') return date.getDate() === s.monthDay
  if (s.frequency === 'once') {
    const iso = `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
    return iso === s.onceDate
  }
  return s.weekdays.includes(date.getDay())
}

export function getNextOccurrence(s: VisualSchedule, from: Date = new Date()): Date | null {
  const start = new Date(from.getFullYear(), from.getMonth(), from.getDate(), s.hour, s.minute, 0, 0)
  for (let offset = 0; offset < 370; offset++) {
    const candidate = new Date(start.getFullYear(), start.getMonth(), start.getDate() + offset, s.hour, s.minute, 0, 0)
    if (candidate.getTime() <= from.getTime()) continue
    if (matchesScheduleDate(s, candidate)) return candidate
  }
  return null
}

export function formatNextRun(date: Date | null): string {
  if (!date) return 'Not scheduled'
  const day = new Intl.DateTimeFormat('en-MY', { weekday: 'short', day: 'numeric', month: 'short' }).format(date)
  return `${day} · ${formatClock(date.getHours(), date.getMinutes())}`
}

export function buildGoogleCalendarUrl(
  definition: TaskDefinition,
  schedule: VisualSchedule,
  steps: string[],
): string {
  const next = getNextOccurrence(schedule) ?? new Date(Date.now() + 86_400_000)
  const end = new Date(next.getTime() + 30 * 60_000)
  const fmt = (d: Date) =>
    `${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}T${pad2(d.getHours())}${pad2(d.getMinutes())}00`

  const params = new URLSearchParams({
    action: 'TEMPLATE',
    text: definition.name.trim() || 'let jer scheduled task',
    dates: `${fmt(next)}/${fmt(end)}`,
    ctz: definition.timezone || 'Asia/Kuala_Lumpur',
  })

  if (schedule.frequency === 'daily') {
    params.set('recur', 'RRULE:FREQ=DAILY')
  } else if (schedule.frequency === 'weekly') {
    const byDay = WEEKDAYS.filter(w => schedule.weekdays.includes(w.cron)).map(w => w.rrule)
    if (byDay.length) params.set('recur', `RRULE:FREQ=WEEKLY;BYDAY=${byDay.join(',')}`)
  } else if (schedule.frequency === 'monthly') {
    params.set('recur', `RRULE:FREQ=MONTHLY;BYMONTHDAY=${schedule.monthDay}`)
  }

  const cleanSteps = steps.map(s => s.trim()).filter(Boolean)
  const details = [
    'Scheduled task in let jer',
    cleanSteps.length ? '\nSteps:\n' + cleanSteps.map((s, i) => `${i + 1}. ${s}`).join('\n') : '',
    '\nNothing is sent to customers until you approve it in let jer.',
  ]
    .filter(Boolean)
    .join('\n')
  params.set('details', details)

  return `https://calendar.google.com/calendar/render?${params.toString()}`
}

export function buildTimeOptions(): { value: string; label: string }[] {
  const options: { value: string; label: string }[] = []
  for (let h = 0; h < 24; h++) {
    for (const m of [0, 30]) {
      options.push({ value: `${pad2(h)}:${pad2(m)}`, label: formatClock(h, m) })
    }
  }
  return options
}

export const TASK_ACCENTS = ['#1664c6', '#0d9b76', '#d9820b', '#7c3aed', '#0284c7'] as const

export function taskAccent(id: number, status: string): string {
  if (status === 'paused' || status === 'disabled') return '#94a3b8'
  if (status === 'draft') return '#94a3b8'
  return TASK_ACCENTS[Math.abs(id) % TASK_ACCENTS.length]
}

export interface UpcomingItem {
  dateKey: string
  dateLabel: string
  timeLabel: string
  taskId: number
  taskName: string
  color: string
}

export function formatShortRunDate(iso: string | null, tz: string): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const now = new Date()
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
  const same = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
  const time = new Intl.DateTimeFormat('en-MY', {
    hour: 'numeric', minute: '2-digit', hour12: true, timeZone: tz,
  }).format(d)
  if (same(d, now)) return `Today, ${time}`
  if (same(d, tomorrow)) return `Tomorrow, ${time}`
  return new Intl.DateTimeFormat('en-MY', {
    weekday: 'short', day: 'numeric', month: 'short', timeZone: tz,
  }).format(d)
}

export function buildUpcomingAgenda(
  tasks: { id: number; name: string; status: string; definition: TaskDefinition; active_definition: TaskDefinition | null }[],
  maxDays = 14,
  maxItems = 8,
): UpcomingItem[] {
  const activeTasks = tasks.filter(t => t.status === 'active')
  if (!activeTasks.length) return []
  const now = new Date()
  const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1)
  const same = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()

  const parsed = activeTasks.map(t => ({
    task: t,
    schedule: parseCronToSchedule((t.active_definition ?? t.definition).cron),
    color: taskAccent(t.id, t.status),
  }))

  const items: UpcomingItem[] = []
  for (let offset = 0; offset < maxDays && items.length < maxItems; offset++) {
    const day = new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset)
    const dayMatches = parsed
      .filter(p => matchesScheduleDate(p.schedule, day))
      .map(p => ({
        ...p,
        at: new Date(day.getFullYear(), day.getMonth(), day.getDate(), p.schedule.hour, p.schedule.minute),
      }))
      .filter(p => p.at.getTime() > now.getTime())
      .sort((a, b) => a.at.getTime() - b.at.getTime())

    for (const m of dayMatches) {
      if (items.length >= maxItems) break
      const shortDay = new Intl.DateTimeFormat('en-MY', {
        weekday: 'short', day: 'numeric', month: 'short',
      }).format(day)
      const dateLabel = same(day, now)
        ? `Today · ${shortDay}`
        : same(day, tomorrow)
          ? `Tomorrow · ${shortDay}`
          : shortDay
      items.push({
        dateKey: `${day.getFullYear()}-${pad2(day.getMonth() + 1)}-${pad2(day.getDate())}`,
        dateLabel,
        timeLabel: formatClock(m.schedule.hour, m.schedule.minute),
        taskId: m.task.id,
        taskName: m.task.name,
        color: m.color,
      })
    }
  }
  return items
}
