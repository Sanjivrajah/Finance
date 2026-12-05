import { formatRM } from './client'
import type { DashboardSummary, DecidePayload, FollowUpTab, InboxTab, InvoiceDraftInput, InvoiceTemplatePatch, LedgerResponse, Runway,
  TreasurySummary, VoiceCard, VoiceToolResult, VoiceTurnResult } from './client'
import { approvalCounts, fixture, followCounts, followList, initialize, ledgerRows, matches, nextId, recordEvent, reset,
  stamp, state, tabs } from './previewState'
import { capture, creditNote, decide, editLedger, find, importStatement, updateFollowUp } from './previewRecords'
import { savePreviewInvoice, savePreviewInvoiceLogo, savePreviewInvoiceTemplate } from './previewInvoices'
import { addFact, docCounts, draftMail, inbox, memoryCounts, patchSettings, profile, saveDoc, searchBrain, sendMail,
  undoMail, updateMemory, workspace } from './previewCompany'

const base = 'https://preview.finance.test'
let card: VoiceCard | null = null
let lastVoiceSend: number[] = []

function input<T>(init: RequestInit): T {
  return (typeof init.body === 'string' ? JSON.parse(init.body) : {}) as T
}
function fileOf(init: RequestInit) {
  const file = init.body instanceof FormData ? init.body.get('file') : null
  if (!(file instanceof File)) throw new Error('Choose a sample file to continue.')
  return file
}
function countsForLedger(entries: ReturnType<typeof ledgerRows>) {
  return { all: entries.length, proof_found: entries.filter((entry) => entry.proof_tone === 'green').length,
    missing_receipt: entries.filter((entry) => entry.proof_status === 'missing_receipt').length,
    mismatch: entries.filter((entry) => entry.proof_status === 'mismatch').length }
}

function dashboard() {
  const summary = fixture<DashboardSummary>('dashboard/summary')
  const needsYou = summary.needs_you.filter((entry) => state.approvals.some((item) =>
    item.id === entry.approval_id && (item.status === 'pending' || item.status === 'blocked')))
  return { ...summary, needs_you: needsYou, needs_you_total: approvalCounts().open,
    activity: state.activity.slice(0, 12), activity_count: state.activity.length, follow_ups_needing_you: followCounts().ar_overdue,
    heads_up: { ...summary.heads_up, safety_buffer_sen: state.policy.settings.safety_buffer_sen } }
}

function runway(search: URLSearchParams) {
  const days = search.get('days') ?? '30'
  const run = fixture<Runway>(`treasury/runway?days=${days}`)
  const selectedIds = search.has('include_fixes')
    ? (search.get('include_fixes') || '').split(',').filter(Boolean).map(Number)
    : run.fixes.suggested_ids
  const candidates = run.fixes.candidates.map((item) => ({ ...item, selected: selectedIds.includes(item.follow_up_id) }))
  const selected = candidates.filter((item) => item.selected)
  const extra = selected.reduce((total, item) => total + item.amount_sen, 0)
  const buffer = state.policy.settings.safety_buffer_sen
  const firstProjected = run.bars.find((bar) => bar.kind === 'projected')?.date
  const bars = run.bars.map((bar) => {
    const withFixes = bar.kind === 'projected' ? extra : 0
    return { ...bar, below_buffer: bar.balance_sen < buffer, with_fixes_below_buffer: bar.balance_sen + withFixes < buffer,
      with_fixes_sen: bar.balance_sen + withFixes, fixes_in_sen: bar.date === firstProjected ? extra : 0 }
  })
  const lowest = bars.filter((bar) => bar.kind !== 'confirmed').reduce((low, bar) => bar.with_fixes_sen < low.with_fixes_sen ? bar : low)
  return { ...run, buffer_sen: buffer, bars, fixes: { ...run.fixes, candidates,
    selected_ids: selectedIds, selected_total_sen: extra, closes_gap: lowest.with_fixes_sen >= buffer },
    kpis: { ...run.kpis, buffer: { ...run.kpis.buffer, amount_sen: buffer },
      with_fixes: { ...run.kpis.with_fixes, amount_sen: lowest.with_fixes_sen, date: lowest.date,
        above_buffer: lowest.with_fixes_sen >= buffer, selected_sen: extra, selected_count: selected.length } } }
}

