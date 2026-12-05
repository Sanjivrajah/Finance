// Typed client for the SusunAI FastAPI backend (/api/* is proxied to :8000 by Vite).

export interface HealthStatus {
  status: string
  app: string
  model_provider: string
  telegram_provider: string
  orchestrator_engine?: 'python' | 'langgraph'
  database_connected: boolean
}

export interface WorkspaceSummary {
  workspace_name: string
  workspace_initials: string
  owner_name: string
  owner_initials: string
  currency: string
  safety_buffer_sen: number
  active_agents: string[]
  current_slice: string
  open_approvals: number
  follow_ups_needing_you: number
}

export type Tier = 'red' | 'amber' | 'green'
export type ApprovalStatus = 'pending' | 'blocked' | 'approved' | 'rejected' | 'auto_posted'
export type ApprovalTab = 'all' | 'needs_approval' | 'blocked' | 'auto_posted'
export type Clarity = 'Clear' | 'Missing' | 'Ambiguous'

export interface FieldReading {
  key: string
  label: string
  value: string | null
  clarity: Clarity
  note: string | null
}

export interface DocumentRef {
  id: number
  kind: string
  filename: string | null
  media_type: string | null
  has_file: boolean
  url: string | null
}

export interface Approval {
  id: number
  record_code: string | null
  transaction_id: number | null
  agent_name: string
  tier: Tier
  status: ApprovalStatus
  title: string
  subtitle: string | null
  rationale: string | null
  action_type:
    | 'post_transaction'
    | 'confirm_duplicate'
    | 'pick_amount'
    | 'send_reminder'
    | 'request_credit_note'
    | 'edit_transaction'
    | 'post_adjustment'
  confidence: number | null
  amount_sen: number
  counterparty_name: string | null
  description: string | null
  category: string | null
  date: string | null
  reference_no: string | null
  direction: 'in' | 'out' | null
  type: string | null
  channel: string | null
  fields: FieldReading[]
  alternatives_sen: number[]
  duplicate_of: { record_code: string; transaction_id: number; reason: string } | null
  document_warning: string | null
  transcript: string | null
  document: DocumentRef | null
  rule: { id: number | null; name: string; order_index: number | null; tier: Tier }
  decided_by: string | null
  decided_via: string | null
  decided_at: string | null
  decision_note: string | null
  created_at: string | null
  /** Slice 2: editable message for `request_credit_note` approvals; Slice 3 adds `send_reminder` (Chaser). */
  draft: MessageDraft | null
  for_agent: string | null
  /** Slice 3: the follow-up this message belongs to, and where its send is (scheduled → sent / recorded). */
  follow_up_id: number | null
  send_state: 'scheduled' | 'sending' | 'sent' | 'recorded' | 'failed' | 'undone' | 'cancelled' | 'retry' | null
  send_after: string | null
  channel_out: string | null
  changes?: Record<string, { before: unknown; after: unknown }> | null
  adjustment?: {
    amount_sen: number
    direction: 'in' | 'out'
    date: string | null
    reason: string | null
    parent_record_code: string | null
    reference_no: string | null
    via: string | null
  } | null
  edit_via?: string | null
  /** Slice 6a: memories that shaped this item (category, payee name, draft language …). */
  memory_used?: MemoryUse[]
  /** Slice 6b: company knowledge the note or draft cites (Supplier terms · Ayam Segar …). */
  knowledge_used?: KnowledgeCitation[]
}

export interface MessageDraft {
  channel: string
  to: string
  subject: string
  body: string
}

export interface ApprovalCounts {
  all: number
  needs_approval: number
  blocked: number
  auto_posted: number
  decided: number
  open: number
}

export interface AuditStep {
  id: number
  at: string | null
  actor_type: 'channel' | 'agent' | 'policy' | 'human' | 'system'
  actor_name: string
  step_title: string
  summary: string | null
  tier: Tier | null
  details: Record<string, unknown> | null
}

export interface AuditRecord {
  record_code: string
  transaction_id: number
  approval_id: number | null
  title: string
  amount_sen: number
  direction: 'in' | 'out'
  tier: Tier | null
  status: string
  step_count: number
  actors: string[]
  started_at: string | null
  last_at: string | null
  steps: AuditStep[]
}

export interface CaptureResult {
  record_code: string
  tier: Tier
  status: ApprovalStatus
  rule_key: string
  reason: string
  duplicate_of: string | null
  approval: Approval
  audit: AuditRecord | null
  auditor: AuditSummary | null
  counts: ApprovalCounts
}

export type RuleKey =
  | 'possible_duplicate'
  | 'three_way_mismatch'
  | 'big_amounts'
  | 'talking_to_outsiders'
  | 'price_creep'
  | 'confident_and_small'

export interface PolicyRule {
  id: number
  order_index: number
  tier: Tier
  name: string
  rule_key: RuleKey
  params: Record<string, number>
  enabled: boolean
  this_month: number
}

export interface Simulation {
  total: number
  automatic: number
  waits_for_you: number
  held_back: number
  automatic_pct: number
  waits_for_you_pct: number
  held_back_pct: number
  hours_saved: number
  summary: string
}

export interface WorkspaceSettings {
  company_name: string
  owner_name: string
  safety_buffer_sen: number
  telegram_chat_id: string | null
}

export interface PolicyRulesResponse {
  rules: PolicyRule[]
  fallback: { tier: Tier; label: string; outcome: string }
  simulation: Simulation
  settings: WorkspaceSettings
}

// ---------------------------------------------------------------- Slice 2 · Ledger & Proof check

export type ProofStatus =
  | 'quote_bill_bank'
  | 'bill_bank'
  | 'bank_only'
  | 'missing_receipt'
  | 'mismatch'
  | 'receipt_only'
export type ProofTone = 'green' | 'amber' | 'red' | 'neutral'
export type LedgerSource = 'bank' | 'telegram' | 'email' | 'web' | 'text' | 'voice'

export interface LedgerEntry {
  id: number
  record_code: string
  at: string
  date: string
  description: string
  counterparty_name: string | null
  reference_no: string | null
  category: string | null
  type: string
  source: LedgerSource
  direction: 'in' | 'out'
  amount_sen: number
  proof_status: ProofStatus
  proof_label: string
  proof_tone: ProofTone
  approval_status: string
  has_bank_line: boolean
  adjusts_transaction_id: number | null
  adjusts_record_code: string | null
  adjustment_count: number
}

export interface LedgerResponse {
  month: string | null
  month_label: string | null
  months: { month: string; label: string; count: number }[]
  counts: { all: number; proof_found: number; missing_receipt: number; mismatch: number }
  entries: LedgerEntry[]
  bank_lines: { total: number; unmatched: number }
}

export interface ProofCardLine {
  label: string
  value: string
}

export interface ProofCard {
  role: 'quotation' | 'invoice' | 'bank_slip'
  title: string
  present: boolean
  flagged: boolean
  ref?: string | null
  date?: string | null
  at?: string | null
  lines?: ProofCardLine[]
  total_sen?: number | null
  document: DocumentRef | null
  record_code?: string | null
}

export interface VarianceCell {
  text: string
  flag: boolean
}

export interface VarianceRow {
  field: string
  quotation: VarianceCell
  invoice: VarianceCell
  bank: VarianceCell
  flagged: boolean
}

export interface LinkedAdjustment {
  id: number
  record_code: string
  date: string | null
  amount_sen: number
  direction: 'in' | 'out'
  description: string | null
  reference_no: string | null
  document: DocumentRef | null
  created_at: string | null
}

