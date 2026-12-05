import { useEffect, useState } from 'react'

type Check = 'checking' | 'ready' | 'database_down' | 'api_down'
type Status = 'Checking' | 'Connected' | 'Unavailable' | 'Unknown'

const statusByCheck: Record<Check, { api: Status; database: Status; summary: string }> = {
  checking: { api: 'Checking', database: 'Checking', summary: 'Checking local services…' },
  ready: { api: 'Connected', database: 'Connected', summary: 'The API and database are ready.' },
  database_down: {
    api: 'Connected',
    database: 'Unavailable',
    summary: 'Start the local Postgres service, then check again.',
  },
  api_down: {
    api: 'Unavailable',
    database: 'Unknown',
    summary: 'Start the Finance API, then check again.',
  },
}

async function checkServices(signal: AbortSignal): Promise<Check> {
  const response = await fetch('/api/health', { signal })
  const payload: unknown = await response.json()
  if (typeof payload === 'object' && payload !== null && 'database' in payload) {
    if (response.ok && payload.database === 'ready') return 'ready'
    if (response.status === 503 && payload.database === 'unavailable') return 'database_down'
  }
  return 'api_down'
}

export function App() {
  const [check, setCheck] = useState<Check>('checking')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(5000)])
    checkServices(signal)
      .then((result) => {
        if (!controller.signal.aborted) setCheck(result)
      })
      .catch(() => {
        if (!controller.signal.aborted) setCheck('api_down')
      })
    return () => controller.abort()
  }, [attempt])

  const state = statusByCheck[check]

  return (
    <>
      <header className="topbar">
        <span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>
        <span>Finance</span>
      </header>
      <main className="workspace">
        <h1>Finance workspace</h1>
        <section className="service-panel" aria-labelledby="service-heading">
          <div className="service-heading">
            <div>
              <h2 id="service-heading">Local services</h2>
              <p role="status">{state.summary}</p>
            </div>
            <button
              type="button"
              aria-disabled={check === 'checking'}
              onClick={() => {
                if (check === 'checking') return
                setCheck('checking')
                setAttempt((count) => count + 1)
              }}
            >
              Check again
            </button>
          </div>
          <dl>
            <Service label="API" status={state.api} />
            <Service label="Postgres" status={state.database} />
          </dl>
        </section>
      </main>
    </>
  )
}

function Service({ label, status }: { label: string; status: Status }) {
  return (
    <div className="service-row">
      <dt>{label}</dt>
      <dd data-status={status}>{status}</dd>
    </div>
  )
}
