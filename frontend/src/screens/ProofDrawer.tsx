import { useCallback, useEffect, useRef, useState, type MouseEvent } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { EASE_EXPO, SPRING_SNAPPY } from '../components/motionCurves.ts'
import {
  acceptPrice,
  citedSources,
  clockTime,
  formatDate,
  formatRM,
  postTransactionAdjustment,
  requestCreditNote,
  saveTransactionProof,
  updateTransaction,
  type EditableProofRole,
  type ProofCard,
  type ProofDetail,
  type ProofTone,
  type TransactionEditPayload,
  type VarianceRow,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { DrawerMotion } from '../components/MotionPrimitives.tsx'
import { ProofMatchStrip } from '../components/ProofMatchStrip.tsx'
import { SourcePills } from '../components/SourcePill.tsx'
import { ProofEvidenceForm } from './ProofEvidenceForm.tsx'

interface Props {
  detail: ProofDetail
  onClose: () => void
  onChanged: () => void
  onToast: (message: string) => void
  onOpenAudit: (recordCode: string) => void
  onOpenApproval: (approvalId: number) => void
  onUpdated: (detail: ProofDetail) => void
}

const EMPTY_TEXT: Record<ProofCard['role'], string> = {
  quotation: 'No quotation on file',
  invoice: 'No invoice or receipt yet',
  bank_slip: 'No bank payment yet',
}
/** Which variance-table column a card's numbers come from. */
const VARIANCE_COL: Record<ProofCard['role'], 'quotation' | 'invoice' | 'bank'> = {
  quotation: 'quotation',
  invoice: 'invoice',
  bank_slip: 'bank',
}
/** Card line labels that are shown under a different name in the variance table. */
const LINE_FIELD: Record<string, string> = { Qty: 'Quantity' }
const PILL_TONE: Record<ProofTone, string> = { green: 'auto', amber: 'ask', red: 'block', neutral: 'neutral' }

function stamp(card: ProofCard): string {
  // The document's own date; the clock time only when it was recorded on that same day.
  const day = formatDate(card.date ?? card.at?.slice(0, 10))
  const time = card.at && (!card.date || card.at.slice(0, 10) === card.date) ? clockTime(card.at) : ''
  return [day, time].filter(Boolean).join(' · ')
}

function ProofCardView({
  card,
  variance,
  index,
  reduced,
  edit,
}: {
  card: ProofCard
  variance: VarianceRow[]
  index: number
  reduced: boolean
  edit?: { open: boolean; disabled: boolean; onClick: (event: MouseEvent<HTMLButtonElement>) => void }
}) {
  const actions = (edit || card.document?.url) && (
    <div className="proof-card-actions">
      {edit && (
        <button type="button" className="link-btn" aria-expanded={edit.open} onClick={edit.onClick} disabled={edit.disabled}>
          <Icon name={card.present ? 'pencil' : 'plus'} size={13} />
          {card.present ? 'Edit' : 'Add'} {card.title.toLowerCase()}
        </button>
      )}
      {card.document?.url && (
        <a className="link-btn" href={card.document.url} target="_blank" rel="noreferrer" aria-label={`Open ${card.title.toLowerCase()} file`}>
          <Icon name="external" size={12} /> View file
        </a>
      )}
    </div>
  )
  if (!card.present) {
    return (
      <motion.div
        className="proof-card proof-card-empty"
        initial={reduced ? false : { opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={reduced ? { duration: 0 } : { duration: 0.22, delay: index * 0.05, ease: EASE_EXPO }}
      >
        <div className="proof-card-title-row">
          <span className="proof-card-title">{card.title}</span>
          <span className="proof-card-state is-missing" aria-hidden="true" />
        </div>
        <p className="proof-card-ref">{EMPTY_TEXT[card.role]}</p>
        {actions}
      </motion.div>
    )
  }
  const col = VARIANCE_COL[card.role]
  const lineFlagged = (label: string) =>
    card.flagged && variance.some((r) => r.field === (LINE_FIELD[label] ?? label) && r[col].flag)
  return (
    <motion.div
      className={`proof-card ${card.flagged ? 'flagged' : 'matched'}`}
      aria-label={`${card.title}${card.flagged ? ', does not match' : ''}`}
      initial={reduced ? false : { opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={reduced ? { duration: 0 } : { duration: 0.22, delay: index * 0.05, ease: EASE_EXPO }}
    >
      <div className="proof-card-head">
        <div className="proof-card-title-row">
          <span className="proof-card-title">{card.title}</span>
          <span
            className={`proof-card-state ${card.flagged ? 'is-flag' : 'is-ok'}`}
            title={card.flagged ? 'Discrepancy detected' : 'Verified'}
            aria-hidden="true"
          />
        </div>
        <div className="proof-card-ref mono-id">{card.ref ?? '—'}</div>
        <div className="proof-card-ref">{stamp(card)}</div>
      </div>
      <div className="proof-box">
        {(card.lines ?? []).map((line) => (
          <div key={`${line.label}-${line.value}`} className="proof-line">
            <span>{line.label}</span>
            <span className={`proof-value mono-num ${lineFlagged(line.label) ? 'proof-value-flag' : ''}`}>{line.value}</span>
          </div>
        ))}
      </div>
      <div className="proof-total">
        <span className="proof-total-label">Total</span>
        <span className={`mono-num ${lineFlagged('Total') ? 'proof-value-flag' : ''}`}>
          {card.total_sen != null ? formatRM(card.total_sen) : '—'}
        </span>
      </div>
      {actions}
    </motion.div>
  )
}

function Connector({
  state,
  index,
  reduced,
}: {
  state: 'ok' | 'mismatch' | null
  index: number
  reduced: boolean
}) {
  if (!state) {
    return (
      <span className="connector-slot connector-missing" aria-hidden="true">
        <span className="connector-rail is-dashed" />
        <span className="connector-hollow" />
      </span>
    )
  }
  return (
    <span
      className={`connector-slot connector-slot-${state}`}
      role="img"
      aria-label={state === 'ok' ? 'Matches' : "Doesn't match"}
    >
      <motion.span
        className={`connector-rail is-${state}`}
        initial={reduced ? false : { scaleX: 0 }}
        animate={{ scaleX: 1 }}
        transition={reduced ? { duration: 0 } : { duration: 0.26, delay: 0.1 + index * 0.08, ease: EASE_EXPO }}
        aria-hidden="true"
      />
      <motion.span
        className={`connector connector-${state}`}
        initial={reduced ? false : { scale: 0.6, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        transition={reduced ? { duration: 0 } : { ...SPRING_SNAPPY, delay: 0.14 + index * 0.08 }}
      >
        <Icon name={state === 'ok' ? 'check' : 'x'} size={10} />
      </motion.span>
    </span>
  )
}

export function ProofDrawer({ detail: d, onClose, onChanged, onToast, onOpenAudit, onOpenApproval, onUpdated }: Props) {
  const [busy, setBusy] = useState<'credit' | 'accept' | 'edit' | 'adjust' | 'evidence' | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [accepting, setAccepting] = useState(false)
  const [reason, setReason] = useState('')
  const [evidence, setEvidence] = useState<EditableProofRole | null>(null)
  const evidenceTrigger = useRef<HTMLButtonElement>(null)

  const [editing, setEditing] = useState(false)
  const [counterparty, setCounterparty] = useState(d.counterparty_name ?? '')
  const [description, setDescription] = useState(d.description ?? '')
  const [category, setCategory] = useState(d.category ?? '')
  const [dueDate, setDueDate] = useState(d.due_date ?? '')
  const [amountRm, setAmountRm] = useState((d.amount_sen / 100).toFixed(2))
  const [txnDate, setTxnDate] = useState(d.date ?? '')
  const [direction, setDirection] = useState<'in' | 'out'>(d.direction)
  const [referenceNo, setReferenceNo] = useState(d.reference_no ?? '')
  const [editReason, setEditReason] = useState('')

  const [adjusting, setAdjusting] = useState(false)
  const [adjAmountRm, setAdjAmountRm] = useState('')
  const [adjKind, setAdjKind] = useState<'reduce' | 'increase'>('reduce')
  const [adjDate, setAdjDate] = useState(() => new Date().toISOString().slice(0, 10))
  const [adjRef, setAdjRef] = useState('')
  const [adjReason, setAdjReason] = useState('')
  const [adjFile, setAdjFile] = useState<File | null>(null)

  const reduced = Boolean(useReducedMotion())

  function openEditForm() {
    setCounterparty(d.counterparty_name ?? '')
    setDescription(d.description ?? '')
    setCategory(d.category ?? '')
    setDueDate(d.due_date ?? '')
    setAmountRm((d.amount_sen / 100).toFixed(2))
    setTxnDate(d.date ?? '')
    setDirection(d.direction)
    setReferenceNo(d.reference_no ?? '')
    setEditReason('')
    setError(null)
    setEvidence(null)
    setAdjusting(false)
    setEditing((v) => !v)
  }

  function openAdjustForm() {
    setAdjAmountRm('')
    setAdjKind('reduce')
    setAdjDate(new Date().toISOString().slice(0, 10))
    setAdjRef('')
    setAdjReason('')
    setAdjFile(null)
    setError(null)
    setEvidence(null)
    setEditing(false)
    setAdjusting((v) => !v)
  }

  const closeEvidence = useCallback(() => {
    setEvidence(null)
    window.requestAnimationFrame(() => evidenceTrigger.current?.focus())
  }, [])

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key !== 'Escape' || busy === 'evidence') return
      if (evidence) closeEvidence()
      else onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, closeEvidence, evidence, onClose])

  function editEvidence(role: EditableProofRole) {
    if (d.approval_status === 'rejected') return undefined
    return {
      open: evidence === role,
      disabled: busy !== null,
      onClick: (event: MouseEvent<HTMLButtonElement>) => {
        evidenceTrigger.current = event.currentTarget
        setEditing(false)
        setAdjusting(false)
        setAccepting(false)
        setError(null)
        setEvidence(evidence === role ? null : role)
      },
    }
  }

  async function saveEvidence(role: EditableProofRole, form: FormData) {
    setBusy('evidence')
    try {
      const { detail } = await saveTransactionProof(d.id, role, form)
      onUpdated(detail)
      closeEvidence()
      onToast(`${detail.cards[role].title} saved · ${detail.record_code}`)
      onChanged()
    } finally {
      setBusy(null)
    }
  }

  const credit = d.actions.credit_note
  const pendingId = credit.pending_approval_id
  const file = d.actions.open_file
  const price = d.variance?.rows.find((r) => r.field === 'Unit price')
  const varianceRows = d.variance?.rows ?? []
  const pillTone = PILL_TONE[d.pill.tone]
  const lockedHint = d.financial_locked
    ? 'Locked because this entry has supporting proof (receipt or bank line). Use "+ Adjust" to post a linked adjustment or credit note.'
    : undefined

  // Build the highlighted Delta Bridge comparing the disagreeing proof pair
  const v = d.variance
  const isQuoteMismatch = Boolean(
    v && d.cards.quotation.present && d.cards.invoice.present && d.connectors.quote_invoice === 'mismatch' && v.total_diff_sen !== 0,
  )
  const isBankMismatch = Boolean(
    v && !isQuoteMismatch && d.cards.invoice.present && d.cards.bank.present && d.connectors.invoice_bank === 'mismatch' && v.total_diff_sen !== 0,
  )
  const bridge =
    v && (isQuoteMismatch || isBankMismatch)
      ? {
          accepted: v.accepted,
          pair: isQuoteMismatch ? ('quote_invoice' as const) : ('invoice_bank' as const),
          leftLabel: isQuoteMismatch ? 'Quotation' : 'Invoice',
          leftRef: isQuoteMismatch ? d.cards.quotation.ref : d.cards.invoice.ref,
          leftTotal: isQuoteMismatch ? d.cards.quotation.total_sen : d.cards.invoice.total_sen,
          rightLabel: isQuoteMismatch ? 'Invoice' : 'Bank slip',
          rightRef: isQuoteMismatch ? d.cards.invoice.ref : d.cards.bank.ref,
          rightTotal: isQuoteMismatch ? d.cards.invoice.total_sen : d.cards.bank.total_sen,
          over: v.total_diff_sen > 0,
          diffAmount: formatRM(Math.abs(v.total_diff_sen), { whole: true }),
          pct: Math.abs(v.unit_price_variance_pct),
          unitLeft: isQuoteMismatch ? price?.quotation.text : null,
          unitRight: isQuoteMismatch ? price?.invoice.text : null,
        }
      : null

  async function askCreditNote() {
    setBusy('credit')
    setError(null)
    try {
      const res = await requestCreditNote(d.id)
      onUpdated(res.detail)
      onToast(`Credit note request queued in Approvals · ${d.record_code}`)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not queue the request')
    } finally {
      setBusy(null)
    }
  }

  async function accept() {
    setBusy('accept')
    setError(null)
    try {
      const res = await acceptPrice(d.id, reason.trim() || undefined)
      onUpdated(res.detail)
      setAccepting(false)
      setReason('')
      onToast(`New price accepted · ${d.record_code}`)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not accept the price')
    } finally {
      setBusy(null)
    }
  }

  async function saveEdit() {
    setBusy('edit')
    setError(null)
    try {
      const payload: TransactionEditPayload = {
        counterparty_name: counterparty.trim() || null,
        description: description.trim() || null,
        category: category.trim() || null,
        due_date: dueDate || null,
        reason: editReason.trim() || null,
      }
      if (!d.financial_locked) {
        const parsed = Number(amountRm)
        if (!Number.isFinite(parsed) || parsed <= 0) {
          setError('Enter a valid amount greater than RM 0.00')
          setBusy(null)
          return
        }
        payload.amount_sen = Math.round(parsed * 100)
        payload.date = txnDate || null
        payload.direction = direction
        payload.reference_no = referenceNo.trim() || null
      }
      const res = await updateTransaction(d.id, payload)
      onUpdated(res.detail)
      setEditing(false)
      setEditReason('')
      const count = Object.keys(res.changes).length
      onToast(count > 0 ? `Updated ${d.record_code}` : 'No changes to save')
      if (count > 0) onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update the entry')
    } finally {
      setBusy(null)
    }
  }

  async function submitAdjustment() {
    const parsed = Number(adjAmountRm)
    if (!Number.isFinite(parsed) || parsed <= 0) {
      setError('Enter an adjustment amount greater than RM 0.00')
      return
    }
    if (!adjReason.trim()) {
      setError('A reason is required when posting an adjustment')
      return
    }
    setBusy('adjust')
    setError(null)
    try {
      const form = new FormData()
      const adjDirection = adjKind === 'reduce' ? (d.direction === 'out' ? 'in' : 'out') : d.direction
      form.append('amount_sen', String(Math.round(parsed * 100)))
      form.append('direction', adjDirection)
      if (adjDate) form.append('date', adjDate)
      form.append('reason', adjReason.trim())
      if (adjRef.trim()) form.append('reference_no', adjRef.trim())
      if (adjFile) form.append('file', adjFile)

      const res = await postTransactionAdjustment(d.id, form)
      onUpdated(res.detail)
      setAdjusting(false)
      onToast(`Posted adjustment ${res.adjustment.record_code} · ${d.record_code}`)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not post adjustment')
    } finally {
      setBusy(null)
    }
  }

  return (
    <DrawerMotion className="drawer drawer-wide proof-drawer" ariaLabel={`Proof check: ${d.title}`}>
      <div className="drawer-body proof-body">
        <div className="proof-head">
          <div className="proof-head-top">
            <span className={`sa-pill sa-pill--compact sa-pill--${pillTone} proof-pill`}>
              <span className={`sa-dot sa-dot--sm proof-pill-dot tone-${d.pill.tone}`} aria-hidden="true" />
              {d.pill.label}
            </span>
            <div className="proof-head-actions">
              <button
                type="button"
                className={`btn-secondary btn-xs proof-edit-btn ${editing ? 'active' : ''}`}
                onClick={openEditForm}
                disabled={busy !== null}
              >
                <Icon name="pencil" size={12} /> {editing ? 'Close edit' : 'Edit'}
              </button>
              {d.type !== 'adjustment' && (
                <button
                  type="button"
                  className={`btn-secondary btn-xs proof-adjust-btn ${adjusting ? 'active' : ''}`}
                  onClick={openAdjustForm}
                  disabled={busy !== null}
                >
                  <Icon name="plus" size={12} /> Adjust
                </button>
              )}
              <button
                type="button"
                className="proof-code-link mono-id"
                onClick={() => onOpenAudit(d.record_code)}
                aria-label={`Open audit trail ${d.record_code}`}
                title="Audit trail"
              >
                {d.record_code}
                <Icon name="external" size={11} />
              </button>
              <button type="button" className="icon-btn proof-close" onClick={onClose} aria-label="Close proof check" disabled={busy === 'evidence'}>
                <Icon name="x" size={16} />
              </button>
            </div>
          </div>
          <h2>{d.title}</h2>
          <p className="proof-subtitle mono-num">
            {d.subtitle}
            {d.adjustments.length > 0 && (
              <> · Net <strong className="mono-num">{formatRM(d.net_amount_sen)}</strong></>
            )}
          </p>
          {d.adjusts_record_code && (
            <div className="proof-adj-banner">
              <Icon name="cornerDownRight" size={13} />
              <span>Linked adjustment for <strong className="mono-id">{d.adjusts_record_code}</strong></span>
            </div>
          )}
        </div>

        {editing && (
          <section className="proof-edit-card" aria-label="Edit ledger entry">
            <div className="proof-edit-head">
              <strong>Edit {d.record_code}</strong>
              {d.financial_locked && (
                <span className="proof-lock-badge">
                  <Icon name="lock" size={11} /> Proof-backed financials locked
                </span>
              )}
            </div>
            {d.financial_locked && (
              <p className="muted small proof-lock-note">
                This entry has supporting proof (receipt/document or bank line). Amount, date, direction, and reference are locked — use{' '}
                <button type="button" className="link-btn" onClick={openAdjustForm}>
                  Adjust
                </button>{' '}
                to post a linked credit note or adjustment.
              </p>
            )}
            <div className="proof-edit-grid">
              <label className="field-label">
                <span>Counterparty</span>
                <input
                  className="text-input"
                  value={counterparty}
                  onChange={(e) => setCounterparty(e.target.value)}
                  maxLength={200}
                />
              </label>
              <label className="field-label">
                <span>Category</span>
                <input
                  className="text-input"
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                  maxLength={80}
                />
              </label>
              <label className="field-label proof-edit-span2">
                <span>Description</span>
                <input
                  className="text-input"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  maxLength={500}
                />
              </label>
              <label className="field-label" title={lockedHint}>
                <span>
                  Amount (RM){' '}
                  {d.financial_locked && <Icon name="lock" size={11} className="proof-field-lock" />}
                </span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="text-input mono-num"
                  value={amountRm}
                  disabled={d.financial_locked}
                  title={lockedHint}
                  onChange={(e) => setAmountRm(e.target.value)}
                />
              </label>
              <label className="field-label" title={lockedHint}>
                <span>Direction</span>
                <select
                  className="text-input"
                  value={direction}
                  disabled={d.financial_locked}
                  title={lockedHint}
                  onChange={(e) => setDirection(e.target.value as 'in' | 'out')}
                >
                  <option value="out">Money out</option>
                  <option value="in">Money in</option>
                </select>
              </label>
              <label className="field-label" title={lockedHint}>
                <span>Date</span>
                <input
                  type="date"
                  className="text-input mono-num"
                  value={txnDate}
                  disabled={d.financial_locked}
                  title={lockedHint}
                  onChange={(e) => setTxnDate(e.target.value)}
                />
              </label>
              <label className="field-label" title={lockedHint}>
                <span>Reference no.</span>
                <input
                  className="text-input mono-id"
                  value={referenceNo}
                  disabled={d.financial_locked}
                  title={lockedHint}
                  onChange={(e) => setReferenceNo(e.target.value)}
                  maxLength={80}
                />
              </label>
              <label className="field-label">
                <span>Due date</span>
                <input
                  type="date"
                  className="text-input mono-num"
                  value={dueDate}
                  onChange={(e) => setDueDate(e.target.value)}
                />
              </label>
              <label className="field-label">
                <span>Audit note (optional)</span>
                <input
                  className="text-input"
                  placeholder="Why was this edited?"
                  value={editReason}
                  onChange={(e) => setEditReason(e.target.value)}
                  maxLength={500}
                />
              </label>
            </div>
            <div className="confirm-actions">
              <button type="button" className="btn-secondary" onClick={() => setEditing(false)} disabled={busy !== null}>
                Cancel
              </button>
              <button type="button" className="btn-primary" onClick={() => void saveEdit()} disabled={busy !== null}>
                {busy === 'edit' ? 'Saving…' : 'Save changes'}
              </button>
            </div>
          </section>
        )}

        {adjusting && (
          <section className="proof-edit-card proof-adjust-card" aria-label="Post linked adjustment">
            <div className="proof-edit-head">
              <strong>Post adjustment / credit note for {d.record_code}</strong>
            </div>
            <p className="muted small proof-lock-note">
              Creates a linked adjustment entry so {d.record_code} stays intact in the audit trail.
            </p>
            <div className="proof-edit-grid">
              <label className="field-label">
                <span>Adjustment amount (RM)</span>
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  className="text-input mono-num"
                  placeholder="0.00"
                  value={adjAmountRm}
                  onChange={(e) => setAdjAmountRm(e.target.value)}
                />
              </label>
              <label className="field-label">
                <span>Effect</span>
                <select
                  className="text-input"
                  value={adjKind}
                  onChange={(e) => setAdjKind(e.target.value as 'reduce' | 'increase')}
                >
                  <option value="reduce">Credit / reduce {d.record_code}</option>
                  <option value="increase">Debit / increase {d.record_code}</option>
                </select>
              </label>
              <label className="field-label">
                <span>Adjustment date</span>
                <input
                  type="date"
                  className="text-input mono-num"
                  value={adjDate}
                  onChange={(e) => setAdjDate(e.target.value)}
                />
              </label>
              <label className="field-label">
                <span>Credit note / ref no.</span>
                <input
                  className="text-input mono-id"
                  placeholder="e.g. CN-104"
                  value={adjRef}
                  onChange={(e) => setAdjRef(e.target.value)}
                  maxLength={80}
                />
              </label>
              <label className="field-label proof-edit-span2">
                <span>Reason (required)</span>
                <input
                  className="text-input"
                  placeholder="e.g. Supplier credit note for short-delivered items"
                  value={adjReason}
                  onChange={(e) => setAdjReason(e.target.value)}
                  maxLength={500}
                />
              </label>
              <label className="field-label proof-edit-span2">
                <span>Supporting credit note / receipt (optional)</span>
                <input
                  type="file"
                  accept=".pdf,image/jpeg,image/png,image/webp"
                  onChange={(e) => setAdjFile(e.target.files?.[0] ?? null)}
                />
              </label>
            </div>
            <div className="confirm-actions">
              <button type="button" className="btn-secondary" onClick={() => setAdjusting(false)} disabled={busy !== null}>
                Cancel
              </button>
              <button type="button" className="btn-primary" onClick={() => void submitAdjustment()} disabled={busy !== null}>
                {busy === 'adjust' ? 'Posting…' : 'Post adjustment'}
              </button>
            </div>
          </section>
        )}

        <div className="proof-section">
          <div className="proof-label">3-way proof check</div>
          <ProofMatchStrip cards={[d.cards.quotation, d.cards.invoice, d.cards.bank]} tone={d.pill.tone} />
          <div className="proof-cards">
            <ProofCardView card={d.cards.quotation} variance={varianceRows} index={0} reduced={reduced} edit={editEvidence('quotation')} />
            <Connector state={d.connectors.quote_invoice} index={0} reduced={reduced} />
            <ProofCardView card={d.cards.invoice} variance={varianceRows} index={1} reduced={reduced} edit={editEvidence('invoice')} />
            <Connector state={d.connectors.invoice_bank} index={1} reduced={reduced} />
            <ProofCardView card={d.cards.bank} variance={varianceRows} index={2} reduced={reduced} />
          </div>
          {evidence && (
            <ProofEvidenceForm
              key={evidence}
              card={d.cards[evidence]}
              saving={busy === 'evidence'}
              onSave={(form) => saveEvidence(evidence, form)}
              onCancel={closeEvidence}
            />
          )}

          {bridge && (
            <motion.div
              className={`proof-bridge ${bridge.accepted ? 'is-accepted' : 'is-mismatch'} pair-${bridge.pair}`}
              role="status"
              initial={reduced ? false : { opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={reduced ? { duration: 0 } : { duration: 0.26, delay: 0.16, ease: EASE_EXPO }}
            >
              <div className="proof-bridge-span">
                <div className="proof-bridge-node">
                  <span className="proof-bridge-k">{bridge.leftLabel}</span>
                  <strong className="mono-num">{bridge.leftTotal != null ? formatRM(bridge.leftTotal) : '—'}</strong>
                </div>

                <div className="proof-bridge-mid">
                  <motion.span
                    className="proof-bridge-rail"
                    initial={reduced ? false : { scaleX: 0 }}
                    animate={{ scaleX: 1 }}
                    transition={reduced ? { duration: 0 } : { duration: 0.34, delay: 0.2, ease: EASE_EXPO }}
                    aria-hidden="true"
                  />
                  <motion.span
                    className="proof-bridge-pill mono-num"
                    initial={reduced ? false : { scale: 0.85, opacity: 0 }}
                    animate={{ scale: 1, opacity: 1 }}
                    transition={reduced ? { duration: 0 } : { ...SPRING_SNAPPY, delay: 0.24 }}
                  >
                    {bridge.pct > 0 && (
                      <>
                        <span>
                          {bridge.over ? '+' : '−'}
                          {bridge.pct.toLocaleString('en-MY', { maximumFractionDigits: 1 })}%
                        </span>
                        <span className="proof-bridge-sep" aria-hidden="true">/</span>
                      </>
                    )}
                    <span>
                      {bridge.over ? '+' : '−'}
                      {bridge.diffAmount}
                    </span>
                  </motion.span>
                </div>

                <div className="proof-bridge-node is-right">
                  <span className="proof-bridge-k">{bridge.rightLabel}</span>
                  <strong className="mono-num">{bridge.rightTotal != null ? formatRM(bridge.rightTotal) : '—'}</strong>
                </div>
              </div>

              <div className="proof-bridge-foot">
                {bridge.accepted ? (
                  <span className="proof-bridge-detail">
                    <Icon name="check" size={12} /> Price difference accepted and logged to audit trail
                  </span>
                ) : (
                  <span className="proof-bridge-detail">
                    {bridge.unitLeft && bridge.unitRight && bridge.unitLeft !== '—' && bridge.unitRight !== '—' ? (
                      <>
                        Unit price shifted <span className="mono-num">{bridge.unitLeft}</span> →{' '}
                        <strong className="mono-num">{bridge.unitRight}</strong>
                      </>
                    ) : (
                      <>
                        {bridge.rightLabel} is <strong className="mono-num">{bridge.diffAmount}</strong> {bridge.over ? 'above' : 'below'}{' '}
                        {bridge.leftLabel.toLowerCase()}
                      </>
                    )}
                  </span>
                )}
              </div>
            </motion.div>
          )}
        </div>

        {d.variance && (
          <table className="variance-table">
            <thead>
              <tr>
                <th>Field</th>
                <th>Quotation</th>
                <th>Invoice</th>
                <th>Bank</th>
              </tr>
            </thead>
            <tbody>
              {d.variance.rows.map((row) => (
                <tr key={row.field} className={row.flagged ? 'flagged' : ''}>
                  <td>{row.field}</td>
                  {(['quotation', 'invoice', 'bank'] as const).map((col) => (
                    <td key={col} className={`${row.field !== 'Quantity' ? 'mono-num' : ''} ${row[col].flag ? 'cell-flag' : ''}`}>
                      {row[col].text}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <section className="note-card proof-note">
          <div className="note-title">Note from let jer</div>
          {d.variance?.unit_price_comparison && <p className="mono-num"><strong>{d.variance?.unit_price_comparison}</strong></p>}
          <p>{d.note}</p>
          <SourcePills sources={citedSources(d.knowledge_used)} />
        </section>

        {d.adjustments.length > 0 && (
          <section className="proof-adjustments" aria-label="Linked adjustments">
            <div className="proof-adjustments-head">
              <span className="proof-label">Linked adjustments ({d.adjustments.length})</span>
              <span className="proof-net-total mono-num">
                Net total: <strong>{formatRM(d.net_amount_sen)}</strong>
              </span>
            </div>
            <div className="proof-adjustments-list">
              {d.adjustments.map((adj) => {
                const reduces = adj.direction !== d.direction
                return (
                  <div key={adj.id} className="proof-adj-row">
                    <div className="proof-adj-main">
                      <div className="proof-adj-top">
                        <span className="mono-id proof-adj-code">{adj.record_code}</span>
                        {adj.reference_no && <span className="mono-id muted small">· {adj.reference_no}</span>}
                        {adj.date && <span className="muted small">· {formatDate(adj.date)}</span>}
                      </div>
                      <div className="proof-adj-desc">{adj.description ?? 'Adjustment'}</div>
                    </div>
                    <div className="proof-adj-right">
                      <span className={`mono-num ${reduces ? 'amount-in' : ''}`}>
                        {reduces ? '−' : '+'}
                        {formatRM(adj.amount_sen).replace(/^RM\s/, 'RM ')}
                      </span>
                      {adj.document?.url && (
                        <a className="link-btn small" href={adj.document.url} target="_blank" rel="noreferrer">
                          Artifact
                        </a>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          </section>
        )}

        {d.missing_receipt && (
          <section className="doc-card missing-card">
            <Icon name="alert" size={15} />
            <span>
              Upload or forward the receipt (<strong>+ Add something</strong>) and the Auditor will match it to this
              payment automatically.
            </span>
          </section>
        )}

        {pendingId && (
          <section className="queued-card" role="status">
            <Icon name="check" size={15} />
            <span>
              A credit note request for <strong className="mono-num">{formatRM(credit.amount_sen || 0, { whole: true })}</strong> is
              waiting in Approvals. Nothing is sent until you approve it.{' '}
              <button type="button" className="link-btn" onClick={() => onOpenApproval(pendingId)}>
                Review draft
              </button>
            </span>
          </section>
        )}

        {accepting && (
          <section className="confirm-card">
            <div className="section-label">
              Accept {price?.invoice.text ? <span className="mono-num">{price.invoice.text}</span> : 'the new price'}?
            </div>
            <p className="muted small">
              {d.actions.accept_price.approves_held_entry
                ? 'This approves the held invoice and withdraws any pending credit note request.'
                : 'This records your acceptance of the price difference and withdraws any pending credit note request.'}
            </p>
            <input
              className="text-input"
              placeholder="Reason (optional), e.g. chicken prices went up"
              value={reason}
              maxLength={500}
              onChange={(e) => setReason(e.target.value)}
              aria-label="Reason for accepting the new price"
            />
            <div className="confirm-actions">
              <button type="button" className="btn-secondary" onClick={() => setAccepting(false)} disabled={busy !== null}>
                Cancel
              </button>
              <button type="button" className="btn-primary" onClick={() => void accept()} disabled={busy !== null}>
                {busy === 'accept' ? 'Saving…' : 'Yes, accept it'}
              </button>
            </div>
          </section>
        )}

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </div>

      <div className="drawer-footer proof-footer">
        {pendingId ? (
          <button type="button" className="btn-dark" onClick={() => onOpenApproval(pendingId)}>
            Credit note queued · Review
          </button>
        ) : (
          <button
            type="button"
            className="btn-dark"
            disabled={!credit.available || busy !== null}
            onClick={() => void askCreditNote()}
            title={credit.available ? undefined : 'No overcharge to claim on this entry'}
          >
            {busy === 'credit'
              ? 'Queuing…'
              : credit.amount_sen > 0
                ? `Ask for ${formatRM(credit.amount_sen, { whole: true })} credit note`
                : 'Ask for credit note'}
          </button>
        )}
        <button
          type="button"
          className="btn-secondary"
          disabled={!d.actions.accept_price.available || busy !== null}
          onClick={() => {
            setEvidence(null)
            setAccepting(true)
          }}
          title={d.actions.accept_price.available ? undefined : 'There is no price difference to accept'}
        >
          Accept new price
        </button>
        {file?.url ? (
          <a className="btn-secondary" href={file.url} target="_blank" rel="noreferrer">
            Open file
          </a>
        ) : (
          <button type="button" className="btn-secondary" disabled>
            Open file
          </button>
        )}
      </div>
    </DrawerMotion>
  )
}
