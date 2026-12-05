import { useState } from 'react'
import { formatRM } from '../api/client.ts'
import { operationNames, setInvoiceHold, studioError, type StudioFinding, type StudioResult, type StudioTrace } from '../api/studio.ts'
import { Icon, type IconName } from '../components/Icon.tsx'

const findingLabels: Record<StudioFinding['status'], string> = {
  overdue: 'Overdue', preview: 'Proposed draft', draft: 'Draft prepared', pending: 'Waiting for approval',
  approved: 'Approved', held: 'On hold', deferred: 'Reminder deferred', review: 'Needs review',
}

const traceIcons: Record<string, IconName> = {
  completed: 'check', blocked: 'alert', failed: 'alert', rolled_back: 'undo',
}

interface HoldActions { reasons: Record<string, string>; onChange: (invoiceId: number, reason: string | null) => void }

function InvoiceFinding({ item, onApproval, holds }: {
  item: StudioFinding; onApproval: (id: number) => void; holds?: HoldActions
}) {
  const heldReason = holds?.reasons[item.transaction_id]
  const [editing, setEditing] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  async function updateHold(value: string | null) {
    setBusy(true)
    setError('')
    try {
      const current = await setInvoiceHold(item.transaction_id, value)
      holds?.onChange(item.transaction_id, current.status === 'held' ? current.reason : null)
      setEditing(false)
      setNotice(value ? 'Hold recorded. Future runs will show your reason.' : 'Hold released. The next run will check the balance.')
    } catch (err) {
      setError(studioError(err))
    } finally {
      setBusy(false)
    }
  }
  return <li className="studio-finding">
    <div className="studio-finding-top"><strong>{item.customer}</strong>
      <span className="mono-num">{item.balance_sen == null ? 'Balance unverified' : formatRM(item.balance_sen)}</span>
    </div>
    <div className="studio-secondary"><span className="mono-id">{item.invoice_ref || item.record_code}</span> · {item.days_overdue} days overdue · {findingLabels[item.status]}</div>
    <p>{item.reason}</p>
    {heldReason && <p className="studio-current-hold"><strong>Current hold</strong> · {heldReason}</p>}
    <div className="studio-actions">
      {item.approval_id != null && <button type="button" className="link-btn" onClick={() => onApproval(item.approval_id!)}>Open approval <Icon name="arrowRight" size={14}/></button>}
      {holds && !editing && (heldReason
        ? <button type="button" className="link-btn" disabled={busy} onClick={() => void updateHold(null)}>Release hold</button>
        : <button type="button" className="link-btn" onClick={() => setEditing(true)}>Hold reminders</button>)}
    </div>
    {editing && <form className="studio-hold" onSubmit={e => { e.preventDefault(); if (reason.trim()) void updateHold(reason.trim()) }}>
      <label>Reason for holding this invoice<input required maxLength={500} value={reason} autoFocus onChange={e => setReason(e.target.value)}/></label>
      <div className="studio-actions"><button className="sa-btn" disabled={busy || !reason.trim()}>Hold invoice</button><button type="button" className="link-btn" disabled={busy} onClick={() => setEditing(false)}>Cancel</button></div>
    </form>}
    {notice && <p role="status">{notice}</p>}
    {error && <p className="banner banner-danger" role="alert">{error}</p>}
  </li>
}

function ToolTrace({ result }: { result: StudioTrace }) {
  return <>
    {result.planner === 'fake' && <p className="studio-secondary">Local simulator</p>}
    {result.planner === 'openai' && <p className="studio-secondary">Model-selected tools</p>}
    {result.error && <p className="banner banner-danger">{result.error}</p>}
    {result.summary && result.summary !== result.error && <p>{result.summary}</p>}
    {!!result.steps?.length && <h4 className="studio-trace-title">Tools used</h4>}
    <ol className="studio-step-results">{result.steps?.map((step, index) => <li key={index}>
      <Icon name={traceIcons[step.status] ?? 'cornerDownRight'} size={15}/>
      <div><strong>{operationNames[step.op] ?? step.op} · {step.status.replaceAll('_', ' ')}</strong>
        {step.transaction_id != null && <span className="studio-secondary"> · {result.findings?.find(f => f.transaction_id === step.transaction_id)?.invoice_ref || 'Invoice ' + step.transaction_id}</span>}
        {step.decision_reason && <p><b>Why Jer chose this tool</b> · {step.decision_reason}</p>}
        <p>{step.decision_reason && <><b>Tool outcome</b> · </>}{step.reason}</p>
      </div>
    </li>)}</ol>
  </>
}

export function StudioResults({ result, outcome = result.outcome, onApproval, holds }: {
  result: StudioResult; outcome?: string; onApproval: (id: number) => void; holds?: HoldActions
}) {
  return <>
    <ToolTrace result={result}/>
    {result.findings.length > 0
      ? <ul className="studio-findings">{result.findings.map(item => <InvoiceFinding key={item.transaction_id} item={item} onApproval={onApproval} holds={holds}/>)}</ul>
      : (outcome === 'completed' || outcome === undefined) && result.steps.some(step => step.op === 'list_overdue_invoices' && step.status === 'completed') ? <p className="studio-secondary">No invoice findings.</p> : null}
    {!!result.previous_attempts?.length && <details className="studio-previous-attempts">
      <summary>Previous attempts ({result.previous_attempts.length})</summary>
      {result.previous_attempts.map(attempt => <section key={attempt.attempt}>
        <h4>Attempt {attempt.attempt}{attempt.outcome && ' · ' + attempt.outcome.replaceAll('_', ' ')}</h4>
        <ToolTrace result={attempt}/>
      </section>)}
    </details>}
  </>
}
