import type { InvoiceDraftInput, InvoiceRecord, InvoiceTemplatePatch } from './client'
import { invoiceTotals } from './invoiceAmounts'
import { nextId, stamp, state } from './previewState'

export function savePreviewInvoiceTemplate(patch: InvoiceTemplatePatch) {
  const template = { ...state.invoiceTemplate, ...patch }
  template.invoice_prefix = template.invoice_prefix.trim() || 'INV-'
  if (!/^#[0-9a-f]{6}$/i.test(template.accent_color)) throw new Error('Enter a six-digit hex color, such as #1B6FD0.')
  if (!Number.isSafeInteger(template.next_number) || template.next_number < 1) {
    throw new Error('Use a positive whole number for the next invoice.')
  }
  if (!Number.isInteger(template.default_sst_pct) || template.default_sst_pct < 0 || template.default_sst_pct > 100) {
    throw new Error('Use a whole SST percentage between 0 and 100.')
  }
  const used = new Set(state.invoices.map(({ invoice_number }) => invoice_number))
  while (used.has(`${template.invoice_prefix}${template.next_number}`)) template.next_number += 1
  template.next_invoice_number = `${template.invoice_prefix}${template.next_number}`
  template.updated_at = stamp()
  state.invoiceTemplate = template
  return template
}

export async function savePreviewInvoiceLogo(file: File) {
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type) || file.size > 2_000_000) {
    throw new Error('Choose a PNG, JPEG, or WebP image under 2 MB.')
  }
  const owner = state
  const logoUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      if (typeof reader.result === 'string') resolve(reader.result)
      else reject(new Error('Could not read this image.'))
    }
    reader.onerror = () => reject(new Error('Could not read this image.'))
    reader.readAsDataURL(file)
  })
  if (owner !== state) throw new Error('The preview was reset. Select the logo again.')
  return savePreviewInvoiceTemplate({ logo_url: logoUrl })
}

export function savePreviewInvoice(body: InvoiceDraftInput, id?: number): InvoiceRecord {
  const existing = state.invoices.find((invoice) => invoice.id === id)
  if (id !== undefined && !existing) throw new Error('This invoice draft is unavailable.')
  if (!body.customer_name.trim() || !body.customer_email.trim() || !body.line_items.length) {
    throw new Error('Enter the customer, email, and at least one line item.')
  }
  if (!body.issue_date || !body.due_date || body.issue_date > body.due_date) {
    throw new Error('The due date must be on or after the issue date.')
  }
  if (body.line_items.some(({ description, qty, unit_price_sen }) =>
    !description.trim() || !Number.isFinite(qty) || qty <= 0 || !Number.isSafeInteger(unit_price_sen) || unit_price_sen < 0,
  )) throw new Error('Enter a description, a positive quantity, and a valid unit price for each item.')

  const amounts = invoiceTotals(body.line_items, body.discount_sen, body.sst_pct)
  if (!Number.isSafeInteger(amounts.totalSen)) throw new Error('The invoice total is too large.')
  const invoice: InvoiceRecord = {
    ...body,
    id: existing?.id ?? nextId(state.invoices),
    invoice_number: existing?.invoice_number ?? state.invoiceTemplate.next_invoice_number,
    status: 'draft',
    line_items: body.line_items.map((line, index) => ({ ...line, line_total_sen: amounts.lineTotals[index] })),
    subtotal_sen: amounts.subtotal,
    discount_sen: amounts.disc,
    sst_pct: amounts.pct,
    sst_sen: amounts.sstSen,
    total_sen: amounts.totalSen,
  }
  state.invoices = [invoice, ...state.invoices.filter((item) => item.id !== invoice.id)]
  if (!existing) savePreviewInvoiceTemplate({ next_number: state.invoiceTemplate.next_number + 1 })
  return invoice
}
