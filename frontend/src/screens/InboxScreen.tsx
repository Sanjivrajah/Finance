import { SentInvoiceEmails } from './InvoiceActivity.tsx'
import { useEffect, useRef, useState } from 'react'
import {
  aiDraftNewEmail,
  aiDraftThreadReply,
  approveSend,
  decideApproval,
  fetchInboxThread,
  fetchInboxThreads,
  fetchMailStatus,
  formatDay,
  formatRM,
  formatTime,
  initials,
  markPaid,
  pollMailNow,
  sendInboxEmail,
  simulateEmailReply,
  simulateInboundEmail,
  type InboxContact,
  type InboxListResponse,
  type InboxTab,
  type InboxThreadDetail,
  type InboxThreadSummary,
  type MailStatus,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { InvoiceComposerModal } from '../components/LiveInvoiceComposerModal.tsx'
import { invoiceApiEnabled } from '../api/liveInvoices.ts'
import type { PendingSend } from '../components/UndoToast.tsx'
import { pendingFrom } from './followUpSend.ts'

interface Props {
  refreshKey: number
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
  onOpenAudit: (recordCode: string) => void
  onOpenFollowUp: (followUpId: number) => void
}

const TABS: { key: InboxTab; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'inbox', label: 'Inbox' },
  { key: 'sent', label: 'Sent' },
  { key: 'needs_ok', label: 'Needs OK' },
]

const BADGE_MAP: Record<string, { label: string; tone: 'green' | 'amber' | 'red' | 'accent' | 'neutral' }> = {
  payment_proof: { label: 'Payment proof', tone: 'green' },
  credit_note_issued: { label: 'Credit note', tone: 'green' },
  credit_note: { label: 'Credit note', tone: 'green' },
  promise_to_pay: { label: 'Promise to pay', tone: 'accent' },
  promise: { label: 'Promise to pay', tone: 'accent' },
  dispute: { label: 'Dispute', tone: 'red' },
  price_refusal: { label: 'Price refusal', tone: 'red' },
  question: { label: 'Question', tone: 'amber' },
  out_of_office: { label: 'Out of office', tone: 'neutral' },
  intake_document: { label: 'Document', tone: 'accent' },
  intake_bank_csv: { label: 'Bank CSV', tone: 'accent' },
  intake_text: { label: 'Expense note', tone: 'accent' },
  intake_mixed: { label: 'Documents + CSV', tone: 'accent' },
  sent: { label: 'Sent', tone: 'green' },
  recorded: { label: 'Outbox', tone: 'neutral' },
  scheduled: { label: 'Sending…', tone: 'green' },
  failed: { label: 'Failed', tone: 'red' },
}

const PILL_TONE = {
  green: 'auto',
  amber: 'ask',
  red: 'block',
  accent: 'accent',
  neutral: 'neutral',
} as const

function threadBadge(t: InboxThreadSummary): { label: string; tone: 'green' | 'amber' | 'red' | 'accent' | 'neutral' } {
  if (t.undo_ms_left > 0) return { label: 'Sending…', tone: 'green' }
  if (t.has_pending_draft) return { label: 'Needs OK', tone: 'amber' }
  if (t.classification && BADGE_MAP[t.classification]) return BADGE_MAP[t.classification]
  if (t.has_inbound) return { label: 'Received', tone: 'accent' }
  return { label: 'Sent', tone: 'neutral' }
}

const COMPOSE_CHIPS = [
  'Ask for a quick payment update on the overdue invoice',
  'Share our Maybank transfer details for settlement',
  'Thank them for sending the invoice and confirm we received it',
  'Request a credit note for the price difference',
]

