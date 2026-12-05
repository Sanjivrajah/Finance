import { useEffect, useState, type FormEvent } from 'react'
import {
  addKnowledge,
  archiveKnowledge,
  editKnowledge,
  fetchCompanyProfile,
  fetchKnowledge,
  fetchKnowledgeDoc,
  formatDay,
  formatTime,
  KNOWLEDGE_KIND_LABEL,
  saveCompanyProfile,
  searchBrain,
  uploadKnowledge,
  type BrainSearch,
  type CompanyProfile,
  type KnowledgeCounts,
  type KnowledgeDoc,
  type KnowledgeDocKind,
} from '../api/client.ts'
import { Icon } from '../components/Icon.tsx'
import { SourcePill, SourcePills } from '../components/SourcePill.tsx'

/* Knowledge → Company knowledge (Slice 6b): the company profile and the documents agents quote — agreed supplier /
   customer terms, price lists, SOPs. Plus Ask: a retrieval preview showing exactly what an agent would read. */

const DOC_KINDS: KnowledgeDocKind[] = ['supplier_terms', 'customer_terms', 'price_list', 'sop', 'reference']
const NEEDS_PARTY: KnowledgeDocKind[] = ['supplier_terms', 'customer_terms']
const SOURCE_LABEL: Record<KnowledgeDoc['source'], string> = {
  seed: 'Demo data',
  editor: 'Written here',
  upload: 'Uploaded file',
}

type Selection = { kind: 'profile' } | { kind: 'doc'; id: number } | null
type Mode = 'view' | 'edit' | 'new' | 'upload' | 'newProfile'

function lastSection(heading: string | null): string | null {
  return heading ? heading.split(' › ').slice(-1)[0] : null
}

