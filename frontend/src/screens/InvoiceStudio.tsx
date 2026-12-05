import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { InvoiceRecord, InvoiceTemplate } from '../api/client.ts'
import type { InvoiceTemplatePatch } from '../api/liveInvoices.ts'
import { Icon } from '../components/Icon.tsx'
import { InvoicePaper } from './InvoicePaper.tsx'

const ACCENT_SWATCHES = ['#1D4ED8', '#0D9B76', '#0F172A', '#B45309', '#7C3AED', '#BE123C']
const LAYOUT_OPTIONS = [
  { key: 'classic', label: 'Classic', hint: 'Top accent bar' },
  { key: 'minimal', label: 'Minimal', hint: 'Thin accent rule' },
  { key: 'modern', label: 'Modern', hint: 'Solid color header' },
] satisfies { key: InvoiceTemplate['layout_style']; label: string; hint: string }[]

export type InvoiceStudioView = 'template' | 'recent'

interface Props {
  template: InvoiceTemplate
  view: InvoiceStudioView
  onView: (view: InvoiceStudioView) => void
  error: string | null
  onNewInvoice: () => void
  onSave: (patch: InvoiceTemplatePatch) => Promise<void>
  onUploadLogo: (file: File) => Promise<void>
  recentInvoices: ReactNode
  previewDraft?: InvoiceRecord | null
  onClearPreview?: () => void
  children: ReactNode
}

