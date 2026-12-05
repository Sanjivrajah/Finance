import { Icon } from './Icon.tsx'

/** Where a quoted answer came from ("Supplier terms · Ayam Segar"). Styles: `.source-pill` in screens/screens.css. */
export function SourcePill({ source, small }: { source: string; small?: boolean }) {
  return (
    <span className={`source-pill ${small ? 'source-pill-sm' : ''}`} title={`Source: ${source}`}>
      <Icon name="book" size={small ? 10 : 11} />
      <span>{source}</span>
    </span>
  )
}

export function SourcePills({ sources }: { sources?: string[] }) {
  if (!sources?.length) return null
  return (
    <span className="source-pills" aria-label="Sources">
      {sources.map((s) => (
        <SourcePill key={s} source={s} small />
      ))}
    </span>
  )
}