export function InboxScreen({ refreshKey, onChanged, onToast, onScheduled, onOpenAudit, onOpenFollowUp }: Props) {
  const [tab, setTab] = useState<InboxTab>('all')
  const [composingInvoice, setComposingInvoice] = useState(false)
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [loadedList, setLoadedList] = useState<{ response: InboxListResponse; refreshKey: number } | null>(null)
  const list = loadedList?.response
  const [mailStatus, setMailStatus] = useState<MailStatus | null>(null)
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<InboxThreadDetail | null>(null)
  const [composing, setComposing] = useState(false)
  const composingRef = useRef(composing)
  useEffect(() => {
    composingRef.current = composing
  }, [composing])
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(search), 250)
    return () => window.clearTimeout(timer)
  }, [search])
  const [polling, setPolling] = useState(false)
  const [simMenuOpen, setSimMenuOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Pending AI draft editing state (for threads with a waiting Chaser approval)
  const [pendingKey, setPendingKey] = useState('')
  const [pendingForm, setPendingForm] = useState({ to: '', subject: '', body: '' })

  // Inline reply composer state (write yourself OR ask AI to draft reply)
  const [replyKey, setReplyKey] = useState('')
  const [replyForm, setReplyForm] = useState({ to: '', subject: '', body: '' })
  const [replyDraftedBy, setReplyDraftedBy] = useState('human')
  const [replyRationale, setReplyRationale] = useState<string | null>(null)
  const [replyAiInstruction, setReplyAiInstruction] = useState('')

  // Compose new email state
  const [composeForm, setComposeForm] = useState({ to: '', recipientName: '', subject: '', body: '' })
  const [composeFollowUpId, setComposeFollowUpId] = useState<number | null>(null)
  const [composePrompt, setComposePrompt] = useState('')
  const [composeDraftedBy, setComposeDraftedBy] = useState('human')
  const [composeRationale, setComposeRationale] = useState<string | null>(null)

  // HTML preview toggle per message ID
  const [htmlViewIds, setHtmlViewIds] = useState<Record<string, boolean>>({})
  const [busy, setBusy] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchMailStatus()
      .then((s) => !cancelled && setMailStatus(s))
      .catch(() => {
        /* non-blocking */
      })
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  useEffect(() => {
    let cancelled = false
    fetchInboxThreads(tab, debouncedSearch)
      .then((res) => {
        if (cancelled) return
        setLoadedList({ response: res, refreshKey })
        setError(null)
        if (!composingRef.current) {
          setSelectedId((cur) => (cur && res.threads.some((t) => t.id === cur) ? cur : res.threads[0]?.id ?? null))
        }
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load inbox'))
    return () => {
      cancelled = true
    }
  }, [tab, debouncedSearch, refreshKey])

  const activeThreadId = loadedList?.refreshKey === refreshKey && list?.threads.some((thread) => thread.id === selectedId)
    ? selectedId
    : null

  useEffect(() => {
    if (!activeThreadId || composing) return
    let cancelled = false
    fetchInboxThread(activeThreadId)
      .then((d) => {
        if (!cancelled) setDetail(d)
      })
      .catch(() => {
        if (!cancelled) setDetail(null)
      })
    return () => {
      cancelled = true
    }
  }, [activeThreadId, composing])

  const shownDetail = !composing && detail && detail.id === selectedId ? detail : null

  // Sync editable pending draft form when thread/draft changes (state adjustment during render)
  const nextPendingKey = shownDetail?.pending_draft
    ? `${shownDetail.id}:${shownDetail.pending_draft.approval_id ?? 'none'}:${shownDetail.pending_draft.body}`
    : ''
  if (nextPendingKey && nextPendingKey !== pendingKey) {
    setPendingKey(nextPendingKey)
    setPendingForm({
      to: shownDetail!.pending_draft!.to,
      subject: shownDetail!.pending_draft!.subject,
      body: shownDetail!.pending_draft!.body,
    })
  }

  // Sync reply composer defaults when switching threads
  const nextReplyKey = shownDetail ? `${shownDetail.id}:${shownDetail.reply_defaults.to}:${shownDetail.reply_defaults.subject}` : ''
  if (nextReplyKey && nextReplyKey !== replyKey) {
    setReplyKey(nextReplyKey)
    setReplyForm({
      to: shownDetail!.reply_defaults.to,
      subject: shownDetail!.reply_defaults.subject,
      body: '',
    })
    setReplyDraftedBy('human')
    setReplyRationale(null)
    setReplyAiInstruction('')
  }

  async function handleCheckInbox() {
    setPolling(true)
    try {
      const res = await pollMailNow()
      const fresh = res.results.filter((r) => r.kind && r.kind !== 'duplicate' && r.kind !== 'ignored')
      onToast(
        fresh.length
          ? `Inbox checked · ${fresh.length} new email${fresh.length === 1 ? '' : 's'} received`
          : 'Inbox checked · no new emails',
      )
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not check inbox')
    } finally {
      setPolling(false)
    }
  }

  async function handleAiReply(instructionOverride?: string) {
    if (!shownDetail) return
    setBusy('ai-reply')
    setError(null)
    try {
      const instr = instructionOverride !== undefined ? instructionOverride : replyAiInstruction
      const draft = await aiDraftThreadReply(shownDetail.id, instr)
      setReplyForm({ to: draft.to || replyForm.to, subject: draft.subject || replyForm.subject, body: draft.body })
      setReplyDraftedBy(draft.drafted_by)
      setReplyRationale(draft.rationale)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not draft reply')
    } finally {
      setBusy(null)
    }
  }

  async function handleSendReply() {
    if (!shownDetail) return
    setBusy('send-reply')
    setError(null)
    try {
      const res = await sendInboxEmail({
        to: replyForm.to,
        subject: replyForm.subject,
        body: replyForm.body,
        follow_up_id: shownDetail.follow_up_id,
        in_reply_to: shownDetail.reply_defaults.in_reply_to,
        references: shownDetail.reply_defaults.references,
        drafted_by: replyDraftedBy,
      })
      onScheduled({
        ids: [res.approval_id],
        kind: 'mail',
        message: `Email to ${shownDetail.peer_name} · “${res.subject}”`,
        deadline: Date.now() + res.undo_ms_left,
        channel: 'email',
      })
      setReplyForm((prev) => ({ ...prev, body: '' }))
      setReplyRationale(null)
      setReplyAiInstruction('')
      setReplyDraftedBy('human')
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send reply')
    } finally {
      setBusy(null)
    }
  }

  async function handleApprovePending() {
    if (!shownDetail?.follow_up_id || !shownDetail.pending_draft) return
    setBusy('approve-pending')
    setError(null)
    try {
      const edits: { to?: string; subject?: string; body?: string } = {}
      if (pendingForm.to.trim() !== shownDetail.pending_draft.to.trim()) edits.to = pendingForm.to.trim()
      if (pendingForm.subject.trim() !== shownDetail.pending_draft.subject.trim()) edits.subject = pendingForm.subject.trim()
      if (pendingForm.body.trim() !== shownDetail.pending_draft.body.trim()) edits.body = pendingForm.body.trim()
      const res = await approveSend(shownDetail.follow_up_id, Object.keys(edits).length ? edits : undefined)
      const pending = pendingFrom([res])
      if (pending) onScheduled(pending)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not approve draft')
    } finally {
      setBusy(null)
    }
  }

  async function handleRejectPending() {
    if (!shownDetail?.pending_draft?.approval_id) return
    setBusy('reject-pending')
    setError(null)
    try {
      await decideApproval(shownDetail.pending_draft.approval_id, { decision: 'reject', reason: 'Dismissed in Inbox' })
      onToast('Draft paused — you can still reply below anytime.')
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not dismiss draft')
    } finally {
      setBusy(null)
    }
  }

  async function handleMarkPaid() {
    if (!shownDetail?.follow_up_id) return
    setBusy('mark-paid')
    setError(null)
    try {
      await markPaid(shownDetail.follow_up_id)
      onToast(`${shownDetail.peer_name} · ${shownDetail.actions.mark_paid_label ?? 'Updated'}`)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update follow-up')
    } finally {
      setBusy(null)
    }
  }

  async function handleAiCompose(promptOverride?: string) {
    const promptText = (promptOverride ?? composePrompt).trim()
    if (promptText.length < 2) return
    setBusy('ai-compose')
    setError(null)
    try {
      const draft = await aiDraftNewEmail({
        to: composeForm.to,
        recipient_name: composeForm.recipientName || undefined,
        prompt: promptText,
        follow_up_id: composeFollowUpId,
      })
      setComposeForm((prev) => ({
        ...prev,
        to: draft.to || prev.to,
        subject: draft.subject,
        body: draft.body,
      }))
      setComposeDraftedBy(draft.drafted_by)
      setComposeRationale(draft.rationale)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not draft email')
    } finally {
      setBusy(null)
    }
  }

  async function handleSendCompose() {
    setBusy('send-compose')
    setError(null)
    try {
      const res = await sendInboxEmail({
        to: composeForm.to,
        subject: composeForm.subject,
        body: composeForm.body,
        follow_up_id: composeFollowUpId,
        drafted_by: composeDraftedBy,
      })
      onScheduled({
        ids: [res.approval_id],
        kind: 'mail',
        message: `Email to ${res.to} · “${res.subject}”`,
        deadline: Date.now() + res.undo_ms_left,
        channel: 'email',
      })
      setComposing(false)
      setSelectedId(res.thread_id)
      setComposeForm({ to: '', recipientName: '', subject: '', body: '' })
      setComposeFollowUpId(null)
      setComposePrompt('')
      setComposeDraftedBy('human')
      setComposeRationale(null)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send email')
    } finally {
      setBusy(null)
    }
  }

  function pickContact(c: InboxContact) {
    setComposeForm((prev) => ({ ...prev, to: c.email, recipientName: c.contact_name || c.name }))
    setComposeFollowUpId(c.follow_up_id)
  }

  async function handleSimulateIncoming(kind: 'supplier_invoice' | 'customer_reply') {
    setSimMenuOpen(false)
    setBusy('sim')
    setError(null)
    try {
      if (kind === 'supplier_invoice') {
        const res = await simulateInboundEmail('supplier_invoice')
        onToast(`Incoming supplier invoice captured (${res.captured_records.join(', ') || 'filed'})`)
      } else {
        const { threads } = await fetchInboxThreads()
        const target = threads.find((thread) =>
          thread.follow_up_id != null
          && thread.follow_up_tab === 'ar_overdue'
          && thread.follow_up_status !== 'paid'
          && thread.follow_up_status !== 'resolved',
        )
        if (!target?.follow_up_id) {
          onToast('No open customer follow-up to simulate a reply on.')
          return
        }
        await simulateEmailReply(target.follow_up_id, `Hi team, we will pay ${target.invoice_ref ?? 'our invoice'} by Friday.`)
        setTab('all')
        setSearch('')
        setSelectedId(target.id)
        onToast(`Simulated reply from ${target.peer_name} · AI reply draft ready`)
      }
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Simulation failed')
    } finally {
      setBusy(null)
    }
  }

  const threads = list?.threads ?? []
  const contacts = list?.contacts ?? []

  return (
    <div className="screen inbox-screen">
      <header className="screen-header inbox-header">
        <div>
          <div className="breadcrumb">
            Kopi &amp; Co · Finance inbox
            {mailStatus && (
              <span className="inbox-provider-pill">
                {mailStatus.inbound_polling
                  ? `Live · ${mailStatus.inbox_address ?? mailStatus.mail_from}`
                  : mailStatus.outbound_provider !== 'fake'
                    ? `${mailStatus.outbound_provider.toUpperCase()} outbound · ${mailStatus.inbound_provider} inbound`
                    : 'Fake mode'}
              </span>
            )}
          </div>
          <h1 className="screen-title">Inbox</h1>
        </div>
        <div className="header-actions">
          {mailStatus?.inbound_polling && (
            <button type="button" className="btn-secondary" disabled={polling} onClick={() => void handleCheckInbox()}>
              <Icon name="refresh" size={14} /> {polling ? 'Checking…' : 'Check inbox'}
            </button>
          )}
          {mailStatus?.simulator && (
            <div className="menu-wrap">
              <button
                type="button"
                className="btn-secondary"
                disabled={busy !== null}
                aria-expanded={simMenuOpen}
                onClick={() => setSimMenuOpen((v) => !v)}
              >
                <Icon name="chat" size={14} /> Simulate incoming
              </button>
              {simMenuOpen && (
                <div className="menu inbox-sim-menu">
                  <button type="button" className="inbox-menu-btn" onClick={() => void handleSimulateIncoming('customer_reply')}>
                    <span>Customer promise-to-pay reply</span>
                    <span className="muted small">Drafts Amber reply</span>
                  </button>
                  <button type="button" className="inbox-menu-btn" onClick={() => void handleSimulateIncoming('supplier_invoice')}>
                    <span>Supplier invoice PDF email</span>
                    <span className="muted small">Auto-files to Ledger</span>
                  </button>
                </div>
              )}
            </div>
          )}
          {invoiceApiEnabled && (
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setComposing(false)
              setComposingInvoice(true)
              setError(null)
            }}
          >
            <Icon name="plus" size={14} /> New invoice
          </button>
          )}
          <button
            type="button"
            className="btn-primary"
            onClick={() => {
              setComposingInvoice(false)
              setComposing(true)
              setError(null)
            }}
          >
            <Icon name="pencil" size={14} /> Compose
          </button>
        </div>
      </header>

      {invoiceApiEnabled && tab === 'sent' && <SentInvoiceEmails />}
      <div className="inbox-layout">
        {/* Left pane: thread list */}
        <section className="inbox-list-pane" aria-label="Email threads">
          <div className="inbox-list-controls">
            <div className="inbox-tabs" role="tablist" aria-label="Filter emails">
              {TABS.map((t) => (
                <button
                  key={t.key}
                  type="button"
                  role="tab"
                  aria-selected={tab === t.key}
                  className={`inbox-filter-pill ${tab === t.key ? 'active' : ''}`}
                  onClick={() => setTab(t.key)}
                >
                  {t.label}
                  <span className="mono-num inbox-pill-count">{list?.counts[t.key] ?? 0}</span>
                </button>
              ))}
            </div>

            <div className="search-input soft">
              <Icon name="search" size={14} />
              <input
                type="search"
                placeholder="Search contact, subject, INV-…"
                aria-label="Search inbox"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
          </div>

          {threads.length === 0 ? (
            <div className="empty-state">No emails match this filter yet.</div>
          ) : (
            <ul className="inbox-thread-list">
              {threads.map((t) => {
                const badge = threadBadge(t)
                const active = !composing && !composingInvoice && selectedId === t.id
                return (
                  <li key={t.id}>
                    <button
                      type="button"
                      className={`inbox-thread-item ${active ? 'active' : ''}`}
                      onClick={() => {
                        setComposing(false)
                        setComposingInvoice(false)
                        setSelectedId(t.id)
                        setError(null)
                      }}
                    >
                      <div className="inbox-thread-top">
                        <span className="avatar-sq">{initials(t.peer_name)}</span>
                        <div className="inbox-thread-who">
                          <div className="inbox-thread-name-row">
                            <strong className="inbox-thread-name">{t.peer_name}</strong>
                            <span className="inbox-thread-time mono-num">{formatDay(t.last_at)}</span>
                          </div>
                          <div className="inbox-thread-subject">{t.subject}</div>
                        </div>
                      </div>
                      <p className="inbox-thread-snippet">{t.snippet || 'No preview available'}</p>
                      <div className="inbox-thread-meta">
                        <span className={`sa-pill sa-pill--compact sa-pill--${PILL_TONE[badge.tone]}`}>{badge.label}</span>
                        {t.invoice_ref && <span className="mono-id inbox-ref-chip">{t.invoice_ref}</span>}
                        {t.message_count > 1 && <span className="inbox-msg-count mono-num">{t.message_count} msgs</span>}
                        {t.amount_sen != null && t.amount_sen > 0 && (
                          <span className="mono-num inbox-amt">{formatRM(t.amount_sen, { whole: true })}</span>
                        )}
                      </div>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </section>

        {/* Right pane: new invoice OR compose OR thread reader + AI/manual reply */}
        <section
          className="inbox-detail-pane"
          aria-label={composingInvoice ? 'New customer invoice' : composing ? 'Compose email' : 'Email thread'}
        >
          {error && <div className="banner banner-danger">{error}</div>}

          {composingInvoice ? (
            <InvoiceComposerModal
              embedded
              onClose={() => setComposingInvoice(false)}
              onSaved={() => onChanged()}
              onScheduled={(pending) => {
                onScheduled(pending)
                onChanged()
              }}
              onToast={onToast}
            />
          ) : composing ? (
            <div className="inbox-compose">
              <div className="inbox-compose-head">
                <div>
                  <h2 className="inbox-detail-title">New email</h2>
                  <p className="muted small">Ask Jer to draft it for you, or write and send directly (8s Undo applies).</p>
                </div>
                <button
                  type="button"
                  className="fu-drawer-close"
                  aria-label="Close composer"
                  onClick={() => setComposing(false)}
                >
                  <Icon name="x" size={16} />
                </button>
              </div>

              <div className="inbox-ai-bar">
                <div className="inbox-ai-bar-head">
                  <Icon name="sparkle" size={14} className="inbox-ai-icon" />
                  <strong>Ask Jer to draft</strong>
                </div>
                <div className="inbox-ai-input-row">
                  <input
                    className="text-input"
                    placeholder="e.g. Ask Kedai Maju for a payment update on INV-1042 and share our Maybank details"
                    value={composePrompt}
                    onChange={(e) => setComposePrompt(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && void handleAiCompose()}
                  />
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={busy !== null || composePrompt.trim().length < 2}
                    onClick={() => void handleAiCompose()}
                  >
                    <Icon name="sparkle" size={14} /> {busy === 'ai-compose' ? 'Drafting…' : 'Draft with AI'}
                  </button>
                </div>
                <div className="inbox-chip-row">
                  {COMPOSE_CHIPS.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      className="chip-btn"
                      disabled={busy !== null}
                      onClick={() => {
                        setComposePrompt(chip)
                        void handleAiCompose(chip)
                      }}
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              </div>

              {contacts.length > 0 && (
                <div className="inbox-contacts-row">
                  <span className="inbox-field-hint">Quick pick:</span>
                  {contacts.slice(0, 6).map((c) => (
                    <button
                      key={c.email}
                      type="button"
                      className={`inbox-contact-chip ${composeForm.to === c.email ? 'selected' : ''}`}
                      onClick={() => pickContact(c)}
                    >
                      {c.name}
                      {c.invoice_ref && <span className="mono-id"> · {c.invoice_ref}</span>}
                    </button>
                  ))}
                </div>
              )}

              {composeRationale && <div className="inbox-rationale">{composeRationale}</div>}

              <div className="fu-draft-card editable">
                <label className="fu-draft-row">
                  <span className="fu-draft-label">To</span>
                  <input
                    className="fu-draft-input"
                    type="email"
                    placeholder="customer@company.my"
                    value={composeForm.to}
                    onChange={(e) => {
                      setComposeForm((prev) => ({ ...prev, to: e.target.value }))
                      setComposeFollowUpId(null)
                    }}
                  />
                </label>
                <label className="fu-draft-row">
                  <span className="fu-draft-label">Subject</span>
                  <input
                    className="fu-draft-input fu-draft-subject"
                    placeholder="Subject line"
                    value={composeForm.subject}
                    onChange={(e) => setComposeForm((prev) => ({ ...prev, subject: e.target.value }))}
                  />
                </label>
                <textarea
                  className="fu-draft-body"
                  rows={10}
                  placeholder="Write your email here, or use Ask Jer above…"
                  value={composeForm.body}
                  onChange={(e) => {
                    setComposeForm((prev) => ({ ...prev, body: e.target.value }))
                    if (composeDraftedBy === 'template') setComposeDraftedBy('human')
                  }}
                />
              </div>

              <div className="inbox-compose-footer">
                <span className="muted small">Policy Gate Rule #4: goes out after an 8-second Undo window and logs to Audit trail.</span>
                <div className="inbox-compose-actions">
                  <button type="button" className="btn-secondary" onClick={() => setComposing(false)}>
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={
                      busy !== null ||
                      !composeForm.to.includes('@') ||
                      composeForm.subject.trim().length < 1 ||
                      composeForm.body.trim().length < 2
                    }
                    onClick={() => void handleSendCompose()}
                  >
                    <Icon name="send" size={14} /> {busy === 'send-compose' ? 'Sending…' : 'Send email'}
                  </button>
                </div>
              </div>
            </div>
          ) : !shownDetail ? (
            <div className="empty-state">Select a conversation on the left, or click Compose to start a new email.</div>
          ) : (
            <div className="inbox-thread-view">
              <div className="inbox-detail-head">
                <div className="inbox-detail-heading">
                  <h2 className="inbox-detail-title">{shownDetail.subject}</h2>
                  <div className="inbox-detail-sub">
                    <strong>{shownDetail.peer_name}</strong>
                    {shownDetail.peer_email && <span> · {shownDetail.peer_email}</span>}
                    {shownDetail.invoice_ref && (
                      <>
                        <span> · </span>
                        <span className="mono-id">{shownDetail.invoice_ref}</span>
                      </>
                    )}
                    {shownDetail.amount_sen != null && shownDetail.amount_sen > 0 && (
                      <>
                        <span> · </span>
                        <span className="mono-num">{formatRM(shownDetail.amount_sen)}</span>
                      </>
                    )}
                  </div>
                </div>
                <div className="inbox-detail-actions">
                  {shownDetail.actions.can_mark_paid && (
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy !== null}
                      onClick={() => void handleMarkPaid()}
                    >
                      <Icon name="check" size={14} />{' '}
                      {busy === 'mark-paid' ? 'Saving…' : shownDetail.actions.mark_paid_label}
                    </button>
                  )}
                  {shownDetail.follow_up_id != null && (
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => onOpenFollowUp(shownDetail.follow_up_id!)}
                    >
                      Follow-up
                    </button>
                  )}
                  {shownDetail.record_code && (
                    <button
                      type="button"
                      className="btn-secondary"
                      onClick={() => onOpenAudit(shownDetail.record_code!)}
                    >
                      <span className="mono-id">{shownDetail.record_code}</span>
                    </button>
                  )}
                </div>
              </div>

              {shownDetail.inbound_highlight && (
                <section className="fu-proof-highlight" role="status">
                  <div className="fu-proof-highlight-head">
                    <Icon name="mail" size={14} className="fu-proof-highlight-icon" />
                    <strong>{shownDetail.inbound_highlight.title}</strong>
                  </div>
                  <div className="fu-proof-highlight-body">
                    {shownDetail.inbound_highlight.record_code && (
                      <>
                        <button
                          type="button"
                          className="link-btn small"
                          onClick={() => onOpenAudit(shownDetail.inbound_highlight!.record_code!)}
                        >
                          Open <span className="mono-id">{shownDetail.inbound_highlight.record_code}</span>
                        </button>
                        <span aria-hidden="true"> · </span>
                      </>
                    )}
                    <span>{shownDetail.inbound_highlight.action_hint}</span>
                  </div>
                </section>
              )}

              {/* Chronological message list */}
              <div className="inbox-messages">
                {shownDetail.messages.length === 0 ? (
                  <p className="muted small">No sent or received messages in this thread yet.</p>
                ) : (
                  shownDetail.messages.map((m) => {
                    const showHtml = Boolean(m.html_preview && htmlViewIds[m.id])
                    const clsBadge = m.classification ? BADGE_MAP[m.classification] : null
                    return (
                      <article key={m.id} className={`inbox-msg msg-${m.direction}`}>
                        <header className="inbox-msg-head">
                          <div className="inbox-msg-sender">
                            <span className={`dir-tag dir-${m.direction}`}>{m.direction === 'in' ? 'In' : 'Out'}</span>
                            <strong>{m.from_name}</strong>
                            <span className="muted small">→ {m.to_addr}</span>
                            {m.redirected && m.original_to_addr && (
                              <span className="sa-pill sa-pill--compact sa-pill--ask">Demo redirect from {m.original_to_addr}</span>
                            )}
                            {clsBadge && (
                              <span className={`sa-pill sa-pill--compact sa-pill--${PILL_TONE[clsBadge.tone]}`}>
                                {clsBadge.label}
                              </span>
                            )}
                          </div>
                          <div className="inbox-msg-right">
                            {m.html_preview && (
                              <button
                                type="button"
                                className="link-btn small"
                                onClick={() => setHtmlViewIds((prev) => ({ ...prev, [m.id]: !prev[m.id] }))}
                              >
                                <Icon name="eye" size={13} /> {showHtml ? 'Plain text' : 'Formatted HTML'}
                              </button>
                            )}
                            <span className="muted small mono-num">
                              {formatDay(m.at)} · {formatTime(m.at)}
                            </span>
                          </div>
                        </header>

                        <div className="inbox-msg-subject">{m.subject}</div>

                        {showHtml && m.html_preview ? (
                          <iframe
                            sandbox=""
                            title={`Formatted email: ${m.subject}`}
                            srcDoc={m.html_preview}
                            className="inbox-html-frame"
                          />
                        ) : (
                          <div className="inbox-msg-body">{m.body_text}</div>
                        )}

                        {(m.attachments.length > 0 || m.captured_records.length > 0) && (
                          <div className="inbox-msg-footer">
                            {m.attachments.map((a, idx) =>
                              a.url ? (
                                <a key={`${a.filename}-${idx}`} className="attach-chip" href={a.url} target="_blank" rel="noreferrer">
                                  <Icon name="file" size={13} /> {a.filename}
                                </a>
                              ) : (
                                <span key={`${a.filename}-${idx}`} className="attach-chip">
                                  <Icon name={a.media_type === 'image/png' ? 'qr' : 'file'} size={13} /> {a.filename}
                                </span>
                              ),
                            )}
                            {m.captured_records.map((code) => (
                              <button key={code} type="button" className="link-btn small" onClick={() => onOpenAudit(code)}>
                                Filed as <span className="mono-id">{code}</span>
                              </button>
                            ))}
                          </div>
                        )}
                      </article>
                    )
                  })
                )}
              </div>

              {/* Waiting AI draft card (from Chaser Rule #4) */}
              {shownDetail.pending_draft && shownDetail.pending_draft.editable && (
                <section className="inbox-pending-card" aria-label="AI draft waiting for your approval">
                  <div className="inbox-pending-head">
                    <span className="sa-pill sa-pill--compact sa-pill--ask">AI draft · Needs your OK</span>
                    <span className="muted small">Rule #4 Talking to outsiders · editable before sending</span>
                  </div>
                  {shownDetail.pending_draft.rationale && (
                    <p className="inbox-pending-rationale">{shownDetail.pending_draft.rationale}</p>
                  )}
                  <div className="fu-draft-card editable">
                    <label className="fu-draft-row">
                      <span className="fu-draft-label">To</span>
                      <input
                        className="fu-draft-input"
                        value={pendingForm.to}
                        onChange={(e) => setPendingForm((p) => ({ ...p, to: e.target.value }))}
                      />
                    </label>
                    <label className="fu-draft-row">
                      <span className="fu-draft-label">Subject</span>
                      <input
                        className="fu-draft-input fu-draft-subject"
                        value={pendingForm.subject}
                        onChange={(e) => setPendingForm((p) => ({ ...p, subject: e.target.value }))}
                      />
                    </label>
                    <textarea
                      className="fu-draft-body"
                      rows={6}
                      value={pendingForm.body}
                      onChange={(e) => setPendingForm((p) => ({ ...p, body: e.target.value }))}
                    />
                  </div>
                  <div className="inbox-pending-actions">
                    {shownDetail.pending_draft.approval_id != null && (
                      <button
                        type="button"
                        className="btn-secondary"
                        disabled={busy !== null}
                        onClick={() => void handleRejectPending()}
                      >
                        Not now
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn-primary"
                      disabled={busy !== null || pendingForm.body.trim().length < 5}
                      onClick={() => void handleApprovePending()}
                    >
                      <Icon name="send" size={14} /> {busy === 'approve-pending' ? 'Approving…' : 'Approve & send'}
                    </button>
                  </div>
                </section>
              )}

              {/* Inline Reply composer: ask AI to draft OR write and send yourself */}
              <section className="inbox-reply-box" aria-label="Reply to thread">
                <div className="inbox-ai-bar">
                  <div className="inbox-ai-bar-head">
                    <Icon name="sparkle" size={14} className="inbox-ai-icon" />
                    <strong>Reply — ask Jer to draft, or type your own below</strong>
                  </div>
                  <div className="inbox-ai-input-row">
                    <input
                      className="text-input"
                      placeholder="Optional instruction for AI (e.g. 'Agree to wait until Monday', or leave blank for auto-reply)"
                      value={replyAiInstruction}
                      onChange={(e) => setReplyAiInstruction(e.target.value)}
                      onKeyDown={(e) => e.key === 'Enter' && void handleAiReply()}
                    />
                    <button
                      type="button"
                      className="btn-secondary"
                      disabled={busy !== null}
                      onClick={() => void handleAiReply()}
                    >
                      <Icon name="sparkle" size={14} /> {busy === 'ai-reply' ? 'Drafting…' : 'Ask AI to reply'}
                    </button>
                  </div>
                  <div className="inbox-chip-row">
                    <button type="button" className="chip-btn" disabled={busy !== null} onClick={() => void handleAiReply('')}>
                      Auto-reply
                    </button>
                    <button
                      type="button"
                      className="chip-btn"
                      disabled={busy !== null}
                      onClick={() => void handleAiReply('Share our Maybank transfer details for convenience')}
                    >
                      Share bank details
                    </button>
                    <button
                      type="button"
                      className="chip-btn"
                      disabled={busy !== null}
                      onClick={() => void handleAiReply('Thank them and confirm we received their update')}
                    >
                      Thank &amp; confirm
                    </button>
                  </div>
                </div>

                {replyRationale && <div className="inbox-rationale">{replyRationale}</div>}

                <div className="fu-draft-card editable">
                  <label className="fu-draft-row">
                    <span className="fu-draft-label">To</span>
                    <input
                      className="fu-draft-input"
                      value={replyForm.to}
                      onChange={(e) => setReplyForm((p) => ({ ...p, to: e.target.value }))}
                    />
                  </label>
                  <label className="fu-draft-row">
                    <span className="fu-draft-label">Subject</span>
                    <input
                      className="fu-draft-input fu-draft-subject"
                      value={replyForm.subject}
                      onChange={(e) => setReplyForm((p) => ({ ...p, subject: e.target.value }))}
                    />
                  </label>
                  <textarea
                    className="fu-draft-body"
                    rows={5}
                    placeholder={`Write a reply to ${shownDetail.peer_name}…`}
                    value={replyForm.body}
                    onChange={(e) => {
                      setReplyForm((p) => ({ ...p, body: e.target.value }))
                      if (replyDraftedBy === 'template') setReplyDraftedBy('human')
                    }}
                  />
                </div>

                <div className="inbox-reply-footer">
                  <span className="muted small">{shownDetail.channel_note}</span>
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={
                      busy !== null ||
                      !replyForm.to.includes('@') ||
                      replyForm.subject.trim().length < 1 ||
                      replyForm.body.trim().length < 2
                    }
                    onClick={() => void handleSendReply()}
                  >
                    <Icon name="send" size={14} /> {busy === 'send-reply' ? 'Sending…' : 'Send reply'}
                  </button>
                </div>
              </section>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