function answer(text: string): VoiceTurnResult {
  const summary = dashboard()
  let reply: string
  card = null
  if (/remind|send/i.test(text)) {
    const item = state.followUps.find((entry) => entry.draft && entry.status === 'needs_ok')
    if (!item) reply = 'There are no sample reminders waiting for approval.'
    else {
      reply = `Here is a sample reminder for ${item.counterparty_name}. Review it before simulating the send.`
      card = { id: 'preview-reminder', state: 'pending', expires_at: new Date(Date.now() + 180_000).toISOString(),
        kind: 'message', badge: 'Preview', tone: 'amber', title: 'Approve this sample reminder?', subtitle: item.counterparty_name,
        amount_sen: item.amount_sen, amount: formatRM(item.amount_sen), draft: item.draft ?? undefined, note: 'This is a simulated action.',
        confirm_label: 'Simulate send', decline_label: 'Not now', say_hint: '', approval_id: item.approval_id, follow_up_ids: [item.id] }
    }
  } else if (/cash|payroll|runway/i.test(text)) {
    reply = `Cash today is ${formatRM(summary.heads_up.cash_today_sen)}. The sample forecast reaches ${formatRM(summary.heads_up.lowest_sen)}.`
  } else if (/approv|review/i.test(text)) {
    reply = `${approvalCounts().open} items need attention in the sample workspace.`
  } else {
    reply = 'Try asking about cash runway, what needs approval, or drafting a sample reminder.'
  }
  return { reply, results: [], card, unverified_amounts: [] }
}

function voiceConfirmation(confirm: boolean): VoiceToolResult {
  const pending = card?.state === 'pending' ? card : null
  const valid = pending && Date.parse(pending.expires_at) > Date.now()
  if (!valid) return { tool: 'preview_confirmation', status: 'refused', say: 'This preview confirmation expired.',
    output: {}, card: null, ui: {}, record_code: null }
  const followUps = confirm ? pending.follow_up_ids.map((id) => updateFollowUp(id, 'approve-send').follow_up) : []
  if (confirm) lastVoiceSend = pending.follow_up_ids
  card = { ...pending, state: confirm ? 'confirmed' : 'declined',
    title: confirm ? 'The reminder was recorded in the preview.' : 'Sample reminder cancelled.' }
  return { tool: 'preview_confirmation', status: confirm ? 'done' : 'cancelled',
    say: confirm ? 'The reminder was recorded in the preview.' : 'Sample reminder cancelled.',
    output: {}, card, ui: { pending_send: followUps }, record_code: null }
}