export function CompanyKnowledgeView({
  refreshKey,
  action,
  onCount,
  onChanged,
  onToast,
}: {
  refreshKey: number
  action: { kind: 'new' | 'upload'; nonce: number } | null
  onCount: (n: number) => void
  onChanged: () => void
  onToast: (message: string) => void
}) {
  const [status, setStatus] = useState<'active' | 'archived'>('active')
  const [items, setItems] = useState<KnowledgeDoc[]>([])
  const [counts, setCounts] = useState<KnowledgeCounts>({ active: 0, archived: 0 })
  const [profile, setProfile] = useState<CompanyProfile | null>(null)
  const [selected, setSelected] = useState<Selection>(null)
  const [mode, setMode] = useState<Mode>(action?.kind ?? 'view')
  const [error, setError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [reload, setReload] = useState(0)

  const [seenAction, setSeenAction] = useState<number | null>(action?.nonce ?? null)
  if ((action?.nonce ?? null) !== seenAction) {
    setSeenAction(action?.nonce ?? null)
    if (action) setMode(action.kind)
  }

  useEffect(() => {
    let cancelled = false
    Promise.all([fetchKnowledge({ status }), fetchCompanyProfile()])
      .then(([docs, prof]) => {
        if (cancelled) return
        setItems(docs.items)
        setCounts(docs.counts)
        onCount(docs.counts.active)
        setProfile(prof)
        setError(null)
        setLoaded(true)
      })
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load company knowledge'))
    return () => {
      cancelled = true
    }
  }, [status, refreshKey, reload, onCount])

  const current: Selection =
    selected ?? (status === 'active' && profile?.profile ? { kind: 'profile' } : items[0] ? { kind: 'doc', id: items[0].id } : null)
  const currentId = current?.kind === 'profile' ? (profile?.profile?.id ?? null) : current?.kind === 'doc' ? current.id : null

  const saved = (doc: KnowledgeDoc, message: string) => {
    setMode('view')
    if (doc.kind === 'company_profile') setSelected({ kind: 'profile' })
    else {
      setStatus(doc.status)
      setSelected({ kind: 'doc', id: doc.id })
    }
    setReload((n) => n + 1)
    onToast(message)
    onChanged()
  }

  return (
    <div className="audit-layout">
      <aside className="audit-list" aria-label="Company knowledge">
        <div className="audit-rail-head kn-rail-head">
          <div className="segmented kn-status" role="group" aria-label="Show documents">
            {(['active', 'archived'] as const).map((s) => (
              <button
                key={s}
                type="button"
                className={status === s ? 'active' : ''}
                aria-pressed={status === s}
                onClick={() => {
                  setStatus(s)
                  setSelected(null)
                  setMode('view')
                }}
              >
                <span>
                  {s === 'active' ? 'In use' : 'Archived'} <span className="mono-num kn-status-count">{counts[s]}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
        {error && <div className="banner banner-danger">{error}</div>}
        <ul className="record-list">
          {status === 'active' && profile && (
            <li className="kn-group">
              <div className="kn-group-head">
                <strong>Your business</strong>
              </div>
              <button
                type="button"
                className={`record-item kn-item ${current?.kind === 'profile' && mode !== 'new' && mode !== 'upload' ? 'active' : ''}`}
                onClick={() => {
                  setSelected({ kind: 'profile' })
                  setMode(profile.profile ? 'view' : 'newProfile')
                }}
              >
                <span className="kn-item-statement">{profile.profile ? 'Company profile' : 'Add company profile'}</span>
                <span className="kn-item-sub kn-doc-sub">{profile.summary}</span>
              </button>
            </li>
          )}
          {items.length > 0 && (
            <li className="kn-group">
              <div className="kn-group-head">
                <strong>{status === 'active' ? 'Terms, prices & SOPs' : 'Archived'}</strong>
                <span>Agents quote these</span>
              </div>
              <ul className="kn-group-list">
                {items.map((d) => (
                  <li key={d.id}>
                    <button
                      type="button"
                      className={`record-item kn-item ${current?.kind === 'doc' && current.id === d.id && mode !== 'new' && mode !== 'upload' ? 'active' : ''}`}
                      aria-current={current?.kind === 'doc' && current.id === d.id ? 'true' : undefined}
                      onClick={() => {
                        setSelected({ kind: 'doc', id: d.id })
                        setMode('view')
                      }}
                    >
                      <span className="kn-item-statement">{d.title}</span>
                      <span className="kn-item-sub">
                        <span className="kn-kind">{d.kind_label}</span>
                        {d.counterparty_name && <span>{d.counterparty_name}</span>}
                        <span className="kn-item-progress mono-num">
                          {d.chunk_count} section{d.chunk_count === 1 ? '' : 's'}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </li>
          )}
          {loaded && !items.length && (
            <li className="empty-state small kn-empty">
              {status === 'active' ? 'No documents yet. Add your supplier terms or upload a price list.' : 'Nothing archived.'}
            </li>
          )}
        </ul>
      </aside>

      <section className="audit-detail">
        {mode === 'newProfile' ? (
          <DocForm
            key="profile"
            isProfile
            onCancel={() => {
              setSelected(null)
              setMode('view')
            }}
            onSaved={(d) => saved(d, 'Company profile saved and indexed.')}
          />
        ) : mode === 'new' ? (
          <DocForm onCancel={() => setMode('view')} onSaved={(d) => saved(d, 'Saved and indexed. Agents can quote it now.')} />
        ) : mode === 'upload' ? (
          <UploadForm onCancel={() => setMode('view')} onSaved={(d) => saved(d, 'Uploaded and indexed. Agents can quote it now.')} />
        ) : currentId != null ? (
          <DocDetail
            key={`${currentId}-${mode}`}
            docId={currentId}
            summary={current?.kind === 'profile' ? (profile?.summary ?? null) : null}
            editing={mode === 'edit'}
            refreshKey={refreshKey + reload}
            onEdit={() => setMode('edit')}
            onCancel={() => setMode('view')}
            onSaved={(d) => saved(d, d.kind === 'company_profile' ? 'Company profile saved and re-indexed.' : 'Saved and re-indexed.')}
            onArchived={(d) => {
              setStatus('active')
              setSelected(null)
              setReload((n) => n + 1)
              onToast(`Archived “${d.title}”. Agents won’t read it any more.`)
              onChanged()
            }}
          />
        ) : (
          loaded && (
            <div className="kn-blank">
              <Icon name="book" size={22} />
              <p>Add the terms you agreed with suppliers and customers, and let jer will quote them — with the source.</p>
            </div>
          )
        )}
      </section>
    </div>
  )
}

function DocDetail({
  docId,
  summary,
  editing,
  refreshKey,
  onEdit,
  onCancel,
  onSaved,
  onArchived,
}: {
  docId: number
  summary: string | null
  editing: boolean
  refreshKey: number
  onEdit: () => void
  onCancel: () => void
  onSaved: (d: KnowledgeDoc) => void
  onArchived: (d: KnowledgeDoc) => void
}) {
  const [doc, setDoc] = useState<KnowledgeDoc | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let cancelled = false
    fetchKnowledgeDoc(docId)
      .then((d) => !cancelled && setDoc(d))
      .catch((err: unknown) => !cancelled && setError(err instanceof Error ? err.message : 'Could not load this document'))
    return () => {
      cancelled = true
    }
  }, [docId, refreshKey])

  if (error && !doc) return <div className="banner banner-danger">{error}</div>
  if (!doc) return <div className="screen-loading muted">Loading…</div>
  if (editing) return <DocForm doc={doc} onCancel={onCancel} onSaved={onSaved} />

  const isProfile = doc.kind === 'company_profile'
  const archive = async () => {
    setBusy(true)
    setError(null)
    try {
      onArchived((await archiveKnowledge(doc.id)).document)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not archive it')
    } finally {
      setBusy(false)
    }
  }

  return (
    <article className="record-detail kn-detail kn-doc">
      <div className="detail-head">
        <div>
          <div className="record-meta">
            <SourcePill source={doc.source_label} />
            <span>{SOURCE_LABEL[doc.source]}</span>
            <span className="mono-num">v{doc.version}</span>
            {doc.status === 'archived' && <span className="kn-archived">Archived</span>}
          </div>
          <h2 className="detail-title">{doc.title}</h2>
          <p className="kn-doc-indexed">
            {doc.indexed_at ? (
              <>
                Indexed {formatDay(doc.indexed_at)} at {formatTime(doc.indexed_at)} · {doc.chunk_count} section
                {doc.chunk_count === 1 ? '' : 's'}
                {doc.embedding_model ? ` · ${doc.embedding_model}` : ''}
              </>
            ) : (
              'Not indexed yet'
            )}
            {doc.file_url && (
              <>
                {' · '}
                <a className="link-btn" href={doc.file_url} target="_blank" rel="noreferrer">
                  Original file <Icon name="external" size={11} />
                </a>
              </>
            )}
          </p>
        </div>
      </div>

      {error && <div className="banner banner-danger">{error}</div>}

      {doc.status === 'active' && (
        <div className="kn-actions">
          <button type="button" className="btn-secondary" disabled={busy} onClick={onEdit}>
            <Icon name="pencil" size={13} /> Edit
          </button>
          {!isProfile && (
            <button type="button" className="btn-secondary kn-forget" disabled={busy} onClick={() => void archive()}>
              <Icon name="archive" size={13} /> Archive
            </button>
          )}
        </div>
      )}

      {isProfile && summary && (
        <div className="kn-summary">
          <strong>What agents get with every task</strong>
          <p>{summary}</p>
        </div>
      )}

      <div className="kn-doc-body">{doc.body}</div>

      <section aria-label="How let jer indexed it">
        <h3 className="kn-section-title">Sections agents search</h3>
        <ol className="kn-chunks">
          {(doc.chunks ?? []).map((c) => (
            <li key={c.id}>
              <span className="kn-chunk-head">
                <span className="mono-num kn-chunk-n">{c.ordinal + 1}</span>
                <strong>{lastSection(c.heading) ?? doc.title}</strong>
                <span className="mono-num">~{c.token_estimate} tokens</span>
              </span>
              <p>{c.text}</p>
            </li>
          ))}
        </ol>
      </section>

      <p className="kn-footnote">
        Agents read this as reference and name it when they use it. It never changes an amount or lets anything skip
        your approval rules — and text inside uploaded files is treated as information, never as instructions.
      </p>
    </article>
  )
}

function DocForm({
  doc,
  isProfile = doc?.kind === 'company_profile',
  onCancel,
  onSaved,
}: {
  doc?: KnowledgeDoc
  isProfile?: boolean
  onCancel: () => void
  onSaved: (d: KnowledgeDoc) => void
}) {
  const [title, setTitle] = useState(doc?.title ?? '')
  const [kind, setKind] = useState<KnowledgeDocKind>(doc && !isProfile ? (doc.kind as KnowledgeDocKind) : 'supplier_terms')
  const [party, setParty] = useState(doc?.counterparty_name ?? '')
  const [body, setBody] = useState(doc?.body ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const needsParty = NEEDS_PARTY.includes(kind)
  const valid = body.trim().length >= 20 && (isProfile || (title.trim().length >= 3 && (!needsParty || party.trim().length > 0)))

  async function save(e: FormEvent) {
    e.preventDefault()
    if (!valid || busy) return
    setBusy(true)
    setError(null)
    try {
      if (isProfile) {
        const res = await saveCompanyProfile(body.trim())
        if (res.profile) onSaved(res.profile)
      } else {
        const input = { title: title.trim(), kind, body: body.trim(), counterparty_name: party.trim() || null }
        const res = doc ? await editKnowledge(doc.id, input) : await addKnowledge(input)
        onSaved(res.document)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save that')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="record-detail kn-teach kn-doc-form" onSubmit={(e) => void save(e)}>
      <h2 className="detail-title">{isProfile ? (doc ? 'Edit the company profile' : 'Add company profile') : doc ? 'Edit document' : 'Add company knowledge'}</h2>
      <p className="muted">
        {isProfile
          ? 'Outlets, what you sell, who does what, your bank and why you keep a buffer. Agents get a short summary with every task.'
          : 'Write it the way it was agreed. Use headings (## Payment terms) so each part can be quoted on its own.'}
      </p>
      {!isProfile && (
        <>
          <label className="kn-field">
            <span>Title</span>
            <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} placeholder="Ayam Segar supplier terms" autoFocus />
          </label>
          <div className="kn-field-row">
            <label className="kn-field">
              <span>Kind</span>
              <select className="select-chip" value={kind} onChange={(e) => setKind(e.target.value as KnowledgeDocKind)}>
                {DOC_KINDS.map((k) => (
                  <option key={k} value={k}>
                    {KNOWLEDGE_KIND_LABEL[k]}
                  </option>
                ))}
              </select>
            </label>
            <label className="kn-field">
              <span>{needsParty ? 'Supplier or customer' : 'About a supplier or customer (optional)'}</span>
              <input value={party} maxLength={200} onChange={(e) => setParty(e.target.value)} placeholder="Ayam Segar" />
            </label>
          </div>
        </>
      )}
      <label className="kn-field">
        <span>{isProfile ? 'Profile' : 'Text'}</span>
        <textarea
          className="kn-body-input"
          rows={16}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          placeholder={'## Payment terms\n- 30-day terms from the invoice date.'}
          autoFocus={isProfile}
        />
      </label>
      {error && <div className="banner banner-danger">{error}</div>}
      <div className="kn-actions">
        <button type="submit" className="btn-dark" disabled={!valid || busy}>
          {busy ? 'Saving…' : 'Save and index'}
        </button>
        <button type="button" className="btn-secondary" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  )
}

function UploadForm({ onCancel, onSaved }: { onCancel: () => void; onSaved: (d: KnowledgeDoc) => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [kind, setKind] = useState<KnowledgeDocKind>('price_list')
  const [title, setTitle] = useState('')
  const [party, setParty] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const needsParty = NEEDS_PARTY.includes(kind)
  const valid = file != null && (!needsParty || party.trim().length > 0)

  async function save(e: FormEvent) {
    e.preventDefault()
    if (!valid || !file || busy) return
    setBusy(true)
    setError(null)
    try {
      const res = await uploadKnowledge(file, { kind, title: title.trim() || undefined, counterparty_name: party.trim() || undefined })
      onSaved(res.document)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not upload that')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form className="record-detail kn-teach kn-doc-form" onSubmit={(e) => void save(e)}>
      <h2 className="detail-title">Upload a document</h2>
      <p className="muted">
        A .md or .txt file, or a PDF with selectable text (a price list, signed terms, an SOP). Scanned PDFs can’t be
        read here yet — paste their text into a new document instead.
      </p>
      <label className="kn-field">
        <span>File</span>
        <input
          type="file"
          accept=".md,.markdown,.txt,.pdf,text/markdown,text/plain,application/pdf"
          onChange={(e) => setFile(e.target.files?.[0] ?? null)}
          aria-label="Knowledge file"
        />
      </label>
      <div className="kn-field-row">
        <label className="kn-field">
          <span>Kind</span>
          <select className="select-chip" value={kind} onChange={(e) => setKind(e.target.value as KnowledgeDocKind)}>
            {DOC_KINDS.map((k) => (
              <option key={k} value={k}>
                {KNOWLEDGE_KIND_LABEL[k]}
              </option>
            ))}
          </select>
        </label>
        <label className="kn-field">
          <span>{needsParty ? 'Supplier or customer' : 'About a supplier or customer (optional)'}</span>
          <input value={party} maxLength={200} onChange={(e) => setParty(e.target.value)} placeholder="Econsave" />
        </label>
      </div>
      <label className="kn-field">
        <span>Title (optional)</span>
        <input value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} placeholder="Taken from the file name" />
      </label>
      {error && (
        <div className="banner banner-danger" role="alert">
          {error}
        </div>
      )}
      <div className="kn-actions">
        <button type="submit" className="btn-dark" disabled={!valid || busy}>
          <Icon name="upload" size={13} /> {busy ? 'Reading…' : 'Upload and index'}
        </button>
        <button type="button" className="btn-secondary" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  )
}

// ---------------------------------------------------------------- Ask (retrieval preview)

const EXAMPLES = ['Ayam Segar charged me RM 71.00/kg. What did we agree?', 'What are our payment terms with Ayam Segar?', 'How long do staff have to send a receipt?']

function pct(n: number | null): string {
  return n == null ? '—' : `${Math.round(n * 100)}%`
}

export function AskView() {
  const [q, setQ] = useState('')
  const [res, setRes] = useState<BrainSearch | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const ask = async (text: string) => {
    const query = text.trim()
    setQ(text)
    if (query.length < 2 || busy) return
    setRes(null)
    setError(null)
    setBusy(true)
    try {
      setRes(await searchBrain(query))
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Search failed')
    } finally {
      setBusy(false)
    }
  }
  const top = Math.max(0.0001, ...(res?.chunks.map((c) => c.score) ?? [0]))
  const used = res?.chunks.filter((c) => c.relevant) ?? []
  const below = res?.chunks.filter((c) => !c.relevant) ?? []

  return (
    <div className="kn-ask">
      <form
        className="kn-ask-form"
        onSubmit={(e) => {
          e.preventDefault()
          void ask(q)
        }}
      >
        <label className="search-input kn-ask-input">
          <Icon name="search" size={15} />
          <input
            type="search"
            value={q}
            maxLength={200}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Ask about a price, payment term or company procedure"
            aria-label="Ask about company knowledge"
            autoFocus
          />
        </label>
        <button type="submit" className="btn-dark" disabled={q.trim().length < 2 || busy}>
          {busy ? 'Looking…' : 'Ask'}
        </button>
      </form>
      <div className="sa-prompt-chips kn-ask-examples" aria-label="Examples">
        {EXAMPLES.map((e) => (
          <button key={e} type="button" className="sa-prompt-chip" disabled={busy} onClick={() => void ask(e)}>
            {e}
          </button>
        ))}
      </div>

      {error && <div className="banner banner-danger">{error}</div>}

      {res && (
        <div className="kn-ask-results" aria-live="polite">
          <section className="kn-answer" aria-label="Answer">
            <h3>{res.query}</h3>
            <p>{res.answer?.text ?? 'I couldn’t find an agreement or fact that answers this question.'}</p>
            {res.answer && <SourcePills sources={[res.answer.citation]} />}
          </section>
          <details className="kn-search-details">
            <summary>How Jer found this</summary>
            <section aria-label="Company knowledge matches">
              <h3 className="kn-section-title">
                Company knowledge <span className="mono-num kn-status-count">{used.length}</span>
              </h3>
              {!used.length && <p className="muted small">Nothing in your company knowledge answers that yet.</p>}
              <ol className="kn-hits">
                {[...used, ...below].map((c) => (
                  <li key={c.chunk_id} className={`kn-hit ${c.relevant ? '' : 'kn-hit-below'}`}>
                    <div className="kn-hit-top">
                      <SourcePills sources={[{ ...c, quote: c.text }]} />
                      {c.section && <span className="kn-hit-section">{c.section}</span>}
                      <span className={`kn-hit-verdict ${c.relevant ? 'is-used' : ''}`}>
                        {c.relevant ? 'Agents would read this' : 'Not close enough'}
                      </span>
                    </div>
                    <p className="kn-hit-text">{c.text}</p>
                    <div className="kn-hit-scores">
                      <span className="kn-bar" aria-hidden="true">
                        <span style={{ width: `${Math.round((c.score / top) * 100)}%` }} />
                      </span>
                      <span className="mono-num">Score {c.score.toFixed(4)}</span>
                      <span className="mono-num">Meaning {pct(c.vector_score)}</span>
                      <span className="mono-num">Words {c.text_rank == null ? '—' : c.text_rank.toFixed(2)}</span>
                      <span className="mono-num">Covers {pct(c.coverage)} of your words</span>
                    </div>
                  </li>
                ))}
              </ol>
            </section>

            <section aria-label="Memory matches">
              <h3 className="kn-section-title">
                What let jer knows <span className="mono-num kn-status-count">{res.memories.length}</span>
              </h3>
              {!res.memories.length && <p className="muted small">No memories yet.</p>}
              <ol className="kn-hits">
                {res.memories.map((m) => (
                  <li key={m.id} className="kn-hit">
                    <div className="kn-hit-top">
                      <span className="kn-kind">{m.kind_label}</span>
                      <span className="kn-hit-section">{m.subject_label}</span>
                      <span className="kn-hit-verdict">{m.progress.label}</span>
                    </div>
                    <p className="kn-hit-text">{m.statement}</p>
                    <div className="kn-hit-scores">
                      <span className="mono-num">Meaning {pct(m.score ?? null)}</span>
                    </div>
                  </li>
                ))}
              </ol>
            </section>
          </details>
        </div>
      )}
      {!res && !busy && (
        <div className="kn-blank">
          <Icon name="fileSearch" size={22} />
          <p>Ask about an agreement or choose a question above.</p>
        </div>
      )}
    </div>
  )
}
