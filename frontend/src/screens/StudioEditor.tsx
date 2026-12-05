import { useRef, useState } from 'react'
import {
  activateVersion, interpretTask, localDate, operationNames, previewTask, readTools, saveVersion, studioError,
  type StudioTask, type TaskDefinition, type TaskPreview,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { StudioResults } from './StudioResults.tsx'

const example = 'Every Monday at 9 AM Kuala Lumpur time, list customer invoices overdue by more than 30 days and draft reminders.'
const blank: TaskDefinition = {
  name: '', timezone: 'Asia/Kuala_Lumpur', cron: '0 9 * * 1', catch_up: 'latest',
  skill_file: '', allowed_tools: readTools, overdue_days: 30,
}
const maxSkillLength = 32_000

function exportSkill(contents: string) {
  const url = URL.createObjectURL(new Blob([contents], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'SKILL.md'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function StudioEditor({ task, onApproval, onDone, onCancel }: {
  task: StudioTask | null; onApproval: (id: number) => void
  onDone: (task: StudioTask, notice: string) => void; onCancel: () => void
}) {
  const [instruction, setInstruction] = useState('')
  const [definition, setDefinition] = useState<TaskDefinition>(task?.definition ?? blank)
  const [preview, setPreview] = useState<TaskPreview | null>(null)
  const [persisted, setPersisted] = useState<StudioTask | null>(task)
  const [dirty, setDirty] = useState(!task)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [question, setQuestion] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const [proposalOpen, setProposalOpen] = useState(false)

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
  async function importSkill(file: File) {
    setError('')
    if (!/\.md$/i.test(file.name)) { setError('Choose a Markdown file with the .md extension.'); return }
    if (file.size > maxSkillLength * 4) { setError('Choose a skill file with up to 32,000 characters.'); return }
    setBusy('Reading skill file…')
    try {
      const contents = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(await file.arrayBuffer())
      if (Array.from(contents).length > maxSkillLength) { setError('Choose a skill file with up to 32,000 characters.'); return }
      if (!contents.trim() || contents.includes('\u0000')) { setError('Choose a Markdown file containing skill instructions.'); return }
      change({ ...definition, skill_file: contents })
    } catch { setError('Could not read the skill file. Save it as UTF-8 Markdown and try again.') }
    finally { setBusy('') }
  }
  function save(activate: boolean) {
    const token = preview?.preview_token
    if (!preview || !token || (activate && preview.can_activate === false)) return
    void action(activate ? 'Activating…' : 'Saving…', async () => {
      let saved = persisted
      if (dirty || !saved) {
        saved = await saveVersion(preview, persisted?.id)
        setPersisted(saved)
        setDirty(false)
      }
      if (activate) saved = await activateVersion(saved.id, saved.version, token)
      onDone(saved, activate ? 'Schedule activated.' : 'Version saved. Your schedule has not changed.')
    })
  }
  const allowsDraft = definition.allowed_tools.includes('draft_reminder')
  const valid = !!definition.name.trim() && !!definition.skill_file.trim() && Array.from(definition.skill_file).length <= maxSkillLength
    && !!definition.cron.trim() && !!definition.timezone.trim() && Number.isInteger(definition.overdue_days)
    && definition.overdue_days >= 0 && definition.overdue_days <= 3650

  return <fieldset className="studio-editor" disabled={!!busy}>
    <div className="studio-section-heading"><h2>{task ? 'Edit task' : 'Create a task'}</h2><button className="link-btn" type="button" onClick={onCancel}>Cancel</button></div>
    <div className="studio-proposal">
      <button type="button" className="link-btn" aria-expanded={proposalOpen} onClick={() => setProposalOpen(!proposalOpen)}><Icon name="sparkle" size={15}/>Describe a task to Jer</button>
      {proposalOpen && <form className="studio-section" onSubmit={e => {
        e.preventDefault()
        void action('Drafting skill…', async () => {
          const result = await interpretTask(instruction)
          if (!result.definition) { setQuestion(result.clarification ?? 'Add the timing and the work you want Jer to do.'); return }
          change(result.definition)
          setProposalOpen(false)
        })
      }}>
        <label>What should Jer do?<textarea rows={3} maxLength={2000} value={instruction} placeholder={example} onChange={e => { setInstruction(e.target.value); setQuestion('') }}/></label>
        <div className="studio-actions"><button type="submit" className="sa-btn" disabled={!instruction.trim()}>{definition.skill_file ? 'Replace editor with proposal' : 'Generate proposal'}</button>
          <button type="button" className="link-btn" onClick={() => { setInstruction(example); setQuestion('') }}>Use Monday reminder example</button></div>
        {question && <p className="banner banner-warning" role="status">{question}</p>}
      </form>}
    </div>
    <section className="studio-section">
      <label>Task name<input value={definition.name} maxLength={120} placeholder="Weekly receivables review" onChange={e => change({ ...definition, name: e.target.value })}/></label>
      <div className="studio-grid">
        <label>Cron schedule<input className="mono-id" value={definition.cron} placeholder="0 9 * * 1" maxLength={100} onChange={e => change({ ...definition, cron: e.target.value })}/></label>
        <label>Time zone<input value={definition.timezone} maxLength={100} onChange={e => change({ ...definition, timezone: e.target.value })}/></label>
        <label>After downtime<select value={definition.catch_up} onChange={e => change({ ...definition, catch_up: e.target.value as TaskDefinition['catch_up'] })}>
          <option value="latest">Check current balances once</option><option value="each">Evaluate each missed occurrence</option>
        </select></label>
      </div>
    </section>
    <section className="studio-section">
      <div className="studio-section-heading"><label htmlFor="studio-skill-file"><strong>SKILL.md</strong></label>
        <div className="studio-actions">
          <input hidden ref={fileInput} type="file" accept=".md,text/markdown" aria-label="Import skill file" onChange={e => {
            const file = e.currentTarget.files?.[0]
            e.currentTarget.value = ''
            if (file) void importSkill(file)
          }}/>
          <button className="link-btn" type="button" onClick={() => fileInput.current?.click()}><Icon name="upload" size={14}/>Import .md</button>
          <button className="link-btn" type="button" disabled={!definition.skill_file} onClick={() => exportSkill(definition.skill_file)}><Icon name="download" size={14}/>Export .md</button>
        </div>
      </div>
      <p className="studio-secondary">Jer reads this file at run time and chooses from the tools you allow.</p>
      <textarea id="studio-skill-file" className="studio-skill-source" rows={10} spellCheck={false} value={definition.skill_file}
        placeholder={'# Overdue invoice review\n\nList overdue customer invoices.\nInspect each invoice.'}
        onChange={e => change({ ...definition, skill_file: e.target.value })}/>
      <div className="studio-grid">
        <label>Allowed actions<select value={allowsDraft ? 'draft' : 'read'} onChange={e => change({
          ...definition, allowed_tools: e.target.value === 'draft' ? [...readTools, 'draft_reminder'] : [...readTools],
        })}><option value="read">Read invoices only</option><option value="draft">Read invoices and prepare reminder drafts</option></select></label>
        <label>Overdue by more than (days)<input type="number" min="0" max="3650" value={Number.isFinite(definition.overdue_days) ? definition.overdue_days : ''}
          onChange={e => change({ ...definition, overdue_days: e.target.valueAsNumber })}/></label>
      </div>
    </section>
    <div className="studio-actions"><button type="button" className={'sa-btn' + (preview ? '' : ' sa-btn--primary')} disabled={!valid}
      onClick={() => void action('Previewing skill…', async () => { setPreview(await previewTask(definition, persisted?.id)) })}>
      <Icon name="eye" size={16}/>{preview ? 'Refresh preview' : 'Preview task'}
    </button></div>
    {preview && <section className="studio-preview">
      <div className="studio-section-heading"><h3>Activation preview</h3><span className="studio-chip">{preview.result.outcome === 'incomplete' ? 'Incomplete dry run' : 'Dry run'}</span></div>
      <dl className="studio-facts"><div><dt>Schedule</dt><dd><code>{preview.definition.cron}</code> · {preview.definition.timezone}</dd></div>
        <div><dt>Next local runs</dt><dd>{preview.occurrences.map(date => <div key={date}>{localDate(date, preview.definition.timezone)}</div>)}</dd></div>
        <div><dt>After downtime</dt><dd>{preview.definition.catch_up === 'latest' ? 'Run one check with current balances' : 'Evaluate each missed occurrence'}</dd></div>
        <div><dt>Invoice scope</dt><dd>More than {preview.definition.overdue_days} days overdue</dd></div>
        <div><dt>Permitted tools</dt><dd>{preview.definition.allowed_tools.map(name => operationNames[name]).join(' · ')}</dd></div>
        <div><dt>Possible effects</dt><dd>{preview.definition.allowed_tools.includes('draft_reminder') ? 'May stage a reminder draft. Every send requires your approval.' : 'Read invoices and record findings.'}</dd></div>
        <div><dt>Output</dt><dd>Run history · findings needing attention appear in Overview</dd></div>
      </dl>
      <StudioResults result={preview.result} onApproval={onApproval}/>
      {preview.can_activate === false && <p className="banner banner-warning" role="status">You can save this version as a draft. Edit the skill or its permissions and preview it again before activation.</p>}
      <div className="studio-actions"><button type="button" className="sa-btn sa-btn--primary" disabled={preview.can_activate === false} onClick={() => save(true)}>Activate schedule</button>
        <button type="button" className="sa-btn" onClick={() => save(false)}>Save without activating</button></div>
    </section>}
    {busy && <p role="status" className="studio-secondary">{busy}</p>}
    {error && <div role="alert" className="banner banner-danger">{error}</div>}
  </fieldset>
}
