import { useCallback, useEffect, useMemo, useState, type RefCallback } from 'react'
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from 'motion/react'
import { RowFocusRail, RowPresence, TabUnderline } from '../components/MotionPrimitives.tsx'
import { SPRING_SMOOTH } from '../components/motionCurves.ts'
import { useKeyboardTriage } from '../components/useKeyboardTriage.ts'
import {
  approveSend,
  fetchFollowUp,
  fetchFollowUps,
  fetchMailMessages,
  fetchMailStatus,
  formatDay,
  formatRM,
  formatTime,
  initials,
  pollMailNow,
  type FollowUpDetail,
  type FollowUpList,
  type FollowUpRow,
  type FollowUpTab,
  type MailMessage,
  type MailStatus,
  type Tone,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { AllClearVisual } from '../components/SusunVisuals.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'
import type { FocusRequest } from './ApprovalsScreen.tsx'
import { FollowUpDrawer } from './FollowUpDrawer.tsx'
import { pendingFrom } from './followUpSend.ts'

interface Props {
  refreshKey: number
  focus: FocusRequest<number> | null
  onChanged: () => void
  onToast: (message: string) => void
  onScheduled: (pending: PendingSend) => void
  onOpenAudit: (recordCode: string) => void
  onOpenLedger: (transactionId: number) => void
  onGoPolicy: () => void
  onOpenKnowledge?: (memoryId: number) => void
}

const TABS: { key: FollowUpTab; label: string }[] = [
  { key: 'ar_overdue', label: 'Customers owe you' },
  { key: 'missing_receipt', label: 'Missing receipts' },
  { key: 'supplier_dispute', label: 'Supplier disputes' },
]

const COLUMNS: Record<FollowUpTab, [string, string]> = {
  ar_overdue: ['Customer', 'Late by'],
  missing_receipt: ['Paid to', 'Waiting'],
  supplier_dispute: ['Supplier', 'Open for'],
}

/** V2 status dot: red/amber/green tiers, Royal blue for "Susun AI is handling it" (sky). */
function Dot({ tone }: { tone: Tone }) {
  return <span className={`fu-dot fu-dot-${tone}`} aria-hidden="true" />
}

/** Group header dot follows the V2 page: over-month red, needs-OK amber, handling Royal. */
const GROUP_TONE: Record<string, Tone> = { over_month: 'red', needs_ok: 'amber', handling: 'sky' }

const NOUN: Record<FollowUpTab, string> = {
  ar_overdue: 'reminder',
  missing_receipt: 'nudge',
  supplier_dispute: 'request',
}

const CLASSIFICATION_META: Record<string, { label: string; tone: 'green' | 'amber' | 'red' | 'accent' | 'neutral' }> = {
  payment_proof: { label: 'Payment proof', tone: 'green' },
  credit_note_issued: { label: 'Credit note', tone: 'green' },
  promise_to_pay: { label: 'Promise to pay', tone: 'accent' },
  dispute: { label: 'Dispute', tone: 'red' },
  price_refusal: { label: 'Price refusal', tone: 'red' },
  question: { label: 'Question', tone: 'amber' },
  out_of_office: { label: 'Out of office', tone: 'neutral' },
  intake_document: { label: 'Document', tone: 'accent' },
  intake_bank_csv: { label: 'Bank CSV', tone: 'accent' },
  intake_text: { label: 'Expense note', tone: 'accent' },
  intake_mixed: { label: 'Documents + CSV', tone: 'accent' },
  non_financial: { label: 'Ignored', tone: 'neutral' },
  other: { label: 'Reply', tone: 'neutral' },
}

const PILL_TONE = {
  green: 'auto',
  amber: 'ask',
  red: 'block',
  accent: 'accent',
  neutral: 'neutral',
} as const

function mailBadge(m: MailMessage): { label: string; tone: 'green' | 'amber' | 'red' | 'accent' | 'neutral' } {
  if (m.classification && CLASSIFICATION_META[m.classification]) return CLASSIFICATION_META[m.classification]
  if (m.classification) return { label: m.classification.replace(/_/g, ' '), tone: 'neutral' }
  if (m.direction === 'out') {
    if (m.status === 'sent') return { label: 'Sent', tone: 'green' }
    if (m.status === 'failed') return { label: 'Failed', tone: 'red' }
    return { label: 'Outbox', tone: 'neutral' }
  }
  if (m.status === 'ignored') return { label: 'Ignored', tone: 'neutral' }
  return { label: 'Received', tone: 'accent' }
}

export function FollowUpsScreen(props: Props) {
  const { refreshKey, focus, onChanged, onToast, onScheduled } = props
  const [tab, setTab] = useState<FollowUpTab>('ar_overdue')
  const [data, setData] = useState<FollowUpList | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [openId, setOpenId] = useState<number | null>(null)
  const [detail, setDetail] = useState<FollowUpDetail | null>(null)
  const [showClosed, setShowClosed] = useState(false)
  const [batching, setBatching] = useState(false)
  const [mailStatus, setMailStatus] = useState<MailStatus | null>(null)
  const [showMail, setShowMail] = useState(false)
  const [mailMessages, setMailMessages] = useState<MailMessage[]>([])
  const [loadingMail, setLoadingMail] = useState(false)
  const [pollingMail, setPollingMail] = useState(false)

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

  const loadMailMessages = useCallback(async () => {
    setLoadingMail(true)
    try {
      const res = await fetchMailMessages(30)
      setMailMessages(res.messages)
    } catch {
      /* keep previous list */
    } finally {
      setLoadingMail(false)
    }
  }, [])

  useEffect(() => {
    if (!showMail) return
    let cancelled = false
    fetchMailMessages(30)
      .then((res) => {
        if (!cancelled) setMailMessages(res.messages)
      })
      .catch(() => {
        /* keep previous list */
      })
    return () => {
      cancelled = true
    }
  }, [showMail, refreshKey])

  async function checkInboxNow() {
    setPollingMail(true)
    try {
      const res = await pollMailNow()
      const fresh = res.results.filter((r) => r.kind && r.kind !== 'duplicate' && r.kind !== 'ignored')
      if (fresh.length > 0) {
        onToast(`Inbox checked · ${fresh.length} new email${fresh.length === 1 ? '' : 's'} processed`)
      } else {
        onToast('Inbox checked · no new emails')
      }
      onChanged()
      if (showMail) await loadMailMessages()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not check inbox')
    } finally {
      setPollingMail(false)
    }
  }

  useEffect(() => {
    let cancelled = false
    fetchFollowUps(tab)
      .then((d) => {
        if (cancelled) return
        setData(d)
        setError(null)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load follow-ups'))
    return () => {
      cancelled = true
    }
  }, [tab, refreshKey])

  useEffect(() => {
    if (openId == null) return
    let cancelled = false
    fetchFollowUp(openId)
      .then((d) => {
        if (cancelled) return
        setDetail(d)
        setTab(d.tab)
      })
      .catch(() => !cancelled && setOpenId(null))
    return () => {
      cancelled = true
    }
  }, [openId, refreshKey])

  // Deep link / "Needs you" jump: open that follow-up (adjust state while rendering).
  const [handledNonce, setHandledNonce] = useState<number | null>(null)
  if (focus && focus.nonce !== handledNonce) {
    setHandledNonce(focus.nonce)
    setOpenId(focus.target)
  }

  const shownDetail = detail && detail.id === openId ? detail : null
  const approvable = data?.approvable_ids ?? []
  const [col1, col2] = COLUMNS[tab]
  const reduced = useReducedMotion()

  const visibleIds = useMemo(() => {
    const out: number[] = []
    for (const g of data?.groups ?? []) {
      for (const item of g.items) out.push(item.id)
    }
    if (showClosed && data?.closed.items) {
      for (const item of data.closed.items) out.push(item.id)
    }
    return out
  }, [data, showClosed])

  const closeDrawer = useCallback(() => setOpenId(null), [])
  const { focusedId, setFocusedId, registerRow } = useKeyboardTriage({
    ids: visibleIds,
    openId,
    onOpen: setOpenId,
    onClose: closeDrawer,
  })

  async function approveAll() {
    if (!approvable.length) return
    setBatching(true)
    try {
      const results = []
      for (const id of approvable) results.push(await approveSend(id))
      const pending = pendingFrom(results)
      if (pending) onScheduled(pending)
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Could not approve')
      onChanged()
    } finally {
      setBatching(false)
    }
  }

  const s = data?.summary
  const agingTotal = s ? s.aging.reduce((sum, a) => sum + a.amount_sen, 0) : 0

  return (
    <div className={`screen split-screen followups-screen ${shownDetail ? 'with-drawer' : ''}`}>
      <div className="split-main">
        <div className="split-topbar">
          <header className="screen-header">
            <div>
              <div className="breadcrumb">Kopi &amp; Co · {data?.breadcrumb ?? 'Money owed to you'}</div>
              <h1 className="screen-title">Follow-ups</h1>
            </div>
            <div className="header-actions">
              {mailStatus?.inbound_polling && (
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={pollingMail}
                  onClick={() => void checkInboxNow()}
                >
                  <Icon name="refresh" size={14} /> {pollingMail ? 'Checking…' : 'Check inbox'}
                </button>
              )}
              <button
                type="button"
                className={`btn-secondary ${showMail ? 'is-active' : ''}`}
                aria-expanded={showMail}
                onClick={() => setShowMail((v) => !v)}
              >
                <Icon name="mail" size={14} /> Recent emails
              </button>
              <button type="button" className="btn-secondary" onClick={props.onGoPolicy}>
                Chasing rules
              </button>
              <button
                type="button"
                className={approvable.length ? 'btn-primary' : 'btn-secondary'}
                disabled={!approvable.length || batching}
                onClick={() => void approveAll()}
              >
                {batching
                  ? 'Approving…'
                  : approvable.length
                    ? `Approve ${approvable.length} ${NOUN[tab]}${approvable.length === 1 ? '' : 's'}`
                    : 'All approved'}
              </button>
            </div>
          </header>

          <div className="fu-tabs-bar">
            <nav className="tabs tabs-flush" aria-label="Follow-up types">
              {TABS.map((t) => (
                <button
                  key={t.key}
                  type="button"
                  className={`tab ${tab === t.key ? 'active' : ''}`}
                  aria-pressed={tab === t.key}
                  onClick={() => {
                    setTab(t.key)
                    setOpenId(null)
                    setShowClosed(false)
                  }}
                >
                  {t.label} <span className="tab-count mono-num">{data?.counts[t.key] ?? 0}</span>
                  {tab === t.key && <TabUnderline layoutId="fu-tabs" />}
                </button>
              ))}
            </nav>
            <div className="triage-hints" aria-hidden="true">
              <span>
                <kbd>↑</kbd>
                <kbd>↓</kbd> Move
              </span>
              <span>
                <kbd>↵</kbd> Inspect
              </span>
              <span>
                <kbd>Esc</kbd> Close
              </span>
            </div>
          </div>
        </div>

        <div className="split-scroll fu-scroll">
          {showMail && (
        <section className="fu-mail-panel" aria-label="Recent emails">
          <div className="fu-mail-head">
            <div className="fu-mail-title-wrap">
              <Icon name="mail" size={15} className="fu-mail-title-icon" />
              <strong>Recent emails</strong>
              {mailStatus && (
                <span className="fu-mail-meta">
                  {mailStatus.inbound_polling
                    ? `IMAP · ${mailStatus.inbox_address ?? mailStatus.mail_from}`
                    : `${mailStatus.outbound_provider} outbound · ${mailStatus.inbound_provider} inbound`}
                </span>
              )}
            </div>
            <div className="fu-mail-controls">
              <button
                type="button"
                className="link-btn small"
                disabled={loadingMail}
                onClick={() => void loadMailMessages()}
              >
                {loadingMail ? 'Refreshing…' : 'Refresh'}
              </button>
              <button
                type="button"
                className="fu-drawer-close"
                aria-label="Close recent emails"
                onClick={() => setShowMail(false)}
              >
                <Icon name="x" size={15} />
              </button>
            </div>
          </div>

          {mailMessages.length === 0 ? (
            <div className="fu-mail-empty">
              {loadingMail ? 'Loading email activity…' : 'No emails sent or received yet.'}
            </div>
          ) : (
            <ul className="fu-mail-list">
              {mailMessages.map((m) => {
                const badge = mailBadge(m)
                const isIn = m.direction === 'in'
                const peer = isIn
                  ? m.meta.from_name
                    ? `${m.meta.from_name} (${m.from_addr})`
                    : m.from_addr
                  : m.original_to_addr
                    ? `${m.to_addr} (redirect from ${m.original_to_addr})`
                    : m.to_addr
                const captured = Array.isArray(m.meta.captured_records) ? m.meta.captured_records : []
                return (
                  <li key={m.id} className="fu-mail-item">
                    <div className="fu-mail-row-top">
                      <span className={`dir-tag dir-${m.direction}`}>{isIn ? 'In' : 'Out'}</span>
                      <span className="fu-mail-peer">{peer}</span>
                      <span className={`sa-pill sa-pill--compact sa-pill--${PILL_TONE[badge.tone]}`}>{badge.label}</span>
                      <span className="fu-mail-time mono-num">
                        {formatDay(m.created_at)} · {formatTime(m.created_at)}
                      </span>
                    </div>
                    <div className="fu-mail-row-sub">
                      <span className="fu-mail-subject">{m.subject || '(no subject)'}</span>
                      <span className="fu-mail-jumps">
                        {m.follow_up_id != null && (
                          <button
                            type="button"
                            className="link-btn small"
                            onClick={() => {
                              setOpenId(m.follow_up_id)
                              setShowMail(false)
                            }}
                          >
                            Open follow-up
                          </button>
                        )}
                        {captured.map((code) => (
                          <button
                            key={code}
                            type="button"
                            className="link-btn small"
                            onClick={() => {
                              setShowMail(false)
                              props.onOpenAudit(code)
                            }}
                          >
                            <span className="mono-id">{code}</span>
                          </button>
                        ))}
                      </span>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
        </section>
      )}

      {error && <div className="banner banner-danger">{error}</div>}

      {s && (
        <section className="fu-summary" aria-label="Aging summary">
          <div className="fu-summary-head">
            <div>
              <h2 className="fu-headline mono-num">{s.headline}</h2>
              <p className="fu-subline">{s.subline}</p>
            </div>
            <div className="fu-collected">
              <span className="fu-collected-label">{s.closed_label}</span>
              <strong className="fu-collected-value mono-num">{formatRM(s.closed_amount_sen)}</strong>
            </div>
          </div>
          <div className="aging-bar" role="img" aria-label={s.aging.map((a) => `${a.label} ${formatRM(a.amount_sen)}`).join(', ')}>
            {agingTotal === 0 ? (
              <span className="aging-seg aging-empty" style={{ flexGrow: 1 }} />
            ) : (
              s.aging
                .filter((a) => a.amount_sen > 0)
                .map((a) => <span key={a.key} className={`aging-seg aging-${a.tone}`} style={{ flexGrow: a.amount_sen }} />)
            )}
          </div>
          <ul className="aging-legend">
            {s.aging.map((a) => (
              <li key={a.key} className={`legend-${a.tone}`}>
                <span className={`legend-dot aging-${a.tone}`} aria-hidden="true" />
                <span>
                  {a.label} · <span className="mono-num">{formatRM(a.amount_sen, { whole: true })}</span>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <LayoutGroup id="fu-triage">
      <div className="fu-table" role="table" aria-label={data?.label ?? 'Follow-ups'}>
        <div className="fu-head" role="row">
          <span>{col1}</span>
          <span>{col2}</span>
          <span>Status</span>
          <span className="right">Amount</span>
        </div>

        {data?.groups.map((g) => (
          <motion.div
            key={g.key}
            layout={reduced ? false : 'position'}
            transition={reduced ? { duration: 0 } : { layout: SPRING_SMOOTH }}
            role="rowgroup"
            aria-label={g.label}
          >
            <div className={`fu-group group-${g.key}`}>
              <Dot tone={GROUP_TONE[g.key] ?? g.tone} />
              <span className="fu-group-label">{g.label}</span>
              <span className="fu-group-count mono-num">{g.count}</span>
              {g.hint && <span className="fu-group-hint">· {g.hint}</span>}
            </div>
            {/* an approved reminder folds out of "Needs your OK" and unfolds, tinted, under "Susun AI is handling it" */}
            <AnimatePresence initial={false}>
              {g.items.length === 0 && g.key === 'needs_ok' && (
                <RowPresence key="empty">
                  <div className="fu-empty">
                    <AllClearVisual compact /> All clear. Nothing waiting for you.
                  </div>
                </RowPresence>
              )}
              {g.items.length === 0 && g.key === 'handling' && (
                <RowPresence key="empty">
                  <div className="fu-empty">Nothing in progress.</div>
                </RowPresence>
              )}
              {g.items.map((r) => (
                <RowPresence key={r.id}>
                  <Row
                    row={r}
                    open={openId === r.id}
                    focused={focusedId === r.id}
                    groupKey={g.key}
                    rowRef={registerRow(r.id)}
                    onFocus={() => setFocusedId(r.id)}
                    onOpen={() => {
                      setFocusedId(r.id)
                      setOpenId(r.id)
                    }}
                  />
                </RowPresence>
              ))}
            </AnimatePresence>
          </motion.div>
        ))}

        {data && data.closed.count > 0 && (
          <motion.div
            layout={reduced ? false : 'position'}
            transition={reduced ? { duration: 0 } : { layout: SPRING_SMOOTH }}
            role="rowgroup"
            aria-label={data.closed.label}
          >
            <button type="button" className="fu-group fu-closed" aria-expanded={showClosed} onClick={() => setShowClosed((v) => !v)}>
              <Icon name={showClosed ? 'chevronDown' : 'chevronRight'} size={13} />
              <Dot tone="green" />
              <span className="fu-group-label">{data.closed.label}</span>
              <span className="fu-group-hint">
                · {data.closed.sub} · <span className="mono-num">{formatRM(data.closed.amount_sen)}</span>
              </span>
            </button>
            <AnimatePresence initial={false}>
              {showClosed &&
                data.closed.items.map((r) => (
                  <RowPresence key={r.id}>
                    <Row
                      row={r}
                      open={openId === r.id}
                      focused={focusedId === r.id}
                      groupKey="closed"
                      rowRef={registerRow(r.id)}
                      onFocus={() => setFocusedId(r.id)}
                      onOpen={() => {
                        setFocusedId(r.id)
                        setOpenId(r.id)
                      }}
                    />
                  </RowPresence>
                ))}
            </AnimatePresence>
          </motion.div>
        )}
          </div>
      </LayoutGroup>
        </div>
      </div>

      <AnimatePresence mode="popLayout">
        {shownDetail && (
          <FollowUpDrawer
            key={`${shownDetail.id}-${shownDetail.approval?.id ?? 'none'}-${shownDetail.status}`}
            detail={shownDetail}
            onClose={() => setOpenId(null)}
            onChanged={onChanged}
            onToast={onToast}
            onScheduled={onScheduled}
            onOpenAudit={props.onOpenAudit}
            onOpenLedger={props.onOpenLedger}
            onOpenKnowledge={props.onOpenKnowledge}
          />
        )}
      </AnimatePresence>
    </div>
  )
}

function Row({
  row: r,
  open,
  focused,
  groupKey,
  rowRef,
  onFocus,
  onOpen,
}: {
  row: FollowUpRow
  open: boolean
  focused: boolean
  groupKey: string
  rowRef: RefCallback<HTMLElement>
  onFocus: () => void
  onOpen: () => void
}) {
  const fresh = r.undo_ms_left > 0 || r.status_title.includes('just now')
  return (
    <div
      ref={rowRef}
      role="row"
      tabIndex={0}
      className={`fu-row ${open ? 'open' : ''} ${focused ? 'is-focused' : ''} ${groupKey === 'over_month' ? 'urgent' : ''} ${fresh && groupKey === 'handling' ? 'fresh' : ''}`}
      onClick={onOpen}
      onFocus={onFocus}
    >
      {focused && <RowFocusRail layoutId="fu-focus-rail" />}
      <span className="item-cell">
        <span className="avatar-sq">{initials(r.counterparty_name)}</span>
        <span>
          <span className="item-title">{r.counterparty_name}</span>
          {r.ref_label && <span className="item-sub">{r.ref_label}</span>}
        </span>
      </span>
      <span className={`fu-age age-${r.age_tone}`}>{r.age_label}</span>
      <span className="fu-status">
        <Dot tone={r.status_tone} />
        <span className="fu-status-text">
          <span className="fu-status-title">{r.status_title}</span>
          {r.status_detail && <span className="fu-status-detail">{r.status_detail}</span>}
        </span>
      </span>
      <span className="right amount mono-num">{formatRM(r.amount_sen)}</span>
    </div>
  )
}
