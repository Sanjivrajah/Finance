import { useEffect, useMemo, useRef, useState } from 'react'
import {
  fetchAgentGraphs,
  GRAPH_PULSE_EVENT,
  type AgentGraph,
  type AgentGraphs,
  type GraphNode,
  type GraphPulse,
} from '../api/client.ts'

const ACTIVE_MS = 4500

/** Where a node can end the run early, in the owner's words (the graph's conditional edges to the end). */
const EXIT_NOTE: Record<string, string> = {
  collect: 'Not a receipt or invoice? It stops here and nothing is filed.',
}

/** Lay a small DAG out in columns: each node sits one column after the furthest node that leads into it. */
function columns(graph: AgentGraph): GraphNode[][] {
  const inner = graph.nodes.filter((n) => !n.id.startsWith('__'))
  const depth = new Map<string, number>()
  const visit = (id: string, seen: Set<string>): number => {
    if (depth.has(id)) return depth.get(id)!
    const preds = graph.edges.filter((e) => e.target === id && e.source !== '__start__' && !seen.has(e.source))
    const d = preds.length ? Math.max(...preds.map((e) => visit(e.source, new Set([...seen, id])) + 1)) : 0
    depth.set(id, d)
    return d
  }
  inner.forEach((n) => visit(n.id, new Set()))
  const cols: GraphNode[][] = []
  inner.forEach((n) => {
    const d = depth.get(n.id) ?? 0
    ;(cols[d] ??= []).push(n)
  })
  return cols.filter(Boolean)
}

function Lane(props: { graph: AgentGraph; pulse: GraphPulse | null; active: boolean; waiting: number }) {
  const { graph, pulse, active } = props
  const cols = useMemo(() => columns(graph), [graph])
  const exits = graph.nodes.filter((n) => EXIT_NOTE[n.id] && graph.edges.some((e) => e.source === n.id && e.target === '__end__'))
  return (
    <div className="mc-flow-lane">
      <h3 className="mc-flow-lane-title">{graph.title}</h3>
      <ol className="mc-flow-track" aria-label={`${graph.title}: ${cols.map((c) => c.map((n) => n.label).join(' or ')).join(', then ')}`}>
        {cols.map((col, i) => (
          <li key={col.map((n) => n.id).join('|')} className={`mc-flow-col ${col.length > 1 ? 'mc-flow-col--fork' : ''}`}>
            {i > 0 && <span className="mc-flow-link" aria-hidden="true" />}
            <div className="mc-flow-stack">
              {col.map((n) => {
                const running = active && pulse?.node === n.id
                return (
                  <div
                    key={n.id}
                    className={`mc-flow-node ${n.interrupt ? 'mc-flow-node--wait' : ''} ${running ? 'mc-flow-node--live' : ''}`}
                    title={n.detail ?? undefined}
                  >
                    <span className="mc-flow-node-label">
                      {n.interrupt && <span className="mc-flow-pause" aria-hidden="true" />}
                      {n.label}
                      {running && <span className="mc-flow-sr"> (running now)</span>}
                    </span>
                    <span className="mc-flow-node-agent">
                      {n.interrupt && props.waiting > 0 ? `${props.waiting} waiting` : n.agent}
                    </span>
                  </div>
                )
              })}
            </div>
          </li>
        ))}
      </ol>
      {exits.map((n) => (
        <p key={n.id} className="mc-flow-note">
          {EXIT_NOTE[n.id]}
        </p>
      ))}
      <p className="mc-flow-live" aria-live="polite">
        {pulse ? (
          <>
            <span className={`mc-flow-live-dot ${active ? 'mc-flow-live-dot--on' : ''}`} aria-hidden="true" />
            {pulse.summary}
          </>
        ) : (
          <span className="mc-flow-live-idle">Lights up the step that is running.</span>
        )}
      </p>
    </div>
  )
}

/** Mission Control · "How Susun AI works": the Finance Controller's two graphs, with the running node lit live. */
export function HowItWorks(props: { refreshKey: number }) {
  const [data, setData] = useState<AgentGraphs | null>(null)
  const [pulses, setPulses] = useState<Partial<Record<AgentGraph['key'], GraphPulse>>>({})
  const [now, setNow] = useState(() => Date.now())
  const timer = useRef<number | undefined>(undefined)

  useEffect(() => {
    let cancelled = false
    fetchAgentGraphs()
      .then((d) => !cancelled && setData(d))
      .catch(() => undefined) // optional panel: the rest of Mission Control works without it
    return () => {
      cancelled = true
    }
  }, [props.refreshKey])

  useEffect(() => {
    const onPulse = (ev: Event) => {
      const p = (ev as CustomEvent<GraphPulse>).detail
      setPulses((prev) => ({ ...prev, [p.graph]: p }))
      setNow(p.at)
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => setNow(Date.now()), ACTIVE_MS)
    }
    window.addEventListener(GRAPH_PULSE_EVENT, onPulse)
    return () => {
      window.removeEventListener(GRAPH_PULSE_EVENT, onPulse)
      window.clearTimeout(timer.current)
    }
  }, [])

  if (!data) return null
  const graphEngine = data.engine === 'langgraph'
  const engineNote = graphEngine
    ? data.checkpointer === 'postgres'
      ? 'Runs as a LangGraph graph. A message waiting for your OK stays paused through a restart.'
      : 'Runs as a LangGraph graph. Pauses are kept in memory, so a restart starts them afresh.'
    : 'Runs as the original fixed chain: the same steps, without saved pauses.'

  return (
    <section className="mc-flow" aria-labelledby="mc-flow-title">
      <div className="sa-needs-header">
        <h2 id="mc-flow-title" className="sa-section-title mc-section-title">
          How Susun AI works
        </h2>
      </div>
      <p className="mc-flow-engine">{engineNote}</p>
      <div className="mc-flow-card">
        {data.graphs.map((g) => {
          const pulse = pulses[g.key] ?? null
          return (
            <Lane
              key={g.key}
              graph={g}
              pulse={pulse}
              active={!!pulse && now - pulse.at < ACTIVE_MS}
              waiting={g.key === 'follow_up' ? data.waiting_for_owner : 0}
            />
          )
        })}
        <details className="mc-flow-mermaid">
          <summary>Show the graphs as Mermaid</summary>
          {data.graphs.map((g) => (
            <pre key={g.key} className="mono-id" aria-label={`${g.title} in Mermaid`}>
              {g.mermaid.trim()}
            </pre>
          ))}
        </details>
      </div>
    </section>
  )
}
