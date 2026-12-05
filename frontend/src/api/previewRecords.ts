import type { Approval, AuditRecord, AuditSummary, BankImportResult, CaptureResult, DecidePayload, FollowUpActionResult, FollowUpDetail, LedgerEntry, ProofDetail, TransactionEditPayload } from './client'
import { approvalCounts, followCounts, nextId, recordEvent, stamp, state } from './previewState'

export function find<T extends { id: number }>(items: T[], id: number): T {
  const item = items.find((entry) => entry.id === id)
  if (!item) throw new Error('This sample record is unavailable.')
  return item
}

export function decide(id: number, input: DecidePayload) {
  const item = find(state.approvals, id)
  if (item.status !== 'pending' && !(item.status === 'blocked' && input.decision === 'override' && input.reason?.trim())) {
    throw new Error('This sample approval is no longer available.')
  }
  if (input.draft && item.draft) Object.assign(item.draft, input.draft)
  if (input.edits) Object.assign(item, input.edits)
  if (input.amount_sen !== undefined) item.amount_sen = input.amount_sen
  item.status = input.decision === 'reject' ? 'rejected' : 'approved'
  item.decided_at = stamp()
  item.decided_by = 'Preview'
  item.decided_via = 'ui'
  item.decision_note = input.reason ?? null
  if (item.status === 'approved' && item.draft) {
    item.send_state = 'recorded'
    if (item.follow_up_id) {
      const followUp = find(state.followUps, item.follow_up_id)
      followUp.status = 'handling'
      followUp.status_title = 'Simulated reminder recorded'
    }
  }
  const entry = state.entries.find((record) => record.id === item.transaction_id)
  if (entry) {
    entry.approval_status = item.status
    entry.amount_sen = item.amount_sen
  }
  recordEvent(item.record_code, `Simulated ${item.status === 'approved' ? 'approval' : 'rejection'}`, item.title, item.tier)
  return { approval: item, counts: approvalCounts() }
}

export function capture(channel: 'web' | 'text' | 'voice', input: string, sample?: 'duplicate' | 'faded'): CaptureResult {
  const id = nextId(state.approvals)
  const transactionId = nextId(state.entries)
  const code = `FN-${1000 + id}`
  const at = stamp()
  const date = at.slice(0, 10)
  const amount = /\bRM\s*(\d+(?:\.\d{1,2})?)/i.exec(input)?.[1]
  const amountSen = amount ? Math.round(Number(amount) * 100) : 8_450
  const limit = state.policy.rules.find((rule) => rule.rule_key === 'confident_and_small' && rule.enabled)
  const ruleAmount = limit?.params.max_amount_sen ?? 20_000
  const tier: Approval['tier'] = sample === 'duplicate' ? 'red' : channel === 'text' && amountSen < ruleAmount && !sample && limit ? 'green' : 'amber'
  const status = tier === 'green' ? 'auto_posted' : tier === 'red' ? 'blocked' : 'pending'
  const reason = tier === 'green' ? 'The sample amount is below the automatic posting threshold.'
    : tier === 'red' ? 'A synthetic invoice with this reference already exists.' : 'Review the extracted values for this sample capture.'
  const approval: Approval = {
    id, record_code: code, transaction_id: transactionId, agent_name: 'Collector', tier, status,
    title: sample === 'duplicate' ? 'Possible duplicate sample invoice' : 'Sample capture',
    subtitle: input, rationale: reason, action_type: sample === 'faded' ? 'pick_amount' : sample === 'duplicate' ? 'confirm_duplicate' : 'post_transaction',
    confidence: sample === 'faded' ? .68 : .97, amount_sen: amountSen, counterparty_name: 'Sample vendor',
    description: input, category: 'Supplies', date, reference_no: code, direction: 'out', type: 'expense', channel,
    fields: [{ key: 'description', label: 'Description', value: input, clarity: 'Clear', note: null }],
    alternatives_sen: sample === 'faded' ? [amountSen, amountSen + 5_000] : [], duplicate_of: null,
    document_warning: null, transcript: channel === 'voice' ? 'Sample transcript' : null, document: null,
    rule: { id: limit?.id ?? null, name: 'Preview policy', order_index: null, tier }, decided_by: null,
    decided_via: null, decided_at: null, decision_note: null, created_at: at, draft: null, for_agent: null,
    follow_up_id: null, send_state: null, send_after: null, channel_out: null,
  }
  const entry: LedgerEntry = {
    id: transactionId, record_code: code, at, date, description: input, counterparty_name: approval.counterparty_name,
    reference_no: code, category: approval.category, type: 'expense', source: channel, direction: 'out', amount_sen: amountSen,
    proof_status: 'missing_receipt', proof_label: 'Missing proof', proof_tone: 'amber', approval_status: status,
    has_bank_line: false, adjusts_transaction_id: null, adjusts_record_code: null, adjustment_count: 0,
  }
  const detail: ProofDetail = {
    ...entry, title: 'Sample capture', subtitle: code, due_date: null, net_amount_sen: amountSen,
    financial_locked: false, editable_fields: ['description', 'category', 'counterparty_name', 'amount_sen'],
    adjustments: [], pill: { label: 'Missing proof', tone: 'amber' },
    cards: {
      quotation: { role: 'quotation', title: 'Quotation', present: false, flagged: false, document: null },
      invoice: { role: 'invoice', title: 'Invoice', present: false, flagged: false, document: null },
      bank: { role: 'bank_slip', title: 'Bank slip', present: false, flagged: false, document: null },
    },
    connectors: { quote_invoice: null, invoice_bank: null }, variance: null, note: 'Sample intake is awaiting supporting proof.',
    accepted: false, approval: { id, status, tier, title: approval.title }, actions: {
      credit_note: { available: false, amount_sen: 0, pending_approval_id: null }, accept_price: { available: false }, open_file: null,
    }, missing_receipt: true,
  }
  state.approvals.unshift(approval)
  state.entries.unshift(entry)
  state.proofs.unshift(detail)
  const audit: AuditRecord = { record_code: code, transaction_id: transactionId, approval_id: id, title: approval.title,
    amount_sen: amountSen, direction: 'out' as const, tier, status, step_count: 0, actors: ['Preview'], started_at: at,
    last_at: at, steps: [] }
  state.audit.records.unshift(audit)
  recordEvent(code, 'Simulated capture', reason, tier)
  return { record_code: code, tier, status, rule_key: 'preview', reason, duplicate_of: null, approval, audit,
    auditor: null, counts: approvalCounts() }
}

