import { useRef, useState } from 'react'
import {
  activateVersion, localDate, dryRunTask, planTask, type ProcessPlan, readTools, saveVersion, studioError,
  type StudioTask, type TaskDefinition, type TaskPreview,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'
import { StudioProposal } from './StudioProposal.tsx'
import { StudioResults } from './StudioResults.tsx'

const blank: TaskDefinition = {
  name: '', timezone: 'Asia/Kuala_Lumpur', cron: '0 9 * * 1', catch_up: 'latest',
  skill_file: '', allowed_tools: readTools, overdue_days: 0,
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
  const [generated, setGenerated] = useState<TaskDefinition | null>(null)
  const [preview, setPreview] = useState<TaskPreview | null>(null)
  const [persisted, setPersisted] = useState<StudioTask | null>(task)
  const [dirty, setDirty] = useState(!task)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [question, setQuestion] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const [proposalOpen, setProposalOpen] = useState(false)

  const [plan, setPlan] = useState<ProcessPlan | null>(null)

  const [invoiceControls, setInvoiceControls] = useState(false)

  function change(next: TaskDefinition) {
    if (next.skill_file !== definition.skill_file) setInvoiceControls(false)
    setDefinition(next)
    setDirty(true)
    setPlan(null)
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
    const token = preview?.preview_token ?? plan?.draft_token
    if (!plan || !token || (activate && !preview?.can_activate)) return
    void action(activate ? 'Activating…' : 'Saving…', async () => {
      let saved = persisted
      if (dirty || !saved || JSON.stringify(plan.definition.allowed_tools) !== JSON.stringify(saved.definition.allowed_tools)) {
        saved = await saveVersion({ definition: plan.definition, preview_token: token }, persisted?.id)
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
    <StudioProposal instruction={instruction} onInstruction={setInstruction} open={proposalOpen} onOpen={setProposalOpen}
      clarification={question} onClarification={setQuestion} canAutofill={definition === blank || definition === generated}
      generate={fn => { void action('Checking available processes…', fn) }} apply={proposal => {
        const next = proposal.definition ?? (proposal.draft && { ...blank, cron: '', ...proposal.draft })
        if (next) {
          setGenerated(next)
          change(next)
        }
      }}/>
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
      {invoiceControls && <div className="studio-grid">
        <label>Allowed actions<select value={allowsDraft ? 'draft' : 'read'} onChange={e => change({
          ...definition, allowed_tools: e.target.value === 'draft' ? [...readTools, 'draft_reminder'] : [...readTools],
        })}><option value="read">Read invoices only</option><option value="draft">Read invoices and prepare reminder drafts</option></select></label>
        <label>Overdue by more than (days)<input type="number" min="0" max="3650" value={Number.isFinite(definition.overdue_days) ? definition.overdue_days : ''}
          onChange={e => change({ ...definition, overdue_days: e.target.valueAsNumber })}/></label>
      </div>}
    </section>
    <button type="button" className="sa-btn sa-btn--primary" disabled={!valid}
      onClick={() => void action('Matching skill processes…', async () => {
        setPreview(null)
        setPlan(null)
        const matched = await planTask(definition, persisted?.id)
        setPlan(matched)
        setInvoiceControls(matched.processes.some(p => p.availability === 'schedulable'))
      })}><Icon name="eye" size={16}/>{plan ? 'Refresh preview' : 'Preview task'}</button>
    {plan && <section className="studio-preview">
      <h3>Skill preview</h3>
      <p><code>{plan.definition.cron}</code> · {plan.definition.timezone}</p>
      {plan.plan_token && <p>Invoice scope · More than {plan.definition.overdue_days} days overdue</p>}
      <p>Next runs · {plan.occurrences.map(date => localDate(date, plan.definition.timezone)).join(' · ')}</p>
      <h4>Processes involved</h4>
      <ul>{plan.processes.map(p => <li key={p.id}><strong>{p.label}</strong> · {p.availability === 'schedulable' ? 'Available to schedule' : p.availability === 'interactive' ? 'Requires owner interaction' : 'Available in the app'}</li>)}</ul>
      {plan.gaps.length > 0 && <div className="banner banner-warning"><strong>Dry run unavailable</strong><ul>{plan.gaps.map(gap => <li key={gap}>{gap}</li>)}</ul></div>}
      <div className="studio-actions"><button type="button" className="sa-btn" disabled={!plan.plan_token}
        onClick={() => void action('Running previewed skill…', async () => {
          setPreview(null)
          setPreview(await dryRunTask(plan, persisted?.id))
        })}>Dry run</button>
        <button type="button" className="sa-btn" onClick={() => save(false)}>Save without activating</button></div>
      {preview && <><h4>Dry run result</h4><StudioResults result={preview.result} onApproval={onApproval}/>
        <button type="button" className="sa-btn sa-btn--primary" disabled={!preview.can_activate} onClick={() => save(true)}>Activate schedule</button></>}
    </section>}
    {busy && <p role="status" className="studio-secondary">{busy}</p>}
    {error && <div role="alert" className="banner banner-danger">{error}</div>}
  </fieldset>
}