export interface ProofDetail {
  id: number
  record_code: string
  type: string
  title: string
  subtitle: string
  counterparty_name: string | null
  description: string | null
  reference_no: string | null
  due_date: string | null
  direction: 'in' | 'out'
  amount_sen: number
  net_amount_sen: number
  category: string | null
  date: string | null
  proof_status: ProofStatus
  proof_label: string
  approval_status: string
  financial_locked: boolean
  editable_fields: string[]
  adjusts_transaction_id: number | null
  adjusts_record_code: string | null
  adjustments: LinkedAdjustment[]
  pill: { label: string; tone: ProofTone }
  cards: { quotation: ProofCard; invoice: ProofCard; bank: ProofCard }
  connectors: { quote_invoice: 'ok' | 'mismatch' | null; invoice_bank: 'ok' | 'mismatch' | null }
  variance: {
    rows: VarianceRow[]
    total_diff_sen: number
    unit_price_variance_pct: number
    mismatch: boolean
    accepted: boolean
  } | null
  note: string
  /** Slice 6b: company knowledge the note cites. */
  knowledge_used?: KnowledgeCitation[]
  accepted: boolean
  approval: { id: number; status: ApprovalStatus; tier: Tier; title: string } | null
  actions: {
    credit_note: { available: boolean; amount_sen: number; pending_approval_id: number | null }
    accept_price: { available: boolean }
    open_file: DocumentRef | null
  }
  missing_receipt: boolean
}

export interface AuditSummary {
  matched: number
  by_method: Record<string, number>
  merged: number
  created: number
  missing_receipts: number
  mismatches: number
  blocked: number
  double_payments: number
  evaluated: string[]
  llm_error: string | null
}

export interface BankImportResult {
  import: {
    document_id: number | null
    filename: string
    account_name: string
    total_rows: number
    new_lines: number
    duplicate_lines: number
    period_start: string | null
    period_end: string | null
    money_in_sen: number
    money_out_sen: number
    warnings: string[]
    same_file_before: boolean
  }
  audit: AuditSummary
  month: string | null
  counts: LedgerResponse['counts']
  bank_lines: { total: number; unmatched: number }
  approval_counts: ApprovalCounts
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init)
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') message = body.detail
      else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg?: string }) => d.msg).join('; ')
    } catch {
      // non-JSON error body
    }
    throw new ApiError(res.status, message)
  }
  return (await res.json()) as T
}

function jsonInit(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
}

export const fetchHealth = () => request<HealthStatus>('/api/health')
export const fetchWorkspace = () => request<WorkspaceSummary>('/api/workspace')

export function fetchApprovals(tab: ApprovalTab, q?: string) {
  const params = new URLSearchParams({ tab })
  if (q) params.set('q', q)
  return request<{ items: Approval[]; counts: ApprovalCounts }>(`/api/approvals?${params}`)
}

export interface DecidePayload {
  decision: 'approve' | 'edit_approve' | 'pick_amount' | 'reject' | 'override'
  reason?: string
  edits?: Record<string, string | number | null>
  amount_sen?: number
  draft?: Partial<Pick<MessageDraft, 'to' | 'subject' | 'body'>>
}

export const decideApproval = (id: number, payload: DecidePayload) =>
  request<{ approval: Approval; counts: ApprovalCounts }>(`/api/approvals/${id}/decide`, jsonInit('POST', payload))

export const batchApprove = (ids: number[]) =>
  request<{
    approved: { id: number; title: string }[]
    skipped: { id: number; reason: string }[]
    counts: ApprovalCounts
  }>('/api/approvals/batch-approve', jsonInit('POST', { ids }))

export function captureFile(file: File, note?: string) {
  const form = new FormData()
  form.append('file', file)
  if (note) form.append('note', note)
  return request<CaptureResult>('/api/capture/file', { method: 'POST', body: form })
}

export const captureText = (text: string) => request<CaptureResult>('/api/capture/text', jsonInit('POST', { text }))

export function captureVoice(blob: Blob, filename: string) {
  const form = new FormData()
  form.append('file', blob, filename)
  return request<CaptureResult>('/api/capture/voice', { method: 'POST', body: form })
}

export function fetchAudit(filters: { days: number; agent?: string; tier?: string; q?: string }) {
  const params = new URLSearchParams({ days: String(filters.days) })
  if (filters.agent && filters.agent !== 'any') params.set('agent', filters.agent)
  if (filters.tier && filters.tier !== 'any') params.set('tier', filters.tier)
  if (filters.q) params.set('q', filters.q)
  return request<{ records: AuditRecord[]; actors: string[] }>(`/api/audit?${params}`)
}

export const fetchPolicyRules = () => request<PolicyRulesResponse>('/api/policy/rules')

export const updatePolicyRule = (id: number, body: { enabled?: boolean; params?: Record<string, number> }) =>
  request<{ rule: PolicyRule; simulation: Simulation }>(`/api/policy/rules/${id}`, jsonInit('PUT', body))

export const updateWorkspaceSettings = (body: Partial<Pick<WorkspaceSettings, 'safety_buffer_sen'>>) =>
  request<WorkspaceSettings>('/api/workspace/settings', jsonInit('PUT', body))

export function fetchLedger(opts: { month?: string | null; filter?: 'all' | 'proof_found'; q?: string }) {
  const params = new URLSearchParams()
  if (opts.month) params.set('month', opts.month)
  if (opts.filter && opts.filter !== 'all') params.set('filter', opts.filter)
  if (opts.q) params.set('q', opts.q)
  return request<LedgerResponse>(`/api/transactions?${params}`)
}

export const fetchTransaction = (id: number) => request<ProofDetail>(`/api/transactions/${id}`)

export const requestCreditNote = (id: number) =>
  request<{ approval: Approval; detail: ProofDetail; counts: ApprovalCounts }>(
    `/api/transactions/${id}/request-credit-note`,
    { method: 'POST' },
  )

export const acceptPrice = (id: number, reason?: string) =>
  request<{ detail: ProofDetail; counts: ApprovalCounts }>(
    `/api/transactions/${id}/accept-price`,
    jsonInit('POST', { reason: reason || null }),
  )

export interface TransactionEditPayload {
  counterparty_name?: string | null
  description?: string | null
  category?: string | null
  date?: string | null
  amount_sen?: number
  direction?: 'in' | 'out'
  reference_no?: string | null
  due_date?: string | null
  reason?: string | null
}

export const updateTransaction = (id: number, payload: TransactionEditPayload) =>
  request<{ detail: ProofDetail; changes: Record<string, { before: unknown; after: unknown }> }>(
    `/api/transactions/${id}`,
    jsonInit('PATCH', payload),
  )

export const postTransactionAdjustment = (id: number, form: FormData) =>
  request<{ detail: ProofDetail; adjustment: ProofDetail }>(
    `/api/transactions/${id}/adjustments`,
    { method: 'POST', body: form },
  )

export function importBankCsv(file: File) {
  const form = new FormData()
  form.append('file', file)
  return request<BankImportResult>('/api/bank/import', { method: 'POST', body: form })
}

export function describeBankImport(r: BankImportResult): string {
  const { import: imp, audit } = r
  const parts = [`${imp.new_lines} new line${imp.new_lines === 1 ? '' : 's'}`]
  if (imp.duplicate_lines) parts.push(`${imp.duplicate_lines} already imported`)
  if (audit.matched) parts.push(`${audit.matched} matched`)
  if (audit.missing_receipts) parts.push(`${audit.missing_receipts} need${audit.missing_receipts === 1 ? 's' : ''} a receipt`)
  if (audit.mismatches) parts.push(`${audit.mismatches} don’t match`)
  if (audit.double_payments) parts.push(`${audit.double_payments} paid twice?`)
  return parts.join(' · ')
}

