import seedUrl from './seed.json?url'
import type {
  ActivityItem, Approval, ApprovalCounts, AppSettingsResponse, AuditRecord, FollowUpDetail,
  FollowUpList, FollowUpTab, InboxThreadDetail, InboxThreadSummary, KnowledgeDoc, LedgerEntry,
  InvoiceRecord, InvoiceTemplate, LedgerResponse, Memory, PolicyRulesResponse, ProofDetail, WorkspaceSummary,
} from './client'

type SeedResponses = Record<string, unknown>
let seed: SeedResponses
let loading: Promise<void> | undefined

export async function initialize() {
  loading ??= fetch(seedUrl).then(async (response) => {
    if (!response.ok) throw new Error('The local preview fixtures could not be loaded.')
    seed = await response.json() as SeedResponses
    reset()
  })
  await loading
}

// The seed response shapes mirror the client contracts. Mutable state is isolated to this tab.
export function fixture<T>(key: string): T {
  if (!(key in seed)) throw new Error('This sample record is unavailable.')
  return structuredClone(seed[key]) as T
}

function details<T>(prefix: string): T[] {
  return Object.keys(seed).filter((key) => key.startsWith(prefix) && !key.includes('?')).map((key) => fixture<T>(key))
}

export const tabs = ['ar_overdue', 'missing_receipt', 'supplier_dispute'] as const
export const stamp = () => new Date().toISOString()
export const matches = (query: string, ...values: (string | null | undefined)[]) =>
  values.some((value) => value?.toLowerCase().includes(query.toLowerCase()))

function initialState() {
  const ledger = fixture<LedgerResponse>('transactions')
  const invoiceTemplate: InvoiceTemplate = {
    layout_style: 'classic', accent_color: '#1D4ED8', company_name: fixture<WorkspaceSummary>('workspace').workspace_name,
    ssm_number: '', company_address: '', company_email: 'billing@kopico.example', company_phone: '',
    logo_url: null, show_logo: true, invoice_prefix: 'INV-', next_number: 1052,
    next_invoice_number: 'INV-1052', default_terms_days: 14, default_sst_pct: 0,
    bank_name: '', bank_account_name: '', bank_account_no: '', show_duitnow_qr: true,
    duitnow_id: '', footer_notes: 'Thank you for your business. Please include the invoice number in your payment reference.', updated_at: null,
  }
  return {
    approvals: fixture<{ items: Approval[] }>('approvals').items,
    audit: fixture<{ records: AuditRecord[] }>('audit?days=90'),
    activity: fixture<{ items: ActivityItem[] }>('dashboard/activity').items,
    ledger,
    entries: ledger.months.flatMap(({ month }) => fixture<LedgerResponse>(`transactions?month=${month}`).entries),
    proofs: details<ProofDetail>('transactions/'),
    followUps: details<FollowUpDetail>('follow-ups/'),
    threads: details<InboxThreadDetail>('mail/threads/'),
    memories: details<Memory>('brain/memories/'),
    documents: details<KnowledgeDoc>('brain/knowledge/'),
    policy: fixture<PolicyRulesResponse>('policy/rules'),
    settings: fixture<AppSettingsResponse>('settings'),
    voice: fixture<import('./client').VoiceSession>('preview/voice'),
    commitments: fixture<import('./client').CommitmentList>('commitments'),
    scenarios: fixture<{ items: import('./client').DemoScenario[] }>('demo/scenarios').items,
    deliveries: new Map<number, number>(),
    invoiceTemplate,
    invoices: [] as InvoiceRecord[],
  }
}

export let state: ReturnType<typeof initialState>
export function reset() { state = initialState() }
export function nextId(items: { id: number }[]) { return Math.max(0, ...items.map((item) => item.id)) + 1 }

export function ledgerRows(month: string | null, search = '', verified = false): LedgerEntry[] {
  return state.entries.filter((entry) => (!month || entry.date.startsWith(month)) &&
    (!verified || entry.proof_tone === 'green') &&
    (!search || matches(search, entry.record_code, entry.description, entry.counterparty_name, entry.reference_no)))
}

export function approvalCounts(): ApprovalCounts {
  const count = (status: Approval['status']) => state.approvals.filter((item) => item.status === status).length
  const needs_approval = count('pending')
  const blocked = count('blocked')
  return { all: state.approvals.length, needs_approval, blocked, auto_posted: count('auto_posted'),
    decided: count('approved') + count('rejected'), open: needs_approval + blocked }
}

export function followCounts() {
  return Object.fromEntries(tabs.map((tab) => [tab, state.followUps.filter((item) => item.tab === tab &&
    item.status !== 'paid' && item.status !== 'resolved').length])) as Record<FollowUpTab, number>
}

export function followList(tab: FollowUpTab): FollowUpList {
  const base = fixture<FollowUpList>(`follow-ups?tab=${tab}`)
  const all = state.followUps.filter((item) => item.tab === tab)
  const closed = all.filter((item) => item.status === 'paid' || item.status === 'resolved')
  const open = all.filter((item) => !closed.includes(item))
  const approvable = open.filter((item) => item.status === 'needs_ok')
  const sum = (items: FollowUpDetail[]) => items.reduce((total, item) => total + item.amount_sen, 0)
  const groups = base.groups.map((group) => {
    const items = open.filter((item) => item.status === group.key)
    return { ...group, items, count: items.length }
  })
  return { ...base, groups, counts: followCounts(), approvable_ids: approvable.map((item) => item.id),
    summary: { ...base.summary, open_count: open.length, open_amount_sen: sum(open),
      needs_you: approvable.length, closed_amount_sen: sum(closed), closed_count: closed.length },
    closed: { ...base.closed, items: closed, count: closed.length, amount_sen: sum(closed) }, server_now: stamp() }
}

export function threadSummary(thread: InboxThreadDetail): InboxThreadSummary {
  const pending = thread.pending_draft
  return { ...thread, has_pending_draft: pending?.status === 'pending', pending_approval_id: pending?.approval_id ?? null }
}

export function recordEvent(recordCode: string | null, title: string, detail: string, tier: Approval['tier'] | null = null) {
  const entry: ActivityItem = { id: nextId(state.activity), at: stamp(), actor_type: 'human', actor_name: 'You · Preview',
    step_title: title, summary: detail, tier, record_code: recordCode }
  state.activity.unshift(entry)
  const name = title.includes('capture') ? 'capture.processed' : title.includes('reminder') ? 'chaser.drafted' : 'approval.decided'
  window.dispatchEvent(new Event(name))
  const record = state.audit.records.find((item) => item.record_code === recordCode)
  if (record) {
    record.steps.push({ id: entry.id, at: entry.at, actor_type: entry.actor_type, actor_name: entry.actor_name,
      step_title: title, summary: detail, tier, details: null })
    record.step_count = record.steps.length
    record.last_at = entry.at
  }
}
