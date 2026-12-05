import { useEffect, useMemo, useState } from 'react'
import {
  approveSend,
  formatDay,
  formatRM,
  formatTime,
  initials,
  markPaid,
  nudgeFollowUp,
  simulateEmailReply,
  simulateTelegramReceipt,
  undoSend,
  type ConversationEntry,
  type FollowUpActionResult,
  type FollowUpDetail,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { MemoryUsed } from '../components/MemoryUsed.tsx'
import { DrawerMotion } from '../components/MotionPrimitives.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'
import { pendingFrom } from './followUpSend.ts'

interface Props {
  detail: FollowUpDetail
  onClose: () => void
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
  onOpenAudit: (recordCode: string) => void
  onOpenLedger: (transactionId: number) => void
  onOpenKnowledge?: (memoryId: number) => void
}

/** "Reminder sent: “Hi Encik Ali, just checking INV-1042 reached you…”" — like the mockup's timeline. */
function summarize(e: ConversationEntry): string {
  if (e.direction !== 'out' || !e.label) return e.text
  const parts = e.text.split('\n\n').map((s) => s.trim()).filter(Boolean)
  const body = e.channel === 'email' ? parts.slice(1) : parts
  const quote = (body.length > 1 ? `${body[0]} ${body[1]}` : (body[0] ?? '')).replace(/\s+/g, ' ').trim()
  const label = e.status === 'recorded' ? e.label.replace(' sent', ' logged').replace('requested', 'request logged') : e.label
  return `${label}: “${quote.length > 170 ? `${quote.slice(0, 167)}…` : quote}”`
}

function isAssistantSender(name: string): boolean {
  return name === 'let jer' || name === 'Susun AI' || name === 'Finance'
}

function Avatar({ entry }: { entry: ConversationEntry }) {
  const isUs = isAssistantSender(entry.who)
  return (
    <span className={`conv-avatar ${isUs ? 'us' : entry.who === 'You' ? 'you' : 'them'}`} aria-hidden="true">
      {isUs ? 'J' : entry.who === 'You' ? 'Y' : initials(entry.who)}
    </span>
  )
}

export function FollowUpDrawer({
  detail: d,
  onClose,
  onChanged,
  onToast,
  onScheduled,
  onOpenAudit,
  onOpenLedger,
  onOpenKnowledge,
}: Props) {
  const draftKey = `${d.id}:${d.approval?.id ?? 'none'}:${d.draft?.subject ?? ''}:${d.draft?.body ?? ''}`
  const [prevDraftKey, setPrevDraftKey] = useState(draftKey)
  const [msg, setMsg] = useState({ to: d.draft?.to ?? '', subject: d.draft?.subject ?? '', body: d.draft?.body ?? '' })
  const [simReplyText, setSimReplyText] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  if (draftKey !== prevDraftKey) {
    setPrevDraftKey(draftKey)
    setMsg({ to: d.draft?.to ?? '', subject: d.draft?.subject ?? '', body: d.draft?.body ?? '' })
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const editable = Boolean(d.draft?.editable)
  const isEmail = d.channel === 'email'
  const edits = useMemo(() => {
    const out: { to?: string; subject?: string; body?: string } = {}
    if (!d.draft) return out
    if (isEmail && msg.to.trim() !== d.draft.to.trim()) out.to = msg.to.trim()
    if (isEmail && msg.subject.trim() !== (d.draft.subject ?? '').trim()) out.subject = msg.subject.trim()
    if (msg.body.trim() !== d.draft.body.trim()) out.body = msg.body.trim()
    return out
  }, [msg, d.draft, isEmail])
  const changed = Object.keys(edits).length > 0
  const invalid = editable && msg.body.trim().length < 5

  async function run(label: string, fn: () => Promise<FollowUpActionResult>, done: (r: FollowUpActionResult) => void) {
    setBusy(label)
    setError(null)
    try {
      const r = await fn()
      done(r)
      onChanged()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong')
    } finally {
      setBusy(null)
    }
  }

  const sub = d.tab === 'missing_receipt' ? `Asking ${d.recipient.name ?? 'your staff'}` : d.tab === 'supplier_dispute' ? 'Asking' : 'Usually pays'
  const habit =
    d.tab === 'ar_overdue'
      ? d.habit
      : d.tab === 'missing_receipt'
        ? { label: 'On Telegram', sub: d.status === 'resolved' ? 'receipt matched' : `${d.attempts} message${d.attempts === 1 ? '' : 's'} so far` }
        : { label: 'By email', sub: d.recipient.contact ?? '' }
  const contact = [d.recipient.name, d.recipient.contact].filter(Boolean).join(' · ')

  return (
    <DrawerMotion className="drawer fu-drawer" ariaLabel={`Follow-up: ${d.counterparty_name}`}>
      <div className="drawer-body fu-drawer-body">
        <div className="fu-drawer-top">
          <div className="fu-drawer-heading">
            <h2 className="fu-drawer-title">{d.counterparty_name}</h2>
            {d.kpi.sub && <div className="fu-drawer-sub">{d.kpi.sub}</div>}
          </div>
          <button type="button" className="fu-drawer-close" onClick={onClose} aria-label="Close follow-up">
            <Icon name="x" size={16} />
          </button>
        </div>

        <div className="fu-kpis">
          <div>
            <div className="fu-kpi-label">{d.kpi.label}</div>
            <div className="fu-kpi-big mono-num">{formatRM(d.amount_sen)}</div>
          </div>
          {habit && (
            <div>
              <div className="fu-kpi-label">{sub}</div>
              <div className="fu-kpi-big fu-kpi-word">{habit.label}</div>
              {habit.sub && <div className="fu-kpi-sub">{habit.sub}</div>}
            </div>
          )}
        </div>

        {d.inbound_highlight && (
          <section className="fu-proof-highlight" role="status" aria-label={d.inbound_highlight.title}>
            <div className="fu-proof-highlight-head">
              <Icon name="mail" size={14} className="fu-proof-highlight-icon" />
              <strong>{d.inbound_highlight.title}</strong>
            </div>
            <div className="fu-proof-highlight-body">
              {d.inbound_highlight.record_code && (
                <>
                  <button
                    type="button"
                    className="link-btn small"
                    onClick={() => onOpenAudit(d.inbound_highlight!.record_code!)}
                  >
                    Open <span className="mono-id">{d.inbound_highlight.record_code}</span>
                  </button>
                  <span aria-hidden="true"> · </span>
                </>
              )}
              <span>{d.inbound_highlight.action_hint}</span>
            </div>
          </section>
        )}

        <section className="fu-details" aria-label="Follow-up details">
          <span className="fu-cap-label">Follow-up details</span>
          <dl className="fu-kv">
            <dt>Status</dt>
            <dd>{d.status_title}</dd>
            {d.status_detail && (
              <>
                <dt>Where it stands</dt>
                <dd>{d.status_detail}</dd>
              </>
            )}
            {d.tab === 'ar_overdue' && contact && (
              <>
                <dt>Contact</dt>
                <dd>{contact}</dd>
              </>
            )}
          </dl>
        </section>

        <section className="fu-conv" aria-label="Conversation">
          <span className="fu-cap-label">Conversation</span>
          {d.conversation.length === 0 && !(d.approval && d.approval.status === 'pending') ? (
            <p className="fu-conv-empty">No messages yet.</p>
          ) : (
            <ol className="conv-list fu-timeline">
              {d.conversation.map((e, i) => (
                <li key={`${e.at}-${i}`} className={`conv-item fu-tl-item conv-${e.direction}`}>
                  <div className="fu-tl-head">
                    <span className="fu-tl-sender">
                      <Avatar entry={e} />
                      <strong>{isAssistantSender(e.who) ? 'let jer' : e.who}</strong>
                    </span>
                    <span className="mono-num">
                      {formatDay(e.at)} · {formatTime(e.at)}
                    </span>
                  </div>
                  <p className="conv-text">{summarize(e)}</p>
                  {e.meta && <div className="fu-tl-meta">{e.meta}</div>}
                  {e.record_code && (
                    <button type="button" className="link-btn small" onClick={() => onOpenAudit(e.record_code!)}>
                      Open <span className="mono-id">{e.record_code}</span>
                    </button>
                  )}
                </li>
              ))}
              {d.approval && d.approval.status === 'pending' && (
                <li className="conv-item fu-tl-item conv-draft">
                  <div className="fu-tl-head">
                    <span className="fu-tl-sender">
                      <span className="conv-avatar us" aria-hidden="true">J</span>
                      <strong>let jer</strong>
                    </span>
                    <span>Now</span>
                  </div>
                  <p className="conv-text">{d.approval.note ?? d.approval.rationale}</p>
                </li>
              )}
            </ol>
          )}
        </section>

        <MemoryUsed items={d.approval?.memory_used} onOpen={onOpenKnowledge} />

        {d.draft && (
          <section className="fu-draft" aria-label={isEmail ? 'Draft email' : 'Draft Telegram message'}>
            <div className="fu-draft-head">
              <strong>{isEmail ? 'Draft email' : 'Draft Telegram message'}</strong>
              {editable && (
                <span className="fu-draft-hint">
                  <Icon name="pencil" size={12} /> You can edit this
                </span>
              )}
            </div>
            <div className={`fu-draft-card ${editable ? 'editable' : ''}`}>
              <label className="fu-draft-row">
                <span className="fu-draft-label">To</span>
                <input
                  className="fu-draft-input"
                  value={msg.to}
                  readOnly={!editable || !isEmail}
                  onChange={(e) => setMsg({ ...msg, to: e.target.value })}
                  aria-label="Recipient"
                />
              </label>
              {isEmail && (
                <label className="fu-draft-row">
                  <span className="fu-draft-label">Subject</span>
                  <input
                    className="fu-draft-input fu-draft-subject"
                    value={msg.subject}
                    readOnly={!editable}
                    onChange={(e) => setMsg({ ...msg, subject: e.target.value })}
                    aria-label="Subject"
                  />
                </label>
              )}
              <textarea
                className="fu-draft-body"
                rows={isEmail ? 9 : 4}
                value={msg.body}
                readOnly={!editable}
                maxLength={4000}
                onChange={(e) => setMsg({ ...msg, body: e.target.value })}
                aria-label="Message"
              />
              {d.draft.attachments.length > 0 && (
                <div className="fu-draft-attachments">
                  {d.draft.attachments.map((a) =>
                    a.url ? (
                      <a key={a.label} className="attach-chip" href={a.url} target="_blank" rel="noreferrer">
                        <Icon name="file" size={13} /> {a.label}
                      </a>
                    ) : (
                      <span key={a.label} className="attach-chip">
                        <Icon name="qr" size={13} /> {a.label}
                      </span>
                    ),
                  )}
                </div>
              )}
            </div>
            <p className="fu-draft-note">{d.channel_note}</p>
          </section>
        )}

        {d.actions.simulate_reply && (
          <section className="sim-card">
            <div>
              <strong>Fake Telegram mode</strong>
              <p className="muted small">
                Pretend {d.recipient.name ?? 'your staff'} replied on Telegram with the receipt photo. It goes through the same
                Collector → Auditor → Chaser path as a real message.
              </p>
            </div>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy !== null}
              onClick={() => {
                setBusy('simulate')
                setError(null)
                simulateTelegramReceipt()
                  .then((r) => {
                    onToast(
                      r.result.resolved.length
                        ? `${d.recipient.name ?? 'Staff'} sent the receipt · matched as ${r.result.record_code}`
                        : `Filed as ${r.result.record_code ?? '—'}, but it didn’t match this payment`,
                    )
                    onChanged()
                  })
                  .catch((err: unknown) => setError(err instanceof Error ? err.message : 'Simulation failed'))
                  .finally(() => setBusy(null))
              }}
            >
              <Icon name="chat" size={14} /> {busy === 'simulate' ? 'Sending…' : `Simulate ${d.recipient.name ?? 'staff'}’s reply`}
            </button>
          </section>
        )}

        {d.mail_simulator && (
          <section className="sim-card">
            <div>
              <strong>Fake email mode · simulate a reply</strong>
              <p className="muted small">
                Pretend {d.recipient.name ?? d.counterparty_name} replied by email. let jer reads it, updates the schedule, and
                drafts an Amber reply for your OK.
              </p>
              <div className="sim-reply-actions">
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={busy !== null}
                  onClick={() => {
                    const text =
                      d.tab === 'supplier_dispute'
                        ? `Hi, we have issued the credit note for ${d.invoice_ref ?? 'your invoice'} today.`
                        : `Hi, sorry for the delay — we will pay ${d.invoice_ref ?? 'this'} by Friday.`
                    setBusy('sim-mail')
                    setError(null)
                    simulateEmailReply(d.id, text)
                      .then((r) => {
                        onToast(`Email reply read (${r.classification?.replace('_', ' ') ?? 'reply'}) · reply draft ready`)
                        onChanged()
                      })
                      .catch((err: unknown) => setError(err instanceof Error ? err.message : 'Simulation failed'))
                      .finally(() => setBusy(null))
                  }}
                >
                  <Icon name="chat" size={14} />{' '}
                  {busy === 'sim-mail'
                    ? 'Reading…'
                    : d.tab === 'supplier_dispute'
                      ? '“Credit note issued”'
                      : '“Will pay Friday”'}
                </button>
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={busy !== null}
                  onClick={() => {
                    const text =
                      d.tab === 'supplier_dispute'
                        ? 'Market prices went up 18% this month so we cannot issue a credit note.'
                        : `Already paid ${d.invoice_ref ?? ''} via DuitNow earlier today.`
                    setBusy('sim-mail')
                    setError(null)
                    simulateEmailReply(d.id, text)
                      .then((r) => {
                        onToast(`Email reply read (${r.classification?.replace('_', ' ') ?? 'reply'}) · reply draft ready`)
                        onChanged()
                      })
                      .catch((err: unknown) => setError(err instanceof Error ? err.message : 'Simulation failed'))
                      .finally(() => setBusy(null))
                  }}
                >
                  {d.tab === 'supplier_dispute' ? '“Cannot issue CN”' : '“Already paid”'}
                </button>
              </div>
              <div className="sim-reply-row">
                <input
                  className="sa-input"
                  placeholder="Or type a custom customer/supplier reply…"
                  value={simReplyText}
                  onChange={(e) => setSimReplyText(e.target.value)}
                  disabled={busy !== null}
                />
                <button
                  type="button"
                  className="btn-secondary btn-sm"
                  disabled={busy !== null || simReplyText.trim().length < 2}
                  onClick={() => {
                    setBusy('sim-mail')
                    setError(null)
                    simulateEmailReply(d.id, simReplyText.trim())
                      .then((r) => {
                        setSimReplyText('')
                        onToast(`Email reply read (${r.classification?.replace('_', ' ') ?? 'reply'})`)
                        onChanged()
                      })
                      .catch((err: unknown) => setError(err instanceof Error ? err.message : 'Simulation failed'))
                      .finally(() => setBusy(null))
                  }}
                >
                  Send
                </button>
              </div>
            </div>
          </section>
        )}

        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        {d.footnote && (
          <div className="fu-callout">
            <span className="fu-callout-label">Next step</span>
            {d.footnote}
          </div>
        )}
        {(d.record_code || (d.tab !== 'ar_overdue' && d.transaction_id != null && d.status !== 'resolved')) && (
          <div className="fu-links">
            {d.record_code && (
              <button type="button" className="link-btn" onClick={() => onOpenAudit(d.record_code!)}>
                Audit trail · <span className="mono-id">{d.record_code}</span>
              </button>
            )}
            {d.tab !== 'ar_overdue' && d.transaction_id != null && d.status !== 'resolved' && (
              <button type="button" className="link-btn" onClick={() => onOpenLedger(d.transaction_id!)}>
                Proof check
              </button>
            )}
          </div>
        )}
      </div>

      <div className="drawer-footer fu-drawer-footer">
        {d.actions.mark_paid && (
          <button
            type="button"
            className="btn-secondary"
            disabled={busy !== null}
            onClick={() =>
              void run('paid', () => markPaid(d.id), () => {
                onToast(`${d.counterparty_name} · ${d.tab === 'ar_overdue' ? 'marked as paid' : 'credit note received'}`)
                onClose()
              })
            }
          >
            {busy === 'paid' ? 'Saving…' : d.actions.mark_paid_label}
          </button>
        )}
        {d.actions.nudge && (
          <button
            type="button"
            className="btn-secondary"
            disabled={busy !== null}
            onClick={() => void run('nudge', () => nudgeFollowUp(d.id), () => onToast(`Drafted the next nudge for ${d.counterparty_name} · check it before it goes`))}
          >
            {busy === 'nudge' ? 'Drafting…' : 'Nudge now'}
          </button>
        )}
        {d.actions.undo_send && (
          <button
            type="button"
            className="btn-secondary"
            disabled={busy !== null}
            onClick={() => void run('undo', () => undoSend(d.id), () => onToast('Undone. The draft is back in Needs your OK.'))}
          >
            <Icon name="undo" size={14} /> Undo
          </button>
        )}
        <span className="spacer" />
        {d.actions.approve_send && (
          <button
            type="button"
            className="btn-primary"
            disabled={busy !== null || invalid}
            onClick={() =>
              void run('send', () => approveSend(d.id, changed ? edits : undefined), (r) => {
                const pending = pendingFrom([r])
                if (pending) onScheduled(pending)
                onClose()
              })
            }
          >
            {busy === 'send' ? 'Approving…' : changed ? 'Save & send' : 'Approve & send'}
          </button>
        )}
      </div>
    </DrawerMotion>
  )
}
