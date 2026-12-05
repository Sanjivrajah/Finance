import { useState } from 'react'
import { formatRM } from '../api/client.ts'
import { operationNames, setInvoiceHold, studioError, type StudioFinding, type StudioResult } from '../api/studio.ts'
import { Icon } from '../components/Icon.tsx'

const findingLabels: Record<StudioFinding['status'], string> = {
  overdue: 'Overdue', preview: 'Proposed draft', draft: 'Draft prepared', pending: 'Waiting for approval',
  approved: 'Approved', held: 'On hold', review: 'Needs review',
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

export function StudioResults({ result, onApproval, holds }: {
  result: StudioResult; onApproval: (id: number) => void; holds?: HoldActions
}) {
  return <>
    <ul className="studio-step-results">{result.steps.map(step => <li key={step.op}>
      <Icon name={step.status === 'completed' ? 'check' : 'cornerDownRight'} size={15}/>
      <div><strong>{operationNames[step.op]} · {step.status}</strong><p>{step.reason}</p></div>
    </li>)}</ul>
    {result.findings.length > 0
      ? <ul className="studio-findings">{result.findings.map(item => <InvoiceFinding key={item.transaction_id} item={item} onApproval={onApproval} holds={holds}/>)}</ul>
      : <p className="studio-secondary">No matching invoices.</p>}
  </>
}