async function dispatch(path: string, init: RequestInit) {
  const url = new URL(path, base)
  const key = url.pathname.replace('/api/', '')
  const search = url.searchParams
  const q = search.get('q') ?? ''
  const method = init.method ?? 'GET'
  const [section, rawId, action, subAction] = key.split('/')
  const id = Number(rawId)

  if (section === 'invoices') {
    if (method === 'GET' && key === 'invoices/template') return state.invoiceTemplate
    if (method === 'GET' && key === 'invoices') return { invoices: state.invoices }
    if (method === 'GET' && key === 'invoices/customers') {
      return { customers: [
        { name: 'Kedai Maju', email: 'billing@kedaimaju.example', address: null },
        { name: 'Apex Trading', email: 'billing@apex.example', address: null },
      ] }
    }
    if (method === 'PUT' && key === 'invoices/template') return savePreviewInvoiceTemplate(input<InvoiceTemplatePatch>(init))
    if (method === 'POST' && key === 'invoices/template/logo') return savePreviewInvoiceLogo(fileOf(init))
    if (method === 'POST' && key === 'invoices') return { invoice: savePreviewInvoice(input<InvoiceDraftInput>(init)) }
    if (method === 'PUT' && Number.isSafeInteger(id) && !action) {
      return { invoice: savePreviewInvoice(input<InvoiceDraftInput>(init), id) }
    }
    throw new Error('This invoice action is unavailable in the offline preview.')
  }

  if (method === 'GET') {
    switch (key) {
      case 'workspace': return { ...workspace(), open_approvals: approvalCounts().open,
        follow_ups_needing_you: state.followUps.filter((item) => item.status === 'needs_ok').length }
      case 'health': return { app: 'Finance', status: 'preview', model_provider: 'fake', telegram_provider: 'fake', database_connected: false }
      case 'approvals': {
        const tab = search.get('tab') ?? 'all'
        const statuses: Record<string, string> = { needs_approval: 'pending', blocked: 'blocked', auto_posted: 'auto_posted' }
        return { counts: approvalCounts(), items: state.approvals.filter((item) =>
          (tab === 'all' || item.status === statuses[tab] || (tab === 'decided' && (item.status === 'approved' || item.status === 'rejected'))) &&
          matches(q, item.title, item.record_code, item.counterparty_name, item.reference_no)) }
      }
      case 'audit': {
        const days = Number(search.get('days')) || 90
        const since = Date.parse(fixture<DashboardSummary>('dashboard/summary').activity[0]?.at ?? stamp()) - days * 86_400_000
        const actor = search.get('agent')
        const tier = search.get('tier')
        return { ...state.audit, records: state.audit.records.filter((item) => Date.parse(item.last_at ?? '') >= since &&
          (!tier || item.tier === tier) && (!actor || item.actors.includes(actor)) && matches(q, item.record_code, item.title)) }
      }
      case 'dashboard/activity': return { items: state.activity.slice(0, Number(search.get('limit')) || 60) }
      case 'dashboard/summary': return dashboard()
      case 'policy/rules': return state.policy
      case 'settings': return state.settings
      case 'demo/scenarios': return { items: state.scenarios }
      case 'transactions': {
        const month = search.get('month') ?? state.ledger.month
        const all = ledgerRows(month)
        return { ...state.ledger, month, month_label: state.ledger.months.find((item) => item.month === month)?.label ?? null,
          counts: countsForLedger(all), entries: ledgerRows(month, q, search.has('filter')) } satisfies LedgerResponse
      }
      case 'follow-ups': return followList((search.get('tab') ?? tabs[0]) as FollowUpTab)
      case 'commitments': return state.commitments
      case 'treasury/runway': return runway(search)
      case 'treasury/summary': {
        const days = search.get('days') ?? '365'
        const supported = ['7', '14', '30', '60', '90', '365'].includes(days) ? days : '365'
        const summary = fixture<TreasurySummary>(`treasury/summary?days=${supported}`)
        if (!search.has('start_date')) return summary
        const start = search.get('start_date') ?? summary.range.start_date
        const end = search.get('end_date') ?? summary.range.end_date
        const bars = summary.bars.filter((bar) => bar.date >= start && bar.date <= end)
        const plus = bars.reduce((sum, bar) => sum + bar.inflow_sen, 0)
        const minus = bars.reduce((sum, bar) => sum + bar.outflow_sen, 0)
        return { ...summary, bars, range: { ...summary.range, start_date: start, end_date: end, days: bars.length },
          kpis: { ...summary.kpis, inflow_sen: plus, outflow_sen: minus, net_change_sen: plus - minus,
            closing_balance_sen: bars.at(-1)?.closing_balance_sen ?? 0 } }
      }
      case 'mail/threads': return inbox((search.get('tab') ?? 'all') as InboxTab, q)
      case 'brain/company-profile': return profile()
      case 'brain/search': return searchBrain(q)
      case 'brain/knowledge': return { items: state.documents.filter((item) => item.status === (search.get('status') ?? 'active') &&
        matches(q, item.title, item.counterparty_name, item.body)), counts: docCounts() }
      case 'brain/memories': return { items: state.memories.filter((item) => item.status === (search.get('status') ?? 'active') &&
        matches(q, item.statement, item.subject_label)), counts: memoryCounts() }
    }
    if (section === 'transactions') return find(state.proofs, id)
    if (section === 'follow-ups') return find(state.followUps, id)
    if (key.startsWith('brain/knowledge/')) return find(state.documents, Number(action))
    if (key.startsWith('brain/memories/')) return find(state.memories, Number(action))
    if (key.startsWith('mail/threads/')) {
      const thread = state.threads.find((item) => item.id === decodeURIComponent(action))
      if (!thread) throw new Error('This sample conversation is unavailable.')
      return thread
    }
    return fixture(key)
  }

  if (key === 'demo/reset') {
    reset()
    card = null
    lastVoiceSend = []
    return approvalCounts()
  }
  if (section === 'demo' && rawId === 'inject') {
    const scenario = state.scenarios.find((item) => item.key === action)
    if (!scenario) throw new Error('This sample scenario is unavailable.')
    const already = scenario.injected
    let open = null
    if (!already) {
      const created = capture('web', scenario.label, action === 'duplicate_invoice' ? 'duplicate' : action === 'faded_receipt' ? 'faded' : undefined)
      scenario.injected = true
      scenario.record_code = created.record_code
      open = { screen: 'approvals', id: created.approval.id }
    }
    return { scenario: scenario.key, label: scenario.label, status: already ? 'already_injected' : 'injected',
      summary: `Preview scenario: ${scenario.label}`, record_code: scenario.record_code, open, scenarios: state.scenarios }
  }
  if (key === 'approvals/batch-approve') {
    const approved: { id: number; title: string }[] = []
    const skipped: { id: number; reason: string }[] = []
    for (const id of input<{ ids: number[] }>(init).ids) {
      const item = state.approvals.find((approval) => approval.id === id)
      if (item?.status === 'pending' && item.action_type !== 'pick_amount' && !item.draft) {
        decide(id, { decision: 'approve' })
        approved.push({ id, title: item.title })
      } else skipped.push({ id, reason: 'Review individually in the preview.' })
    }
    return { approved, skipped, counts: approvalCounts() }
  }
  if (section === 'approvals' && action === 'decide') return decide(id, input<DecidePayload>(init))
  if (section === 'capture') {
    if (rawId === 'text') return capture('text', input<{ text: string }>(init).text)
    return capture(rawId === 'voice' ? 'voice' : 'web', fileOf(init).name)
  }
  if (key === 'bank/import') {
    const file = fileOf(init)
    return importStatement(file, await file.text())
  }
  if (section === 'transactions') {
    if (action === 'request-credit-note') return creditNote(id)
    if (method === 'PATCH') return editLedger(id, input(init))
    if (action === 'accept-price') {
      const detail = find(state.proofs, id)
      const entry = find(state.entries, id)
      detail.accepted = true
      if (detail.variance) detail.variance.accepted = true
      detail.actions.accept_price.available = false
      entry.proof_tone = 'green'
      entry.proof_label = 'Price accepted in preview'
      recordEvent(detail.record_code, 'Simulated price acceptance', input<{ reason?: string }>(init).reason || 'Price accepted.', 'green')
      return { detail, counts: approvalCounts() }
    }
    if (action === 'adjustments') {
      if (!(init.body instanceof FormData)) throw new Error('Enter the adjustment details.')
      const original = find(state.proofs, id)
      const amount = Number(init.body.get('amount_sen'))
      const result = capture('text', `Adjustment for ${original.record_code} · RM ${amount / 100}`)
      const adjustment = find(state.proofs, result.approval.transaction_id!)
      adjustment.adjusts_transaction_id = id
      adjustment.adjusts_record_code = original.record_code
      return { detail: original, adjustment }
    }
  }
  if (section === 'follow-ups') return updateFollowUp(id, action, input<{ draft?: Partial<NonNullable<import('./client').FollowUpDetail['draft']>> }>(init).draft)
  if (key === 'treasury/send-gap-reminders') {
    const ids = input<{ follow_up_ids?: number[] }>(init).follow_up_ids ?? dashboard().heads_up.fix_ids
    const follow_ups = ids.map((id) => updateFollowUp(id, 'approve-send').follow_up)
    return { sent: ids, skipped: [], follow_ups, counts: followCounts(), approval_counts: approvalCounts() }
  }
  if (section === 'commitments') {
    const items = state.commitments.items
    if (method === 'DELETE') state.commitments.items = items.filter((item) => item.id !== id)
    else {
      const body = input<import('./client').CommitmentInput>(init)
      if (method === 'PUT') Object.assign(find(items, id), body, { due_label: `Day ${body.due_day}` })
      else items.push({ ...body, id: nextId(items), due_label: `Day ${body.due_day}`, next_date: null })
    }
    const metrics = state.commitments
    metrics.monthly_out_sen = metrics.items.filter((item) => item.direction === 'out').reduce((sum, item) => sum + item.amount_sen, 0)
    metrics.monthly_in_sen = metrics.items.filter((item) => item.direction === 'in').reduce((sum, item) => sum + item.amount_sen, 0)
    return { ...metrics, commitment: method === 'PUT' ? find(metrics.items, id) : metrics.items.at(-1), deleted: id }
  }
  if (key === 'workspace/settings') {
    Object.assign(state.policy.settings, input(init))
    state.settings.workspace.safety_buffer_sen = state.policy.settings.safety_buffer_sen
    return state.policy.settings
  }
  if (section === 'policy' && rawId === 'rules') {
    const rule = find(state.policy.rules, Number(action))
    Object.assign(rule, input(init))
    recordEvent(null, 'Simulated policy update', rule.name)
    return { rule, simulation: state.policy.simulation }
  }
  if (key === 'settings') return patchSettings(input(init))
  if (section === 'settings') {
    if (rawId === 'test') return { ok: true, mode: 'preview', message: 'Simulated check. No external service was contacted.' }
    return { ok: true, checked: state.documents.length, rebuilt_documents: 0, chunks: 0, memories: state.memories.length,
      model: 'preview', message: 'The local sample index is available.' }
  }
  if (key === 'brain/company-profile') {
    saveDoc(input(init), undefined, true)
    return profile()
  }
  if (section === 'brain' && rawId === 'memories') return action ? updateMemory(Number(action), subAction, input(init)) : addFact(input(init))
  if (section === 'brain' && rawId === 'knowledge') {
    if (action === 'upload') {
      const file = fileOf(init)
      const body = file.name.toLowerCase().endsWith('.pdf') ? 'Sample PDF source. Text extraction is simulated.' : (await file.text()).slice(0, 15_000)
      return saveDoc({ title: file.name, body })
    }
    if (subAction === 'archive') {
      const document = find(state.documents, Number(action))
      document.status = 'archived'
      return { document, counts: docCounts() }
    }
    return saveDoc(input(init), action ? Number(action) : undefined)
  }
  if (section === 'mail') {
    if (rawId === 'send' && subAction === 'undo') return undoMail(Number(action))
    if (rawId === 'send') return sendMail(input(init))
    if (key.endsWith('ai-draft')) return draftMail(input(init), state.threads.find((item) => item.id === decodeURIComponent(action || '')))
    if (rawId === 'poll-now') return { checked: 0, results: [] }
    if (rawId === 'simulate') {
      const followUpId = init.body instanceof FormData ? Number(init.body.get('follow_up_id')) : 0
      const followUp = state.followUps.find((item) => item.id === followUpId)
      if (followUp && init.body instanceof FormData) followUp.conversation.push({ at: stamp(), who: followUp.counterparty_name,
        direction: 'in', channel: 'email', text: String(init.body.get('body') || 'Sample reply'), meta: 'Simulated reply', status: null })
      else {
        const sample = capture('web', 'Simulated inbound supplier document')
        return { ok: true, kind: 'preview', record_code: sample.record_code, follow_up: null, follow_up_id: null }
      }
      return { ok: true, kind: 'preview', follow_up: followUp, follow_up_id: followUpId, record_code: followUp?.record_code }
    }
  }
  if (section === 'telegram') {
    const sample = capture('web', 'Simulated receipt from Telegram')
    return { result: { ok: true, record_code: sample.record_code, resolved: [] }, bot_replies: [{ text: 'Sample receipt recorded.' }] }
  }
  if (section === 'voice') {
    if (key === 'voice/session') { card = null; lastVoiceSend = []; return state.voice }
    if (key === 'voice/tools/undo_last_send') {
      if (!lastVoiceSend.length) throw new Error('There is no sample reminder to undo.')
      const undone = lastVoiceSend
      undone.forEach((id) => updateFollowUp(id, 'undo-send'))
      lastVoiceSend = []
      return { tool: 'undo_last_send', status: 'done', say: 'Simulated reminder undone.',
        output: {}, card: null, ui: { undone }, record_code: null } satisfies VoiceToolResult
    }
    if (key === 'voice/turn') return answer(input<{ text: string }>(init).text)
    if (rawId === 'confirmations') return voiceConfirmation(input<{ decision: string }>(init).decision === 'confirm')
    if (subAction === 'end' || (rawId === 'session' && key.endsWith('/end'))) return { session_id: action, duration: 'Preview', cost_usd: null }
    if (rawId === 'transcript') return { id: 1, unverified_amounts: [], unconfirmed_claim: false, control_intent: null }
  }
  throw new Error('This action is unavailable in the offline preview.')
}

export async function previewRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  await initialize()
  return structuredClone(await dispatch(path, init)) as T
}

export function previewProofUrl(documentId: string) {
  return fixture<Record<string, string>>('preview/files')[documentId] ?? null
}

export function previewLedgerExport(month: string | null, format: 'csv' | 'zip') {
  if (format === 'zip' && month && state.ledger.months.some((item) => item.month === month)) {
    return `/preview-proof/ledger-${month}.zip`
  }
  const rows = ledgerRows(month).map((entry) => [entry.record_code, entry.date, entry.description, entry.counterparty_name,
    entry.direction, entry.amount_sen, entry.proof_label])
  const csv = [['Record', 'Date', 'Description', 'Counterparty', 'Direction', 'Amount (sen)', 'Proof'], ...rows]
    .map((row) => row.map((value) => {
      const text = String(value ?? '')
      return `"${(/^[=+\-@]/.test(text.trimStart()) ? "'" + text : text).replaceAll('"', '""')}"`
    }).join(',')).join('\r\n')
  return 'data:text/csv;charset=utf-8,' + encodeURIComponent(csv)
}
