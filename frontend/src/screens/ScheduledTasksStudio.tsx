import { useEffect, useRef, useState } from 'react'
import {
  changeTaskStatus, fetchRuns, fetchTasks, localDate, operationNames, runTask, studioError, taskCounts, versionSkillUrl,
  type StudioRun, type StudioTask,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { StudioEditor } from './StudioEditor.tsx'
import { StudioResults } from './StudioResults.tsx'
import './studio.css'

export interface StudioLocation { taskId: number | null; runId: number | null }
type Navigate = (taskId: number | null, runId?: number | null) => void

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
    setNotice(action === 'resume' ? 'Normal schedule resumed.' : action === 'pause' ? 'Future runs paused.' : 'Schedule disabled.')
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
  const activeZone = task.active_definition?.timezone ?? task.definition.timezone
  const latest = runs?.[0]
  const showingDraft = task.active_version !== null && task.active_version !== task.version
  return <>
    <section className="studio-card">
      <div className="studio-section-heading"><h2>{task.name}</h2><span className={'studio-chip studio-chip-' + task.status}>{task.status}</span></div>
      <dl className="studio-facts">
        <div><dt>Active version</dt><dd>{task.active_version != null ? 'v' + task.active_version : 'Awaiting activation'}</dd></div>
        <div><dt>Next run</dt><dd>{task.next_run_at ? localDate(task.next_run_at, activeZone) + ' · ' + activeZone : 'Unscheduled'}</dd></div>
        <div><dt>Last result</dt><dd>{latest ? latest.outcome + ' · ' + localDate(latest.scheduled_at, latest.timezone) : runs ? 'No runs yet' : 'Loading…'}</dd></div>
      </dl>
      <section className="studio-skill-panel">
        <div className="studio-section-heading">
          <h3>SKILL.md · v{task.version}</h3>
          <a className="link-btn" href={versionSkillUrl(task.id, task.version)} download="SKILL.md"><Icon name="download" size={14}/>Download skill</a>
        </div>
        <pre className="studio-skill-source">{task.definition.skill_file}</pre>
        <dl className="studio-facts">
          <div><dt>Cron schedule</dt><dd><code>{task.definition.cron}</code> · {task.definition.timezone}</dd></div>
          <div><dt>Permitted tools</dt><dd>{task.definition.allowed_tools.map(name => operationNames[name]).join(' · ')}</dd></div>
          <div><dt>Invoice scope</dt><dd>More than {task.definition.overdue_days} days overdue</dd></div>
        </dl>
        {showingDraft && task.active_version && <p className="studio-secondary">
          The schedule still uses <a href={versionSkillUrl(task.id, task.active_version)} download="SKILL.md">v{task.active_version}</a>.
          Preview and activate v{task.version} to switch versions.
        </p>}
      </section>
      <fieldset className="studio-actions" disabled={!!busy}>
        <button type="button" className="sa-btn sa-btn--primary" onClick={onEdit}><Icon name="pencil" size={14}/>{task.status === 'draft' || showingDraft ? 'Review version' : 'Edit task'}</button>
        {task.active_version != null && task.status !== 'disabled' && <button type="button" className="sa-btn" onClick={manual}>Run now</button>}
        {task.status === 'active' && <button type="button" className="sa-btn" onClick={() => void perform('Checking reminders…', async () => {
          setCounts(await taskCounts(task.id)); setConfirm('pause')
        })}>Pause</button>}
        {task.status === 'paused' && <button type="button" className="sa-btn" onClick={() => void perform('Resuming…', () => change('resume'))}>Resume</button>}
        {task.status !== 'disabled' && task.status !== 'draft' && <button type="button" className="link-btn" onClick={() => setConfirm('disable')}>Disable</button>}
      </fieldset>
      {confirm && <section className="studio-confirm">
        <h3>{confirm === 'pause' ? 'Pause future runs?' : 'Disable this schedule?'}</h3>
        {confirm === 'pause' && counts && <p>{counts.pending_drafts} drafts will stay in review. {counts.approved_sends} approved reminders can still send after a balance check. Paused dates are skipped.</p>}
        {confirm === 'disable' && <p>Future starts stop. Run history stays available.</p>}
        <div className="studio-actions"><button type="button" className="sa-btn" disabled={!!busy} onClick={() => void perform('Updating schedule…', () => change(confirm))}>{confirm === 'pause' ? 'Confirm pause' : 'Confirm disable'}</button>
          <button type="button" className="link-btn" disabled={!!busy} onClick={() => setConfirm(null)}>Cancel</button></div>
      </section>}
      {error && <p className="banner banner-danger" role="alert">{error}</p>}
      {(busy || notice) && <p className="studio-secondary" role="status">{busy || notice}</p>}
    </section>
    <div className="studio-card" ref={history}>
      <div className="studio-section-heading"><h2>Run history</h2><button type="button" className="link-btn" onClick={() => setRevision(n => n + 1)}><Icon name="refresh" size={14}/>Refresh</button></div>
      {historyError && <p className="banner banner-danger" role="alert">{historyError}</p>}
      {!historyError && !runs && <p role="status">Loading runs…</p>}
      {runs?.length === 0 && <p className="studio-secondary">Each run will appear here with its results and approvals.</p>}
      {runs && focusRun && !runs.some(r => r.id === focusRun) && <p className="studio-secondary">This run is unavailable in the current history.</p>}
      {runs?.map(run => <div className="studio-run" id={'studio-run-' + run.id} key={run.id}>
        <button type="button" className="studio-run-title" aria-expanded={focusRun === run.id} onClick={() => {
          const next = focusRun === run.id ? null : run.id
          navigate(task.id, next)
        }}><Icon name={focusRun === run.id ? 'chevronDown' : 'chevronRight'} size={16}/><span><strong>{localDate(run.scheduled_at, run.timezone)}</strong>
          <small>{run.timezone} · {run.trigger.replaceAll('_', ' ')} · v{run.version} · <span className="mono-id">Run {run.id}</span></small></span><span className="studio-chip">{run.outcome}</span></button>
        {focusRun === run.id && <div className="studio-run-body">
          <a href={versionSkillUrl(task.id, run.version)} className="link-btn studio-history-file" download="SKILL.md"><Icon name="download" size={14}/>SKILL.md · v{run.version}</a>
          {!run.result?.steps && (run.error || run.result?.error) && <p role="alert" className="banner banner-danger">{run.error || run.result?.error}</p>}
          {(run.reason || run.result?.reason) && <p>{run.reason || run.result?.reason}</p>}
          {run.result?.steps && <StudioResults result={run.result} outcome={run.outcome} onApproval={onApproval} holds={run.id === runs.find(r => r.result?.findings?.length)?.id ? {
            reasons: holds, onChange: (invoiceId, reason) => setHolds(before => {
              const next = { ...before }
              if (reason) next[invoiceId] = reason
              else delete next[invoiceId]
              return next
            }),
          } : undefined}/>}
        </div>}
      </div>)}
    </div>
  </>
}

