import { useState } from 'react'
import {
  activateVersion, interpretTask, localDate, operationNames, previewTask, saveVersion, studioError,
  type StudioTask, type TaskDefinition, type TaskPreview,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { StudioResults } from './StudioResults.tsx'

const example = 'Every Monday at 9 AM Kuala Lumpur time, list customer invoices overdue by more than 30 days and draft reminders.'
const blank: TaskDefinition = { name: '', timezone: 'Asia/Kuala_Lumpur', cron: '0 9 * * 1', catch_up: 'latest', steps: [] }
const weekdays = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

function ScheduleFields({ value, change }: { value: TaskDefinition; change: (v: TaskDefinition) => void }) {
  const weekly = /^(\d{1,2}) (\d{1,2}) \* \* ([0-6])$/.exec(value.cron)
  const [custom, setCustom] = useState(!weekly)
  const [minute, hour, weekday] = weekly?.slice(1) ?? ['0', '9', '1']
  return <div className="studio-grid">
    <label>Frequency<select value={custom ? 'custom' : 'weekly'} onChange={e => {
      setCustom(e.target.value === 'custom')
      if (e.target.value === 'weekly' && !weekly) change({ ...value, cron: '0 9 * * 1' })
    }}><option value="weekly">Weekly</option><option value="custom">Custom cron</option></select></label>
    {!custom && <>
      <label>Day<select value={weekday} onChange={e => change({ ...value, cron: [minute, hour, '*', '*', e.target.value].join(' ') })}>
        {weekdays.map((day, i) => <option key={day} value={i}>{day}</option>)}</select></label>
      <label>Local time<input type="time" required value={hour.padStart(2, '0') + ':' + minute.padStart(2, '0')} onChange={e => {
        if (!e.target.value) return
        const [h, m] = e.target.value.split(':').map(Number)
        change({ ...value, cron: [m, h, '*', '*', weekday].join(' ') })
      }}/></label>
    </>}
    {custom && <label>Cron expression<input value={value.cron} className="mono-id" onChange={e => change({ ...value, cron: e.target.value })}/></label>}
    <label>Time zone<input value={value.timezone} onChange={e => change({ ...value, timezone: e.target.value })}/></label>
    <label className="studio-span">After downtime<select value={value.catch_up} onChange={e => change({ ...value, catch_up: e.target.value as TaskDefinition['catch_up'] })}>
      <option value="latest">Check current balances once</option><option value="each">Evaluate each missed occurrence</option>
    </select></label>
  </div>
}

export function StudioEditor({ task, onApproval, onDone, onCancel }: {
  task: StudioTask | null; onApproval: (id: number) => void
  onDone: (task: StudioTask, notice: string) => void; onCancel: () => void
}) {
  const [mode, setMode] = useState<'describe' | 'build'>(task ? 'build' : 'describe')
  const [instruction, setInstruction] = useState('')
  const [definition, setDefinition] = useState<TaskDefinition>(task?.definition ?? blank)
  const [preview, setPreview] = useState<TaskPreview | null>(null)
  const [persisted, setPersisted] = useState<StudioTask | null>(task)
  const [dirty, setDirty] = useState(!task)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [question, setQuestion] = useState('')
  const listStep = definition.steps.find(s => s.op === 'list_overdue_invoices')
  const drafts = definition.steps.some(s => s.op === 'draft_reminders')

  function change(next: TaskDefinition) {
    setDefinition(next)
    setDirty(true)
    setPreview(null)
    setQuestion('')
    setError('')
  }
  async function action(label: string, fn: () => Promise<void>) {
    setBusy(label)
    setError('')
    try { await fn() } catch (e) { setError(studioError(e)) } finally { setBusy('') }
  }
  function save(activate: boolean) {
    if (!preview) return
    void action(activate ? 'Activating…' : 'Saving…', async () => {
      let saved = persisted
      if (dirty || !saved) {
        saved = await saveVersion(preview, persisted?.id)
        setPersisted(saved)
        setDirty(false)
      }
      if (activate) saved = await activateVersion(saved.id, saved.version, preview.preview_token)
      onDone(saved, activate ? 'Schedule activated.' : 'Version saved. Your schedule has not changed.')
    })
  }
  return <fieldset className="studio-editor" disabled={!!busy}>
    <div className="studio-section-heading"><h2>{task ? 'Edit task' : 'Create a task'}</h2><button className="link-btn" type="button" onClick={onCancel}>Cancel</button></div>
    <div className="studio-mode">
      <button type="button" aria-pressed={mode === 'describe'} onClick={() => setMode('describe')}><Icon name="chat" size={16}/> Describe a task</button>
      <button type="button" aria-pressed={mode === 'build'} onClick={() => setMode('build')}><Icon name="grid" size={16}/> Build from steps</button>
    </div>
    {mode === 'describe' ? <form className="studio-section" onSubmit={e => {
      e.preventDefault()
      void action('Reading instructions…', async () => {
        const result = await interpretTask(instruction)
        if (!result.definition) { setQuestion(result.clarification ?? 'Add the timing and the work you want Finance to do.'); return }
        change(result.definition)
        setMode('build')
      })
    }}>
      <label>What should Finance do?<textarea rows={3} value={instruction} placeholder={example} onChange={e => { setInstruction(e.target.value); setQuestion('') }}/></label>
      <div className="studio-actions"><button type="submit" className="sa-btn sa-btn--primary" disabled={!instruction.trim()}>Review steps <Icon name="arrowRight" size={15}/></button><button type="button" className="link-btn" onClick={() => { setInstruction(example); setQuestion('') }}>Use Monday reminder example</button></div>
      {question && <p className="banner banner-warning" role="status">{question}</p>}
    </form> : <>
      <section className="studio-section">
        <label>Task name<input value={definition.name} maxLength={120} placeholder="Weekly receivables review" onChange={e => change({ ...definition, name: e.target.value })}/></label>
        <h3>Schedule</h3><ScheduleFields value={definition} change={change}/>
      </section>
      <section className="studio-section">
        <h3>Operations</h3>
        {listStep ? <>
          <div className="studio-operation"><Icon name="fileSearch"/><div><strong>{operationNames.list_overdue_invoices}</strong>
            <label>Overdue by more than<input aria-label="Days overdue" type="number" min="0" max="3650" value={Number.isFinite(listStep.days) ? listStep.days : ''} onChange={e => change({ ...definition, steps: [{ op: 'list_overdue_invoices', days: e.target.valueAsNumber }, ...definition.steps.filter(s => s.op === 'draft_reminders')] })}/>days</label>
          </div></div>
          {drafts ? <div className="studio-operation"><Icon name="cornerDownRight"/><div><strong>{operationNames.draft_reminders}</strong>
            <p>When the previous step finds overdue invoices. Every send needs your approval.</p>
          </div><button className="link-btn" type="button" onClick={() => change({ ...definition, steps: [listStep] })}>Remove</button></div> :
            <button className="sa-btn" type="button" onClick={() => change({ ...definition, steps: [listStep, { op: 'draft_reminders', when: 'has_findings' }] })}><Icon name="plus" size={15}/>Add reminder drafts</button>}
        </> : <button type="button" className="sa-btn" onClick={() => change({ ...definition, steps: [{ op: 'list_overdue_invoices', days: 30 }] })}><Icon name="plus" size={15}/>Find overdue customer invoices</button>}
      </section>
      <div className="studio-actions"><button type="button" className={'sa-btn' + (preview ? '' : ' sa-btn--primary')} disabled={!definition.name.trim() || !listStep || !Number.isInteger(listStep.days) || listStep.days < 0} onClick={() => void action('Checking invoices…', async () => {
        const checked = await previewTask(definition, persisted?.id)
        setPreview(checked)
      })}><Icon name="eye" size={16}/>{preview ? 'Refresh preview' : 'Preview task'}</button></div>
      {preview && <section className="studio-preview">
        <div className="studio-section-heading"><h3>Activation preview</h3><span className="studio-chip">Dry run</span></div>
        <p>Nothing is sent or posted during this check.</p>
        <dl className="studio-facts"><div><dt>Schedule</dt><dd><code>{preview.definition.cron}</code> · {preview.definition.timezone}</dd></div>
          <div><dt>Next local runs</dt><dd>{preview.occurrences.map(date => <div key={date}>{localDate(date, preview.definition.timezone)}</div>)}</dd></div>
          <div><dt>After downtime</dt><dd>{preview.definition.catch_up === 'latest' ? 'Run one check with current balances' : 'Evaluate each missed occurrence'}</dd></div>
          <div><dt>Output</dt><dd>Run history · findings needing attention appear in Overview</dd></div>
        </dl>
        <StudioResults result={preview.result} onApproval={onApproval}/>
        <div className="studio-actions"><button type="button" className="sa-btn sa-btn--primary" onClick={() => save(true)}>Activate schedule</button>
          <button type="button" className="sa-btn" onClick={() => save(false)}>Save without activating</button></div>
      </section>}
    </>}
    {busy && <p role="status" className="studio-secondary">{busy}</p>}
    {error && <div role="alert" className="banner banner-danger">{error}</div>}
  </fieldset>
}