export function ledgerExportUrl(month: string | null, format: 'csv' | 'zip') {
  const params = new URLSearchParams({ format })
  if (month) params.set('month', month)
  return `/api/export/ledger?${params}`
}

export const resetDemo = () => request<Record<string, number>>('/api/demo/reset', { method: 'POST' })

// ---------------------------------------------------------------- Slice 3 · Follow-ups (Chaser) & Mission Control

export type FollowUpTab = 'ar_overdue' | 'missing_receipt' | 'supplier_dispute'
export type FollowUpStatus = 'over_month' | 'needs_ok' | 'handling' | 'paid' | 'resolved'
export type Tone = 'red' | 'amber' | 'green' | 'neutral' | 'sky'

export interface FollowUpRow {
  id: number
  tab: FollowUpTab
  counterparty_name: string
  invoice_ref: string | null
  ref_label: string | null
  amount_sen: number
  age_days: number
  age_label: string
  age_tone: Tone
  status: FollowUpStatus
  status_title: string
  status_detail: string
  status_tone: Tone
  channel: 'email' | 'telegram'
  attempts: number
  approval_id: number | null
  scheduled_approval_id: number | null
  send_after: string | null
  undo_ms_left: number
  record_code: string | null
  transaction_id: number | null
  next_nudge_at: string | null
  closed_at: string | null
  updated_at: string | null
}

export interface FollowUpGroup {
  key: 'over_month' | 'needs_ok' | 'handling'
  label: string
  hint: string | null
  tone: Tone
  count: number
  items: FollowUpRow[]
}

export interface FollowUpList {
  tab: FollowUpTab
  label: string
  breadcrumb: string
  counts: Record<FollowUpTab, number>
  summary: {
    headline: string
    subline: string
    open_amount_sen: number
    open_count: number
    needs_you: number
    closed_label: string
    closed_amount_sen: number
    closed_count: number
    aging: { key: string; label: string; amount_sen: number; count: number; tone: Tone }[]
  }
  groups: FollowUpGroup[]
  closed: { label: string; sub: string; count: number; amount_sen: number; items: FollowUpRow[] }
  approvable_ids: number[]
  server_now: string
}

export interface ConversationEntry {
  at: string
  who: string
  direction: 'out' | 'in' | 'note'
  channel: 'email' | 'telegram' | 'app'
  text: string
  meta: string | null
  status: string | null
  kind?: string
  label?: string
  record_code?: string
  message_id?: string
}

export interface InboundHighlight {
  kind: string
  title: string
  action_hint: string
  record_code: string | null
  who: string | null
  at: string | null
}

export interface FollowUpDetail extends FollowUpRow {
  due_date: string | null
  kpi: { label: string; sub: string }
  habit: { label: string; sub: string; hint: string | null } | null
  recipient: { name: string | null; contact: string | null; channel: string }
  language: string
  conversation: ConversationEntry[]
  draft: {
    channel: 'email' | 'telegram'
    to: string
    subject: string | null
    body: string
    attachments: { label: string; kind: 'document' | 'qr'; url: string | null }[]
    drafted_by: string | null
    editable: boolean
  } | null
  approval: {
    id: number
    status: ApprovalStatus
    tier: Tier
    title: string
    rationale: string | null
    note: string | null
    send_state: string | null
    memory_used?: MemoryUse[]
  } | null
  document: { id: number; filename: string | null; url: string } | null
  footnote: string | null
  actions: {
    approve_send: boolean
    undo_send: boolean
    nudge: boolean
    mark_paid: boolean
    mark_paid_label: string
    simulate_reply: boolean
  }
  mail_simulator?: boolean
  inbound_highlight?: InboundHighlight | null
  channel_note: string
}

export interface EmailReplySimResult {
  ok: boolean
  kind: string
  follow_up_id: number | null
  classification: string | null
  approval_id: number | null
  captured_records: string[]
  next_nudge_at?: string | null
}

export function simulateEmailReply(followUpId: number, body: string, opts?: { subject?: string; file?: File }) {
  const form = new FormData()
  form.append('follow_up_id', String(followUpId))
  form.append('body', body)
  if (opts?.subject) form.append('subject', opts.subject)
  if (opts?.file) form.append('file', opts.file)
  return request<EmailReplySimResult>('/api/mail/simulate/reply', { method: 'POST', body: form })
}

export interface MailStatus {
  outbound_provider: string
  outbound_connected: boolean
  outbound_problem: string | null
  inbound_provider: string
  inbound_polling: boolean
  intake_enabled: boolean
  mail_from: string
  inbox_address: string | null
  redirect_to: string | null
  redirect_mode: string
  simulator: boolean
}

export interface MailPollResult {
  checked: number
  results: { ok?: boolean; kind?: string; captured_records?: string[]; bank_imports?: unknown[] }[]
}

export interface MailMessage {
  id: number
  direction: 'in' | 'out'
  from_addr: string
  to_addr: string
  original_to_addr: string | null
  subject: string | null
  status: string
  classification: string | null
  provider: string
  follow_up_id: number | null
  document_id: number | null
  approval_id: number | null
  meta: {
    from_name?: string
    summary?: string
    captured_records?: string[]
    redirected?: boolean
    attachments?: { filename: string; media_type: string; size: number }[]
  }
  created_at: string | null
}

export const fetchMailStatus = () => request<MailStatus>('/api/mail/status')
export const fetchMailMessages = (limit = 30) =>
  request<{ messages: MailMessage[] }>(`/api/mail/messages?${new URLSearchParams({ limit: String(limit) })}`)
export const pollMailNow = () => request<MailPollResult>('/api/mail/poll-now', { method: 'POST' })

export type InboxTab = 'all' | 'inbox' | 'sent' | 'needs_ok'

export interface InboxContact {
  name: string
  contact_name: string | null
  email: string
  follow_up_id: number | null
  invoice_ref: string | null
  amount_sen: number | null
}

export interface InboxMessageAttachment {
  filename: string
  media_type: string
  size: number
  url: string | null
}

export interface InboxMessage {
  id: string
  message_id: string | null
  direction: 'in' | 'out'
  from_name: string
  from_addr: string
  to_addr: string
  original_to_addr: string | null
  redirected: boolean
  subject: string
  body_text: string
  html_preview: string | null
  at: string | null
  status: string | null
  classification: string | null
  attachments: InboxMessageAttachment[]
  captured_records: string[]
  meta: string | null
}

export interface InboxPendingDraft {
  approval_id: number | null
  action_type: string
  status: ApprovalStatus
  tier: Tier
  to: string
  subject: string
  body: string
  rationale: string | null
  drafted_by: string | null
  editable: boolean
  send_state: string | null
  undo_ms_left: number
  attachments: { label: string; kind: 'document' | 'qr'; url: string | null }[]
}

export interface InboxThreadSummary {
  id: string
  kind: 'follow_up' | 'email'
  follow_up_id: number | null
  follow_up_tab: FollowUpTab | null
  follow_up_status: FollowUpStatus | null
  record_code: string | null
  transaction_id: number | null
  invoice_ref: string | null
  amount_sen: number | null
  peer_name: string
  peer_contact_name: string | null
  peer_email: string
  subject: string
  snippet: string
  last_at: string | null
  message_count: number
  has_inbound: boolean
  has_outbound: boolean
  classification: string | null
  has_pending_draft: boolean
  pending_approval_id: number | null
  scheduled_approval_id: number | null
  scheduled_kind: 'follow_up' | 'mail'
  undo_ms_left: number
  captured_records: string[]
  inbound_highlight: InboundHighlight | null
  channel_note: string
}

