import { documentFileUrl } from '../api/client'
import { useEffect, useMemo, useState } from 'react'
import {
  fetchAudit,
  formatDay,
  formatRM,
  formatTime,
  initials,
  type AuditRecord,
  type AuditStep,
  type FieldReading,
} from '../api/client.ts'
import { Icon, type IconName } from '../components/Icon.tsx'
import { AuditSealVisual } from '../components/RiveExtras.tsx'
import { ClarityTag, TierDot } from '../components/Status.tsx'
import { DocumentPreview } from './ApprovalDrawer.tsx'
import type { FocusRequest } from './ApprovalsScreen.tsx'

interface Props {
  refreshKey: number
  focus: FocusRequest<string> | null
  /** Open this record's entry in the Ledger (Proof check). */
  onOpenLedger?: (transactionId: number) => void
}

const CHANNEL_ICONS: Record<string, IconName> = {
  Telegram: 'send',
  Email: 'mail',
  'Web upload': 'globe',
  'Voice note': 'mic',
  Text: 'type',
  'Bank statement': 'bank',
}

interface Crumb {
  label: string
  icon: IconName
  tone?: 'amber' | 'red' | 'green' | 'blue'
}

function crumbFor(step: AuditStep): Crumb {
  if (step.details?.send_state === 'cancelled') return { label: 'Cancelled', icon: 'x' }
  switch (step.actor_type) {
    case 'channel':
      return { label: step.actor_name, icon: CHANNEL_ICONS[step.actor_name] ?? 'globe' }
    case 'agent':
      return { label: step.actor_name, icon: 'bot' }
    case 'policy':
      if (step.tier === 'red') return { label: 'Held back', icon: 'shield', tone: 'red' }
      if (step.tier === 'amber') return { label: 'Your OK', icon: 'shield', tone: 'amber' }
      return { label: 'Your rules', icon: 'shield', tone: 'green' }
    case 'human':
      if (step.step_title.includes('rejected')) return { label: 'Rejected', icon: 'user', tone: 'red' }
      return { label: 'Approved', icon: 'user', tone: 'blue' }
    default:
      if (step.actor_name === 'Books') return { label: 'Books', icon: 'book' }
      if (step.actor_name === 'Storage') return { label: 'Saved', icon: 'archive' }
      return { label: step.actor_name, icon: 'file' }
  }
}

function pipeline(steps: AuditStep[]): Crumb[] {
  const out: Crumb[] = []
  for (const s of steps) {
    const c = crumbFor(s)
    if (out.length && out[out.length - 1].label === c.label) continue
    out.push(c)
  }
  return out
}

/** Small icon in front of the actor's name (people get a Sky monogram, like the sidebar avatar). */
function actorIcon(step: AuditStep): IconName {
  if (step.actor_type === 'channel') return CHANNEL_ICONS[step.actor_name] ?? 'globe'
  if (step.actor_type === 'agent') return 'bot'
  if (step.actor_type === 'policy') return 'shield'
  if (step.actor_name === 'Books') return 'book'
  if (step.actor_name === 'Storage') return 'archive'
  return 'file'
}

function actorClass(step: AuditStep): string {
  if (step.actor_type === 'human') return 'actor-human'
  if (step.actor_type === 'policy') return `actor-policy tone-${step.tier ?? 'amber'}`
  return 'actor-default'
}

/** Display audit ID for a step: record code + its position in the append-only trail (SA-0412-03). */
function stepAuditId(recordCode: string, index: number): string {
  return `${recordCode}-${String(index + 1).padStart(2, '0')}`
}

