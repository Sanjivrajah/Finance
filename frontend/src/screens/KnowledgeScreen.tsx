import { useEffect, useMemo, useState } from 'react'
import {
  addFact,
  confirmMemory,
  editMemory,
  fetchKnowledge,
  fetchMemories,
  fetchMemory,
  forgetMemory,
  formatDay,
  formatTime,
  type Memory,
  type MemoryCounts,
  type MemoryScope,
  type MemoryStatus,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { TabUnderline } from '../components/MotionPrimitives.tsx'
import type { FocusRequest } from './ApprovalsScreen.tsx'
import { AskView, CompanyKnowledgeView } from './CompanyKnowledge.tsx'

interface Props {
  refreshKey: number
  focus: FocusRequest<number> | null
  onChanged: () => void
  onToast: (message: string) => void
  onOpenAudit: (recordCode: string) => void
}

const TABS: { key: MemoryStatus; label: string; empty: string }[] = [
  {
    key: 'active',
    label: 'In use',
    empty:
      'Nothing in use yet. Correct a category, rename a supplier or rewrite a reminder, and let jer learns from it.',
  },
  { key: 'proposed', label: 'Still learning', empty: 'Nothing half-learned right now.' },
  { key: 'archived', label: 'Forgotten', empty: 'Nothing forgotten.' },
]

const SCOPE_LABEL: Record<MemoryScope, string> = {
  workspace: 'Your business',
  counterparty: 'Supplier or customer',
  person: 'Person',
  category: 'Category',
}

/** Filled dots = owner decisions that agree; hollow = still needed before let jer uses it. */
export function EvidenceMeter({ memory }: { memory: Memory }) {
  const need = memory.progress.required ?? 1
  const total = Math.max(need, Math.min(memory.evidence_count, 6))
  const filled = memory.status === 'active' ? total : Math.min(memory.progress.net, need)
  const tone = memory.status === 'active' ? 'on' : memory.status === 'archived' ? 'off' : 'learning'
  return (
    <span className={`kn-meter kn-meter-${tone}`} role="img" aria-label={memory.progress.label}>
      {Array.from({ length: total }, (_, i) => (
        <span key={i} className={`kn-meter-dot ${i < filled ? 'filled' : ''}`} />
      ))}
    </span>
  )
}

function progressSentence(m: Memory): string {
  if (m.status === 'archived') return 'let jer no longer uses this.'
  if (m.status === 'active') {
    if (!m.use_count) return 'In use. let jer hasn’t needed it yet.'
    return `In use. Used ${m.use_count} time${m.use_count === 1 ? '' : 's'}, last on ${formatDay(m.last_used_at)}.`
  }
  if (m.progress.required == null) return 'let jer won’t use this unless you confirm it.'
  const left = m.progress.required - m.progress.net
  return `Seen ${m.progress.net} of ${m.progress.required} times. let jer starts using it after ${left} more ${
    left === 1 ? 'decision' : 'decisions'
  } like this.`
}

type KnowledgeView = 'memories' | 'company' | 'ask'

const VIEWS: { key: KnowledgeView; label: string; lede: string }[] = [
  {
    key: 'memories',
    label: 'What let jer knows',
    lede: 'What let jer has learned from your decisions. It only uses something once it’s sure, and you can change or forget anything here.',
  },
  {
    key: 'company',
    label: 'Company knowledge',
    lede: 'What your business has agreed: the company profile, supplier and customer terms, price lists and SOPs. Agents quote it and name the source.',
  },
  {
    key: 'ask',
    label: 'Ask',
    lede: 'Ask about your business and open the source behind each answer.',
  },
]

export function KnowledgeScreen({ refreshKey, focus, onChanged, onToast, onOpenAudit }: Props) {
  const [view, setView] = useState<KnowledgeView>('memories')
  const [docCount, setDocCount] = useState<number | null>(null)
  const [memoryCount, setMemoryCount] = useState<number | null>(null)
  const [action, setAction] = useState<{ kind: 'teach' | 'new' | 'upload'; nonce: number } | null>(null)

  // Deep link (#knowledge/12) or "Why" from a drawer always lands on the memory itself.
  const [seenFocus, setSeenFocus] = useState<number | undefined>(focus?.nonce)
  if (focus && focus.nonce !== seenFocus) {
    setSeenFocus(focus.nonce)
    setView('memories')
  }

  useEffect(() => {
    let cancelled = false
    const load =
      view === 'memories'
        ? fetchKnowledge().then((docs) => {
            if (!cancelled) setDocCount(docs.counts.active)
          })
        : fetchMemories({ status: 'active' }).then((mems) => {
            if (!cancelled) setMemoryCount(mems.counts.active)
          })
    load.catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [refreshKey, view])

  const meta = VIEWS.find((v) => v.key === view)!
  const start = (kind: 'teach' | 'new' | 'upload') => setAction({ kind, nonce: Date.now() })

  return (
    <div className="screen audit-screen knowledge-screen">
      <div className="ap-topbar">
        <header className="screen-header">
          <div>
            <div className="breadcrumb">Kopi &amp; Co · Company Brain</div>
            <h1 className="screen-title">Knowledge</h1>
            <p className="kn-lede">{meta.lede}</p>
          </div>
          <div className="header-actions">
            {view === 'memories' && (
              <button type="button" className="btn-dark" onClick={() => start('teach')}>
                <Icon name="plus" size={14} /> Teach let jer
              </button>
            )}
            {view === 'company' && (
              <>
                <button type="button" className="btn-secondary" onClick={() => start('upload')}>
                  <Icon name="upload" size={14} /> Upload
                </button>
                <button type="button" className="btn-dark" onClick={() => start('new')}>
                  <Icon name="plus" size={14} /> Add document
                </button>
              </>
            )}
          </div>
        </header>
        <nav className="tabs tabs-flush" aria-label="Knowledge">
          {VIEWS.map((v) => {
            const count = v.key === 'memories' ? memoryCount : v.key === 'company' ? docCount : null
            return (
              <button
                key={v.key}
                type="button"
                className={`tab ${view === v.key ? 'active' : ''}`}
                aria-current={view === v.key ? 'page' : undefined}
                onClick={() => {
                  setView(v.key)
                  setAction(null)
                }}
              >
                {v.label} {count != null && <span className="tab-count mono-num">{count}</span>}
                {view === v.key && <TabUnderline layoutId="kn-views" />}
              </button>
            )
          })}
        </nav>
      </div>

      {view === 'memories' && (
        <MemoriesView
          refreshKey={refreshKey}
          focus={focus}
          teachNonce={action?.kind === 'teach' ? action.nonce : null}
          onCount={setMemoryCount}
          onChanged={onChanged}
          onToast={onToast}
          onOpenAudit={onOpenAudit}
        />
      )}
      {view === 'company' && (
        <CompanyKnowledgeView
          refreshKey={refreshKey}
          action={action?.kind === 'new' || action?.kind === 'upload' ? { kind: action.kind, nonce: action.nonce } : null}
          onCount={setDocCount}
          onChanged={onChanged}
          onToast={onToast}
        />
      )}
      {view === 'ask' && <AskView />}
    </div>
  )
}

function MemoriesView({
  refreshKey,
  focus,
  teachNonce,
  onCount,
  onChanged,
  onToast,
  onOpenAudit,
}: {
  refreshKey: number
  focus: FocusRequest<number> | null
  teachNonce: number | null
  onCount: (n: number) => void
  onChanged: () => void
  onToast: (message: string) => void
  onOpenAudit: (recordCode: string) => void
}) {
  const [tab, setTab] = useState<MemoryStatus>('active')
  const [items, setItems] = useState<Memory[]>([])
  const [counts, setCounts] = useState<MemoryCounts>({ active: 0, proposed: 0, archived: 0 })
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [selected, setSelected] = useState<number | null>(focus?.target ?? null)
  const [teaching, setTeaching] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(t)
  }, [query])

  // Deep link (#knowledge/12) or "Why" from a drawer: open that memory on whichever tab it lives.
  const [seenFocus, setSeenFocus] = useState<number | undefined>(focus?.nonce)
  if (focus && focus.nonce !== seenFocus) {
    setSeenFocus(focus.nonce)
    setSelected(focus.target)
    setTeaching(false)
  }
  const [seenTeach, setSeenTeach] = useState<number | null>(teachNonce)
  if (teachNonce !== seenTeach) {
    setSeenTeach(teachNonce)
    if (teachNonce != null) {
      setTeaching(true)
      setSelected(null)
    }
  }
  useEffect(() => {
    if (!focus) return
    let cancelled = false
    fetchMemory(focus.target)
      .then((m) => !cancelled && setTab(m.status))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [focus])

  useEffect(() => {
    let cancelled = false
    fetchMemories({ status: tab, q: debounced || undefined })
      .then((res) => {
        if (cancelled) return
        setItems(res.items)
        setCounts(res.counts)
        onCount(res.counts.active)
        setError(null)
        setLoaded(true)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load what let jer knows'))
    return () => {
      cancelled = true
    }
  }, [tab, debounced, refreshKey, onCount])

  const groups = useMemo(() => {
    const out = new Map<string, { label: string; scope: MemoryScope; items: Memory[] }>()
    for (const m of items) {
      const g = out.get(m.subject_key) ?? { label: m.subject_label, scope: m.scope, items: [] }
      g.items.push(m)
      out.set(m.subject_key, g)
    }
    return [...out.values()]
  }, [items])

  const current = items.find((m) => m.id === selected) ?? (teaching ? null : items[0] ?? null)
  const tabMeta = TABS.find((t) => t.key === tab)!

  return (
    <div className="audit-layout">
      <aside className="audit-list" aria-label="Memories">
        <div className="audit-rail-head kn-rail-head">
          <div className="segmented kn-status" role="group" aria-label="Show memories">
            {TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                className={tab === t.key ? 'active' : ''}
                aria-pressed={tab === t.key}
                onClick={() => {
                  setTab(t.key)
                  setSelected(null)
                }}
              >
                <span>
                  {t.label} <span className="mono-num kn-status-count">{counts[t.key]}</span>
                </span>
              </button>
            ))}
          </div>
          <label className="search-input soft">
            <Icon name="search" size={14} />
            <input
              type="search"
              placeholder="Search a supplier, person or fact"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search what let jer knows"
            />
          </label>
        </div>
        {error && <div className="banner banner-danger">{error}</div>}
        <ul className="record-list">
          {groups.map((g) => (
            <li key={g.label + g.scope} className="kn-group">
              <div className="kn-group-head">
                <strong>{g.label}</strong>
                {g.scope !== 'workspace' && <span>{SCOPE_LABEL[g.scope]}</span>}
              </div>
              <ul className="kn-group-list">
                {g.items.map((m) => (
                  <li key={m.id}>
                    <button
                      type="button"
                      className={`record-item kn-item ${current?.id === m.id ? 'active' : ''}`}
                      aria-current={current?.id === m.id ? 'true' : undefined}
                      onClick={() => {
                        setSelected(m.id)
                        setTeaching(false)
                      }}
                    >
                      <span className="kn-item-statement">{m.statement}</span>
                      <span className="kn-item-sub">
                        <EvidenceMeter memory={m} />
                        <span>{m.kind_label}</span>
                        <span className="kn-item-progress">{m.progress.label}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </li>
          ))}
          {loaded && !items.length && <li className="empty-state small kn-empty">{debounced ? 'Nothing matches that search.' : tabMeta.empty}</li>}
        </ul>
      </aside>

      <section className="audit-detail">
        {teaching ? (
          <TeachForm
            onCancel={() => setTeaching(false)}
            onSaved={(m) => {
              setTeaching(false)
              setTab('active')
              setSelected(m.id)
              onToast('Saved. let jer will use it from now on.')
              onChanged()
            }}
          />
        ) : current ? (
          <MemoryDetail
            key={current.id}
            memoryId={current.id}
            refreshKey={refreshKey}
            onOpenAudit={onOpenAudit}
            onToast={onToast}
            onChanged={(m) => {
              if (m.status !== tab) setTab(m.status)
              setSelected(m.id)
              onChanged()
            }}
          />
        ) : (
          loaded && (
            <div className="kn-blank">
              <Icon name="navKnowledge" size={22} />
              <p>{tabMeta.empty}</p>
            </div>
          )
        )}
      </section>
    </div>
  )
}

function MemoryDetail({
  memoryId,
  refreshKey,
  onOpenAudit,
  onToast,
  onChanged,
}: {
  memoryId: number
  refreshKey: number
  onOpenAudit: (recordCode: string) => void
  onToast: (message: string) => void
  onChanged: (m: Memory) => void
}) {
  const [m, setM] = useState<Memory | null>(null)
  const [editing, setEditing] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchMemory(memoryId)
      .then((res) => {
        if (cancelled) return
        setM(res)
        setText(res.statement)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load this memory'))
    return () => {
      cancelled = true
    }
  }, [memoryId, refreshKey])

  async function act(fn: () => Promise<{ memory: Memory }>, message: string) {
    setBusy(true)
    setError(null)
    try {
      const res = await fn()
      setM(res.memory)
      setEditing(false)
      onToast(message)
      onChanged(res.memory)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save that')
    } finally {
      setBusy(false)
    }
  }

  if (error && !m) return <div className="banner banner-danger">{error}</div>
  if (!m) return <div className="screen-loading muted">Loading…</div>

  const supports = (m.evidence ?? []).filter((e) => e.signal === 'supports')
  const against = (m.evidence ?? []).filter((e) => e.signal === 'contradicts')

  return (
    <article className="record-detail kn-detail">
      <div className="detail-head">
        <div>
          <div className="record-meta">
            <span>
              {m.scope === 'workspace' ? (
                <strong className="kn-subject">{SCOPE_LABEL.workspace}</strong>
              ) : (
                <>
                  {SCOPE_LABEL[m.scope]} · <strong className="kn-subject">{m.subject_label}</strong>
                </>
              )}
            </span>
            <span>{m.kind_label}</span>
          </div>
          {editing ? (
            <textarea
              className="kn-edit"
              rows={3}
              maxLength={300}
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-label="What let jer knows"
              autoFocus
            />
          ) : (
            <h2 className="detail-title kn-statement">{m.statement}</h2>
          )}
        </div>
      </div>

      <div className={`kn-progress kn-progress-${m.status}`}>
        <EvidenceMeter memory={m} />
        <div>
          <strong>{m.progress.label}</strong>
          <p>{progressSentence(m)}</p>
        </div>
      </div>

      {error && <div className="banner banner-danger">{error}</div>}

      <div className="kn-actions">
        {editing ? (
          <>
            <button
              type="button"
              className="btn-dark"
              disabled={busy || text.trim().length < 3}
              onClick={() => void act(() => editMemory(m.id, text.trim()), 'Saved your change.')}
            >
              Save
            </button>
            <button type="button" className="btn-secondary" disabled={busy} onClick={() => setEditing(false)}>
              Cancel
            </button>
          </>
        ) : (
          <>
            {m.status === 'proposed' && (
              <button
                type="button"
                className="btn-dark"
                disabled={busy}
                onClick={() => void act(() => confirmMemory(m.id), 'let jer will use this from now on.')}
              >
                <Icon name="check" size={14} /> Use it from now on
              </button>
            )}
            {m.status !== 'archived' && (
              <button type="button" className="btn-secondary" disabled={busy} onClick={() => setEditing(true)}>
                <Icon name="pencil" size={13} /> Edit
              </button>
            )}
            {m.status !== 'archived' && (
              <button
                type="button"
                className="btn-secondary kn-forget"
                disabled={busy}
                onClick={() => void act(() => forgetMemory(m.id), 'Forgotten. let jer won’t use it.')}
              >
                Forget this
              </button>
            )}
          </>
        )}
      </div>

      <section className="kn-evidence" aria-label="Where this came from">
        <h3 className="kn-section-title">
          {m.source === 'owner' ? 'You told let jer this' : 'Learned from these decisions'}
        </h3>
        {supports.length === 0 && against.length === 0 ? (
          <p className="muted small">
            {m.source === 'owner' ? `Added ${formatDay(m.created_at)} at ${formatTime(m.created_at)}.` : 'No decisions recorded.'}
          </p>
        ) : (
          <ol className="kn-evidence-list">
            {[...supports, ...against].map((e) => (
              <li key={`${e.audit_event_id}-${e.signal}`} className={`kn-ev kn-ev-${e.signal}`}>
                <span className="kn-ev-mark" aria-hidden="true">
                  <Icon name={e.signal === 'supports' ? 'check' : 'minus'} size={11} />
                </span>
                <div className="kn-ev-main">
                  <div className="kn-ev-top">
                    <strong>{e.signal === 'supports' ? e.step_title : `Went against it · ${e.step_title}`}</strong>
                    {e.record_code && (
                      <button type="button" className="link-btn mono-id" onClick={() => onOpenAudit(e.record_code!)}>
                        {e.record_code}
                      </button>
                    )}
                  </div>
                  {e.summary && <p>{e.summary}</p>}
                  <span className="kn-ev-when">
                    {e.actor_name} · {formatDay(e.at)} {formatTime(e.at)}
                  </span>
                </div>
              </li>
            ))}
          </ol>
        )}
      </section>

      <p className="kn-footnote">
        Memories shape categories, supplier names and how reminders are written. They never change an amount or
        let anything skip your approval rules.
      </p>
    </article>
  )
}

function TeachForm({ onCancel, onSaved }: { onCancel: () => void; onSaved: (m: Memory) => void }) {
  const [statement, setStatement] = useState('')
  const [scope, setScope] = useState<MemoryScope>('workspace')
  const [label, setLabel] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const needsName = scope !== 'workspace'
  const valid = statement.trim().length >= 3 && (!needsName || label.trim().length > 0)

  async function save() {
    setBusy(true)
    setError(null)
    try {
      const res = await addFact({ statement: statement.trim(), scope, label: needsName ? label.trim() : undefined })
      onSaved(res.memory)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save that')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="record-detail kn-teach"
      onSubmit={(e) => {
        e.preventDefault()
        if (valid && !busy) void save()
      }}
    >
      <h2 className="detail-title">Teach let jer something</h2>
      <p className="muted">
        Write it the way you’d tell a new staff member. let jer uses it straight away when drafting and filing.
      </p>
      <label className="kn-field">
        <span>What should let jer know?</span>
        <textarea
          rows={3}
          maxLength={300}
          value={statement}
          onChange={(e) => setStatement(e.target.value)}
          placeholder="Kedai Maju always pays on the 15th, so don’t chase them before then."
          autoFocus
        />
      </label>
      <div className="kn-field-row">
        <label className="kn-field">
          <span>It’s about</span>
          <select className="select-chip" value={scope} onChange={(e) => setScope(e.target.value as MemoryScope)}>
            <option value="workspace">Your business in general</option>
            <option value="counterparty">A supplier or customer</option>
            <option value="person">A person</option>
          </select>
        </label>
        {needsName && (
          <label className="kn-field">
            <span>{scope === 'person' ? 'Their name' : 'Supplier or customer'}</span>
            <input
              value={label}
              maxLength={200}
              onChange={(e) => setLabel(e.target.value)}
              placeholder={scope === 'person' ? 'Aisyah' : 'Kedai Maju'}
            />
          </label>
        )}
      </div>
      {error && <div className="banner banner-danger">{error}</div>}
      <div className="kn-actions">
        <button type="submit" className="btn-dark" disabled={!valid || busy}>
          Save
        </button>
        <button type="button" className="btn-secondary" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  )
}
