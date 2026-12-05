import { KNOWLEDGE_KIND_LABEL, initials } from './client'
import type { BrainSearch, CompanyProfile, InboxListResponse, InboxTab, InboxThreadDetail, KnowledgeDoc, KnowledgeInput,
  MailDraftResult, Memory, MemoryScope, SendEmailResponse, SettingsPatchPayload, WorkspaceSummary } from './client'
import { fixture, matches, nextId, recordEvent, stamp, state, threadSummary } from './previewState'
import { find } from './previewRecords'

export function inbox(tab: InboxTab, query: string): InboxListResponse {
  const data = fixture<InboxListResponse>('mail/threads?tab=all')
  const threads = state.threads.map(threadSummary)
  const accepts = (item: typeof threads[number], view: InboxTab) => view === 'all' ||
    (view === 'inbox' && item.has_inbound) || (view === 'sent' && item.has_outbound) || (view === 'needs_ok' && item.has_pending_draft)
  const tabs = ['all', 'inbox', 'sent', 'needs_ok'] as const
  return { ...data, tab, counts: Object.fromEntries(tabs.map((view) => [view, threads.filter((item) => accepts(item, view)).length])) as InboxListResponse['counts'],
    threads: threads.filter((item) => accepts(item, tab) && matches(query, item.peer_name, item.subject, item.snippet)) }
}

export function draftMail(input: { to?: string; prompt?: string; instruction?: string }, thread?: InboxThreadDetail): MailDraftResult {
  return { to: thread?.reply_defaults.to ?? input.to ?? '', subject: thread?.reply_defaults.subject ?? 'Sample payment follow-up',
    body: input.instruction || input.prompt || 'Hi, could you confirm the payment date for the outstanding invoice? Thank you.',
    rationale: 'A sample draft for review.', drafted_by: 'Preview' }
}

export function sendMail(input: { to: string; subject: string; body: string; follow_up_id?: number }): SendEmailResponse {
  const id = nextId(state.approvals) + state.threads.length + 1000
  const at = stamp()
  const existing = state.threads.find((thread) => input.follow_up_id && thread.follow_up_id === input.follow_up_id)
  const threadId = existing?.id ?? `preview-${id}`
  const message = {
    id: String(id), message_id: null, direction: 'out' as const, from_name: 'Finance Preview',
    from_addr: 'finance@example.test', to_addr: input.to, original_to_addr: null, redirected: false,
    subject: input.subject, body_text: input.body, html_preview: null, at, status: 'recorded',
    classification: null, attachments: [], captured_records: [], meta: 'Simulated email',
  }
  const deadline = Date.now() + 8_000
  const thread: InboxThreadDetail = existing ?? {
    id: threadId, kind: 'email', follow_up_id: null, follow_up_tab: null, follow_up_status: null, record_code: null,
    transaction_id: null, invoice_ref: null, amount_sen: null, peer_name: input.to, peer_contact_name: null,
    peer_email: input.to, subject: input.subject, snippet: input.body, last_at: at, message_count: 0,
    has_inbound: false, has_outbound: true, classification: null, has_pending_draft: false,
    pending_approval_id: null, scheduled_approval_id: null, scheduled_kind: 'mail', undo_ms_left: 0,
    captured_records: [], inbound_highlight: null, channel_note: 'Preview outbox', messages: [],
    pending_draft: null, reply_defaults: { to: input.to, subject: `Re: ${input.subject}`, in_reply_to: null, references: null },
    actions: { can_mark_paid: false, mark_paid_label: null, can_open_follow_up: false, can_undo: false, undo_id: null, undo_kind: 'mail' },
  }
  thread.messages.push(message)
  thread.message_count = thread.messages.length
  thread.has_outbound = true
  thread.pending_draft = null
  if (!existing) state.threads.unshift(thread)
  state.deliveries.set(id, deadline)
  recordEvent(thread.record_code, 'Simulated email recorded', input.subject)
  return { approval_id: id, send_after: new Date(deadline).toISOString(), undo_ms_left: 8_000, to: input.to,
    delivered_to: input.to, redirected: false, subject: input.subject, thread_id: threadId }
}

export function undoMail(id: number) {
  if ((state.deliveries.get(id) ?? 0) < Date.now()) throw new Error('The preview undo window has closed.')
  state.deliveries.delete(id)
  for (const thread of state.threads) {
    thread.messages = thread.messages.filter((message) => message.id !== String(id))
    thread.has_outbound = thread.messages.some((message) => message.direction === 'out')
    thread.message_count = thread.messages.length
  }
  state.threads = state.threads.filter((thread) => thread.messages.length > 0 || thread.kind === 'follow_up')
  return { undone: true, approval_id: id }
}