export function AuditTrail({ refreshKey, focus, onOpenLedger }: Props) {
  const [days, setDays] = useState(7)
  const [agent, setAgent] = useState('any')
  const [tier, setTier] = useState('any')
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [records, setRecords] = useState<AuditRecord[]>([])
  const [actors, setActors] = useState<string[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(query.trim()), 250)
    return () => window.clearTimeout(t)
  }, [query])

  // Jump to a record requested from Approvals (adjust state while rendering).
  const [handledNonce, setHandledNonce] = useState<number | null>(null)
  if (focus && focus.nonce !== handledNonce) {
    setHandledNonce(focus.nonce)
    setSelected(focus.target)
    setDays(0)
    setAgent('any')
    setTier('any')
    setQuery('')
    setDebounced('')
  }

  useEffect(() => {
    let cancelled = false
    fetchAudit({ days, agent, tier, q: debounced || undefined })
      .then((data) => {
        if (cancelled) return
        setRecords(data.records)
        setActors((prev) => Array.from(new Set([...prev, ...data.actors])).sort())
        setError(null)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load audit trail'))
    return () => {
      cancelled = true
    }
  }, [days, agent, tier, debounced, refreshKey])

  const current = useMemo(
    () => records.find((r) => r.record_code === selected) ?? records[0] ?? null,
    [records, selected],
  )

  return (
    <div className="audit-layout">
      <aside className="audit-list" aria-label="Audit records">
        <div className="audit-rail-head">
          <label className="search-input soft ap-search">
            <Icon name="search" size={14} />
            <input
              type="search"
              placeholder="Search records, runs or people"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="Search audit records"
            />
          </label>
          <div className="filter-row">
            <select className="select-chip" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Date range">
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={0}>All time</option>
            </select>
            <select className="select-chip" value={agent} onChange={(e) => setAgent(e.target.value)} aria-label="Agent or person">
              <option value="any">Any agent</option>
              {actors.map((a) => (
                <option key={a} value={a}>
                  {a}
                </option>
              ))}
            </select>
            <select className="select-chip" value={tier} onChange={(e) => setTier(e.target.value)} aria-label="Tier">
              <option value="any">Any tier</option>
              <option value="red">Held back</option>
              <option value="amber">Waits for you</option>
              <option value="green">Automatic</option>
            </select>
          </div>
        </div>
        {error && <div className="banner banner-danger">{error}</div>}
        <ul className="record-list">
          {records.map((r) => (
            <li key={r.record_code}>
              <button
                type="button"
                className={`record-item ${current?.record_code === r.record_code ? 'active' : ''}`}
                aria-current={current?.record_code === r.record_code ? 'true' : undefined}
                onClick={() => setSelected(r.record_code)}
              >
                <span className="record-top">
                  <TierDot tier={r.tier} />
                  <strong>{r.title}</strong>
                  <span className="mono-id record-code">{r.record_code}</span>
                </span>
                <span className="record-sub">
                  <span>
                    {r.amount_sen === null ? 'Investigation run' : <span className="mono-num">{formatRM(r.amount_sen)}</span>} · {r.step_count} {r.step_count === 1 ? 'step' : 'steps'}
                  </span>
                  {r.last_at && (
                    <span className="record-when" title={r.last_at}>
                      <span className="when-date">{formatDay(r.last_at)}</span>
                      <span className="when-time">{formatTime(r.last_at)}</span>
                    </span>
                  )}
                </span>
              </button>
            </li>
          ))}
          {!records.length && <li className="empty-state small">No records match these filters.</li>}
        </ul>
      </aside>

      <section className="audit-detail">{current ? <RecordDetail record={current} onOpenLedger={onOpenLedger} /> : null}</section>
    </div>
  )
}

function RecordDetail({ record, onOpenLedger }: { record: AuditRecord; onOpenLedger?: (transactionId: number) => void }) {
  const [preview, setPreview] = useState<{ url: string; mediaType: string | null } | null>(null)
  const transactionId = record.transaction_id
  const crumbs = pipeline(record.steps)
  const fileStep = record.steps.find((s) => s.actor_type === 'channel')
  const mediaType = (fileStep?.details?.media_type as string | null | undefined) ?? null

  return (
    <div className="record-detail">
      <div className="detail-head">
        <div>
          <div className="record-meta">
            <span>
              {record.transaction_id === null ? 'Investigation run' : 'Record'} <span className="mono-id">{record.record_code}</span>
            </span>
            <span className="lock-pill">
              <AuditSealVisual recordKey={record.record_code} /> Can’t be edited
            </span>
          </div>
          <h2 className="detail-title">
            {record.title}{record.amount_sen !== null && <> · <span className="mono-num">{formatRM(record.amount_sen)}</span></>}
          </h2>
          {onOpenLedger && transactionId !== null && (
            <button type="button" className="link-btn ap-ledger-link" onClick={() => onOpenLedger(transactionId)}>
              Open in Ledger <Icon name="external" size={12} />
            </button>
          )}
        </div>
        <a className="btn-secondary ap-export" href={`/api/audit/${encodeURIComponent(record.record_code)}/export.csv`} download>
          <Icon name="download" size={14} /> Export trail
        </a>
      </div>

      <div className="pipeline" aria-label="Agent pipeline">
        {crumbs.map((c, i) => (
          <span key={`${c.label}-${i}`} className="pipeline-step">
            {i > 0 && <Icon name="chevronRight" size={12} className="pipeline-sep" />}
            <span className={`crumb ${c.tone ? `tone-${c.tone}` : ''}`}>
              <Icon name={c.icon} size={13} /> {c.label}
            </span>
          </span>
        ))}
      </div>

      <ol className="timeline">
        {record.steps.map((s, i) => (
          <li key={s.id} className="timeline-item">
            <span className="timeline-time" title={s.at ?? ''}>
              <span className="when-time">{formatTime(s.at)}</span>
              <span className="timeline-day">{formatDay(s.at)}</span>
            </span>
            <span className="timeline-rail" aria-hidden="true">
              <span className={`timeline-dot ${dotClass(s)}`} />
            </span>
            <div className="timeline-body">
              <div className="timeline-headline">
                <span className={`actor ${actorClass(s)}`}>
                  {s.actor_type === 'human' ? (
                    <span className="actor-mono" aria-hidden="true">
                      {initials(s.actor_name)}
                    </span>
                  ) : (
                    <Icon name={actorIcon(s)} size={13} className="actor-icon" />
                  )}
                  {s.actor_name}
                </span>
                <strong>{s.step_title}</strong>
                <span className="mono-id step-id" title={`Audit event #${s.id}`}>
                  {stepAuditId(record.record_code, i)}
                </span>
              </div>
              {s.summary && <div className="muted">{s.summary}</div>}
              {typeof s.details?.investigation_id === 'string' && <RunDetails details={s.details} />}
              {s.details?.send_state === 'cancelled' && (
                <a className="link-btn" href={`#approvals/${s.details.approval_id}`}>Approval #{String(s.details.approval_id)}</a>
              )}
              {s.details?.changes != null && <FieldChanges changes={s.details.changes} />}
              {Array.isArray(s.details?.fields) && (
                <ExtractionTable
                  fields={s.details!.fields as FieldReading[]}
                  tookMs={Number(s.details!.took_ms ?? 0)}
                  documentUrl={
                    s.details!.has_file && s.details!.document_id ? documentFileUrl(String(s.details!.document_id)) : null
                  }
                  onPreview={(url) => setPreview({ url, mediaType })}
                />
              )}
            </div>
          </li>
        ))}
      </ol>

      <div className="audit-footnote">
        <Icon name="lock" size={13} />
        <span>Events can’t be edited or deleted. Every step is kept as it happened.</span>
      </div>

      {preview && (
        <div className="modal-backdrop" onClick={() => setPreview(null)}>
          <div className="modal-card preview-card" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-label="Original">
            <div className="modal-header">
              <h3>Original · {record.record_code}</h3>
              <button type="button" className="icon-btn" onClick={() => setPreview(null)} aria-label="Close preview">
                <Icon name="x" />
              </button>
            </div>
            <DocumentPreview url={preview.url} mediaType={preview.mediaType} />
          </div>
        </div>
      )}
    </div>
  )
}

function FieldChanges({ changes }: { changes: unknown }) {
  if (!changes || typeof changes !== 'object') return null
  const rows = Object.entries(changes).flatMap(([field, change]) => {
    if (!change || typeof change !== 'object') return []
    const values = 'from' in change ? [change.from, change.to] : [change.before, change.after]
    if (values.every(value => value === undefined)) return []
    const formatted = values.map(value =>
      field === 'amount_sen' && typeof value === 'number' ? formatRM(value) : String(value ?? '—')
    )
    return (
      <div key={field}>
        <dt>{field === 'amount_sen' ? 'Amount' : field.replaceAll('_', ' ')}</dt>
        <dd>{formatted.join(' → ')}</dd>
      </div>
    )
  })
  return rows.length ? <dl className="audit-facts">{rows}</dl> : null
}

function RunDetails({ details }: { details: Record<string, unknown> }) {
  const records = details.record_codes as string[]
  const approvals = details.approval_ids as number[]
  return (
    <dl className="audit-facts">
      <div><dt>Investigation</dt><dd>{String(details.investigation_id)} · Version {String(details.version)}</dd></div>
      <div><dt>Trigger</dt><dd>{String(details.trigger).replaceAll('_', ' ')}</dd></div>
      {records.length > 0 && <div><dt>Related records</dt><dd>{records.map(code =>
        <a key={code} href={`#audit/${code}`}>{code}</a>)}</dd></div>}
      {approvals.length > 0 && <div><dt>Related approvals</dt><dd>{approvals.map(id =>
        <a key={id} href={`#approvals/${id}`}>#{id}</a>)}</dd></div>}
    </dl>
  )
}

function dotClass(s: AuditStep): string {
  if (s.actor_type === 'human') return 'dot-human'
  if (s.actor_type === 'policy' && s.tier) return `dot-${s.tier}`
  if (s.tier === 'red') return 'dot-red'
  return ''
}

function ExtractionTable(props: {
  fields: FieldReading[]
  tookMs: number
  documentUrl: string | null
  onPreview: (url: string) => void
}) {
  const [open, setOpen] = useState(true)
  return (
    <div className="extraction">
      <button type="button" className="extraction-toggle" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
        <span>On the document</span>
        <span>Read as</span>
        <Icon name={open ? 'chevronDown' : 'chevronRight'} size={13} />
      </button>
      {open && (
        <>
          <table className="extraction-table">
            <tbody>
              {props.fields.map((f) => (
                <tr key={`${f.key}-${f.label}`}>
                  <td className="ext-field">{f.label}</td>
                  <td className={f.clarity === 'Clear' ? 'ext-value' : 'ext-value ext-value-warn'}>
                    {f.value ?? (f.clarity === 'Missing' ? 'Not on the document' : '—')}
                  </td>
                  <td className="right">
                    <ClarityTag clarity={f.clarity} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="extraction-foot">
            <span>
              Took {props.tookMs >= 1500 ? `${Math.round(props.tookMs / 1000)} seconds` : 'under a second'}
            </span>
            {props.documentUrl && (
              <button type="button" className="link-btn small" onClick={() => props.onPreview(props.documentUrl!)}>
                See original
              </button>
            )}
          </div>
        </>
      )}
    </div>
  )
}