export function editLedger(id: number, body: TransactionEditPayload) {
  const detail = find(state.proofs, id)
  const entry = find(state.entries, id)
  const changes: Record<string, { before: unknown; after: unknown }> = {}
  for (const key of detail.editable_fields) {
    if (!(key in body)) continue
    const after = body[key as keyof TransactionEditPayload]
    changes[key] = { before: detail[key as keyof ProofDetail], after }
    Object.assign(detail, { [key]: after })
    if (key in entry) Object.assign(entry, { [key]: after })
  }
  recordEvent(detail.record_code, 'Simulated ledger edit', Object.keys(changes).join(', '))
  return { detail, changes }
}

export function creditNote(id: number) {
  const detail = find(state.proofs, id)
  const previous = detail.actions.credit_note.pending_approval_id
  if (previous) return { approval: find(state.approvals, previous), detail, counts: approvalCounts() }
  const source = state.approvals.find((item) => item.transaction_id === id) ?? state.approvals[0]
  const amount = detail.actions.credit_note.amount_sen || Math.abs(detail.variance?.total_diff_sen ?? 0)
  const approval: Approval = { ...source, id: nextId(state.approvals), record_code: detail.record_code,
    transaction_id: id, amount_sen: amount, tier: 'amber', title: 'Review a sample credit note request',
    status: 'pending', follow_up_id: null, action_type: 'request_credit_note', decided_at: null, send_state: null,
    created_at: stamp(), rationale: 'Review this draft before simulating approval.',
    draft: { channel: 'email', to: 'supplier@example.test', subject: 'Credit note request',
      body: `Please review the price variance on ${detail.reference_no ?? detail.record_code}.` } }
  detail.actions.credit_note.pending_approval_id = approval.id
  state.approvals.unshift(approval)
  recordEvent(detail.record_code, 'Simulated credit-note draft', approval.title, 'amber')
  return { approval, detail, counts: approvalCounts() }
}

export function updateFollowUp(id: number, action: string, draft?: Partial<NonNullable<FollowUpDetail['draft']>>): FollowUpActionResult {
  const follow_up = find(state.followUps, id)
  const approval = state.approvals.find((item) => item.id === follow_up.approval_id)
  if (action === 'approve-send') {
    if (follow_up.draft && draft) Object.assign(follow_up.draft, draft)
    if (approval?.status === 'pending') decide(approval.id, { decision: 'approve' })
    const deadline = Date.now() + 8_000
    state.deliveries.set(id, deadline)
    Object.assign(follow_up, { status: 'handling', status_title: 'Reminder recorded in preview', status_tone: 'green',
      send_after: new Date(deadline).toISOString(), scheduled_approval_id: approval?.id ?? id, undo_ms_left: 8_000 })
  } else if (action === 'undo-send') {
    if ((state.deliveries.get(id) ?? 0) < Date.now()) throw new Error('The preview undo window has closed.')
    if (approval) approval.status = 'pending'
    state.deliveries.delete(id)
    Object.assign(follow_up, { status: 'needs_ok', status_title: 'Needs your OK', status_tone: 'amber',
      send_after: null, scheduled_approval_id: null, undo_ms_left: 0 })
  } else if (action === 'mark-paid') {
    if (approval?.status === 'pending') approval.status = 'rejected'
    Object.assign(follow_up, { status: follow_up.tab === 'ar_overdue' ? 'paid' : 'resolved',
      status_title: 'Resolved in preview', status_tone: 'green', closed_at: stamp() })
  } else {
    Object.assign(follow_up, { status: 'needs_ok', status_title: 'Needs your OK', status_tone: 'amber' })
  }
  recordEvent(follow_up.record_code, `Simulated ${action.replaceAll('-', ' ')}`, follow_up.counterparty_name)
  return { follow_up, counts: followCounts(), approval_counts: approvalCounts() }
}

export function importStatement(file: File, text: string): BankImportResult {
  const rows = text.trim().split(/\r?\n/).filter(Boolean).length - 1
  if (rows < 1) throw new Error('Choose a CSV with a header and at least one sample row.')
  const audit: AuditSummary = { matched: 0, by_method: {}, merged: 0, created: 0, missing_receipts: 0,
    mismatches: 0, blocked: 0, double_payments: 0, evaluated: [], llm_error: null }
  recordEvent(null, 'Simulated CSV import', file.name)
  return { import: { document_id: null, filename: file.name, account_name: 'Preview bank account', total_rows: rows,
    new_lines: rows, duplicate_lines: 0, period_start: null, period_end: null, money_in_sen: 0, money_out_sen: 0,
    warnings: ['Preview counted sample rows. Bank reconciliation is simulated.'], same_file_before: false },
    audit, month: state.ledger.month, counts: state.ledger.counts, bank_lines: state.ledger.bank_lines, approval_counts: approvalCounts() }
}