export interface InboxThreadDetail extends InboxThreadSummary {
  messages: InboxMessage[]
  pending_draft: InboxPendingDraft | null
  reply_defaults: {
    to: string
    subject: string
    in_reply_to: string | null
    references: string | null
  }
  actions: {
    can_mark_paid: boolean
    mark_paid_label: string | null
    can_open_follow_up: boolean
    can_undo: boolean
    undo_id: number | null
    undo_kind: 'follow_up' | 'mail'
  }
}

export interface InboxListResponse {
  tab: InboxTab
  counts: Record<InboxTab, number>
  threads: InboxThreadSummary[]
  contacts: InboxContact[]
  server_now: string
}

export interface MailDraftResult {
  to: string
  subject: string
  body: string
  rationale: string
  drafted_by: string
}

export interface SendEmailResponse {
  approval_id: number
  send_after: string
  undo_ms_left: number
  to: string
  delivered_to: string
  redirected: boolean
  subject: string
  thread_id: string
}

export function fetchInboxThreads(tab: InboxTab = 'all', q?: string) {
  const params = new URLSearchParams({ tab })
  if (q && q.trim()) params.set('q', q.trim())
  return request<InboxListResponse>(`/api/mail/threads?${params}`)
}

export const fetchInboxThread = (threadId: string) =>
  request<InboxThreadDetail>(`/api/mail/threads/${encodeURIComponent(threadId)}`)

export const aiDraftThreadReply = (threadId: string, instruction?: string) =>
  request<MailDraftResult>(
    `/api/mail/threads/${encodeURIComponent(threadId)}/ai-draft`,
    jsonInit('POST', { instruction: instruction?.trim() || null }),
  )

export const aiDraftNewEmail = (payload: { to?: string; recipient_name?: string; prompt: string; follow_up_id?: number | null }) =>
  request<MailDraftResult>('/api/mail/ai-draft', jsonInit('POST', payload))

export const sendInboxEmail = (payload: {
  to: string
  subject: string
  body: string
  follow_up_id?: number | null
  in_reply_to?: string | null
  references?: string | null
  drafted_by?: string
}) => request<SendEmailResponse>('/api/mail/send', jsonInit('POST', payload))

export const undoMailSend = (approvalId: number) =>
  request<{ undone: boolean; approval_id: number }>(`/api/mail/send/${approvalId}/undo`, { method: 'POST' })

export function simulateInboundEmail(sample: 'supplier_invoice' | 'duplicate_invoice' | 'lim_chong_receipt' | 'utility_bill') {
  const form = new FormData()
  form.append('sample', sample)
  return request<EmailReplySimResult>('/api/mail/simulate/inbound', { method: 'POST', body: form })
}

export interface FollowUpActionResult {
  follow_up: FollowUpDetail
  counts: Record<FollowUpTab, number>
  approval_counts: ApprovalCounts
}

export const fetchFollowUps = (tab: FollowUpTab) =>
  request<FollowUpList>(`/api/follow-ups?${new URLSearchParams({ tab })}`)
export const fetchFollowUp = (id: number) => request<FollowUpDetail>(`/api/follow-ups/${id}`)

export const approveSend = (id: number, draft?: Partial<Pick<MessageDraft, 'to' | 'subject' | 'body'>>) =>
  request<FollowUpActionResult>(`/api/follow-ups/${id}/approve-send`, jsonInit('POST', { draft: draft ?? null }))
export const undoSend = (id: number) =>
  request<FollowUpActionResult>(`/api/follow-ups/${id}/undo-send`, { method: 'POST' })
export const nudgeFollowUp = (id: number) => request<FollowUpActionResult>(`/api/follow-ups/${id}/nudge`, { method: 'POST' })
export const markPaid = (id: number) => request<FollowUpActionResult>(`/api/follow-ups/${id}/mark-paid`, { method: 'POST' })

export interface NeedsYouItem {
  approval_id: number
  kind: 'duplicate' | 'amount' | 'reminder' | 'receipt' | 'credit' | 'mismatch' | 'big' | 'approve'
  tier: Tier
  title: string
  subtitle: string
  action_label: string
  target: { screen: 'approvals' | 'follow-ups' | 'ledger'; id: number }
  record_code: string | null
  agent: string
}

export interface ActivityItem {
  id: number
  at: string | null
  actor_type: AuditStep['actor_type']
  actor_name: string
  step_title: string
  summary: string | null
  tier: Tier | null
  record_code: string | null
}

export interface DashboardFinances {
  month_label: string
  cash_on_hand_sen: number | null
  cash_subline: string
  money_in_sen: number
  money_in_count: number
  money_out_sen: number
  money_out_count: number
  owed_sen: number
  owed_count: number
}

export interface DashboardAgentImpact {
  auto_handled: {
    pct: number
    count: number
    hours_saved: number
    window_days: number
    subline: string
  }
  caught: {
    count: number
    protected_sen: number
    subline: string
  }
  chased: {
    amount_sen: number
    count: number
    subline: string
  }
}

export interface DashboardSummary {
  date_label: string
  greeting: string
  headline: string
  finances: DashboardFinances
  agent_impact: DashboardAgentImpact
  handled: {
    pct: number
    handled: number
    total: number
    window_days: number
    hours_saved: number
    subline: string
    bars: { date: string; handled: number }[]
  }
  owed: { amount_sen: number; count: number; subline: string }
  needs_you: NeedsYouItem[]
  needs_you_total: number
  follow_ups_needing_you: number
  activity: ActivityItem[]
  activity_count: number
  heads_up: HeadsUp
}

// ---------------------------------------------------------------- Slice 4 · Treasury Sentinel

export interface HeadsUp {
  available: boolean
  state: 'shortfall' | 'clear'
  days: number
  title: string
  cash_today_sen: number
  cash_label: string
  lowest_sen: number
  lowest_date: string
  lowest_label: string
  safety_buffer_sen: number
  shortfall_sen: number
  cause: { label: string; date: string; amount_sen: number } | null
  fix_line: string
  fix_ids: number[]
  fix_total_sen: number
  fix_customers: { follow_up_id: number; counterparty: string; invoice_ref: string | null; amount_sen: number }[]
  closes_gap: boolean
  lowest_with_fixes_sen: number
  send_label: string | null
  can_send: boolean
  chasing: Record<string, 'sending' | 'sent'>
  owed_sen: number
}

export interface RunwayFlow {
  date: string
  amount_sen: number
  kind: 'sales' | 'invoice' | 'bill' | 'commitment' | 'fix'
  label: string
  ref: string | null
}

export interface RunwayMarker {
  label: string
  amount_sen: number
  commitment_id: number
  category: string | null
  causes_dip: boolean
}

export interface RunwayBar {
  date: string
  kind: 'confirmed' | 'today' | 'projected'
  balance_sen: number
  with_fixes_sen: number
  below_buffer: boolean
  with_fixes_below_buffer: boolean
  in_sen: number
  out_sen: number
  fixes_in_sen: number
  sales_sen: number
  flows: RunwayFlow[]
  markers: RunwayMarker[]
  is_low: boolean
}

export interface BreakdownRow {
  key: string
  label: string
  sub: string
  amount_sen: number
  kind: string
  category?: string
}

export interface FixCandidate {
  follow_up_id: number
  transaction_id: number | null
  record_code: string | null
  counterparty: string
  invoice_ref: string | null
  amount_sen: number
  due_date: string
  days_late: number
  habit_label: string
  avg_days_late: number | null
  usual_date: string
  state: 'on_track' | 'late' | 'not_due'
  counted_on: string | null
  counted_note: string
  disputed: boolean
  suggested: boolean
  selected: boolean
  status_title: string | null
  status_detail: string | null
  status_tone: Tone | null
  approval_id: number | null
  undo_ms_left: number
  can_send: boolean
}

