import type { CSSProperties } from 'react'
import { formatRM, type InvoiceRecord, type InvoiceTemplate } from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'

const sampleLines: InvoiceRecord['line_items'] = [
  { description: 'House Blend Arabica 1 kg', qty: 40, unit_price_sen: 4500, line_total_sen: 180000 },
  { description: 'Robusta Espresso 1 kg', qty: 20, unit_price_sen: 3000, line_total_sen: 60000 },
]

export function InvoicePaper({ template, draft }: { template: InvoiceTemplate; draft?: InvoiceRecord | null }) {
  const lines = draft?.line_items ?? sampleLines
  const subtotal = draft?.subtotal_sen ?? sampleLines.reduce((sum, line) => sum + line.line_total_sen, 0)
  const discount = draft?.discount_sen ?? 0
  const taxRate = draft?.sst_pct ?? template.default_sst_pct
  const tax = draft?.sst_sen ?? Math.round(subtotal * taxRate / 100)
  const total = draft?.total_sen ?? subtotal + tax
  const customerAddress = draft ? draft.customer_address : '18, Jalan Bukit Bintang, KL'
  const paymentTerms = template.default_terms_days === 0 ? 'Due on receipt' : `Net ${template.default_terms_days} days`
  const hasBankDetails = template.bank_name || template.bank_account_name || template.bank_account_no
  const style: CSSProperties & { '--inv-accent': string } = {
    '--inv-accent': /^#[0-9a-f]{6}$/i.test(template.accent_color) ? template.accent_color : 'var(--color-accent)',
  }

  return (
    <article className={`inv-a4-paper inv-style-${template.layout_style}`} style={style}>
      <div className="inv-a4-header">
        <div className="inv-a4-brand">
          {template.show_logo && template.logo_url && <img src={template.logo_url} alt="Company logo" className="inv-a4-logo" />}
          <div>
            <div className="inv-a4-company">{template.company_name || 'Your company'}</div>
            {template.ssm_number && <div className="inv-a4-meta">Reg: {template.ssm_number}</div>}
            {template.company_address && <div className="inv-a4-meta inv-a4-pre">{template.company_address}</div>}
            <div className="inv-a4-meta">{[template.company_email, template.company_phone].filter(Boolean).join(' · ')}</div>
          </div>
        </div>
        <div className="inv-a4-title-block">
          <div className="inv-a4-word">Invoice</div>
          <div className="mono-id inv-a4-num">{draft?.invoice_number ?? `${template.invoice_prefix}${template.next_number}`}</div>
        </div>
      </div>

      <div className="inv-a4-meta-grid">
        <div>
          <div className="inv-a4-label">Bill to</div>
          <div className="inv-a4-bill-name">{draft?.customer_name ?? 'Kedai Maju'}</div>
          <div className="inv-a4-meta">{draft?.customer_email ?? 'ali@kedaimaju.example'}</div>
          {customerAddress && <div className="inv-a4-meta inv-a4-pre">{customerAddress}</div>}
        </div>
        <div className="inv-a4-dates">
          <div><span>Issue date</span><strong>{draft?.issue_date ?? '4 Dec 2026'}</strong></div>
          <div><span>{draft ? 'Due date' : 'Payment terms'}</span><strong>{draft?.due_date ?? paymentTerms}</strong></div>
          <div><span>Amount due</span><strong className="mono-num">{formatRM(total)}</strong></div>
        </div>
      </div>

      <table className="inv-a4-table">
        <thead><tr><th>Description</th><th className="right">Qty</th><th className="right">Unit</th><th className="right">Amount</th></tr></thead>
        <tbody>
          {lines.map((line, index) => (
            <tr key={index}>
              <td>{line.description}</td>
              <td className="right mono-num">{line.qty}</td>
              <td className="right mono-num">{formatRM(line.unit_price_sen)}</td>
              <td className="right mono-num">{formatRM(line.line_total_sen)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="inv-a4-totals">
        <div><span>Subtotal</span><span className="mono-num">{formatRM(subtotal)}</span></div>
        {discount > 0 && <div><span>Discount</span><span className="mono-num">−{formatRM(discount)}</span></div>}
        {taxRate > 0 && <div><span>SST ({taxRate}%)</span><span className="mono-num">{formatRM(tax)}</span></div>}
        <div className="inv-a4-grand"><span>Total due</span><span className="mono-num">{formatRM(total)}</span></div>
      </div>

      {(!draft || hasBankDetails || template.duitnow_id || template.show_duitnow_qr) && (
        <div className="inv-a4-paybox">
          <div>
            <div className="inv-a4-pay-label">Payment instructions</div>
            {!hasBankDetails && !draft && <div className="inv-a4-meta">No bank details in this sample</div>}
            <div className="inv-a4-bank">{template.bank_name}</div>
            {template.bank_account_name && <div className="inv-a4-meta">Account holder: {template.bank_account_name}</div>}
            {template.bank_account_no && <div className="inv-a4-meta">Account number: {template.bank_account_no}</div>}
            {template.duitnow_id && <div className="inv-a4-meta">DuitNow ID: {template.duitnow_id}</div>}
          </div>
          {template.show_duitnow_qr && <div className="inv-a4-qr-mock"><Icon name="qr" /><span>Sample QR</span></div>}
        </div>
      )}
      {draft?.notes && <div className="inv-a4-footer">{draft.notes}</div>}
      {template.footer_notes && <div className="inv-a4-footer">{template.footer_notes}</div>}
    </article>
  )
}
