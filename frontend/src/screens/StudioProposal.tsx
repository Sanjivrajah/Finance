import { useEffect, useRef, useState } from 'react'
import {
  fetchStudioProcesses, interpretTask, type StudioProcess, type StudioProposal as Proposal,
} from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'

const example = 'Every Monday at 9 AM Kuala Lumpur time, list customer invoices overdue by more than 30 days and draft reminders.'
const availabilityNames: Record<StudioProcess['availability'], string> = {
  schedulable: 'Runs on a schedule',
  app_only: 'Available in the app',
  interactive: 'Requires owner interaction',
}
const availabilityOrder = ['schedulable', 'app_only', 'interactive'] as const

function ProcessCatalog({ processes, selected, onToggle }: {
  processes: StudioProcess[]; selected: string[]; onToggle: (id: string) => void
}) {
  const [query, setQuery] = useState('')
  const [group, setGroup] = useState('')
  const groups = [...new Set(processes.map(process => process.group))]
  const words = query.toLowerCase().trim().split(/\s+/)
  const filtered = processes.filter(process => {
    if (group && group !== process.group) return false
    const text = [process.id, process.label, process.group, process.description, ...(process.keywords ?? []), availabilityNames[process.availability]].join(' ').toLowerCase()
    return words.every(word => text.includes(word))
  })

  return <section className="studio-catalog" aria-label="Process catalog">
    <div className="studio-grid">
      <label>Search processes<input autoFocus id="studio-process-search" type="search" value={query} onChange={e => setQuery(e.target.value)} placeholder="Search by name or purpose"/></label>
      <label>App area<select value={group} onChange={e => setGroup(e.target.value)}>
        <option value="">All areas</option>
        {groups.map(name => <option key={name}>{name}</option>)}
      </select></label>
    </div>
    <p className="studio-secondary" role="status">{filtered.length} {filtered.length === 1 ? 'process' : 'processes'}</p>
    {filtered.length > 0 ? <div className="studio-catalog-scroll">
      {groups.map(name => {
        const rows = filtered.filter(process => process.group === name)
        return rows.length > 0 && <fieldset className="studio-process-group" key={name}>
          <legend>{name}</legend>
          {rows.map(process => <label key={process.id} className="studio-process-row">
            <input type="checkbox" checked={selected.includes(process.id)} onChange={() => onToggle(process.id)} aria-label={process.label} aria-describedby={"process-description-" + process.id + " process-availability-" + process.id}/>
            <span><strong>{process.label}</strong><small id={"process-description-" + process.id}>{process.description}</small></span>
            <span id={"process-availability-" + process.id} className={'studio-availability studio-availability-' + process.availability}>{availabilityNames[process.availability]}</span>
          </label>)}
        </fieldset>
      })}
    </div> : <div className="studio-actions"><span>No matching processes.</span><button className="link-btn" type="button" onClick={() => { setQuery(''); setGroup('') }}>Clear filters</button></div>}
  </section>
}

