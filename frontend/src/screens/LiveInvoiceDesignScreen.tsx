import { useCallback, useEffect, useRef, useState, type ChangeEvent } from 'react'
import {
  fetchInvoices,
  fetchInvoiceTemplate,
  formatRM,
  invoicePdfUrl,
  sendInvoice,
  updateInvoiceTemplate,
  uploadInvoiceLogo,
  type InvoiceLayoutStyle,
  type InvoiceRecord,
  type InvoiceTemplate,
} from '../api/liveInvoices.ts'
import { Icon } from '../components/Icon.tsx'
import { InvoiceComposerModal } from '../components/LiveInvoiceComposerModal.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'

const ACCENT_SWATCHES = ['#1D4ED8', '#0D9B76', '#0F172A', '#B45309', '#7C3AED', '#BE123C']

const LAYOUT_OPTIONS: { key: InvoiceLayoutStyle; label: string; hint: string }[] = [
  { key: 'classic', label: 'Classic', hint: 'Top accent bar, ruled ledger table' },
  { key: 'minimal', label: 'Minimal', hint: 'Airy monochrome with crisp dividers' },
  { key: 'modern', label: 'Modern', hint: 'Bold colored header & striped rows' },
]

interface Props {
  refreshKey: number
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
}

export function InvoiceDesignScreen({ refreshKey, onChanged, onToast, onScheduled }: Props) {
  const [form, setForm] = useState<InvoiceTemplate | null>(null)
  const [invoices, setInvoices] = useState<InvoiceRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [uploadingLogo, setUploadingLogo] = useState(false)
  const [logoCacheBust, setLogoCacheBust] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [composerOpen, setComposerOpen] = useState(false)
  const [editingDraft, setEditingDraft] = useState<InvoiceRecord | null>(null)
  const logoInput = useRef<HTMLInputElement>(null)

  const load = useCallback(async () => {
    try {
      const [tpl, invRes] = await Promise.all([fetchInvoiceTemplate(), fetchInvoices()])
      setForm(tpl)
      setInvoices(invRes.invoices)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load invoice design')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    Promise.all([fetchInvoiceTemplate(), fetchInvoices()])
      .then(([tpl, invRes]) => {
        if (cancelled) return
        setForm(tpl)
        setInvoices(invRes.invoices)
        setError(null)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to load invoice design')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  async function handleSave() {
    if (!form) return
    setSaving(true)
    setError(null)
    try {
      const saved = await updateInvoiceTemplate({
        layout_style: form.layout_style,
        accent_color: form.accent_color,
        company_name: form.company_name,
        ssm_number: form.ssm_number,
        company_address: form.company_address,
        company_email: form.company_email,
        company_phone: form.company_phone,
        show_logo: form.show_logo,
        invoice_prefix: form.invoice_prefix,
        next_number: form.next_number,
        default_terms_days: form.default_terms_days,
        default_sst_pct: form.default_sst_pct,
        bank_name: form.bank_name,
        bank_account_name: form.bank_account_name,
        bank_account_no: form.bank_account_no,
        show_duitnow_qr: form.show_duitnow_qr,
        duitnow_id: form.duitnow_id,
        footer_notes: form.footer_notes,
      })
      setForm(saved)
      onToast('Invoice design template saved')
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save template')
    } finally {
      setSaving(false)
    }
  }

  async function handleLogoChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setUploadingLogo(true)
    setError(null)
    try {
      const updated = await uploadInvoiceLogo(file)
      setForm(updated)
      setLogoCacheBust((n) => n + 1)
      onToast('Company logo updated')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Logo upload failed')
    } finally {
      setUploadingLogo(false)
    }
  }

  async function handleQuickSend(inv: InvoiceRecord) {
    try {
      const res = await sendInvoice(inv.id)
      onScheduled({
        ids: [res.invoice.id],
        kind: 'invoice',
        message: `Sending ${res.invoice.invoice_number} to ${res.invoice.customer_name} (${formatRM(res.invoice.total_sen)})`,
        deadline: Date.now() + res.undo_seconds * 1000,
        channel: 'email',
      })
      void load()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not send invoice')
    }
  }

  if (loading && !form) {
    return <div className="screen-loading muted">Loading invoice design studio…</div>
  }

  if (!form) {
    return <div className="banner banner-danger">{error || 'Unable to load invoice design template.'}</div>
  }

  const sampleSubtotal = 240_000
  const sampleSst = Math.round((sampleSubtotal * (form.default_sst_pct || 0)) / 100)
  const sampleTotal = sampleSubtotal + sampleSst

  return (
    <div className="screen inv-design-screen">
      <header className="screen-header">
        <div>
          <h1 className="screen-title">Invoice Design</h1>
          <p className="muted small">
            Configure your brand layout, numbering, bank &amp; DuitNow QR defaults once — every new invoice uses them automatically.
          </p>
        </div>
        <div className="header-actions">
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setEditingDraft(null)
              setComposerOpen(true)
            }}
          >
            <Icon name="plus" size={14} /> New invoice
          </button>
          <button type="button" className="btn-primary" disabled={saving} onClick={() => void handleSave()}>
            <Icon name="check" size={14} /> {saving ? 'Saving…' : 'Save template'}
          </button>
        </div>
      </header>

      {error && <div className="banner banner-danger">{error}</div>}

      <div className="inv-studio-grid">
        {/* Left: configuration controls */}
        <section className="inv-studio-form" aria-label="Template settings">
          <div className="inv-card">
            <h2 className="inv-card-title">Look &amp; brand</h2>
            <div className="inv-layout-pills">
              {LAYOUT_OPTIONS.map((opt) => (
                <button
                  key={opt.key}
                  type="button"
                  className={`inv-layout-btn ${form.layout_style === opt.key ? 'active' : ''}`}
                  onClick={() => setForm({ ...form, layout_style: opt.key })}
                >
                  <strong>{opt.label}</strong>
                  <span className="muted small">{opt.hint}</span>
                </button>
              ))}
            </div>

            <div className="inv-color-row">
              <span className="inv-field-label">Accent color</span>
              <div className="inv-swatches">
                {ACCENT_SWATCHES.map((hex) => (
                  <button
                    key={hex}
                    type="button"
                    aria-label={`Accent ${hex}`}
                    className={`inv-swatch ${form.accent_color.toUpperCase() === hex ? 'active' : ''}`}
                    style={{ background: hex }}
                    onClick={() => setForm({ ...form, accent_color: hex })}
                  />
                ))}
                <input
                  className="text-input mono-id inv-hex-input"
                  value={form.accent_color}
                  maxLength={7}
                  onChange={(e) => setForm({ ...form, accent_color: e.target.value })}
                />
              </div>
            </div>

            <div className="inv-logo-row">
              <div>
                <span className="inv-field-label">Company logo</span>
                <p className="muted small">PNG, JPEG, or WebP (max 2 MB)</p>
              </div>
              <div className="inv-logo-actions">
                <input
                  ref={logoInput}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  hidden
                  onChange={(e) => void handleLogoChange(e)}
                />
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={uploadingLogo}
                  onClick={() => logoInput.current?.click()}
                >
                  <Icon name="upload" size={13} /> {uploadingLogo ? 'Uploading…' : form.logo_url ? 'Replace logo' : 'Upload logo'}
                </button>
                <label className="inv-check-inline">
                  <input
                    type="checkbox"
                    checked={form.show_logo}
                    onChange={(e) => setForm({ ...form, show_logo: e.target.checked })}
                  />
                  <span>Show on PDF</span>
                </label>
              </div>
            </div>
          </div>

          <div className="inv-card">
            <h2 className="inv-card-title">Business header</h2>
            <div className="inv-form-2">
              <div className="inv-field">
                <label htmlFor="tpl-company">Company name</label>
                <input
                  id="tpl-company"
                  className="text-input"
                  value={form.company_name}
                  onChange={(e) => setForm({ ...form, company_name: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-ssm">SSM / Registration No.</label>
                <input
                  id="tpl-ssm"
                  className="text-input"
                  placeholder="202101034812 (1435112-K)"
                  value={form.ssm_number}
                  onChange={(e) => setForm({ ...form, ssm_number: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-email">Billing email</label>
                <input
                  id="tpl-email"
                  className="text-input"
                  value={form.company_email}
                  onChange={(e) => setForm({ ...form, company_email: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-phone">Phone</label>
                <input
                  id="tpl-phone"
                  className="text-input"
                  value={form.company_phone}
                  onChange={(e) => setForm({ ...form, company_phone: e.target.value })}
                />
              </div>
            </div>
            <div className="inv-field">
              <label htmlFor="tpl-addr">Business address</label>
              <textarea
                id="tpl-addr"
                className="text-input"
                rows={2}
                value={form.company_address}
                onChange={(e) => setForm({ ...form, company_address: e.target.value })}
              />
            </div>
          </div>

          <div className="inv-card">
            <h2 className="inv-card-title">Numbering &amp; default terms</h2>
            <div className="inv-form-4">
              <div className="inv-field">
                <label htmlFor="tpl-prefix">Prefix</label>
                <input
                  id="tpl-prefix"
                  className="text-input mono-id"
                  value={form.invoice_prefix}
                  onChange={(e) => setForm({ ...form, invoice_prefix: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-next">Next #</label>
                <input
                  id="tpl-next"
                  type="number"
                  min={1}
                  className="text-input mono-num"
                  value={form.next_number}
                  onChange={(e) => setForm({ ...form, next_number: Number(e.target.value) || 1 })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-terms">Default Net days</label>
                <select
                  id="tpl-terms"
                  className="text-input"
                  value={form.default_terms_days}
                  onChange={(e) => setForm({ ...form, default_terms_days: Number(e.target.value) })}
                >
                  <option value={0}>Due on receipt (0d)</option>
                  <option value={7}>Net 7 days</option>
                  <option value={14}>Net 14 days</option>
                  <option value={30}>Net 30 days</option>
                  <option value={60}>Net 60 days</option>
                </select>
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-sst">Default SST %</label>
                <input
                  id="tpl-sst"
                  type="number"
                  min={0}
                  max={100}
                  className="text-input mono-num"
                  value={form.default_sst_pct}
                  onChange={(e) => setForm({ ...form, default_sst_pct: Number(e.target.value) || 0 })}
                />
              </div>
            </div>
          </div>

          <div className="inv-card">
            <h2 className="inv-card-title">Bank details &amp; DuitNow QR</h2>
            <div className="inv-form-2">
              <div className="inv-field">
                <label htmlFor="tpl-bank">Bank name</label>
                <input
                  id="tpl-bank"
                  className="text-input"
                  value={form.bank_name}
                  onChange={(e) => setForm({ ...form, bank_name: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-acct-no">Account number</label>
                <input
                  id="tpl-acct-no"
                  className="text-input mono-id"
                  value={form.bank_account_no}
                  onChange={(e) => setForm({ ...form, bank_account_no: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-acct-name">Account holder</label>
                <input
                  id="tpl-acct-name"
                  className="text-input"
                  value={form.bank_account_name}
                  onChange={(e) => setForm({ ...form, bank_account_name: e.target.value })}
                />
              </div>
              <div className="inv-field">
                <label htmlFor="tpl-duitnow">DuitNow ID / SSM</label>
                <input
                  id="tpl-duitnow"
                  className="text-input mono-id"
                  value={form.duitnow_id}
                  onChange={(e) => setForm({ ...form, duitnow_id: e.target.value })}
                />
              </div>
            </div>
            <label className="inv-check-inline">
              <input
                type="checkbox"
                checked={form.show_duitnow_qr}
                onChange={(e) => setForm({ ...form, show_duitnow_qr: e.target.checked })}
              />
              <span>Embed scannable DuitNow QR code on PDF and email</span>
            </label>
            <div className="inv-field">
              <label htmlFor="tpl-footer">Footer notes</label>
              <textarea
                id="tpl-footer"
                className="text-input"
                rows={2}
                value={form.footer_notes}
                onChange={(e) => setForm({ ...form, footer_notes: e.target.value })}
              />
            </div>
          </div>

          {/* Recent outbound invoices */}
          <div className="inv-card">
            <div className="inv-card-head-row">
              <h2 className="inv-card-title">Recent issued &amp; draft invoices</h2>
              <span className="muted small mono-num">{invoices.length} total</span>
            </div>
            {invoices.length === 0 ? (
              <p className="muted small">No invoices drafted yet. Click “New invoice” above to create one from this template.</p>
            ) : (
              <ul className="inv-recent-list">
                {invoices.slice(0, 8).map((inv) => (
                  <li key={inv.id} className="inv-recent-row">
                    <div>
                      <div className="inv-recent-top">
                        <span className="mono-id">{inv.invoice_number}</span>
                        <strong>{inv.customer_name}</strong>
                        <span className={`sa-pill sa-pill--compact sa-pill--${inv.status === 'sent' || inv.status === 'paid' ? 'auto' : inv.status === 'scheduled' ? 'ask' : 'neutral'}`}>
                          {inv.status}
                        </span>
                      </div>
                      <span className="muted small">{inv.customer_email} · Due {inv.due_date}</span>
                    </div>
                    <div className="inv-recent-actions">
                      <span className="mono-num inv-recent-amt">{formatRM(inv.total_sen)}</span>
                      <a
                        className="btn-secondary btn-sm"
                        href={invoicePdfUrl(inv.id)}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        PDF
                      </a>
                      {inv.status === 'draft' && (
                        <>
                          <button
                            type="button"
                            className="btn-secondary btn-sm"
                            onClick={() => {
                              setEditingDraft(inv)
                              setComposerOpen(true)
                            }}
                          >
                            Edit
                          </button>
                          <button type="button" className="btn-primary btn-sm" onClick={() => void handleQuickSend(inv)}>
                            Send
                          </button>
                        </>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        {/* Right: live A4 HTML/CSS preview */}
        <aside className="inv-preview-pane" aria-label="Live A4 invoice preview">
          <div className="inv-preview-caption muted small">
            Live A4 Preview · Next invoice: <span className="mono-id">{form.invoice_prefix}{form.next_number}</span>
          </div>
          <div
            className={`inv-a4-paper inv-style-${form.layout_style}`}
            style={{ ['--inv-accent' as string]: form.accent_color || '#1D4ED8' }}
          >
            <div className="inv-a4-header">
              <div className="inv-a4-brand">
                {form.show_logo && form.logo_url && (
                  <img
                    src={`${form.logo_url}?v=${logoCacheBust}`}
                    alt="Company logo"
                    className="inv-a4-logo"
                  />
                )}
                <div>
                  <div className="inv-a4-company">{form.company_name || 'Your Company Sdn Bhd'}</div>
                  {form.ssm_number && <div className="inv-a4-meta">Reg: {form.ssm_number}</div>}
                  {form.company_address && <div className="inv-a4-meta inv-a4-pre">{form.company_address}</div>}
                  {(form.company_email || form.company_phone) && (
                    <div className="inv-a4-meta">
                      {[form.company_email, form.company_phone].filter(Boolean).join(' · ')}
                    </div>
                  )}
                </div>
              </div>
              <div className="inv-a4-title-block">
                <div className="inv-a4-word">INVOICE</div>
                <div className="mono-id inv-a4-num">{form.invoice_prefix}{form.next_number}</div>
              </div>
            </div>

            <div className="inv-a4-meta-grid">
              <div>
                <div className="inv-a4-label">BILL TO</div>
                <div className="inv-a4-bill-name">Kedai Maju</div>
                <div className="inv-a4-meta">ali@kedaimaju.my</div>
                <div className="inv-a4-meta">18, Jalan Bukit Bintang, KL</div>
              </div>
              <div className="inv-a4-dates">
                <div><span>Issue Date</span><strong>4 Dec 2026</strong></div>
                <div><span>Due Date</span><strong>Net {form.default_terms_days}d</strong></div>
                <div><span>Amount Due</span><strong className="mono-num">{formatRM(sampleTotal)}</strong></div>
              </div>
            </div>

            <table className="inv-a4-table">
              <thead>
                <tr>
                  <th>DESCRIPTION</th>
                  <th className="right">QTY</th>
                  <th className="right">UNIT</th>
                  <th className="right">AMOUNT</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>House Blend Arabica 1kg</td>
                  <td className="right mono-num">40</td>
                  <td className="right mono-num">RM 45.00</td>
                  <td className="right mono-num">RM 1,800.00</td>
                </tr>
                <tr>
                  <td>Robusta Espresso 1kg</td>
                  <td className="right mono-num">20</td>
                  <td className="right mono-num">RM 30.00</td>
                  <td className="right mono-num">RM 600.00</td>
                </tr>
              </tbody>
            </table>

            <div className="inv-a4-totals">
              <div><span>Subtotal</span><span className="mono-num">{formatRM(sampleSubtotal)}</span></div>
              {form.default_sst_pct > 0 && (
                <div><span>SST ({form.default_sst_pct}%)</span><span className="mono-num">{formatRM(sampleSst)}</span></div>
              )}
              <div className="inv-a4-grand">
                <span>TOTAL DUE</span>
                <span className="mono-num">{formatRM(sampleTotal)}</span>
              </div>
            </div>

            {(form.bank_name || form.bank_account_no || form.show_duitnow_qr) && (
              <div className="inv-a4-paybox">
                <div>
                  <div className="inv-a4-label">PAYMENT INSTRUCTIONS</div>
                  {form.bank_name && <div className="inv-a4-bank">{form.bank_name}</div>}
                  {form.bank_account_no && <div className="inv-a4-meta">Account No: {form.bank_account_no}</div>}
                  {form.bank_account_name && <div className="inv-a4-meta">Account Name: {form.bank_account_name}</div>}
                  {form.duitnow_id && <div className="inv-a4-meta">DuitNow ID: {form.duitnow_id}</div>}
                </div>
                {form.show_duitnow_qr && (
                  <div className="inv-a4-qr-mock">
                    <Icon name="qr" size={38} />
                    <span>DuitNow QR</span>
                  </div>
                )}
              </div>
            )}

            {form.footer_notes && <div className="inv-a4-footer">{form.footer_notes}</div>}
          </div>
        </aside>
      </div>

      {composerOpen && (
        <InvoiceComposerModal
          initialDraft={editingDraft}
          onClose={() => setComposerOpen(false)}
          onSaved={() => {
            void load()
            onChanged()
          }}
          onScheduled={onScheduled}
          onToast={onToast}
        />
      )}
    </div>
  )
}