export interface Runway {
  days: 14 | 30 | 60
  horizons: number[]
  today: string
  as_of: string | null
  cash_known: boolean
  buffer_sen: number
  kpis: {
    cash_today: {
      amount_sen: number
      sub: string
      bank_sen: number
      received: { record_code: string; counterparty: string; amount_sen: number; paid_on: string }[]
      accounts: { name: string; label: string; balance_sen: number; as_of: string | null }[]
    }
    lowest: { amount_sen: number; date: string; sub: string; below_buffer: boolean; shortfall_sen: number }
    buffer: { amount_sen: number; sub: string }
    with_fixes: { amount_sen: number; date: string; above_buffer: boolean; selected_count: number; selected_sen: number; sub: string }
  }
  shortfall_sen: number
  cause: { label: string; date: string; amount_sen: number; kind: string } | null
  headline: string
  bars: RunwayBar[]
  markers: (RunwayMarker & { date: string })[]
  breakdown: { in: { total_sen: number; rows: BreakdownRow[] }; out: { total_sen: number; rows: BreakdownRow[] } }
  fixes: {
    candidates: FixCandidate[]
    suggested_ids: number[]
    selected_ids: number[]
    suggested_total_sen: number
    selected_total_sen: number
    closes_gap: boolean
    send_label: string
    chasing: Record<string, 'sending' | 'sent'>
  }
  sales: { daily_sen: number; total_sen: number; days: number; lines: number; channels: string[]; from: string | null; to: string | null }
  assumptions: string[]
  explanation: { text: string; by: string; ranked_ids: number[] }
}

export function fetchRunway(days: number, includeFixes: number[] | null) {
  const params = new URLSearchParams({ days: String(days) })
  if (includeFixes) params.set('include_fixes', includeFixes.join(','))
  return request<Runway>(`/api/treasury/runway?${params}`)
}

export interface TreasuryBar {
  date: string
  inflow_sen: number
  outflow_sen: number
  net_flow_sen: number
  closing_balance_sen: number
  tx_count: number
}

export interface TreasuryBreakdownRow {
  key: string
  label: string
  sub: string
  amount_sen: number
  count: number
}

export interface TreasurySummary {
  range: { start_date: string; end_date: string; days: number; today: string }
  as_of: string | null
  cash_known: boolean
  account_label: string
  kpis: {
    inflow_sen: number
    outflow_sen: number
    net_change_sen: number
    closing_balance_sen: number
    as_of_label: string
  }
  bars: TreasuryBar[]
  breakdown: {
    in: { total_sen: number; rows: TreasuryBreakdownRow[] }
    out: { total_sen: number; rows: TreasuryBreakdownRow[] }
  }
}

export function fetchTreasurySummary(opts: { days?: number; startDate?: string; endDate?: string }) {
  const params = new URLSearchParams()
  if (opts.startDate && opts.endDate) {
    params.set('start_date', opts.startDate)
    params.set('end_date', opts.endDate)
  } else {
    params.set('days', String(opts.days ?? 30))
  }
  return request<TreasurySummary>(`/api/treasury/summary?${params}`)
}

export interface GapSendResult {
  sent: number[]
  skipped: { follow_up_id: number; counterparty: string; reason: string }[]
  follow_ups: FollowUpDetail[]
  counts: Record<FollowUpTab, number>
  approval_counts: ApprovalCounts
}

export const sendGapReminders = (followUpIds?: number[], days = 30) =>
  request<GapSendResult>(
    '/api/treasury/send-gap-reminders',
    jsonInit('POST', followUpIds?.length ? { follow_up_ids: followUpIds, days } : { days }),
  )

export type CommitmentCategory = 'payroll' | 'rent' | 'statutory' | 'utilities' | 'loan' | 'subscription' | 'other'

export interface Commitment {
  id: number
  name: string
  direction: 'in' | 'out'
  amount_sen: number
  due_day: number
  due_label: string
  category: CommitmentCategory
  note: string | null
  next_date: string | null
}

export interface CommitmentList {
  items: Commitment[]
  monthly_out_sen: number
  monthly_in_sen: number
  categories: CommitmentCategory[]
}

export type CommitmentInput = Pick<Commitment, 'name' | 'direction' | 'amount_sen' | 'due_day' | 'category'> & { note: string | null }

export const fetchCommitments = () => request<CommitmentList>('/api/commitments')
export const createCommitment = (body: CommitmentInput) =>
  request<CommitmentList & { commitment: Commitment }>('/api/commitments', jsonInit('POST', body))
export const updateCommitment = (id: number, body: Partial<CommitmentInput>) =>
  request<CommitmentList & { commitment: Commitment }>(`/api/commitments/${id}`, jsonInit('PUT', body))
export const deleteCommitment = (id: number) =>
  request<CommitmentList & { deleted: number }>(`/api/commitments/${id}`, { method: 'DELETE' })

export const fetchDashboard = () => request<DashboardSummary>('/api/dashboard/summary')
export const fetchActivity = (limit = 60) => request<{ items: ActivityItem[] }>(`/api/dashboard/activity?limit=${limit}`)

// ---------------------------------------------------------------- Slice 6c · Finance Controller graphs

export interface GraphNode {
  id: string // '__start__' | '__end__' | node name
  label: string
  agent: string | null
  detail: string | null
  interrupt: boolean // pauses for the owner (LangGraph interrupt)
}

export interface GraphEdge {
  source: string
  target: string
  conditional: boolean
  label: string | null
}

export interface AgentGraph {
  key: 'capture' | 'follow_up'
  title: string
  mermaid: string
  nodes: GraphNode[]
  edges: GraphEdge[]
}

export interface AgentGraphs {
  engine: 'python' | 'langgraph'
  checkpointer: 'postgres' | 'memory' | string | null
  waiting_for_owner: number
  graphs: AgentGraph[]
}

/** `agent.step` SSE pulse from a graph node (live-only, never replayed). */
export interface GraphPulse {
  graph: AgentGraph['key']
  node: string
  summary: string
  at: number
}

export const GRAPH_PULSE_EVENT = 'susunai:graph-node'

export const fetchAgentGraphs = () => request<AgentGraphs>('/api/agents/graph')

export interface TelegramStatus {
  provider: string
  connected: boolean
  problem: string | null
  owner_chat_set: boolean
  staff: { name: string }[]
  simulator: boolean
}

export const fetchTelegramStatus = () => request<TelegramStatus>('/api/telegram/status')

// ---------------------------------------------------------------- Slice 5 · Voice CFO & Demo Injector

export interface VoiceToolDef {
  type: 'function'
  name: string
  description: string
  parameters: Record<string, unknown>
}

export interface VoiceSession {
  session_id: string
  /** `openai` = Realtime (one speech-to-speech model) · `live` = GPT-Live (voice model + delegated backend model). */
  provider: 'fake' | 'openai' | 'live'
  model: string
  /** GPT-Live only: the Responses model that reasons and calls the Voice CFO tools. */
  backend_model?: string
  voice: string | null
  instructions: string
  tools: VoiceToolDef[]
  languages: string[]
  undo_seconds: number
  confirm_ttl_seconds: number
  /** A 60-second OpenAI client secret (`ek_…`) — never the API key. `null` in fake and live mode. */
  client_secret: { value: string; expires_at: number } | null
  /** Realtime: OpenAI's SDP endpoint. Live: our backend's `/api/voice/session/{id}/connect`. */
  connect_url: string | null
  greeting: string
}

export type VoiceCardState = 'pending' | 'confirmed' | 'declined' | 'expired' | 'superseded' | 'failed'