export function InvoiceStudio({
  template, view, onView, error, onNewInvoice, onSave, onUploadLogo,
  recentInvoices, previewDraft, onClearPreview, children,
}: Props) {
  const [changes, setChanges] = useState<InvoiceTemplatePatch>({})
  const [operation, setOperation] = useState<'save' | 'upload' | null>(null)
  const [operationError, setOperationError] = useState<string | null>(null)
  const [logoVersion, setLogoVersion] = useState(0)
  const logoInput = useRef<HTMLInputElement>(null)
  const previewHeading = useRef<HTMLHeadingElement>(null)
  const form = { ...template, ...changes }
  const dirty = Object.keys(changes).length > 0
  const busy = operation !== null

  useEffect(() => {
    if (!previewDraft || view !== 'template') return
    previewHeading.current?.focus({ preventScroll: true })
    previewHeading.current?.scrollIntoView({ block: 'nearest' })
  }, [previewDraft, view])

  function edit<Key extends keyof InvoiceTemplatePatch>(key: Key, value: InvoiceTemplate[Key]) {
    setChanges((current) => {
      const next = { ...current, [key]: value }
      if (value === template[key]) delete next[key]
      return next
    })
  }

  async function save() {
    setOperation('save')
    setOperationError(null)
    try {
      await onSave(changes)
      setChanges({})
    } catch (err) {
      setOperationError(err instanceof Error ? err.message : 'Could not save template')
    } finally {
      setOperation(null)
    }
  }

  async function uploadLogo(file: File) {
    setOperation('upload')
    setOperationError(null)
    try {
      await onUploadLogo(file)
      setLogoVersion((previous) => previous + 1)
    } catch (err) {
      setOperationError(err instanceof Error ? err.message : 'Could not upload logo')
    } finally {
      setOperation(null)
    }
  }

  const paperTemplate = form.logo_url?.startsWith('/api/') && logoVersion
    ? { ...form, logo_url: `${form.logo_url}?v=${logoVersion}` }
    : form

  return (
    <div className="screen inv-design-screen">
      <div className="inv-studio-header">
        <header className="screen-header">
          <div>
            <h1 className="screen-title">Invoice Design</h1>
            <p className="muted small">Set the defaults for new invoices.</p>
          </div>
          <button type="button" className="btn-secondary" onClick={onNewInvoice}>New invoice</button>
        </header>
        <div className="tabs tabs-flush inv-studio-tabs" role="group" aria-label="Invoice Design views">
          <button type="button" className={view === 'template' ? 'tab active' : 'tab'} aria-pressed={view === 'template'} onClick={() => onView('template')}>
            Template
          </button>
          <button type="button" className={view === 'recent' ? 'tab active' : 'tab'} aria-pressed={view === 'recent'} onClick={() => onView('recent')}>
            Recent invoices
          </button>
        </div>
      </div>

      {(operationError || error) && <div className="banner banner-danger inv-error" role="alert">{operationError || error}</div>}

      <div className="inv-studio-content">
        {view === 'recent' ? recentInvoices : (
          <div className="inv-studio-grid">
            <fieldset className="inv-studio-form" aria-label="Template settings" disabled={busy}>
              <section className="inv-card" aria-labelledby="inv-appearance">
                <h2 className="inv-card-title" id="inv-appearance">Appearance</h2>
                <div className="inv-layout-picker">
                  <span className="inv-field-label" id="inv-layout-label">Invoice layout</span>
                  <div className="inv-layout-pills" role="group" aria-labelledby="inv-layout-label">
                    {LAYOUT_OPTIONS.map(({ key, label, hint }) => (
                      <div key={key} className={form.layout_style === key ? 'inv-layout-card active' : 'inv-layout-card'}>
                        <button
                          type="button"
                          className="inv-layout-button"
                          aria-label={label}
                          aria-pressed={form.layout_style === key}
                          onClick={() => edit('layout_style', key)}
                        />
                        <div className="inv-layout-title" aria-hidden="true">
                          {label}
                          {form.layout_style === key && <span className="inv-layout-check"><Icon name="check" size={10} /></span>}
                        </div>
                        <div className="inv-layout-thumbnail" aria-hidden="true" inert>
                          <InvoicePaper template={{ ...paperTemplate, layout_style: key }} />
                        </div>
                        <div className="inv-layout-hint" aria-hidden="true">{hint}</div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="inv-color-row">
                  <label className="inv-field-label" htmlFor="inv-accent-color">Accent color</label>
                  <div className="inv-swatches" role="group" aria-label="Accent colors">
                    {ACCENT_SWATCHES.map((hex) => (
                      <button
                        key={hex}
                        type="button"
                        aria-label={`Accent ${hex}`}
                        aria-pressed={form.accent_color.toUpperCase() === hex}
                        className="inv-swatch"
                        style={{ backgroundColor: hex, color: hex }}
                        onClick={() => edit('accent_color', hex)}
                      />
                    ))}
                  </div>
                  <input
                    id="inv-accent-color"
                    className="text-input mono-id inv-hex-input"
                    value={form.accent_color}
                    maxLength={7}
                    onChange={(e) => edit('accent_color', e.target.value)}
                  />
                </div>

                <div className="inv-logo-row">
                  <div>
                    <span className="inv-field-label">Company logo</span>
                    <p className="muted small">PNG, JPEG or WebP · Up to 2 MB</p>
                  </div>
                  <input
                    ref={logoInput}
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    hidden
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      e.target.value = ''
                      if (file) void uploadLogo(file)
                    }}
                  />
                  <button type="button" className="btn-secondary btn-sm" onClick={() => logoInput.current?.click()}>
                    {operation === 'upload' ? 'Uploading…' : form.logo_url ? 'Replace logo' : 'Upload logo'}
                  </button>
                  {form.logo_url && (
                    <label className="inv-check-inline inv-logo-toggle">
                      <input type="checkbox" checked={form.show_logo} onChange={(e) => edit('show_logo', e.target.checked)} />
                      Show on PDF
                    </label>
                  )}
                </div>
              </section>
              <details className="inv-card inv-disclosure">
                <summary>
                  <span>Business details<small>Company name, registration and contact details</small></span>
                  <Icon name="chevronDown" size={15} />
                </summary>
                <div className="inv-disclosure-body">
                  <div className="inv-form-2">
                    <div className="inv-field">
                      <label htmlFor="tpl-company">Company name</label>
                      <input
                        id="tpl-company"
                        className="text-input"
                        value={form.company_name}
                        onChange={(e) => edit('company_name', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-ssm">SSM / Registration No.</label>
                      <input
                        id="tpl-ssm"
                        className="text-input"
                        placeholder="202101034812 (1435112-K)"
                        value={form.ssm_number}
                        onChange={(e) => edit('ssm_number', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-email">Billing email</label>
                      <input
                        id="tpl-email"
                        className="text-input"
                        value={form.company_email}
                        onChange={(e) => edit('company_email', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-phone">Phone</label>
                      <input
                        id="tpl-phone"
                        className="text-input"
                        value={form.company_phone}
                        onChange={(e) => edit('company_phone', e.target.value)}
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
                      onChange={(e) => edit('company_address', e.target.value)}
                    />
                  </div>
                </div>
              </details>

              <details className="inv-card inv-disclosure">
                <summary>
                  <span>Payment &amp; terms<small>Invoice numbering, SST, bank details and DuitNow QR</small></span>
                  <Icon name="chevronDown" size={15} />
                </summary>
                <div className="inv-disclosure-body">
                  <div className="inv-form-4">
                    <div className="inv-field">
                      <label htmlFor="tpl-prefix">Prefix</label>
                      <input
                        id="tpl-prefix"
                        className="text-input mono-id"
                        value={form.invoice_prefix}
                        onChange={(e) => edit('invoice_prefix', e.target.value)}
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
                        onChange={(e) => edit('next_number', Number(e.target.value) || 1)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-terms">Default Net days</label>
                      <select
                        id="tpl-terms"
                        className="text-input"
                        value={form.default_terms_days}
                        onChange={(e) => edit('default_terms_days', Number(e.target.value))}
                      >
                        <option value={0}>Due on receipt (0d)</option>
                        <option value={7}>Net 7 days</option>
                        <option value={14}>Net 14 days</option>
                        <option value={30}>Net 30 days</option>
                        <option value={60}>Net 60 days</option>
                        {![0, 7, 14, 30, 60].includes(form.default_terms_days) && (
                          <option value={form.default_terms_days}>Net {form.default_terms_days} days</option>
                        )}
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
                        onChange={(e) => edit('default_sst_pct', Number(e.target.value) || 0)}
                      />
                    </div>
                  </div>

                  <div className="inv-form-2">
                    <div className="inv-field">
                      <label htmlFor="tpl-bank">Bank name</label>
                      <input
                        id="tpl-bank"
                        className="text-input"
                        value={form.bank_name}
                        onChange={(e) => edit('bank_name', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-acct-no">Account number</label>
                      <input
                        id="tpl-acct-no"
                        className="text-input mono-id"
                        value={form.bank_account_no}
                        onChange={(e) => edit('bank_account_no', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-acct-name">Account holder</label>
                      <input
                        id="tpl-acct-name"
                        className="text-input"
                        value={form.bank_account_name}
                        onChange={(e) => edit('bank_account_name', e.target.value)}
                      />
                    </div>
                    <div className="inv-field">
                      <label htmlFor="tpl-duitnow">DuitNow ID / SSM</label>
                      <input
                        id="tpl-duitnow"
                        className="text-input mono-id"
                        value={form.duitnow_id}
                        onChange={(e) => edit('duitnow_id', e.target.value)}
                      />
                    </div>
                  </div>
                  <label className="inv-check-inline">
                    <input
                      type="checkbox"
                      checked={form.show_duitnow_qr}
                      onChange={(e) => edit('show_duitnow_qr', e.target.checked)}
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
                      onChange={(e) => edit('footer_notes', e.target.value)}
                    />
                  </div>
                </div>
              </details>
            </fieldset>

            <aside className="inv-preview-pane" aria-label="A4 invoice preview">
              <div className="inv-preview-caption">
                <div>
                  <h2 className="inv-card-title" ref={previewHeading} tabIndex={-1}>{previewDraft ? 'Draft preview' : 'Sample invoice'}</h2>
                  <p className="muted small">A4 preview</p>
                </div>
                {previewDraft ? (
                  <button type="button" className="btn-secondary btn-sm" onClick={onClearPreview}>View sample</button>
                ) : (
                  <span className="muted small">Next invoice · <span className="mono-id">{form.invoice_prefix}{form.next_number}</span></span>
                )}
              </div>
              <div className="inv-preview-stage">
                <div className="inv-paper-width"><InvoicePaper template={paperTemplate} draft={previewDraft} /></div>
              </div>
            </aside>
          </div>
        )}
      </div>

      {view === 'template' && (
        <footer className="inv-save-bar">
          <span className={dirty ? 'inv-save-status dirty' : 'inv-save-status'} role="status">
            {operation === 'save' ? 'Saving…' : dirty ? 'Unsaved changes' : 'Template saved'}
          </span>
          <button type="button" className="btn-primary" disabled={!dirty || busy} onClick={() => void save()}>
            Save template
          </button>
        </footer>
      )}
      {children}
    </div>
  )
}
