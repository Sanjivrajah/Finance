import { useEffect, useMemo, useState } from 'react'
import {
  citedSources,
  decideApproval,
  formatDay,
  formatRM,
  formatTime,
  parseRMToSen,
  type Approval,
  type DecidePayload,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { MemoryUsed } from '../components/MemoryUsed.tsx'
import { SourcePills } from '../components/SourcePill.tsx'
import { DrawerMotion } from '../components/MotionPrimitives.tsx'
import { ClarityTag, StatusPill } from '../components/Status.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'

interface Props {
  approval: Approval
  onClose: () => void
  onDecided: (message: string) => void
  onOpenAudit: (recordCode: string) => void
  onOpenLedger?: (transactionId: number) => void
  /** Slice 3: an approved message waits out its Undo window — App shows the dark Undo toast. */
  onScheduled?: (pending: PendingSend) => void
  onOpenFollowUp?: (followUpId: number) => void
  /** Slice 6a: open a memory that shaped this item on the Knowledge screen. */
  onOpenKnowledge?: (memoryId: number) => void
}

interface Draft {
  counterparty_name: string
  date: string
  amount: string
  category: string
  reference_no: string
  description: string
}

function draftOf(a: Approval): Draft {
  return {
    counterparty_name: a.counterparty_name ?? '',
    date: a.date ?? '',
    amount: (a.amount_sen / 100).toFixed(2),
    category: a.category ?? '',
    reference_no: a.reference_no ?? '',
    description: a.description ?? '',
  }
}

const STATUS_HEADLINE: Record<Approval['status'], string> = {
  pending: 'Needs your approval',
  blocked: 'Held back · needs a decision',
  approved: 'Approved',
  rejected: 'Rejected',
  auto_posted: 'Posted automatically',
}

export function ApprovalDrawer({
  approval: a,
  onClose,
  onDecided,
  onOpenAudit,
  onOpenLedger,
  onScheduled,
  onOpenFollowUp,
  onOpenKnowledge,
}: Props) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<Draft>(() => draftOf(a))
  const [picked, setPicked] = useState<number | null>(a.alternatives_sen[0] ?? null)
  const [reason, setReason] = useState('')
  const [rejecting, setRejecting] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState(false)
  // Slice 2: an editable message (credit note request) queued by the Auditor; Slice 3: Chaser reminders.
  // Approving one starts the 8s Undo window, then the Chaser sends it (email is recorded only in v1).
  const isMessage = (a.action_type === 'request_credit_note' || a.action_type === 'send_reminder') && a.draft !== null
  const isTelegram = a.channel_out === 'telegram' || a.draft?.channel === 'telegram'
  const [msg, setMsg] = useState({ to: a.draft?.to ?? '', subject: a.draft?.subject ?? '', body: a.draft?.body ?? '' })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (preview) setPreview(false)
      else onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, preview])

  const open = a.status === 'pending' || a.status === 'blocked'
  const isPick = a.action_type === 'pick_amount' && a.alternatives_sen.length > 1
  const isBlocked = a.status === 'blocked'

  const edits = useMemo(() => {
    const original = draftOf(a)
    const out: Record<string, string | number | null> = {}
    for (const key of ['counterparty_name', 'date', 'category', 'reference_no', 'description'] as const) {
      if (draft[key].trim() !== original[key].trim()) out[key] = draft[key].trim() || null
    }
    const sen = parseRMToSen(draft.amount)
    if (sen !== null && sen !== a.amount_sen) out.amount_sen = sen
    return out
  }, [draft, a])
  const amountInvalid = editing && (parseRMToSen(draft.amount) === null || parseRMToSen(draft.amount) === 0)
  const hasEdits = Object.keys(edits).length > 0

  async function submit(payload: DecidePayload, message: string) {
    setBusy(true)
    setError(null)
    try {
      const res = await decideApproval(a.id, payload)
      const out = res.approval
      if (out.follow_up_id && out.send_state === 'scheduled' && out.send_after && onScheduled) {
        const now = Date.now()
        const deadline = Math.min(Math.max(Date.parse(out.send_after), now), now + 8500)
        onScheduled({
          ids: [out.follow_up_id],
          message: `${out.action_type === 'request_credit_note' ? 'Credit note request' : 'Message'} approved for ${
            out.counterparty_name ?? out.title.split(' · ')[0]
          } · ${formatRM(out.amount_sen)}`,
          deadline,
          channel: isTelegram ? 'telegram' : 'email',
        })
        onDecided('')
      } else {
        onDecided(message)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save your decision')
    } finally {
      setBusy(false)
    }
  }

  const draftEdits = useMemo(() => {
    const out: { to?: string; subject?: string; body?: string } = {}
    for (const key of ['to', 'subject', 'body'] as const) {
      if (msg[key].trim() !== (a.draft?.[key] ?? '').trim()) out[key] = msg[key].trim()
    }
    return out
  }, [msg, a.draft])
  const draftChanged = Object.keys(draftEdits).length > 0
  const draftInvalid = isMessage && msg.body.trim().length < 5

  function approve() {
    const code = a.record_code ?? ''
    if (isMessage) {
      void submit(
        { decision: 'approve', draft: draftChanged ? draftEdits : undefined },
        `${draftChanged ? 'Edited & approved' : 'Approved'} the message · ${code}`,
      )
    } else if (isBlocked) {
      void submit({ decision: 'override', reason: reason.trim() }, `Override approved · ${code}`)
    } else if (hasEdits) {
      void submit({ decision: 'edit_approve', edits }, `Edited & approved · ${code}`)
    } else if (isPick && picked) {
      void submit({ decision: 'pick_amount', amount_sen: picked }, `Approved ${formatRM(picked)} · ${code}`)
    } else {
      void submit({ decision: 'approve' }, `Approved · ${code}`)
    }
  }

  const headTitle = [a.counterparty_name ?? a.title.split(' · ')[0], a.reference_no ?? a.record_code].filter(Boolean).join(' · ')
  const docTitle = a.document?.filename ?? (a.transcript ? 'Voice note' : 'Typed message')
  const amountField = a.fields.find((f) => f.key === 'amount_sen')
  const docWarning =
    a.document_warning ??
    (a.fields.some((f) => f.clarity !== 'Clear') ? `${a.fields.filter((f) => f.clarity !== 'Clear').map((f) => f.label).join(', ')} unclear` : null)

  let primaryLabel = 'Approve'
  if (isMessage) primaryLabel = draftChanged ? 'Save & send' : 'Approve & send'
  else if (isBlocked) primaryLabel = 'Override & approve'
  else if (hasEdits) primaryLabel = 'Save & approve'
  else if (isPick && picked) primaryLabel = `Approve ${formatRM(picked)}`
  const primaryDisabled = busy || amountInvalid || draftInvalid || (isBlocked && reason.trim().length < 3)

  const docSub = docWarning ? null : `via ${a.channel ?? 'web'} · ${formatDay(a.created_at)} ${formatTime(a.created_at)}`
  const ruleText = a.rule.order_index ? `#${a.rule.order_index} ${a.rule.name}` : a.rule.name
  const showProof = a.agent_name === 'Auditor' && a.transaction_id != null && !!onOpenLedger
  const showFollowUp = a.follow_up_id != null && !!onOpenFollowUp

  return (
    <DrawerMotion className="drawer apv-drawer" ariaLabel={`Inspector: ${a.title}`}>
      <div className="apv-body">
        <div className="apv-top">
          <div className="apv-top-main">
            <h2 className="apv-title">{headTitle}</h2>
            <StatusPill status={a.status} label={STATUS_HEADLINE[a.status]} />
          </div>
          <button type="button" className="icon-btn apv-close" onClick={onClose} aria-label="Close inspector">
            <Icon name="x" size={16} />
          </button>
        </div>

        <div className="apv-kpis">
          <div className="apv-kpi">
            <div className="apv-kpi-label">Amount</div>
            <div className={`apv-kpi-big mono-num ${a.direction === 'in' ? 'amount-in' : ''}`}>
              {isPick && picked ? formatRM(picked) : formatRM(a.amount_sen)}
            </div>
            <div className="apv-kpi-sub">
              {a.action_type === 'request_credit_note'
                ? 'Credit note to ask for'
                : a.action_type === 'send_reminder'
                  ? a.subtitle ?? 'Reminder'
                  : a.direction === 'in'
                    ? 'Money in'
                    : 'Money out'}
              {a.category && !isMessage ? ` · ${a.category}` : ''}
              {a.date && !isMessage ? ` · ${formatDay(a.date)}` : ''}
            </div>
          </div>
          <div className="apv-kpi">
            <div className="apv-kpi-label">Read with</div>
            <div className="apv-kpi-big mono-num">{a.confidence != null ? `${Math.round(a.confidence * 100)}%` : '—'}</div>
            <div className="apv-kpi-sub">confidence</div>
          </div>
        </div>

        <section className="apv-callout">
          <span className="apv-callout-label">Note from let jer</span>
          {a.proof?.unit_price_comparison && <p className="mono-num"><strong>{a.proof.unit_price_comparison}</strong></p>}
          <p>{a.rationale}</p>
          <SourcePills sources={citedSources(a.knowledge_used)} />
        </section>

        <MemoryUsed items={a.memory_used} onOpen={onOpenKnowledge} />

        {a.action_type === 'edit_transaction' && a.changes && (
          <section className="apv-callout" aria-label="Proposed changes">
            <span className="apv-callout-label">
              Proposed changes{a.edit_via ? ` · via ${a.edit_via}` : ''}
            </span>
            <ul style={{ margin: '6px 0 0', paddingLeft: 18, fontSize: 13 }}>
              {Object.entries(a.changes).map(([field, diff]) => (
                <li key={field}>
                  <strong>{field.replace(/_/g, ' ')}</strong>:{' '}
                  <span className="muted">{String(diff.before ?? '—')}</span> →{' '}
                  <strong>{String(diff.after ?? '—')}</strong>
                </li>
              ))}
            </ul>
          </section>
        )}

        {a.action_type === 'post_adjustment' && a.adjustment && (
          <section className="apv-callout" aria-label="Proposed adjustment">
            <span className="apv-callout-label">
              Proposed adjustment{a.adjustment.via ? ` · via ${a.adjustment.via}` : ''}
            </span>
            <p>
              <strong className="mono-num">{formatRM(a.adjustment.amount_sen)}</strong> ({a.adjustment.direction}){' '}
              for <strong className="mono-id">{a.adjustment.parent_record_code ?? a.record_code}</strong>
              {a.adjustment.reference_no ? ` · Ref ${a.adjustment.reference_no}` : ''}
              {a.adjustment.reason ? ` — ${a.adjustment.reason}` : ''}
            </p>
          </section>
        )}

        <section className="apv-doc-row">
          <span className="apv-doc-icon" aria-hidden="true">
            <Icon name={a.transcript ? 'mic' : a.document?.has_file ? 'file' : 'type'} size={16} />
          </span>
          <span className="apv-doc-main">
            <strong>{docTitle}</strong>
            {docWarning ? (
              <span className="apv-doc-warning">
                <span className="tier-dot tier-amber" /> {docWarning}
              </span>
            ) : (
              <span className="apv-doc-sub">{docSub}</span>
            )}
          </span>
          {a.document?.url && (
            <button type="button" className="btn-secondary apv-btn-sm" onClick={() => setPreview(true)}>
              View
            </button>
          )}
        </section>

        {isMessage && (
          <section className="apv-draft">
            <div className="apv-draft-head">
              <strong>
                {isTelegram ? 'Draft Telegram message' : 'Draft email'} to {a.counterparty_name ?? 'them'}
              </strong>
              {open && (
                <span className="apv-edit-hint">
                  <Icon name="pencil" size={12} /> You can edit this
                </span>
              )}
            </div>
            <div className={`apv-draft-card ${open ? '' : 'readonly'}`}>
              <label className="apv-draft-row">
                <span className="apv-draft-label">To</span>
                <input
                  className="apv-draft-input apv-draft-to"
                  value={msg.to}
                  readOnly={!open || isTelegram}
                  onChange={(e) => setMsg({ ...msg, to: e.target.value })}
                  aria-label="Draft recipient"
                />
              </label>
              {!isTelegram && (
                <label className="apv-draft-row">
                  <span className="apv-draft-label">Subject</span>
                  <input
                    className="apv-draft-input apv-draft-subject"
                    value={msg.subject}
                    readOnly={!open}
                    onChange={(e) => setMsg({ ...msg, subject: e.target.value })}
                    aria-label="Draft subject"
                  />
                </label>
              )}
              <textarea
                className="apv-draft-body"
                rows={isTelegram ? 4 : 9}
                value={msg.body}
                readOnly={!open}
                maxLength={4000}
                onChange={(e) => setMsg({ ...msg, body: e.target.value })}
                aria-label="Draft message"
              />
            </div>
            <p className="apv-hint">
              {open
                ? `Approving sends it after an 8-second Undo window${
                    isTelegram ? ' on Telegram.' : '. Email sending is off in v1, so it is recorded in the outbox and the Audit trail.'
                  }`
                : a.send_state === 'recorded'
                  ? 'Recorded in the email outbox (email sending is off in v1).'
                  : a.send_state === 'sent'
                    ? 'Sent on Telegram.'
                    : a.send_state === 'scheduled'
                      ? 'Going out in a few seconds — undo it from the toast or Follow-ups.'
                      : ''}
            </p>
          </section>
        )}

        {a.currency && <p>Source currency · {a.currency}</p>}
        {a.original_text && (
          <section className="apv-transcript">
            <span className="sa-section-label">Original note</span>
            <p style={{ whiteSpace: 'pre-wrap' }}>{a.original_text}</p>
          </section>
        )}

        {a.transcript && (
          <section className="apv-transcript">
            <span className="sa-section-label">What you said</span>
            <p>“{a.transcript}”</p>
          </section>
        )}

        {a.duplicate_of && (
          <section className="apv-dup">
            <Icon name="alert" size={16} />
            <span>
              {a.duplicate_of.reason}{' '}
              <button type="button" className="link-btn" onClick={() => onOpenAudit(a.duplicate_of!.record_code)}>
                Open {a.duplicate_of.record_code}
              </button>
            </span>
          </section>
        )}

        {isPick && open && (
          <section className="apv-card">
            <div className="apv-card-head">
              <span className="sa-section-label">Which total is on the receipt?</span>
            </div>
            <div className="amount-options apv-amount-options" role="radiogroup" aria-label="Pick the right amount">
              {a.alternatives_sen.map((sen) => (
                <button
                  key={sen}
                  type="button"
                  role="radio"
                  aria-checked={picked === sen}
                  className={`amount-option ${picked === sen ? 'active' : ''}`}
                  onClick={() => setPicked(sen)}
                  disabled={editing}
                >
                  <span className="mono-num">{formatRM(sen)}</span>
                </button>
              ))}
            </div>
            {amountField?.note && <p className="apv-hint">{amountField.note}</p>}
          </section>
        )}

        {!isMessage && (
          <section className="apv-card">
            <div className="apv-card-head">
              <span className="sa-section-label">{editing ? 'Fix anything that’s wrong' : 'What let jer read'}</span>
              {open && !isBlocked && (
                <button type="button" className="link-btn apv-edit-toggle" onClick={() => setEditing((v) => !v)}>
                  <Icon name="pencil" size={12} /> {editing ? 'Stop editing' : 'You can edit this'}
                </button>
              )}
            </div>
            {editing ? (
              <div className="edit-grid apv-edit-grid">
                <EditField label="Who" value={draft.counterparty_name} onChange={(v) => setDraft({ ...draft, counterparty_name: v })} />
                <EditField label="Date" type="date" value={draft.date} onChange={(v) => setDraft({ ...draft, date: v })} />
                <EditField
                  label="Amount (RM)"
                  value={draft.amount}
                  mono
                  invalid={amountInvalid}
                  onChange={(v) => setDraft({ ...draft, amount: v })}
                />
                <EditField label="Category" value={draft.category} onChange={(v) => setDraft({ ...draft, category: v })} />
                <EditField label="Reference" value={draft.reference_no} mono onChange={(v) => setDraft({ ...draft, reference_no: v })} />
                <EditField label="Description" value={draft.description} onChange={(v) => setDraft({ ...draft, description: v })} />
              </div>
            ) : (
              <table className="apv-fields">
                <tbody>
                  {a.fields.map((f) => (
                    <tr key={`${f.key}-${f.label}`}>
                      <td className="apv-field-key">{f.label}</td>
                      <td className={f.key === 'amount_sen' ? 'mono-num' : f.key === 'reference_no' ? 'mono-id' : ''}>
                        {f.value ?? <span className="text-warning">Not found</span>}
                      </td>
                      <td className="right">
                        <ClarityTag clarity={f.clarity} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        )}

        {isBlocked && (
          <section className="apv-reason">
            <label className="apv-field-label" htmlFor="override-reason">
              Why should this go through anyway?
            </label>
            <textarea
              id="override-reason"
              className="text-input apv-textarea"
              rows={2}
              maxLength={500}
              placeholder="e.g. Second delivery — supplier reused the invoice number"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </section>
        )}

        {rejecting && (
          <section className="apv-reason">
            <label className="apv-field-label" htmlFor="reject-reason">
              Reason <span className="muted">(optional)</span>
            </label>
            <textarea
              id="reject-reason"
              className="text-input apv-textarea"
              rows={2}
              maxLength={500}
              placeholder="e.g. Personal expense, not for the business"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </section>
        )}

        {!open && (
          <section className="apv-decided">
            {a.status === 'auto_posted'
              ? `Posted automatically by let jer${a.decided_at ? ` · ${formatDay(a.decided_at)} ${formatTime(a.decided_at)}` : ''}`
              : `${a.status === 'approved' ? 'Approved' : 'Rejected'} by ${a.decided_by ?? 'owner'} ${
                  a.decided_via === 'ui' ? 'in the app' : a.decided_via ? `via ${a.decided_via}` : ''
                } · ${formatDay(a.decided_at)} ${formatTime(a.decided_at)}`}
            {a.decision_note && <div className="apv-hint">“{a.decision_note}”</div>}
          </section>
        )}

        <dl className="apv-kv">
          <dt>Rule</dt>
          <dd>{ruleText}</dd>
          <dt>Agent</dt>
          <dd>{a.agent_name}</dd>
          {a.record_code && (
            <>
              <dt>Record</dt>
              <dd>
                <button type="button" className="link-btn" onClick={() => onOpenAudit(a.record_code!)}>
                  Audit trail · <span className="mono-id">{a.record_code}</span>
                </button>
              </dd>
            </>
          )}
          {(showProof || showFollowUp) && (
            <>
              <dt>Related</dt>
              <dd className="apv-kv-links">
                {showProof && (
                  <button type="button" className="link-btn" onClick={() => onOpenLedger!(a.transaction_id!)}>
                    Proof check
                  </button>
                )}
                {showFollowUp && (
                  <button type="button" className="link-btn" onClick={() => onOpenFollowUp!(a.follow_up_id!)}>
                    Follow-up
                  </button>
                )}
              </dd>
            </>
          )}
        </dl>

        {error && <p className="form-error" role="alert">{error}</p>}
      </div>

      {open && (
        <div className="apv-footer">
          {rejecting ? (
            <>
              <button type="button" className="btn-secondary" onClick={() => setRejecting(false)} disabled={busy}>
                Cancel
              </button>
              <button
                type="button"
                className="btn-danger"
                disabled={busy}
                onClick={() =>
                  void submit({ decision: 'reject', reason: reason.trim() || undefined }, `Rejected · ${a.record_code ?? ''}`)
                }
              >
                {busy ? 'Saving…' : 'Reject'}
              </button>
            </>
          ) : (
            <>
              <button type="button" className="btn-danger" onClick={() => setRejecting(true)} disabled={busy}>
                Reject
              </button>
              <button type="button" className="btn-primary" disabled={primaryDisabled} onClick={approve}>
                {busy ? 'Saving…' : primaryLabel}
              </button>
            </>
          )}
        </div>
      )}

      {preview && a.document?.url && (
        <div className="modal-backdrop" onClick={() => setPreview(false)}>
          <div className="modal-card preview-card" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Original document">
            <div className="modal-header">
              <h3>{a.document.filename ?? 'Original'}</h3>
              <div className="header-actions">
                <a className="btn-secondary" href={a.document.url} target="_blank" rel="noreferrer">
                  Open file
                </a>
                <button type="button" className="icon-btn" onClick={() => setPreview(false)} aria-label="Close preview">
                  <Icon name="x" />
                </button>
              </div>
            </div>
            <DocumentPreview url={a.document.url} mediaType={a.document.media_type} />
          </div>
        </div>
      )}
    </DrawerMotion>
  )
}

export function DocumentPreview({ url, mediaType }: { url: string; mediaType: string | null }) {
  if (mediaType?.startsWith('image/')) return <img className="doc-preview" src={url} alt="Original receipt or invoice" />
  if (mediaType?.startsWith('audio/') || mediaType === 'video/webm') return <audio className="doc-audio" controls src={url} />
  return <iframe className="doc-preview" src={url} title="Original document" />
}

function EditField(props: {
  label: string
  value: string
  onChange: (v: string) => void
  type?: string
  mono?: boolean
  invalid?: boolean
}) {
  return (
    <label className="edit-field">
      <span className="edit-field-label">{props.label}</span>
      <input
        type={props.type ?? 'text'}
        className={`text-input ${props.mono ? 'mono-num' : ''} ${props.invalid ? 'invalid' : ''}`}
        value={props.value}
        aria-invalid={props.invalid || undefined}
        onChange={(e) => props.onChange(e.target.value)}
      />
    </label>
  )
}