export interface VoiceCard {
  id: string
  state: VoiceCardState
  expires_at: string
  kind: 'message' | 'gap' | 'expense' | 'approval' | 'memory'
  badge: string
  tone: 'amber'
  title: string
  subtitle: string | null
  amount_sen: number | null
  amount: string | null
  draft?: {
    channel: 'email' | 'telegram'
    to: string
    subject: string | null
    body: string
    attachments: { label: string; kind: 'document' | 'qr' }[]
  }
  lines?: { label: string; value: string; sub?: string }[]
  note: string | null
  confirm_label: string
  decline_label: string
  say_hint: string
  approval_id: number | null
  follow_up_ids: number[]
}

export interface VoiceToolResult {
  tool: string
  status: 'ok' | 'confirm' | 'done' | 'refused' | 'error' | 'cancelled'
  say: string
  output: Record<string, unknown>
  card: VoiceCard | null
  ui: {
    pending_send?: FollowUpDetail[]
    pending_invoice_send?: InvoiceRecord
    undone?: number[]
    undone_invoices?: number[]
    open?: { screen: 'approvals' | 'follow-ups' | 'inbox' | 'ledger' | 'knowledge'; id: number | null }
    record_code?: string
    /** Slice 6b: where a company-knowledge answer came from ("Supplier terms · Ayam Segar"). */
    sources?: KnowledgeSource[]
  }
  record_code: string | null
}

export interface VoiceTurnResult {
  reply: string
  results: VoiceToolResult[]
  card: VoiceCard | null
  unverified_amounts: string[]
}

export const startVoiceSession = () => request<VoiceSession>('/api/voice/session', { method: 'POST' })
/** The card / undo control an owner's line asks for (an explicit yes only counts while a card is open). */
export type VoiceControl = 'confirm_action' | 'cancel_action' | 'undo_last_send'
/** GPT-Live: our backend creates the call with the browser's SDP offer and returns OpenAI's SDP answer. */
export const connectLiveVoice = (sessionId: string, sdp: string) =>
  request<{ session_id: string; live_session_id: string; sdp: string }>(
    `/api/voice/session/${encodeURIComponent(sessionId)}/connect`,
    jsonInit('POST', { sdp }),
  )
export const runVoiceTool = (sessionId: string, name: string, args: Record<string, unknown>, callId?: string) =>
  request<VoiceToolResult>(
    `/api/voice/tools/${encodeURIComponent(name)}`,
    jsonInit('POST', { session_id: sessionId, arguments: args, call_id: callId ?? null }),
  )
export const answerVoiceCard = (sessionId: string, cardId: string, decision: 'confirm' | 'decline') =>
  request<VoiceToolResult>(`/api/voice/confirmations/${encodeURIComponent(cardId)}`, jsonInit('POST', { session_id: sessionId, decision }))
export const postVoiceTranscript = (
  sessionId: string,
  role: 'user' | 'assistant',
  text: string,
  source: 'speech' | 'typed' | 'fake' = 'speech',
  itemId?: string,
) =>
  request<{ id: number; unverified_amounts: string[]; unconfirmed_claim: boolean; control_intent: VoiceControl | null }>(
    '/api/voice/transcript',
    jsonInit('POST', { session_id: sessionId, role, text, source, item_id: itemId ?? null }),
  )
export const voiceTurn = (sessionId: string, text: string) =>
  request<VoiceTurnResult>('/api/voice/turn', jsonInit('POST', { session_id: sessionId, text }))
export const endVoiceSession = (sessionId: string, durationMs: number, usage: Record<string, number> | null) =>
  request<{ session_id: string; duration: string; cost_usd: number | null }>(
    `/api/voice/session/${encodeURIComponent(sessionId)}/end`,
    jsonInit('POST', { duration_ms: Math.max(0, Math.round(durationMs)), usage }),
  )

export interface DemoScenario {
  key: 'faded_receipt' | 'duplicate_invoice' | 'customer_payment' | 'bank_statement'
  label: string
  blurb: string
  effect: string
  injected: boolean
  record_code: string | null
}

export interface InjectResult {
  scenario: DemoScenario['key']
  label: string
  status: 'injected' | 'already_injected'
  summary: string
  record_code: string | null
  open: { screen: 'approvals' | 'follow-ups' | 'ledger'; id: number | null } | null
  scenarios: DemoScenario[]
}

export const fetchScenarios = () => request<{ items: DemoScenario[] }>('/api/demo/scenarios')
export const injectScenario = (key: DemoScenario['key']) => request<InjectResult>(`/api/demo/inject/${key}`, { method: 'POST' })

/** Fake mode only: pretend staff replied on Telegram with the Lim Chong Hardware receipt. */
export function simulateTelegramReceipt() {
  const form = new FormData()
  form.append('role', 'staff')
  form.append('sample', 'lim_chong_receipt')
  return request<{ result: { ok: boolean; record_code: string | null; resolved: number[] }; bot_replies: { text: string }[] }>(
    '/api/telegram/simulate/message',
    { method: 'POST', body: form },
  )
}

// ---------------------------------------------------------------- formatting helpers

export function formatRM(sen: number, opts: { whole?: boolean; round?: boolean } = {}): string {
  if (opts.round) {
    // nearest ringgit, half up (the Mission Control hero card style: "RM 24,629")
    const ringgit = Math.floor((Math.abs(sen) + 50) / 100)
    return `${sen < 0 ? '-' : ''}RM ${ringgit.toLocaleString('en-MY')}`
  }
  const ringgit = sen / 100
  const digits = opts.whole && sen % 100 === 0 ? 0 : 2
  return `RM ${ringgit.toLocaleString('en-MY', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`
}

/** Parse "1,250.80" / "RM 86.4" into integer sen (null if invalid). */
export function parseRMToSen(input: string): number | null {
  const cleaned = input.replace(/rm/i, '').replace(/,/g, '').trim()
  if (!/^\d+(\.\d{0,2})?$/.test(cleaned)) return null
  const [whole, frac = ''] = cleaned.split('.')
  return Number(whole) * 100 + Number((frac + '00').slice(0, 2))
}

export function formatTime(iso: string | null): string {
  if (!iso) return ''
  return new Date(iso).toLocaleTimeString('en-MY', { hour: 'numeric', minute: '2-digit', hour12: true }).toUpperCase()
}

/** "2026-11-25T11:05:00+08:00" → "11:05 AM" in the ledger's own (Kuala Lumpur) clock, "" if no time was recorded. */
export function clockTime(iso: string | null | undefined): string {
  const m = iso?.match(/T(\d{2}):(\d{2})/)
  if (!m || (m[1] === '00' && m[2] === '00')) return ''
  const h = Number(m[1])
  return `${h % 12 || 12}:${m[2]} ${h >= 12 ? 'PM' : 'AM'}`
}

/** "2026-11-24" → "24 Nov" (no timezone shifting for plain dates). */
export function formatDate(date: string | null | undefined): string {
  if (!date) return ''
  const [y, m, d] = date.split('-').map(Number)
  return new Date(y, m - 1, d).toLocaleDateString('en-MY', { day: 'numeric', month: 'short' })
}

/** "2026-11" → "Nov 2026" */
export function shortMonth(month: string): string {
  const [y, m] = month.split('-').map(Number)
  return new Date(y, m - 1, 1).toLocaleDateString('en-MY', { month: 'short', year: 'numeric' })
}

export function formatDay(iso: string | null): string {
  if (!iso) return ''
  return new Date(iso).toLocaleDateString('en-MY', { day: 'numeric', month: 'short' })
}

export function initials(name: string | null | undefined): string {
  const words = (name ?? '?').replace(/[^\p{L}\p{N} ]/gu, ' ').split(/\s+/).filter(Boolean)
  return (words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)).toUpperCase()
}

