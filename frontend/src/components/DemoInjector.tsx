import { useCallback, useEffect, useRef, useState } from 'react'
import { fetchScenarios, injectScenario, type DemoScenario, type InjectResult } from '../api/client.ts'
import { Icon } from './Icon.tsx'
import { BrandMarkLoader } from './SusunVisuals.tsx'

interface Props {
  refreshKey: number
  onInjected: (result: InjectResult) => void
  onToast: (message: string) => void
  onReset: () => void
}

/** The subtle top-bar "Demo" toggle: one click drops a realistic event into the live workspace (idempotent). */
export function DemoInjector({ refreshKey, onInjected, onToast, onReset }: Props) {
  const [open, setOpen] = useState(false)
  const [items, setItems] = useState<DemoScenario[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const root = useRef<HTMLDivElement | null>(null)

  const load = useCallback(() => {
    fetchScenarios()
      .then((r) => setItems(r.items))
      .catch(() => undefined)
  }, [])

  useEffect(() => {
    if (open) load()
  }, [open, load, refreshKey])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  const inject = (s: DemoScenario) => {
    setBusy(s.key)
    injectScenario(s.key)
      .then((res) => {
        setItems(res.scenarios)
        onInjected(res)
      })
      .catch((err: unknown) => onToast(err instanceof Error ? err.message : 'Could not inject that scenario'))
      .finally(() => setBusy(null))
  }

  return (
    <div className="app-topbar" ref={root}>
      <button
        type="button"
        className="demo-toggle"
        aria-expanded={open}
        aria-controls="demo-panel"
        onClick={() => setOpen((o) => !o)}
        title="Demo injector (local only)"
      >
        <Icon name="sparkle" size={13} /> Demo
      </button>
      {open && (
        <div className="demo-panel" id="demo-panel" role="region" aria-label="Demo scenario injector">
          <h4>Inject a scenario</h4>
          <ul className="demo-list">
            {items.map((s) => (
              <li key={s.key} className="demo-row" data-scenario={s.key}>
                <div className="demo-row-text">
                  <strong>{s.label}</strong>
                  <span>{s.blurb}</span>
                </div>
                {s.injected && busy !== s.key ? (
                  <span className="demo-done">
                    <Icon name="check" size={12} /> Injected
                  </span>
                ) : (
                  <button type="button" className="btn-secondary" disabled={busy !== null} onClick={() => inject(s)}>
                    {busy === s.key ? (
                      <>
                        <BrandMarkLoader size={14} /> Injecting…
                      </>
                    ) : (
                      'Inject'
                    )}
                  </button>
                )}
              </li>
            ))}
          </ul>
          <div className="demo-foot">
            <span className="muted">Safe to press twice: nothing is added again.</span>
            <button
              type="button"
              className="link-btn muted-link"
              onClick={() => {
                setOpen(false)
                onReset()
              }}
            >
              <Icon name="refresh" size={12} /> Reset
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