export function ScheduledTasksStudio({ location, navigate, refreshKey, onApproval }: {
  location: StudioLocation; navigate: Navigate; refreshKey: number; onApproval: (id: number) => void
}) {
  const [tasks, setTasks] = useState<StudioTask[] | null>(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState<'new' | number | null>(null)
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
  return <div className="screen screen-canvas studio-screen">
    <header className="canvas-topbar"><div className="sa-page-header"><div>
      <h1 className="sa-page-title">Scheduled Tasks Studio</h1>
      <p className="sa-page-sub">Schedule a skill and review the tools Jer used on each run.</p>
    </div>
    {!editorVisible && <button className={selected ? 'sa-btn' : 'sa-btn sa-btn--primary'} type="button" disabled={!tasks} onClick={() => { navigate(null); setEditing('new'); setNotice('') }}><Icon name="plus" size={15}/>New task</button>}
    </div></header>
    <div className="canvas-scroll"><div className="studio-content">
      {error && <div className="banner banner-danger" role="alert">{error} <button type="button" className="link-btn" onClick={refresh}>Retry</button></div>}
      {notice && <div role="status" className="banner banner-success">{notice}</div>}
      {!tasks && !error && <p role="status">Loading tasks…</p>}
      {(location.taskId !== null || editorVisible) && <button type="button" className="studio-back link-btn" onClick={() => open(null)}>All tasks</button>}
      {editorVisible ? <div className="studio-card"><StudioEditor key={editing} task={editing === 'new' ? null : selected ?? null} onApproval={onApproval}
        onCancel={() => setEditing(null)} onDone={(task, message) => {
          setTasks(previous => [task, ...(previous ?? []).filter(t => t.id !== task.id)])
          setEditing(null); setNotice(message); navigate(task.id); refresh()
        }}/></div>
        : selected ? <TaskDetail key={selected.id} task={selected} refreshKey={refreshKey} focusRun={location.runId}
          navigate={navigate} onEdit={() => { setEditing(selected.id); setNotice('') }} onRefresh={refresh} onApproval={onApproval}/>
        : location.taskId && tasks ? <p className="studio-card">Task unavailable in this workspace.</p>
        : tasks && <section className="studio-card"><div className="studio-section-heading"><h2>Your tasks</h2><button type="button" className="link-btn" onClick={refresh}><Icon name="refresh" size={14}/>Refresh</button></div>
          {tasks.length === 0 ? <div className="studio-empty"><span className="studio-icon"><Icon name="calendar" size={24}/></span><h3>No scheduled tasks yet</h3>
            <p>Create a task to check overdue invoices and prepare reminders for approval.</p></div> :
            <ul className="studio-task-list">{tasks.map(task => <li key={task.id}><button type="button" onClick={() => open(task.id)}>
              <span className="studio-icon"><Icon name="calendar" size={18}/></span><span><strong>{task.name}</strong><small>{task.next_run_at ? 'Next · ' + localDate(task.next_run_at, task.active_definition?.timezone ?? task.definition.timezone) : 'No upcoming run'}</small></span>
              <span className={'studio-chip studio-chip-' + task.status}>{task.status}</span><Icon name="chevronRight" size={15}/></button></li>)}</ul>}
        </section>}
    </div></div>
  </div>
}