// ---------------------------------------------------------------- Company Brain (Slice 6a)

export type MemoryStatus = 'proposed' | 'active' | 'archived'
export type MemoryScope = 'workspace' | 'counterparty' | 'person' | 'category'

/** A memory an agent used on an approval: what it changed, if anything. */
export interface MemoryUse {
  memory_id: number
  kind: string
  statement: string
  field?: string
  from?: string | null
  to?: string
}

export interface MemoryEvidence {
  audit_event_id: number
  signal: 'supports' | 'contradicts'
  record_code: string | null
  step_title: string
  summary: string | null
  actor_name: string
  at: string | null
}

export interface Memory {
  id: number
  scope: MemoryScope
  subject_key: string
  subject_label: string
  kind: string
  kind_label: string
  statement: string
  value: Record<string, unknown>
  status: MemoryStatus
  source: 'learned' | 'owner' | 'seed'
  evidence_count: number
  contradiction_count: number
  progress: { required: number | null; net: number; label: string }
  use_count: number
  last_used_at: string | null
  created_at: string | null
  updated_at: string | null
  evidence_codes?: string[]
  evidence?: MemoryEvidence[]
  score?: number
}

export interface MemoryCounts {
  active: number
  proposed: number
  archived: number
}

export function fetchMemories(params: { status?: MemoryStatus; q?: string } = {}) {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.q) qs.set('q', params.q)
  return request<{ items: Memory[]; counts: MemoryCounts }>(`/api/brain/memories${qs.size ? `?${qs}` : ''}`)
}

export const fetchMemory = (id: number) => request<Memory>(`/api/brain/memories/${id}`)

export const addFact = (body: { statement: string; scope: MemoryScope; label?: string }) =>
  request<{ memory: Memory; counts: MemoryCounts }>('/api/brain/memories', jsonInit('POST', body))

export const editMemory = (id: number, statement: string) =>
  request<{ memory: Memory; counts: MemoryCounts }>(`/api/brain/memories/${id}`, jsonInit('PUT', { statement }))

export const confirmMemory = (id: number) =>
  request<{ memory: Memory; counts: MemoryCounts }>(`/api/brain/memories/${id}/confirm`, { method: 'POST' })

export const forgetMemory = (id: number) =>
  request<{ memory: Memory; counts: MemoryCounts }>(`/api/brain/memories/${id}/forget`, { method: 'POST' })

// ---------------------------------------------------------------- Company knowledge (Slice 6b)

export type KnowledgeKind = 'company_profile' | 'supplier_terms' | 'customer_terms' | 'price_list' | 'sop' | 'reference'
export type KnowledgeDocKind = Exclude<KnowledgeKind, 'company_profile'>

export const KNOWLEDGE_KIND_LABEL: Record<KnowledgeKind, string> = {
  company_profile: 'Company profile',
  supplier_terms: 'Supplier terms',
  customer_terms: 'Customer terms',
  price_list: 'Price list',
  sop: 'SOP',
  reference: 'Reference',
}

/** A company-knowledge citation stored with a note or draft (Slice 6b). `used_for: 'prompt'` = only given to the model. */
export interface KnowledgeCitation {
  source: string
  section?: string | null
  quote?: string | null
  document_id?: number | null
  chunk_id?: number | null
  used_for?: 'note' | 'draft' | 'prompt' | null
}

/** The sources a note actually cites (prompt-only snippets are left out), once each. */
export function citedSources(items?: KnowledgeCitation[] | null): string[] {
  return [...new Set((items ?? []).filter((k) => k.source && k.used_for !== 'prompt').map((k) => k.source))]
}

/** A citation on a Voice CFO answer. */
export interface KnowledgeSource {
  source: string
  document_id: number | null
  memory_id?: number | null
}

export interface KnowledgeChunk {
  id: number
  ordinal: number
  heading: string | null
  text: string
  token_estimate: number
  embedding_model: string | null
}

export interface KnowledgeDoc {
  id: number
  title: string
  kind: KnowledgeKind
  kind_label: string
  counterparty_name: string | null
  source: 'editor' | 'upload' | 'seed'
  source_label: string
  status: 'active' | 'archived'
  version: number
  chunk_count: number
  chars: number
  document_id: number | null
  file_url: string | null
  indexed_at: string | null
  created_by: string | null
  created_at: string | null
  updated_at: string | null
  body?: string
  chunks?: KnowledgeChunk[]
  embedding_model?: string | null
}

export interface KnowledgeCounts {
  active: number
  archived: number
}

export interface KnowledgeHit {
  chunk_id: number
  document_id: number
  title: string
  kind: KnowledgeKind
  kind_label: string
  counterparty: string | null
  source: string
  heading: string | null
  section: string | null
  text: string
  score: number
  vector_score: number | null
  text_rank: number | null
  vector_rank: number | null
  keyword_rank: number | null
  coverage: number
  relevant: boolean
}

export interface BrainSearch {
  query: string
  counterparty: string | null
  memories: Memory[]
  chunks: KnowledgeHit[]
  min_similarity: number
}

export interface CompanyProfile {
  company_name: string | null
  profile: KnowledgeDoc | null
  summary: string | null
}

export function fetchKnowledge(params: { status?: 'active' | 'archived'; q?: string } = {}) {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.q) qs.set('q', params.q)
  return request<{ items: KnowledgeDoc[]; counts: KnowledgeCounts }>(`/api/brain/knowledge${qs.size ? `?${qs}` : ''}`)
}

export const fetchKnowledgeDoc = (id: number) => request<KnowledgeDoc>(`/api/brain/knowledge/${id}`)

export interface KnowledgeInput {
  title: string
  kind: KnowledgeDocKind
  body: string
  counterparty_name?: string | null
}

export const addKnowledge = (body: KnowledgeInput) =>
  request<{ document: KnowledgeDoc; counts: KnowledgeCounts }>('/api/brain/knowledge', jsonInit('POST', body))

export const editKnowledge = (id: number, body: Partial<KnowledgeInput>) =>
  request<{ document: KnowledgeDoc; counts: KnowledgeCounts }>(`/api/brain/knowledge/${id}`, jsonInit('PUT', body))

export const archiveKnowledge = (id: number) =>
  request<{ document: KnowledgeDoc; counts: KnowledgeCounts }>(`/api/brain/knowledge/${id}/archive`, { method: 'POST' })

export function uploadKnowledge(file: File, meta: { kind: KnowledgeDocKind; title?: string; counterparty_name?: string }) {
  const form = new FormData()
  form.append('file', file)
  form.append('kind', meta.kind)
  if (meta.title) form.append('title', meta.title)
  if (meta.counterparty_name) form.append('counterparty_name', meta.counterparty_name)
  return request<{ document: KnowledgeDoc; counts: KnowledgeCounts }>('/api/brain/knowledge/upload', { method: 'POST', body: form })
}

export const fetchCompanyProfile = () => request<CompanyProfile>('/api/brain/company-profile')

export const saveCompanyProfile = (body: string) => request<CompanyProfile>('/api/brain/company-profile', jsonInit('PUT', { body }))

export const searchBrain = (q: string) => request<BrainSearch>(`/api/brain/search?${new URLSearchParams({ q })}`)

// ---------------------------------------------------------------- Settings (runtime .env + workspace)

export interface MaskedSecret {
  is_set: boolean
  masked: string
}

export interface SettingOption {
  value: string
  label: string
}

export interface StaffChatEntry {
  chat_id: string
  name: string
}

