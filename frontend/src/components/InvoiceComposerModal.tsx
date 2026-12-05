import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import {
  createInvoice,
  fetchInvoiceCustomers,
  fetchInvoiceTemplate,
  formatRM,
  updateInvoice,
  type InvoiceCustomerSuggestion,
  type InvoiceRecord,
  type InvoiceTemplate,
} from '../api/client.ts'
import { Icon } from './Icon.tsx'
import { invoiceTotals, rmToSen } from '../api/invoiceAmounts.ts'

interface LineRow {
  key: string
  description: string
  qty: string
  unitPriceRm: string
}

interface Props {
  initialDraft?: InvoiceRecord | null
  onClose: () => void
  onSaved: (invoice: InvoiceRecord, preview: boolean) => void
  onToast: (message: string) => void
}

function addDaysIso(baseIso: string, days: number): string {
  const dt = new Date(`${baseIso}T00:00:00`)
  dt.setDate(dt.getDate() + Math.max(0, days))
  const y = dt.getFullYear()
  const m = String(dt.getMonth() + 1).padStart(2, '0')
  const d = String(dt.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function todayIso(): string {
  const dt = new Date()
  const y = dt.getFullYear()
  const m = String(dt.getMonth() + 1).padStart(2, '0')
  const d = String(dt.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function senToRmInput(sen: number): string {
  return (sen / 100).toFixed(2)
}

export function InvoiceComposerModal({ initialDraft, onClose, onSaved, onToast }: Props) {
  const [tpl, setTpl] = useState<InvoiceTemplate | null>(null)
  const [customers, setCustomers] = useState<InvoiceCustomerSuggestion[]>([])
  const dialogRef = useRef<HTMLDialogElement>(null)
  const customerRef = useRef<HTMLInputElement>(null)

  const draftId = initialDraft?.id
  const [invoiceNumber, setInvoiceNumber] = useState(initialDraft?.invoice_number ?? '')
  const [customerName, setCustomerName] = useState(initialDraft?.customer_name ?? '')
  const [customerEmail, setCustomerEmail] = useState(initialDraft?.customer_email ?? '')
  const [customerAddress, setCustomerAddress] = useState(initialDraft?.customer_address ?? '')
  const [issueDate, setIssueDate] = useState(initialDraft?.issue_date ?? todayIso())
  const [dueDate, setDueDate] = useState(initialDraft?.due_date ?? addDaysIso(todayIso(), 14))
  const [sstPct, setSstPct] = useState(String(initialDraft?.sst_pct ?? 0))
  const [discountRm, setDiscountRm] = useState(initialDraft?.discount_sen ? senToRmInput(initialDraft.discount_sen) : '')
  const [notes, setNotes] = useState(initialDraft?.notes ?? '')
  const [lines, setLines] = useState<LineRow[]>(() =>
    initialDraft?.line_items?.length
      ? initialDraft.line_items.map((item, idx) => ({
          key: `row-${idx}`,
          description: item.description,
          qty: String(item.qty),
          unitPriceRm: senToRmInput(item.unit_price_sen),
        }))
      : [{ key: 'row-0', description: '', qty: '1', unitPriceRm: '' }],
  )

  const [busy, setBusy] = useState<'draft' | 'preview' | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const dialog = dialogRef.current
    dialog?.showModal()
    customerRef.current?.focus()
    return () => dialog?.close()
  }, [])

  useEffect(() => {
    let cancelled = false
    Promise.all([fetchInvoiceTemplate(), fetchInvoiceCustomers()])
      .then(([template, custRes]) => {
        if (cancelled) return
        setTpl(template)
        setCustomers(custRes.customers)
        if (!initialDraft) {
          setInvoiceNumber(template.next_invoice_number)
          setDueDate(addDaysIso(todayIso(), template.default_terms_days))
          setSstPct(String(template.default_sst_pct))
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load invoice template')
      })
    return () => {
      cancelled = true
    }
  }, [initialDraft])

  const totals = useMemo(() => {
    const amounts = invoiceTotals(lines.map((line) => ({
      qty: line.description.trim() ? Number(line.qty) : 0,
      unit_price_sen: rmToSen(line.unitPriceRm),
    })), rmToSen(discountRm), Number(sstPct))
    const computedLines = lines.map((line, index) => ({ ...line, lineTotal: amounts.lineTotals[index] }))
    return { ...amounts, computedLines }
  }, [lines, discountRm, sstPct])

  function updateLine(key: string, patch: Partial<LineRow>) {
    setLines((prev) => prev.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  }

  function addLine() {
    setLines((prev) => [...prev, { key: `row-${Date.now()}-${prev.length}`, description: '', qty: '1', unitPriceRm: '' }])
  }

  function removeLine(key: string) {
    setLines((prev) => (prev.length > 1 ? prev.filter((r) => r.key !== key) : prev))
  }

  function buildPayload() {
    const cleanItems = lines
      .filter((l) => l.description.trim().length > 0)
      .map((l) => ({
        description: l.description.trim(),
        qty: Number(l.qty),
        unit_price_sen: rmToSen(l.unitPriceRm),
      }))
    if (!customerName.trim()) throw new Error('Customer name is required.')
    if (!customerEmail.trim() || !customerEmail.includes('@')) throw new Error('A valid customer email is required.')
    if (cleanItems.length === 0) throw new Error('Add at least one line item with a description.')
    return {
      customer_name: customerName.trim(),
      customer_email: customerEmail.trim(),
      customer_address: customerAddress.trim() || undefined,
      issue_date: issueDate,
      due_date: dueDate,
      line_items: cleanItems,
      discount_sen: totals.disc,
      sst_pct: totals.pct,
      notes: notes.trim() || undefined,
    }
  }

  async function persistDraft(): Promise<InvoiceRecord> {
    const payload = buildPayload()
    if (draftId != null) {
      const res = await updateInvoice(draftId, payload)
      return res.invoice
    }
    return (await createInvoice(payload)).invoice
  }

  async function handleSaveDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const submitter = event.nativeEvent instanceof SubmitEvent ? event.nativeEvent.submitter : null
    const preview = submitter instanceof HTMLButtonElement && submitter.value === 'preview'
    setBusy(preview ? 'preview' : 'draft')
    setError(null)
    try {
      const inv = await persistDraft()
      onSaved(inv, preview)
      onToast(`Saved draft ${inv.invoice_number} (${formatRM(inv.total_sen)})`)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save draft')
    } finally {
      setBusy(null)
    }
  }

  const composerContent = (
    <>
      <div className="inv-modal-head">
        <div>
          <div className="inv-modal-eyebrow">
            <span className="mono-id inv-num-chip">{invoiceNumber || 'INV-…'}</span>
            {tpl && <span className="muted small">{tpl.layout_style} template</span>}
          </div>
          <h2 className="inv-modal-title" id="invoice-composer-title">
            {draftId ? `Edit ${invoiceNumber}` : 'New customer invoice'}
          </h2>
        </div>
        <button
          type="button"
          className="icon-btn"
          aria-label="Close invoice composer"
          onClick={onClose}
        >
          <Icon name="x" size={16} />
        </button>
      </div>

      <form className="inv-modal-body" onSubmit={(event) => void handleSaveDraft(event)}>
          {error && <div className="banner banner-danger">{error}</div>}

          <div className="inv-grid-2">
            <div className="inv-field">
              <label htmlFor="inv-cust-name">Customer</label>
              <input
                id="inv-cust-name"
                ref={customerRef}
                className="text-input"
                placeholder="e.g. Kedai Maju"
                value={customerName}
                list="invoice-customer-suggestions"
                onChange={(e) => {
                  setCustomerName(e.target.value)
                  const customer = customers.find(({ name }) => name === e.target.value)
                  if (customer) {
                    setCustomerEmail(customer.email)
                    setCustomerAddress(customer.address ?? '')
                  }
                }}
                required
              />
              <datalist id="invoice-customer-suggestions">
                {customers.map(({ name, email }) => <option key={name} value={name} label={email} />)}
              </datalist>
            </div>

            <div className="inv-field">
              <label htmlFor="inv-cust-email">Customer email</label>
              <input
                id="inv-cust-email"
                type="email"
                className="text-input"
                placeholder="ali@kedaimaju.my"
                value={customerEmail}
                onChange={(e) => setCustomerEmail(e.target.value)}
                required
              />
            </div>
          </div>

          <div className="inv-grid-3">
            <div className="inv-field">
              <label htmlFor="inv-issue-date">Issue date</label>
              <input
                id="inv-issue-date"
                type="date"
                className="text-input"
                value={issueDate}
                onChange={(e) => setIssueDate(e.target.value)}
              />
            </div>
            <div className="inv-field">
              <label htmlFor="inv-due-date">Due date</label>
              <input
                id="inv-due-date"
                type="date"
                className="text-input"
                value={dueDate}
                onChange={(e) => setDueDate(e.target.value)}
              />
            </div>
            <div className="inv-field">
              <label htmlFor="inv-cust-addr">Billing address (optional)</label>
              <input
                id="inv-cust-addr"
                className="text-input"
                placeholder="Street, city, postcode"
                value={customerAddress}
                onChange={(e) => setCustomerAddress(e.target.value)}
              />
            </div>
          </div>

          <div className="inv-lines-section">
            <div className="inv-lines-head">
              <strong>Line items</strong>
              <button type="button" className="btn-secondary btn-sm" onClick={addLine}>
                <Icon name="plus" size={13} /> Add item
              </button>
            </div>
            <div className="inv-lines-table">
              <div className="inv-lines-cols muted small">
                <span>Description</span>
                <span className="right">Qty</span>
                <span className="right">Unit (RM)</span>
                <span className="right">Amount</span>
                <span />
              </div>
              {totals.computedLines.map((row) => (
                <div key={row.key} className="inv-line-row">
                  <input
                    className="text-input"
                    aria-label="Item description"
                    placeholder="e.g. House Blend Arabica 1kg"
                    value={row.description}
                    onChange={(e) => updateLine(row.key, { description: e.target.value })}
                    required
                  />
                  <input
                    className="text-input mono-num inv-num-input"
                    type="number"
                    aria-label="Quantity"
                    min="0.01"
                    step="any"
                    required
                    value={row.qty}
                    onChange={(e) => updateLine(row.key, { qty: e.target.value })}
                  />
                  <input
                    className="text-input mono-num inv-num-input"
                    type="number"
                    min="0"
                    aria-label="Unit price in RM"
                    step="0.01"
                    placeholder="0.00"
                    value={row.unitPriceRm}
                    onChange={(e) => updateLine(row.key, { unitPriceRm: e.target.value })}
                  />
                  <span className="mono-num inv-line-total">{formatRM(row.lineTotal)}</span>
                  <button
                    type="button"
                    className="icon-btn"
                    title="Remove item"
                    disabled={lines.length === 1}
                    onClick={() => removeLine(row.key)}
                  >
                    <Icon name="x" size={14} />
                  </button>
                </div>
              ))}
            </div>

            <div className="inv-totals-row">
              <div className="inv-totals-opts">
                <div className="inv-field">
                  <label htmlFor="inv-discount">Discount (RM)</label>
                  <input
                    id="inv-discount"
                    className="text-input mono-num"
                    type="number"
                    min="0"
                    step="0.01"
                    placeholder="0.00"
                    value={discountRm}
                    onChange={(e) => setDiscountRm(e.target.value)}
                  />
                </div>
                <div className="inv-field">
                  <label htmlFor="inv-sst">SST %</label>
                  <input
                    id="inv-sst"
                    className="text-input mono-num"
                    type="number"
                    min="0"
                    max="100"
                    value={sstPct}
                    onChange={(e) => setSstPct(e.target.value)}
                  />
                </div>
              </div>
              <div className="inv-totals-summary">
                <div className="inv-tot-line">
                  <span className="muted">Subtotal</span>
                  <span className="mono-num">{formatRM(totals.subtotal)}</span>
                </div>
                {totals.disc > 0 && (
                  <div className="inv-tot-line">
                    <span className="muted">Discount</span>
                    <span className="mono-num">-{formatRM(totals.disc)}</span>
                  </div>
                )}
                {totals.pct > 0 && (
                  <div className="inv-tot-line">
                    <span className="muted">SST ({totals.pct}%)</span>
                    <span className="mono-num">{formatRM(totals.sstSen)}</span>
                  </div>
                )}
                <div className="inv-tot-line inv-tot-grand">
                  <strong>Total</strong>
                  <strong className="mono-num">{formatRM(totals.totalSen)}</strong>
                </div>
              </div>
            </div>
          </div>

          <div className="inv-notes">
            <div className="inv-field">
              <label htmlFor="inv-notes">Invoice notes (optional)</label>
              <input
                id="inv-notes"
                className="text-input"
                placeholder="e.g. Delivery ref DO-410"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>
          </div>

          <div className="inv-modal-foot">
            <button type="submit" value="preview" className="btn-secondary" disabled={busy !== null}>
              <Icon name="eye" size={14} /> {busy === 'preview' ? 'Saving…' : 'Save & preview'}
            </button>
            <div className="spacer" />
            <button type="submit" className="btn-primary" disabled={busy !== null}>
              {busy === 'draft' ? 'Saving…' : 'Save draft'}
            </button>
          </div>
      </form>
    </>
  )

  return (
    <dialog
      ref={dialogRef}
      className="modal-card inv-modal"
      aria-labelledby="invoice-composer-title"
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) onClose()
      }}
    >
      {composerContent}
    </dialog>
  )
}
