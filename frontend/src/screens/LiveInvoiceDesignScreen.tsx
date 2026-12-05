import { useCallback, useEffect, useState } from 'react'
import {
  fetchInvoices,
  fetchInvoiceTemplate,
  formatRM,
  invoicePdfUrl,
  sendInvoice,
  updateInvoiceTemplate,
  uploadInvoiceLogo,
  type InvoiceRecord,
  type InvoiceTemplate,
} from '../api/liveInvoices.ts'
import { InvoiceComposerModal } from '../components/LiveInvoiceComposerModal.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'

import { InvoiceStudio, type InvoiceStudioView } from './InvoiceStudio.tsx'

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
  const [error, setError] = useState<string | null>(null)
  const [composerOpen, setComposerOpen] = useState(false)
  const [editingDraft, setEditingDraft] = useState<InvoiceRecord | null>(null)
  const [view, setView] = useState<InvoiceStudioView>('template')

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

  return (
    <InvoiceStudio
      template={form}
      view={view}
      onView={setView}
      error={error}
      onNewInvoice={() => {
        setEditingDraft(null)
        setComposerOpen(true)
      }}
      onSave={async (patch) => {
        setForm(await updateInvoiceTemplate(patch))
        onToast('Invoice template saved')
        onChanged()
      }}
      onUploadLogo={async (file) => {
        const updated = await uploadInvoiceLogo(file)
        setForm((current) => current && { ...current, logo_url: updated.logo_url, show_logo: updated.show_logo })
        onToast('Company logo updated')
      }}
      recentInvoices={
        <div className="inv-card">
          <div className="inv-card-head-row">
            <h2 className="inv-card-title">Recent invoices</h2>
            <span className="muted small mono-num">{invoices.length} total</span>
          </div>
          {invoices.length === 0 ? (
            <p className="muted small">No invoices yet. Select New invoice to create a draft.</p>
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
      }
    >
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
    </InvoiceStudio>
  )
}
