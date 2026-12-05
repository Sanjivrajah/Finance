import { useEffect, useMemo, useState, type FormEvent } from 'react'
import {
  createInvoice,
  fetchInvoiceCustomers,
  fetchInvoiceTemplate,
  formatRM,
  invoicePdfUrl,
  sendInvoice,
  updateInvoice,
  type InvoiceCustomerSuggestion,
  type InvoiceRecord,
  type InvoiceTemplate,
} from '../api/liveInvoices.ts'
import { Icon } from './Icon.tsx'
import type { PendingSend } from './UndoToast.tsx'

interface LineRow {
  key: string
  description: string
  qty: string
  unitPriceRm: string
}

interface Props {
  initialDraft?: InvoiceRecord | null
  embedded?: boolean
  onClose: () => void
  onSaved: (invoice: InvoiceRecord) => void
  onScheduled: (pending: PendingSend) => void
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

function rmToSen(raw: string): number {
  const cleaned = raw.replace(/[^0-9.]/g, '')
  if (!cleaned) return 0
  const val = Number.parseFloat(cleaned)
  if (!Number.isFinite(val) || val < 0) return 0
  return Math.round(val * 100)
}

function senToRmInput(sen: number): string {
  return (sen / 100).toFixed(2)
}

function emailCopy(company: string, num: string, customer: string, totalSen: number, due: string) {
  const amount = formatRM(totalSen)
  return {
    subject: `Invoice ${num} from ${company} (${amount})`,
    body: `Hi ${customer},\n\n` +
      `Please find attached invoice ${num} for ${amount}, due on ${due}.\n\n` +
      `You can pay via bank transfer or scan the DuitNow QR code attached in the invoice.\n\n` +
      `Thank you for your business,\n${company}`,
  }
}

export function InvoiceComposerModal({ initialDraft, embedded = false, onClose, onSaved, onScheduled, onToast }: Props) {
  const [tpl, setTpl] = useState<InvoiceTemplate | null>(null)
  const [customers, setCustomers] = useState<InvoiceCustomerSuggestion[]>([])
  const [showSuggestions, setShowSuggestions] = useState(false)

  const [draftId, setDraftId] = useState<number | null>(initialDraft?.id ?? null)
  const [invoiceNumber, setInvoiceNumber] = useState(initialDraft?.invoice_number ?? '')
  const [customerName, setCustomerName] = useState(initialDraft?.customer_name ?? '')
  const [customerEmail, setCustomerEmail] = useState(initialDraft?.customer_email ?? '')
  const [customerAddress, setCustomerAddress] = useState(initialDraft?.customer_address ?? '')
  const [issueDate, setIssueDate] = useState(initialDraft?.issue_date ?? todayIso())
  const [dueDate, setDueDate] = useState(initialDraft?.due_date ?? addDaysIso(todayIso(), 14))
  const [sstPct, setSstPct] = useState(String(initialDraft?.sst_pct ?? 0))
  const [discountRm, setDiscountRm] = useState(initialDraft?.discount_sen ? senToRmInput(initialDraft.discount_sen) : '')
  const [notes, setNotes] = useState(initialDraft?.notes ?? '')
  const [emailSubject, setEmailSubject] = useState<string>()
  const [emailBody, setEmailBody] = useState<string>()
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

  const [busy, setBusy] = useState<'draft' | 'send' | 'pdf' | null>(null)
  const [error, setError] = useState<string | null>(null)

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
    const computedLines = lines.map((line) => {
      const qtyNum = Number.parseFloat(line.qty)
      const q = Number.isFinite(qtyNum) && qtyNum > 0 ? qtyNum : 0
      const unitSen = rmToSen(line.unitPriceRm)
      const lineTotal = Math.round(q * unitSen)
      return { ...line, unitSen, lineTotal }
    })
    const subtotal = computedLines.reduce((acc, row) => acc + row.lineTotal, 0)
    const disc = Math.min(rmToSen(discountRm), subtotal)
    const taxable = Math.max(0, subtotal - disc)
    const pct = Math.max(0, Math.min(100, Number.parseInt(sstPct || '0', 10) || 0))
    const sstSen = Math.round((taxable * pct) / 100)
    const totalSen = taxable + sstSen
    return { computedLines, subtotal, disc, pct, sstSen, totalSen }
  }, [lines, discountRm, sstPct])

  const filteredCustomers = useMemo(() => {
    const q = customerName.trim().toLowerCase()
    if (!q) return customers.slice(0, 6)
    return customers
      .filter((c) => c.name.toLowerCase().includes(q) || c.email.toLowerCase().includes(q))
      .slice(0, 6)
  }, [customers, customerName])

  const company = tpl?.company_name || 'Kopi & Co Sdn Bhd'
  const generated = emailCopy(company, invoiceNumber || tpl?.next_invoice_number || 'INV',
    customerName.trim() || 'there', totals.totalSen, dueDate)
  // Only regenerate saved copy that exactly matches the original invoice defaults.
  const original = initialDraft && emailCopy(company, initialDraft.invoice_number, initialDraft.customer_name,
    initialDraft.total_sen, initialDraft.due_date)
  const savedSubject = initialDraft?.email_subject
  const savedBody = initialDraft?.email_body
  // Drafts prepared by Voice CFO use the PDF's human-readable date in the same email.
  const formattedDue = initialDraft && new Intl.DateTimeFormat('en-GB', {
    day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
  }).format(new Date(initialDraft.due_date + 'T00:00:00Z'))
  const serverBody = initialDraft && formattedDue && emailCopy(company, initialDraft.invoice_number,
    initialDraft.customer_name, initialDraft.total_sen, formattedDue).body
  const effectiveSubject = emailSubject ?? (savedSubject && savedSubject !== original?.subject ? savedSubject : generated.subject)
  const effectiveBody = emailBody ?? (savedBody && savedBody !== original?.body && savedBody !== serverBody ? savedBody : generated.body)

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
        qty: Number.parseFloat(l.qty) || 1,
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
      email_subject: effectiveSubject.trim(),
      email_body: effectiveBody.trim(),
    }
  }

  async function persistDraft(): Promise<InvoiceRecord> {
    const payload = buildPayload()
    if (draftId != null) {
      const res = await updateInvoice(draftId, payload)
      return res.invoice
    }
    const res = await createInvoice(payload)
    setDraftId(res.invoice.id)
    setInvoiceNumber(res.invoice.invoice_number)
    return res.invoice
  }

  async function handleSaveDraft() {
    setBusy('draft')
    setError(null)
    try {
      const inv = await persistDraft()
      onSaved(inv)
      onToast(`Saved draft ${inv.invoice_number} (${formatRM(inv.total_sen)})`)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save draft')
    } finally {
      setBusy(null)
    }
  }

  async function handlePreviewPdf() {
    setBusy('pdf')
    setError(null)
    try {
      const inv = await persistDraft()
      onSaved(inv)
      window.open(invoicePdfUrl(inv.id), '_blank', 'noopener,noreferrer')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not generate PDF preview')
    } finally {
      setBusy(null)
    }
  }

  async function handleSend(e: FormEvent) {
    e.preventDefault()
    setBusy('send')
    setError(null)
    try {
      const inv = await persistDraft()
      const res = await sendInvoice(inv.id, {
        email_subject: effectiveSubject.trim(),
        email_body: effectiveBody.trim(),
      })
      onSaved(res.invoice)
      onScheduled({
        ids: [res.invoice.id],
        kind: 'invoice',
        message: `Sending ${res.invoice.invoice_number} to ${res.invoice.customer_name} (${formatRM(res.invoice.total_sen)})`,
        deadline: Date.now() + res.undo_seconds * 1000,
        channel: 'email',
      })
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not schedule invoice email')
    } finally {
      setBusy(null)
    }
  }

  const composerContent = (
    <>
      <div className={embedded ? 'inbox-compose-head' : 'inv-modal-head'}>
        <div>
          <div className="inv-modal-eyebrow">
            <span className="mono-id inv-num-chip">{invoiceNumber || 'INV-…'}</span>
            {tpl && <span className="muted small">{tpl.layout_style} template</span>}
          </div>
          <h2 className={embedded ? 'inbox-detail-title' : 'inv-modal-title'}>
            {draftId ? `Edit ${invoiceNumber}` : 'New customer invoice'}
          </h2>
          {embedded && (
            <p className="muted small">
              Pre-filled from your Invoice Design template — preview the PDF or send with 8s Undo.
            </p>
          )}
        </div>
        <button
          type="button"
          className={embedded ? 'fu-drawer-close' : 'icon-btn'}
          aria-label="Close invoice composer"
          onClick={onClose}
        >
          <Icon name="x" size={16} />
        </button>
      </div>

      <form className={embedded ? 'inv-embedded-body' : 'inv-modal-body'} onSubmit={(e) => void handleSend(e)}>
          {error && <div className="banner banner-danger">{error}</div>}

          <div className="inv-grid-2">
            <div className="inv-field inv-autocomplete">
              <label htmlFor="inv-cust-name">Customer</label>
              <input
                id="inv-cust-name"
                className="text-input"
                placeholder="e.g. Kedai Maju"
                value={customerName}
                onFocus={() => setShowSuggestions(true)}
                onBlur={() => window.setTimeout(() => setShowSuggestions(false), 160)}
                onChange={(e) => {
                  setCustomerName(e.target.value)
                  setShowSuggestions(true)
                }}
                required
              />
              {showSuggestions && filteredCustomers.length > 0 && (
                <div className="inv-suggest-menu">
                  {filteredCustomers.map((c) => (
                    <button
                      key={`${c.name}-${c.email}`}
                      type="button"
                      className="inv-suggest-item"
                      onMouseDown={(ev) => {
                        ev.preventDefault()
                        setCustomerName(c.name)
                        if (c.email) setCustomerEmail(c.email)
                        if (c.address) setCustomerAddress(c.address)
                        setShowSuggestions(false)
                      }}
                    >
                      <span>{c.name}</span>
                      <span className="muted small">{c.email || 'no email on file'}</span>
                    </button>
                  ))}
                </div>
              )}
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
                    placeholder="e.g. House Blend Arabica 1kg"
                    value={row.description}
                    onChange={(e) => updateLine(row.key, { description: e.target.value })}
                    required
                  />
                  <input
                    className="text-input mono-num inv-num-input"
                    type="number"
                    min="0.01"
                    step="any"
                    value={row.qty}
                    onChange={(e) => updateLine(row.key, { qty: e.target.value })}
                  />
                  <input
                    className="text-input mono-num inv-num-input"
                    type="number"
                    min="0"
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

          <div className="inv-email-box">
            <div className="inv-field">
              <label htmlFor="inv-email-subj">Email subject</label>
              <input
                id="inv-email-subj"
                className="text-input"
                value={effectiveSubject}
                onChange={(e) => setEmailSubject(e.target.value)}
              />
            </div>
            <div className="inv-field">
              <label htmlFor="inv-email-body">Email message (PDF + DuitNow QR attached automatically)</label>
              <textarea
                id="inv-email-body"
                className="text-input inv-textarea"
                rows={4}
                value={effectiveBody}
                onChange={(e) => setEmailBody(e.target.value)}
              />
            </div>
            <div className="inv-field">
              <label htmlFor="inv-notes">Invoice notes (shown on PDF, optional)</label>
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
            <button type="button" className="btn-secondary" disabled={busy !== null} onClick={() => void handlePreviewPdf()}>
              <Icon name="eye" size={14} /> {busy === 'pdf' ? 'Rendering…' : 'Preview PDF'}
            </button>
            <div className="spacer" />
            <button type="button" className="btn-secondary" disabled={busy !== null} onClick={() => void handleSaveDraft()}>
              {busy === 'draft' ? 'Saving…' : 'Save draft'}
            </button>
            <button type="submit" className="btn-primary" disabled={busy !== null}>
              <Icon name="send" size={14} /> {busy === 'send' ? 'Scheduling…' : 'Send invoice'}
            </button>
          </div>
      </form>
    </>
  )

  if (embedded) {
    return <div className="inbox-compose inv-embedded">{composerContent}</div>
  }

  return (
    <div className="modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="modal-card inv-modal"
        role="dialog"
        aria-modal="true"
        aria-label="New customer invoice"
        onClick={(e) => e.stopPropagation()}
      >
        {composerContent}
      </div>
    </div>
  )
}
