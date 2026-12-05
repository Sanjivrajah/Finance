import { useCallback, useEffect, useMemo, useState } from 'react'
import { AnimatePresence, LayoutGroup, motion, useReducedMotion } from 'motion/react'
import { RowFocusRail, RowPresence, TabUnderline } from '../components/MotionPrimitives.tsx'
import { COLLAPSE_PRESENCE, SPRING_SMOOTH } from '../components/motionCurves.ts'
import { useKeyboardTriage } from '../components/useKeyboardTriage.ts'
import {
  batchApprove,
  fetchApprovals,
  formatRM,
  initials,
  type Approval,
  type ApprovalCounts,
  type ApprovalTab,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { AllClearVisual } from '../components/SusunVisuals.tsx'
import { StatusPill, TierDot } from '../components/Status.tsx'
import type { PendingSend } from '../components/UndoToast.tsx'
import { ApprovalDrawer } from './ApprovalDrawer.tsx'

export interface FocusRequest<T> {
  target: T
  nonce: number
}

interface Props {
  refreshKey: number
  focus: FocusRequest<number> | null
  onChanged: () => void
  onToast: (message: string) => void
  onAddSomething: () => void
  onGoPolicy: () => void
  onOpenAudit: (recordCode: string) => void
  onOpenLedger?: (transactionId: number) => void
  onScheduled?: (pending: PendingSend) => void
  onOpenFollowUp?: (followUpId: number) => void
  onOpenKnowledge?: (memoryId: number) => void
}

const TABS: { key: ApprovalTab; label: string }[] = [
  { key: 'all', label: 'All' },
  { key: 'needs_approval', label: 'Needs approval' },
  { key: 'blocked', label: 'Blocked' },
  { key: 'auto_posted', label: 'Auto-posted' },
]

type GroupKey = 'blocked' | 'pending' | 'auto_posted' | 'decided'

const GROUPS: { key: GroupKey; label: string; tier: 'red' | 'amber' | 'green' | 'neutral' }[] = [
  { key: 'blocked', label: 'Blocked', tier: 'red' },
  { key: 'pending', label: 'Needs approval', tier: 'amber' },
  { key: 'auto_posted', label: 'Auto-posted', tier: 'green' },
  { key: 'decided', label: 'Decided', tier: 'neutral' },
]

function groupOf(a: Approval): GroupKey {
  if (a.status === 'approved' || a.status === 'rejected') return 'decided'
  return a.status as GroupKey
}

const MONTH = new Date().toLocaleDateString('en-MY', { month: 'long' })

export function ApprovalsScreen(props: Props) {
  const { refreshKey, focus, onChanged, onToast } = props
  const [tab, setTab] = useState<ApprovalTab>('all')
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [items, setItems] = useState<Approval[]>([])
  const [counts, setCounts] = useState<ApprovalCounts | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [openId, setOpenId] = useState<number | null>(null)
  const [collapsed, setCollapsed] = useState<Record<GroupKey, boolean>>({
    blocked: false,
    pending: false,
    auto_posted: true,
    decided: true,
  })
  const [batching, setBatching] = useState(false)

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(t)
  }, [query])

  useEffect(() => {
    let cancelled = false
    fetchApprovals(tab, debounced || undefined)
      .then((data) => {
        if (cancelled) return
        setItems(data.items)
        setCounts(data.counts)
        setError(null)
        setLoading(false)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Could not load approvals')
        setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [tab, debounced, refreshKey])

  // "Open" from the capture modal / elsewhere: jump to the item (adjust state while rendering).
  const [handledNonce, setHandledNonce] = useState<number | null>(null)
  if (focus && focus.nonce !== handledNonce) {
    setHandledNonce(focus.nonce)
    setTab('all')
    setQuery('')
    setDebounced('')
    setOpenId(focus.target)
    setCollapsed((c) => ({ ...c, auto_posted: false, decided: false }))
  }

  // Only still-pending items can stay selected.
  const pendingIds = useMemo(() => new Set(items.filter((i) => i.status === 'pending').map((i) => i.id)), [items])
  const selectedIds = useMemo(() => new Set([...selected].filter((id) => pendingIds.has(id))), [selected, pendingIds])

  const grouped = useMemo(() => {
    const map: Record<GroupKey, Approval[]> = { blocked: [], pending: [], auto_posted: [], decided: [] }
    for (const item of items) map[groupOf(item)].push(item)
    return map
  }, [items])

  const selectable = items.filter((i) => i.status === 'pending')
  const allSelected = selectable.length > 0 && selectable.every((i) => selectedIds.has(i.id))
  const openItem = items.find((i) => i.id === openId) ?? null
  const reduced = useReducedMotion()

  const visibleIds = useMemo(() => {
    const out: number[] = []
    for (const g of GROUPS) {
      if (!collapsed[g.key]) {
        for (const item of grouped[g.key]) out.push(item.id)
      }
    }
    return out
  }, [grouped, collapsed])

  const closeDrawer = useCallback(() => setOpenId(null), [])
  const { focusedId, setFocusedId, registerRow } = useKeyboardTriage({
    ids: visibleIds,
    openId,
    onOpen: setOpenId,
    onClose: closeDrawer,
  })

  function toggle(id: number) {
    setSelected((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  async function approveSelected() {
    if (!selectedIds.size) return
    setBatching(true)
    try {
      const res = await batchApprove([...selectedIds])
      const parts = [`Approved ${res.approved.length}`]
      if (res.skipped.length) parts.push(`skipped ${res.skipped.length} (${res.skipped[0].reason})`)
      const messages = items.filter((i) => res.approved.some((a) => a.id === i.id) && i.follow_up_id != null)
      if (messages.length && props.onScheduled) {
        parts.push(`${messages.length} message${messages.length === 1 ? '' : 's'} go out in 8s`)
        props.onScheduled({
          ids: messages.map((m) => m.follow_up_id!),
          message: parts.join(' · '),
          deadline: Date.now() + 8000,
          channel: 'mixed',
        })
      } else {
        onToast(parts.join(' · '))
      }
      setSelected(new Set())
      onChanged()
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'Batch approve failed')
    } finally {
      setBatching(false)
    }
  }

  const tabCount = (key: ApprovalTab) => (counts ? counts[key] : 0)

  return (
    <div className={`screen split-screen approvals-screen ${openItem ? 'with-drawer' : ''}`}>
      <div className="split-main">
        <div className="split-topbar">
          <header className="screen-header">
            <div>
              <div className="breadcrumb">Kopi &amp; Co · {MONTH}</div>
              <h1 className="screen-title">Approvals</h1>
            </div>
            <div className="header-actions">
              <button type="button" className="btn-dark" onClick={props.onAddSomething}>
                <Icon name="plus" size={14} /> Add something
              </button>
              <button type="button" className="btn-secondary" onClick={props.onGoPolicy}>
                Policy rules
              </button>
              <button
                type="button"
                className="btn-primary"
                disabled={!selectedIds.size || batching}
                onClick={() => void approveSelected()}
              >
                {batching ? 'Approving…' : `Approve ${selectedIds.size} selected`}
              </button>
            </div>
          </header>

          <nav className="tabs" aria-label="Approval filters">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                className={`tab ${tab === t.key ? 'active' : ''}`}
                onClick={() => setTab(t.key)}
              >
                {t.label} <span className="tab-count mono-num">{tabCount(t.key)}</span>
                {tab === t.key && <TabUnderline layoutId="apv-tabs" />}
              </button>
            ))}
          </nav>

          <div className="toolbar apv-toolbar">
            <label className="search-input apv-search">
              <Icon name="search" size={15} />
              <input
                placeholder="Search & filter"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Search approvals"
              />
            </label>
            {query && (
              <button type="button" className="chip-btn" onClick={() => setQuery('')}>
                Clear “{query}”
              </button>
            )}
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

          {error && <div className="banner banner-danger">{error}</div>}
        </div>

        <div className="split-scroll">
          <div className="table apv-table" role="table" aria-label="Approvals">
        <div className="table-head" role="row">
          <span>
            <input
              type="checkbox"
              aria-label="Select all needing approval"
              checked={allSelected}
              disabled={!selectable.length}
              onChange={() => setSelected(allSelected ? new Set() : new Set(selectable.map((i) => i.id)))}
            />
          </span>
          <span>Item</span>
          <span>Agent</span>
          <span>Status</span>
          <span className="right">Amount</span>
        </div>

        {!loading && items.length === 0 && (
          <div className="empty-state rv-all-clear-block">
            <AllClearVisual />
            <div>
              <strong>All clear.</strong> Nothing here{debounced ? ` matching “${debounced}”` : ''}.
            </div>
          </div>
        )}

        {/* approved / rejected rows fold out of their group and the rest reflow; emptied groups fold away too */}
        <LayoutGroup id="apv-triage">
        <AnimatePresence initial={false}>
        {GROUPS.filter((g) => grouped[g.key].length > 0).map((g) => (
          <motion.div
            key={g.key}
            layout={reduced ? false : 'position'}
            role="rowgroup"
            className="row-presence"
            {...COLLAPSE_PRESENCE}
            transition={
              reduced
                ? { duration: 0 }
                : { ...COLLAPSE_PRESENCE.transition, layout: SPRING_SMOOTH }
            }
          >
            <button
              type="button"
              className="group-row apv-group-row"
              aria-expanded={!collapsed[g.key]}
              onClick={() => setCollapsed((c) => ({ ...c, [g.key]: !c[g.key] }))}
            >
              <Icon name={collapsed[g.key] ? 'chevronRight' : 'chevronDown'} size={12} />
              <TierDot tier={g.tier} />
              <span className="apv-group-label">{g.label}</span>
              <span className="apv-group-count mono-num">{grouped[g.key].length}</span>
            </button>
            <AnimatePresence initial={false}>
            {!collapsed[g.key] &&
              grouped[g.key].map((item) => {
                const isFocused = focusedId === item.id
                return (
                <RowPresence key={item.id}>
                <div
                  ref={registerRow(item.id)}
                  role="row"
                  tabIndex={0}
                  className={`table-row ${openId === item.id ? 'open' : ''} ${isFocused ? 'is-focused' : ''} ${selectedIds.has(item.id) ? 'selected' : ''}`}
                  onClick={() => {
                    setFocusedId(item.id)
                    setOpenId(item.id)
                  }}
                  onFocus={() => setFocusedId(item.id)}
                >
                  {isFocused && <RowFocusRail layoutId="apv-focus-rail" />}
                  <span onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={`Select ${item.title}`}
                      checked={selectedIds.has(item.id)}
                      disabled={item.status !== 'pending'}
                      title={item.status === 'blocked' ? 'Held back — open it to override with a reason' : undefined}
                      onChange={() => toggle(item.id)}
                    />
                  </span>
                  <span className="item-cell">
                    <span className="avatar-sq">{initials(item.counterparty_name ?? item.title)}</span>
                    <span>
                      <span className="item-title apv-row-title">
                        <span className="apv-row-title-text">{item.title}</span>
                        {item.category && <span className="sa-cat-tag apv-cat-tag">{item.category}</span>}
                      </span>
                      <span className="item-sub">{item.subtitle}</span>
                    </span>
                  </span>
                  <span className="apv-agent">{item.agent_name}</span>
                  <span>
                    <StatusPill status={item.status} />
                  </span>
                  <span className={`right mono-num amount ${item.direction === 'in' ? 'amount-in' : ''}`}>
                    {item.direction === 'in' ? '+ ' : ''}
                    {formatRM(item.amount_sen)}
                  </span>
                </div>
                </RowPresence>
                )
              })}
            </AnimatePresence>
          </motion.div>
        ))}
        </AnimatePresence>
        </LayoutGroup>
          </div>
        </div>
      </div>

      <AnimatePresence mode="popLayout">
        {openItem && (
          <ApprovalDrawer
            key={openItem.id}
            approval={openItem}
            onClose={() => setOpenId(null)}
            onOpenAudit={props.onOpenAudit}
            onOpenLedger={props.onOpenLedger}
            onScheduled={props.onScheduled}
            onOpenFollowUp={props.onOpenFollowUp}
            onOpenKnowledge={props.onOpenKnowledge}
            onDecided={(message) => {
              if (message) onToast(message)
              onChanged()
            }}
          />
        )}
      </AnimatePresence>
    </div>
  )
}
