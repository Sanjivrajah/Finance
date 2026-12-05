import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { fetchKnowledgeDoc, type KnowledgeCitation, type KnowledgeDoc } from '../api/client.ts'
import { Icon } from './Icon.tsx'

function comparableQuote(text: string) {
  return text.replace(/\*\*|__/g, '').replace(/\s+/g, ' ').trim()
}

/** Where a quoted answer came from ("Supplier terms · Ayam Segar"). Styles: `.source-pill` in screens/screens.css. */
export function SourcePill({ source, small }: { source: string; small?: boolean }) {
  return (
    <span className={`source-pill ${small ? 'source-pill-sm' : ''}`} title={`Source: ${source}`}>
      <Icon name="book" size={small ? 10 : 11} />
      <span>{source}</span>
    </span>
  )
}

function SourceDialog({ citation, onClose }: { citation: KnowledgeCitation; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [doc, setDoc] = useState<KnowledgeDoc | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const el = dialog.current
    el?.showModal()
    let current = true
    if (citation.document_id) {
      fetchKnowledgeDoc(citation.document_id)
        .then((result) => { if (current) setDoc(result) })
        .catch(() => { if (current) setError('The source document could not be opened.') })
    }
    return () => {
      current = false
      el?.close()
    }
  }, [citation.document_id])

  const chunks = doc?.chunks ?? []
  const snapshot = citation.quote?.replace(/…$/, '')
  const matching = snapshot ? chunks.filter((c) => comparableQuote(c.text).includes(comparableQuote(snapshot))) : chunks
  const clause = matching.find((c) => c.id === citation.chunk_id)
    ?? (snapshot && matching.length === 1 ? matching[0] : null)
  const citedClause = Boolean(citation.chunk_id || citation.quote)
  const passage = clause?.text ?? citation.quote ?? (citedClause ? null : doc?.body)
  const quoteAt = snapshot && clause ? clause.text.indexOf(snapshot) : -1
  return createPortal(
    <dialog ref={dialog} className="source-dialog" aria-label="Cited evidence"
      onKeyDown={(e) => { e.stopPropagation() }}
      onCancel={(e) => { e.preventDefault(); onClose() }}>
      <header>
        <div>
          <span className="muted small">{citation.source}{doc?.status === 'archived' && ' · Archived'}</span>
          <h2>{citation.section ?? doc?.title ?? 'Cited evidence'}</h2>
        </div>
        <button type="button" className="icon-btn" aria-label="Close evidence" onClick={onClose}><Icon name="x" size={16} /></button>
      </header>
      {citation.document_id && !doc && !error && <p role="status">Opening source…</p>}
      {error && <p role="status">{error}</p>}
      {doc && citedClause && !clause && <p role="status">The document has changed. {citation.quote ? 'The saved quote is shown below.' : 'The cited section is unavailable.'}</p>}
      {passage && <blockquote>{snapshot && quoteAt >= 0 ? (
        <>{passage.slice(0, quoteAt)}<mark>{snapshot}</mark>{passage.slice(quoteAt + snapshot.length)}</>
      ) : passage}</blockquote>}
      {doc?.file_url && <a className="link-btn" href={doc.file_url} target="_blank" rel="noreferrer">Open original file <Icon name="external" size={12} /></a>}
    </dialog>, document.body,
  )
}

export function SourcePills({ sources }: { sources?: KnowledgeCitation[] }) {
  const [open, setOpen] = useState<KnowledgeCitation | null>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  if (!sources?.length) return null
  return (
    <span className="source-pills" aria-label="Sources">
      {sources.map((s) => {
        const key = JSON.stringify([s.source, s.document_id, s.chunk_id, s.memory_id, s.quote])
        if (!s.document_id && !s.quote) return <SourcePill key={key} source={s.source} small />
        const ref = s.quote?.match(/\bquotation\s+([a-z0-9]+[-/][a-z0-9/-]+)/i)?.[1]
        return <button type="button" key={key} className="source-pill source-action" aria-haspopup="dialog" onClick={(event) => {
          trigger.current = event.currentTarget
          setOpen(s)
        }}>
          <Icon name="book" size={12} /><span>View {ref ?? s.section ?? s.source}</span><Icon name="chevronRight" size={12} />
        </button>
      })}
      {open && <SourceDialog citation={open} onClose={() => {
        setOpen(null)
        requestAnimationFrame(() => trigger.current?.focus({ preventScroll: true }))
      }} />}
    </span>
  )
}