function ProcessMatches({ processes, proposal, selected, onToggle }: {
  processes: StudioProcess[]; proposal: Proposal; selected: string[]; onToggle: (id: string) => void
}) {
  const matched = processes.filter(process => proposal.matched_tool_ids.includes(process.id))
  return <div className="studio-matches">
    <h4>Process matches</h4>
    {matched.length > 0 && <p className="studio-secondary">Select a match to include it when you regenerate.</p>}
    {matched.length === 0 && <p className="studio-secondary">No catalog processes matched this description.</p>}
    {availabilityOrder.map(availability => {
      const rows = matched.filter(process => process.availability === availability)
      return rows.length > 0 && <div key={availability} className="studio-match-group">
        <h5>{availabilityNames[availability]}</h5>
        <ul>{rows.map(process => <li key={process.id}>
          <label className="studio-match-choice"><input type="checkbox" checked={selected.includes(process.id)} onChange={() => onToggle(process.id)} aria-label={'Include ' + process.label}/>
            <span><strong>{process.label}</strong> <small>· {process.group}</small></span>
          </label>
          {process.reason && availability === 'interactive' && !proposal.gaps.includes(process.reason) && <p className="studio-secondary">{process.reason}</p>}
        </li>)}</ul>
      </div>
    })}
    {proposal.gaps.length > 0 && <div className="studio-gap-list"><h4>What the proposal still needs</h4>
      <ul>{proposal.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul></div>}
  </div>
}

interface ProposalProps {
  instruction: string
  onInstruction: (value: string) => void
  open: boolean
  onOpen: (value: boolean) => void
  clarification: string
  onClarification: (value: string) => void
  generate: (fn: () => Promise<void>) => void
  apply: (proposal: Proposal) => void
  canAutofill: boolean
}

export function StudioProposal({ instruction, onInstruction, open, onOpen, clarification, onClarification, generate, apply, canAutofill }: ProposalProps) {
  const [processes, setProcesses] = useState<StudioProcess[] | null>(null)
  const [catalogError, setCatalogError] = useState(false)
  const [retry, setRetry] = useState(0)
  const [catalogOpen, setCatalogOpen] = useState(false)
  const [selected, setSelected] = useState<string[]>([])
  const [response, setResponse] = useState<{ proposal: Proposal; instruction: string; selected: string[]; applied: boolean } | null>(null)
  const review = useRef<HTMLHeadingElement>(null)
  const current = response?.instruction === instruction && response.selected.length === selected.length && selected.every(id => response.selected.includes(id))
  useEffect(() => { if (response) review.current?.focus() }, [response])
  useEffect(() => {
    if (!open) return
    let active = true
    fetchStudioProcesses().then(({ tools }) => {
      if (active) { setProcesses(tools); setCatalogError(false) }
    }).catch(() => { if (active) setCatalogError(true) })
    return () => { active = false }
  }, [open, retry])
  function toggle(id: string) {
    setSelected(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id])
  }
  function browse() {
    setCatalogOpen(!open || !catalogOpen)
    onOpen(true)
  }
  function submit() {
    generate(async () => {
      const proposal = await interpretTask(instruction, selected)
      const applied = canAutofill && !!(proposal.definition || proposal.draft)
      if (applied) apply(proposal)
      setResponse({ proposal, instruction, selected, applied })
      onClarification(proposal.clarification ?? '')
    })
  }

  return <div className="studio-proposal">
    <div className="studio-actions">
      <button type="button" className="link-btn" aria-expanded={open} onClick={() => onOpen(!open)}><Icon name="sparkle" size={15}/>Describe a task to Jer</button>
      <button type="button" className="link-btn" aria-expanded={open && catalogOpen} onClick={browse}><Icon name="grid" size={15}/>Browse processes</button>
    </div>
    {open && <form className="studio-section" onSubmit={e => { e.preventDefault(); submit() }}>
      <label>What should Jer do?<textarea rows={3} maxLength={32000} value={instruction} placeholder={example} onChange={e => onInstruction(e.target.value)}/></label>
      {catalogOpen && processes && <p className="studio-secondary">Choose the processes Jer should consider for this proposal.</p>}
      {catalogOpen && processes && <ProcessCatalog processes={processes} selected={selected} onToggle={toggle}/>}
      {!processes && !catalogError && <p role="status" className="studio-secondary">Loading the process catalog…</p>}
      {catalogError && <p className="banner banner-warning" role="alert">Could not load the process catalog. <button className="link-btn" type="button" onClick={() => setRetry(n => n + 1)}>Try again</button></p>}
      {selected.length > 0 && <div className="studio-selected"><strong>Selected for this proposal</strong>
        <ul>{selected.map(id => {
          const label = processes?.find(process => process.id === id)?.label ?? id
          return <li key={id}><button type="button" className="sa-btn sa-btn--sm" onClick={() => toggle(id)} aria-label={'Remove ' + label}>{label}<Icon name="x" size={12}/></button></li>
        })}</ul></div>}
      <div className="studio-actions"><button type="submit" className="sa-btn" disabled={(!instruction.trim() && selected.length === 0) || !processes}>
        {response ? 'Regenerate proposal' : 'Generate proposal'}</button>
        <button type="button" className="link-btn" onClick={() => onInstruction(example)}>Use Monday reminder example</button></div>
      {response && processes && <section className="studio-proposal-result" aria-label="Proposal review">
        <div className="studio-section-heading"><h3 ref={review} tabIndex={-1}>{current ? 'Proposal review' : 'Previous proposal'}</h3>
          <span className="studio-secondary">{response.proposal.matching_source === 'catalog' || response.proposal.planner === 'fake' ? 'Catalog matching' : 'Model-assisted matching'}</span></div>
        <ProcessMatches processes={processes} proposal={response.proposal} selected={selected} onToggle={toggle}/>
        {clarification && !response.proposal.gaps.includes(clarification) && <p>{clarification}</p>}
        {response.proposal.definition && <p><strong>{response.proposal.definition.name}</strong> · <code>{response.proposal.definition.cron}</code> · {response.proposal.definition.timezone}</p>}
        {response.applied && current && <p role="status">Jer filled in SKILL.md. You can edit it below.</p>}
        {!response.applied && (response.proposal.definition || response.proposal.draft) && <button type="button" disabled={!current} className="sa-btn" onClick={() => {
          apply(response.proposal)
          setResponse({ ...response, applied: true })
          onClarification(response.proposal.clarification ?? '')
        }}>Replace editor with proposal</button>}
        {!current && <p className="studio-secondary" role="status">Regenerate to review your changes.</p>}
        {!response.proposal.definition && current && <button type="button" className="link-btn" onClick={() => { if (catalogOpen) document.getElementById('studio-process-search')?.focus(); else setCatalogOpen(true) }}>Choose processes to refine the proposal</button>}
      </section>}
    </form>}
  </div>
}