export function memoryCounts() {
  const count = (status: Memory['status']) => state.memories.filter((item) => item.status === status).length
  return { active: count('active'), proposed: count('proposed'), archived: count('archived') }
}
export function addFact({ statement, scope, label }: { statement: string; scope: MemoryScope; label?: string }) {
  const id = nextId(state.memories)
  const memory: Memory = {
    ...state.memories[0], id, scope, statement, status: 'active', subject_key: `preview-${id}`,
    subject_label: label || 'Workspace', source: 'owner', evidence: [], evidence_codes: [],
    created_at: stamp(), updated_at: stamp(),
  }
  state.memories.unshift(memory)
  return { memory, counts: memoryCounts() }
}
export function updateMemory(id: number, action: string, input: { statement?: string }) {
  const memory = find(state.memories, id)
  if (input.statement) memory.statement = input.statement
  if (action === 'confirm') memory.status = 'active'
  if (action === 'forget') memory.status = 'archived'
  memory.updated_at = stamp()
  return { memory, counts: memoryCounts() }
}
export function docCounts() {
  const active = state.documents.filter((item) => item.status === 'active').length
  return { active, archived: state.documents.length - active }
}
export function saveDoc(input: Partial<KnowledgeInput>, id?: number, profile = false) {
  const existing = id ? find(state.documents, id) : state.documents.find((item) => profile && item.kind === 'company_profile')
  const kind = profile ? 'company_profile' : input.kind ?? existing?.kind ?? 'reference'
  const title = input.title || existing?.title || 'Company profile'
  const body = input.body ?? existing?.body ?? ''
  const document: KnowledgeDoc = {
    id: existing?.id ?? nextId(state.documents), title, kind, kind_label: KNOWLEDGE_KIND_LABEL[kind],
    body, counterparty_name: input.counterparty_name ?? existing?.counterparty_name ?? null,
    source: 'editor', source_label: 'Preview editor', status: 'active', version: (existing?.version ?? 0) + 1,
    chars: body.length, chunk_count: body ? 1 : 0,
    chunks: body ? [{ id: 1, ordinal: 1, heading: title, text: body, token_estimate: Math.ceil(body.length / 4), embedding_model: null }] : [],
    document_id: null, file_url: null, created_at: existing?.created_at ?? stamp(), updated_at: stamp(),
    indexed_at: stamp(), created_by: 'Preview',
  }
  if (existing) Object.assign(existing, document)
  else state.documents.push(document)
  return { document, counts: docCounts() }
}
export function profile(): CompanyProfile {
  const document = state.documents.find((item) => item.kind === 'company_profile')
  const seed = fixture<CompanyProfile>('brain/company-profile')
  return { ...seed, profile: document ?? seed.profile, company_name: state.settings.workspace.company_name ?? seed.company_name }
}
export function searchBrain(query: string): BrainSearch {
  const words = query.toLowerCase().match(/[\p{L}\p{N}]+/gu)?.filter((word) => word.length > 3) ?? []
  const chunks = state.documents.filter((document) => document.status === 'active').flatMap((document) =>
    (document.chunks ?? []).flatMap((chunk) => {
      const score = words.filter((word) => matches(word, document.title, document.counterparty_name, chunk.text)).length
      return score ? [{ chunk_id: chunk.id, document_id: document.id, title: document.title, kind: document.kind,
        kind_label: document.kind_label, counterparty: document.counterparty_name, source: document.source_label,
        heading: chunk.heading, section: chunk.heading, text: chunk.text, score, vector_score: null, text_rank: null,
        vector_rank: null, keyword_rank: null, coverage: score / words.length, relevant: true }] : []
    })).sort((a, b) => b.score - a.score).slice(0, 8)
  const memories = state.memories.filter((memory) => memory.status === 'active' && words.some((word) => matches(word, memory.statement, memory.subject_label)))
  return { query, chunks, memories, counterparty: null, min_similarity: 0 }
}
export function patchSettings(patch: SettingsPatchPayload) {
  const keys = Object.keys(patch)
  for (const group of [state.settings.ai, state.settings.voice, state.settings.brain, state.settings.telegram,
    state.settings.email, state.settings.automation, state.settings.workspace]) {
    for (const [key, value] of Object.entries(patch)) {
      if (!(key in group) || /(_api_key|_password|_bot_token)$/.test(key)) continue
      Object.assign(group, { [key]: value })
    }
  }
  if (patch.safety_buffer_sen !== undefined) state.policy.settings.safety_buffer_sen = patch.safety_buffer_sen
  return { ...state.settings, changed_fields: keys }
}
export function workspace(): WorkspaceSummary {
  const base = fixture<WorkspaceSummary>('workspace')
  const workspace = state.settings.workspace
  return { ...base, workspace_name: workspace.company_name ?? base.workspace_name,
    workspace_initials: initials(workspace.company_name ?? base.workspace_name), owner_name: workspace.owner_name ?? base.owner_name,
    owner_initials: initials(workspace.owner_name ?? base.owner_name), safety_buffer_sen: state.policy.settings.safety_buffer_sen }
}
