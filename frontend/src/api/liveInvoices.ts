import { goToSignIn, liveAuthEnabled } from './auth.ts'
import { ApiError, type VoiceToolResult, type VoiceTurnResult } from './client.ts'
export { formatRM } from './client.ts'

export { invoiceApiEnabled } from './receiptTransport.ts'

const jsonInit = (method: string, body: unknown): RequestInit =>
  ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function liveInvoiceRequest<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    const response = await fetch(path, init)
    if (!response.headers.get('content-type')?.includes('application/json')) {
      throw new ApiError(503, 'Start the local let jer API to use invoices.')
    }
    const data = await response.json()
    if (response.status === 401 && liveAuthEnabled) goToSignIn()
    if (!response.ok) {
      const detail = data?.detail
      throw new ApiError(response.status, typeof detail === 'string' ? detail : detail?.[0]?.msg ?? 'Could not complete invoice request.')
    }
    return data
  } catch (error) {
    if (error instanceof ApiError) throw error
    throw new ApiError(503, 'Could not reach the local let jer API.')
  }
}

function invoiceRequest<T>(path: string, init?: RequestInit) {
  return liveInvoiceRequest<T>(`/api/invoices${path}`, init)
}

export type InvoiceLayoutStyle = 'classic' | 'minimal' | 'modern'
export type InvoiceStatus = 'draft' | 'pending_approval' | 'scheduled' | 'sent' | 'paid' | 'void'

export interface InvoiceTemplate {
  id: number
  workspace_id: number
  layout_style: InvoiceLayoutStyle
  accent_color: string
  company_name: string
  ssm_number: string
  company_address: string
  company_email: string
  company_phone: string
  logo_url: string | null
  show_logo: boolean
  invoice_prefix: string
  next_number: number
  next_invoice_number: string
  default_terms_days: number
  default_sst_pct: number
  bank_name: string
  bank_account_name: string
  bank_account_no: string
  show_duitnow_qr: boolean
  duitnow_id: string
  footer_notes: string
  updated_at: string | null
}

export interface InvoiceTemplatePatch {
  layout_style?: InvoiceLayoutStyle
  accent_color?: string
  company_name?: string
  ssm_number?: string
  company_address?: string
  company_email?: string
  company_phone?: string
  show_logo?: boolean
  invoice_prefix?: string
  next_number?: number
  default_terms_days?: number
  default_sst_pct?: number
  bank_name?: string
  bank_account_name?: string
  bank_account_no?: string
  show_duitnow_qr?: boolean
  duitnow_id?: string
  footer_notes?: string
}

export interface InvoiceCustomerSuggestion {
  name: string
  email: string
  address: string | null
  source: string
}

export interface InvoiceLineItem {
  description: string
  qty: number | string
  unit_price_sen: number
  line_total_sen?: number
}

export interface InvoiceRecord {
  id: number
  workspace_id: number
  invoice_number: string
  status: InvoiceStatus
  customer_name: string
  customer_email: string
  customer_address: string
  issue_date: string
  due_date: string
  line_items: InvoiceLineItem[]
  subtotal_sen: number
  discount_sen: number
  sst_pct: number
  sst_sen: number
  total_sen: number
  notes: string
  email_subject: string
  email_body: string
  document_id: number | null
  pdf_url: string
  transaction_id: number | null
  email_message_id: number | null
  approval_id: number | null
  send_after: string | null
  undo_ms_left: number
  sent_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface InvoiceCreatePayload {
  customer_name: string
  customer_email: string
  customer_address?: string
  invoice_number?: string
  issue_date?: string
  due_date?: string
  terms_days?: number
  line_items: { description: string; qty: number | string; unit_price_sen: number }[]
  discount_sen?: number
  sst_pct?: number
  notes?: string
  email_subject?: string
  email_body?: string
}

export const fetchInvoiceTemplate = () => liveInvoiceRequest<InvoiceTemplate>('/api/invoices/template')

export const updateInvoiceTemplate = (body: InvoiceTemplatePatch) =>
  liveInvoiceRequest<InvoiceTemplate>('/api/invoices/template', jsonInit('PUT', body))

export async function uploadInvoiceLogo(file: File): Promise<InvoiceTemplate> {
  const form = new FormData()
  form.append('file', file)
  return liveInvoiceRequest<InvoiceTemplate>('/api/invoices/template/logo', { method: 'POST', body: form })
}

export const fetchInvoiceCustomers = (q = '') => {
  const params = new URLSearchParams()
  if (q.trim()) params.set('q', q.trim())
  const qs = params.toString()
  return liveInvoiceRequest<{ customers: InvoiceCustomerSuggestion[] }>(`/api/invoices/customers${qs ? `?${qs}` : ''}`)
}

export const fetchInvoices = (opts?: { status?: string; q?: string }) => {
  const params = new URLSearchParams()
  if (opts?.status) params.set('status', opts.status)
  if (opts?.q?.trim()) params.set('q', opts.q.trim())
  const qs = params.toString()
  return liveInvoiceRequest<{ invoices: InvoiceRecord[] }>(`/api/invoices${qs ? `?${qs}` : ''}`)
}

export const createInvoice = (body: InvoiceCreatePayload) =>
  liveInvoiceRequest<{ invoice: InvoiceRecord }>('/api/invoices', jsonInit('POST', body))

export const updateInvoice = (id: number, body: Partial<InvoiceCreatePayload>) =>
  liveInvoiceRequest<{ invoice: InvoiceRecord }>(`/api/invoices/${id}`, jsonInit('PUT', body))

export const sendInvoice = (id: number, body?: { email_subject?: string; email_body?: string }) =>
  liveInvoiceRequest<{ invoice: InvoiceRecord; undo_seconds: number; send_after: string }>(
    `/api/invoices/${id}/send`,
    jsonInit('POST', body ?? {}),
  )

export const undoInvoiceSend = (id: number) =>
  liveInvoiceRequest<{ undone: boolean; invoice: InvoiceRecord }>(`/api/invoices/${id}/undo-send`, { method: 'POST' })

export const invoicePdfUrl = (id: number) => `/api/invoices/${id}/pdf`

export const startInvoiceVoice = () =>
  invoiceRequest<{ session_id: string; provider: 'fake'; model: string }>('/voice/session', { method: 'POST' })

export const endInvoiceVoice = (sessionId: string, durationMs: number) =>
  invoiceRequest(`/voice/session/${sessionId}/end`, jsonInit('POST', { duration_ms: Math.max(0, Math.round(durationMs)) }))

export const turnInvoiceVoice = (sessionId: string, text: string) =>
  invoiceRequest<VoiceTurnResult>(`/voice/session/${sessionId}/turn`, jsonInit('POST', { text }))

export const decideInvoiceVoice = (sessionId: string, cardId: string, decision: 'confirm' | 'decline') =>
  invoiceRequest<VoiceToolResult>(`/voice/session/${sessionId}/confirmations/${cardId}`, jsonInit('POST', { decision }))

export interface InvoiceReceivable {
  id: number
  record_code: string
  reference_no: string
  due_date: string
  counterparty_name: string
  amount_sen: number
  pdf_url: string
}

export interface SentInvoiceEmail {
  id: number
  to: string
  subject: string
  body: string
  sent_at: string
  invoice_number: string
  provider: string
  pdf_url: string
}

export const fetchInvoiceReceivables = () => invoiceRequest<{ entries: InvoiceReceivable[] }>('/receivables')
export const fetchSentInvoices = () => invoiceRequest<{ messages: SentInvoiceEmail[] }>('/sent')
