import type { MemoryUse } from '../api/client.ts'
import { MemorySynapseVisual } from './RiveExtras.tsx'

/** Slice 6a: "Susun AI remembered…" — which memories shaped this item, each linking to Knowledge. */
export function MemoryUsed({ items, onOpen }: { items: MemoryUse[] | undefined; onOpen?: (memoryId: number) => void }) {
  if (!items?.length) return null
  return (
    <section className="memory-used" aria-label="What Susun AI remembered">
      <div className="memory-used-head">
        <span>
          <MemorySynapseVisual /> Susun AI remembered
        </span>
      </div>
      <ul>
        {items.map((u) => (
          <li key={`${u.memory_id}-${u.field ?? u.kind}`}>
            <span>
              {u.field && u.to ? (
                <>
                  {u.field === 'category' ? 'Filed under' : 'Named'} <strong>{u.to}</strong>
                  {u.from ? <span className="muted"> instead of {u.from}</span> : null}
                </>
              ) : (
                u.statement
              )}
            </span>
            {onOpen && (
              <button type="button" className="link-btn" onClick={() => onOpen(u.memory_id)}>
                Why
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}