export interface AppSettingsResponse {
  ai: {
    model_provider: 'fake' | 'openai'
    openai_api_key: MaskedSecret
    openai_model_default: string
    openai_reasoning_effort: string
    openai_transcribe_model: string
  }
  voice: {
    voice_provider: '' | 'fake' | 'openai' | 'live'
    effective_voice_mode: string
    openai_voice_model: string
    openai_voice: string
    openai_voice_reasoning_effort: string
    openai_voice_transcribe_model: string
    openai_live_model: string
    openai_live_backend_model: string
    openai_live_backend_reasoning_effort: string
    openai_live_service_tier: string
  }
  brain: {
    embedding_provider: 'fake' | 'openai'
    openai_embedding_model: string
    memory_min_evidence: number
    learner_enabled: boolean
  }
  telegram: {
    telegram_provider: 'fake' | 'telegram'
    telegram_bot_token: MaskedSecret
    telegram_owner_chat_id: string
    telegram_staff_chat_ids: string
    telegram_staff: StaffChatEntry[]
  }
  email: {
    mail_provider: 'fake' | 'smtp' | 'resend'
    mail_from: string
    mail_reply_to: string
    mail_redirect_to: string
    mail_redirect_mode: 'demo_only' | 'all' | 'off'
    smtp_host: string
    smtp_port: number
    smtp_user: string
    smtp_password: MaskedSecret
    smtp_use_ssl: boolean
    resend_api_key: MaskedSecret
    mail_inbound_provider: 'fake' | 'imap'
    imap_host: string
    imap_port: number
    imap_user: string
    imap_password: MaskedSecret
    imap_folder: string
    mail_poll_seconds: number
    mail_intake_enabled: boolean
    mail_intake_text_enabled: boolean
  }
  automation: {
    chaser_undo_seconds: number
    chaser_loop_enabled: boolean
    chaser_scan_seconds: number
    orchestrator_engine: 'langgraph' | 'python'
  }
  workspace: {
    company_name?: string
    owner_name?: string
    safety_buffer_sen?: number
    telegram_chat_id?: string | null
  }
  workers: {
    chaser_dispatcher: boolean
    telegram_poll: boolean
    mail_poll: boolean
  }
  env_file: string
  options: {
    agent_models: SettingOption[]
    reasoning_efforts: SettingOption[]
    voice_models: SettingOption[]
    live_models: SettingOption[]
    voices: SettingOption[]
    service_tiers: SettingOption[]
    embedding_models: SettingOption[]
  }
  changed_fields?: string[]
}

export interface SettingsPatchPayload {
  model_provider?: 'fake' | 'openai'
  openai_api_key?: string
  openai_model_default?: string
  openai_reasoning_effort?: string
  openai_transcribe_model?: string
  voice_provider?: '' | 'fake' | 'openai' | 'live'
  openai_voice_model?: string
  openai_voice?: string
  openai_voice_reasoning_effort?: string
  openai_voice_transcribe_model?: string
  openai_live_model?: string
  openai_live_backend_model?: string
  openai_live_backend_reasoning_effort?: string
  openai_live_service_tier?: string
  embedding_provider?: 'fake' | 'openai'
  openai_embedding_model?: string
  memory_min_evidence?: number
  learner_enabled?: boolean
  telegram_provider?: 'fake' | 'telegram'
  telegram_bot_token?: string
  telegram_owner_chat_id?: string
  telegram_staff?: StaffChatEntry[]
  mail_provider?: 'fake' | 'smtp' | 'resend'
  mail_from?: string
  mail_reply_to?: string
  mail_redirect_to?: string
  mail_redirect_mode?: 'demo_only' | 'all' | 'off'
  smtp_host?: string
  smtp_port?: number
  smtp_user?: string
  smtp_password?: string
  smtp_use_ssl?: boolean
  resend_api_key?: string
  mail_inbound_provider?: 'fake' | 'imap'
  imap_host?: string
  imap_port?: number
  imap_user?: string
  imap_password?: string
  imap_folder?: string
  mail_poll_seconds?: number
  mail_intake_enabled?: boolean
  mail_intake_text_enabled?: boolean
  chaser_undo_seconds?: number
  chaser_loop_enabled?: boolean
  chaser_scan_seconds?: number
  orchestrator_engine?: 'langgraph' | 'python'
  company_name?: string
  owner_name?: string
  safety_buffer_sen?: number
  clear_secrets?: string[]
}

export interface ConnectionTestResult {
  ok: boolean
  mode: string
  message: string
  latency_ms?: number
}

export interface ReindexResult {
  ok: boolean
  checked: number
  rebuilt_documents: number
  chunks: number
  memories: number
  model: string
  message: string
}

export const fetchAppSettings = () => request<AppSettingsResponse>('/api/settings')

export const updateAppSettings = (body: SettingsPatchPayload) =>
  request<AppSettingsResponse>('/api/settings', jsonInit('PUT', body))

export const testOpenAiSettings = () =>
  request<ConnectionTestResult>('/api/settings/test/openai', { method: 'POST' })

export const testTelegramSettings = (sendTest = false) =>
  request<ConnectionTestResult>('/api/settings/test/telegram', jsonInit('POST', { send_test: sendTest }))

export const testEmailSettings = (sendTest = false, toEmail?: string) =>
  request<ConnectionTestResult>(
    '/api/settings/test/email',
    jsonInit('POST', { send_test: sendTest, to_email: toEmail || null }),
  )

export const testImapSettings = () =>
  request<ConnectionTestResult>('/api/settings/test/imap', { method: 'POST' })

export const reindexBrainKnowledge = () =>
  request<ReindexResult>('/api/settings/brain/reindex', { method: 'POST' })

// ---------------------------------------------------------------------------
// Invoice Design Template & Outbound Invoices
// ---------------------------------------------------------------------------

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

export const fetchInvoiceTemplate = () => request<InvoiceTemplate>('/api/invoices/template')

export const updateInvoiceTemplate = (body: InvoiceTemplatePatch) =>
  request<InvoiceTemplate>('/api/invoices/template', jsonInit('PUT', body))

export async function uploadInvoiceLogo(file: File): Promise<InvoiceTemplate> {
  const form = new FormData()
  form.append('file', file)
  return request<InvoiceTemplate>('/api/invoices/template/logo', { method: 'POST', body: form })
}

export const fetchInvoiceCustomers = (q = '') => {
  const params = new URLSearchParams()
  if (q.trim()) params.set('q', q.trim())
  const qs = params.toString()
  return request<{ customers: InvoiceCustomerSuggestion[] }>(`/api/invoices/customers${qs ? `?${qs}` : ''}`)
}

export const fetchInvoices = (opts?: { status?: string; q?: string }) => {
  const params = new URLSearchParams()
  if (opts?.status) params.set('status', opts.status)
  if (opts?.q?.trim()) params.set('q', opts.q.trim())
  const qs = params.toString()
  return request<{ invoices: InvoiceRecord[] }>(`/api/invoices${qs ? `?${qs}` : ''}`)
}

export const createInvoice = (body: InvoiceCreatePayload) =>
  request<{ invoice: InvoiceRecord }>('/api/invoices', jsonInit('POST', body))

export const updateInvoice = (id: number, body: Partial<InvoiceCreatePayload>) =>
  request<{ invoice: InvoiceRecord }>(`/api/invoices/${id}`, jsonInit('PUT', body))

export const sendInvoice = (id: number, body?: { email_subject?: string; email_body?: string }) =>
  request<{ invoice: InvoiceRecord; undo_seconds: number; send_after: string }>(
    `/api/invoices/${id}/send`,
    jsonInit('POST', body ?? {}),
  )

export const undoInvoiceSend = (id: number) =>
  request<{ undone: boolean; invoice: InvoiceRecord }>(`/api/invoices/${id}/undo-send`, { method: 'POST' })

export const invoicePdfUrl = (id: number) => `/api/invoices/${id}/pdf`
