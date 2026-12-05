import { useCallback, useEffect, useRef, useState, type ChangeEvent } from 'react'
import {
  fetchInvoices,
  fetchInvoiceTemplate,
  formatRM,
  updateInvoiceTemplate,
  uploadInvoiceLogo,
  type InvoiceLayoutStyle,
  type InvoiceRecord,
  type InvoiceTemplate,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { InvoiceComposerModal } from '../components/InvoiceComposerModal.tsx'
import { InvoicePaper } from './InvoicePaper.tsx'

const ACCENT_SWATCHES = ['#1B6FD0', '#0D9B76', '#0F172A', '#B45309', '#7C3AED', '#BE123C']

const LAYOUT_OPTIONS: { key: InvoiceLayoutStyle; label: string; hint: string }[] = [
  { key: 'classic', label: 'Classic', hint: 'Top accent bar, ruled ledger table' },
  { key: 'minimal', label: 'Minimal', hint: 'Airy monochrome with crisp dividers' },
  { key: 'modern', label: 'Modern', hint: 'Bold colored header & striped rows' },
]

interface Props {
  refreshKey: number
  onToast: (message: string) => void
}

export function InvoiceDesignScreen({ refreshKey, onToast }: Props) {
  const [form, setForm] = useState<InvoiceTemplate | null>(null)
  const [invoices, setInvoices] = useState<InvoiceRecord[]>([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [uploadingLogo, setUploadingLogo] = useState(false)
  const [previewDraft, setPreviewDraft] = useState<InvoiceRecord | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [composerOpen, setComposerOpen] = useState(false)
  const [editingDraft, setEditingDraft] = useState<InvoiceRecord | null>(null)
  const logoInput = useRef<HTMLInputElement>(null)
  const previewCaption = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!previewDraft) return
    previewCaption.current?.focus({ preventScroll: true })
    previewCaption.current?.scrollIntoView({ block: 'nearest' })
  }, [previewDraft])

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
      setForm((current) => current && { ...current, logo_url: updated.logo_url })
      onToast('Company logo updated')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Logo upload failed')
    } finally {
      setUploadingLogo(false)
    }
  }

  if (loading && !form) {
    return <div className="screen-loading muted">Loading invoice design studio…</div>
  }

  if (!form) {
    return <div className="banner banner-danger">{error || 'Unable to load invoice design template.'}</div>
  }

  return (
    <div className="screen inv-design-screen">
      <header className="screen-header">
        <div>
          <h1 className="screen-title">Invoice Design</h1>
          <p className="muted small">
            Set up a branded invoice template and try it with sample drafts. Changes reset when you reload the preview.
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
          <button type="button" className="btn-primary" disabled={saving || uploadingLogo} onClick={() => void handleSave()}>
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
                    aria-pressed={form.accent_color.toUpperCase() === hex}
                    className={`inv-swatch ${form.accent_color.toUpperCase() === hex ? 'active' : ''}`}
                    style={{ background: hex }}
                    onClick={() => setForm({ ...form, accent_color: hex })}
                  />
                ))}
                <input
                  className="text-input mono-id inv-hex-input"
                  aria-label="Accent color hex value"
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
                  disabled={uploadingLogo || saving}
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
                  <span>Show in the preview</span>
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
              <span>Show the DuitNow QR placeholder in the layout</span>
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

          {/* Invoice drafts */}
          <div className="inv-card">
            <div className="inv-card-head-row">
              <h2 className="inv-card-title">Invoice drafts</h2>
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
                        <span className="sa-pill sa-pill--compact sa-pill--neutral">Draft</span>
                      </div>
                      <span className="muted small">{inv.customer_email} · Due {inv.due_date}</span>
                    </div>
                    <div className="inv-recent-actions">
                      <span className="mono-num inv-recent-amt">{formatRM(inv.total_sen)}</span>
                      <button type="button" className="btn-secondary btn-sm" onClick={() => setPreviewDraft(inv)}>
                        Preview
                      </button>
                      <button
                        type="button"
                        className="btn-secondary btn-sm"
                        aria-label={`Edit ${inv.invoice_number}`}
                        onClick={() => {
                          setEditingDraft(inv)
                          setComposerOpen(true)
                        }}
                      >
                        Edit
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <aside className="inv-preview-pane" aria-label="A4 invoice preview">
          <div className="inv-preview-caption muted small" ref={previewCaption} tabIndex={-1}>
            {previewDraft ? (
              <>
                Draft preview · <span className="mono-id">{previewDraft.invoice_number}</span>{' '}
                <button type="button" className="btn-secondary btn-sm" onClick={() => setPreviewDraft(null)}>
                  View sample
                </button>
              </>
            ) : (
              <>Sample A4 preview · Next invoice: <span className="mono-id">{form.invoice_prefix}{form.next_number}</span></>
            )}
          </div>
          <InvoicePaper template={form} draft={previewDraft} />
        </aside>
      </div>

      {composerOpen && (
        <InvoiceComposerModal
          initialDraft={editingDraft}
          onClose={() => setComposerOpen(false)}
          onSaved={(draft, preview) => {
            if (preview || previewDraft?.id === draft.id) setPreviewDraft(draft)
            void load()
          }}
          onToast={onToast}
        />
      )}
    </div>
  )
}
