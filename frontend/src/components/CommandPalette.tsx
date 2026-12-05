import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Icon, type IconName } from './Icon.tsx'
import { EASE_EXPO, SPRING_SNAPPY } from './motionCurves.ts'
import { CommandLensVisual } from './RiveExtras.tsx'

export interface CommandAction {
  id: string
  group: 'Actions' | 'Navigate'
  label: string
  hint?: string
  icon: IconName
  shortcut?: string
  keywords?: string
  run: () => void
}

interface Props {
  open: boolean
  actions: CommandAction[]
  onClose: () => void
  onOpenAudit: (recordCode: string) => void
  onSearchLedger: (text: string) => void
}

/** Spotlight agentic command palette (⌘K): jump to any screen, SA- record, ledger search, or trigger an agent workflow. */
export function CommandPalette({ open, actions, onClose, onOpenAudit, onSearchLedger }: Props) {
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState(0)
  const [typePulse, setTypePulse] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (!open) return
    const t = window.setTimeout(() => inputRef.current?.focus(), 20)
    return () => window.clearTimeout(t)
  }, [open])

  const trimmed = query.trim()
  const saMatch = /^sa-?(\d+)$/i.exec(trimmed)

  const items = useMemo<CommandAction[]>(() => {
    const q = trimmed.toLowerCase()
    const base = q
      ? actions.filter(
          (a) =>
            a.label.toLowerCase().includes(q) ||
            (a.hint?.toLowerCase().includes(q) ?? false) ||
            (a.keywords?.toLowerCase().includes(q) ?? false),
        )
      : actions

    const dynamic: CommandAction[] = []
    if (saMatch) {
      const code = `SA-${saMatch[1]}`
      dynamic.push({
        id: `jump-audit-${code}`,
        group: 'Actions',
        label: `Open audit trail ${code}`,
        hint: 'Inspect full agent timeline',
        icon: 'navAudit',
        run: () => onOpenAudit(code),
      })
    }
    if (trimmed.length >= 2) {
      dynamic.push({
        id: `search-ledger-${trimmed}`,
        group: 'Actions',
        label: `Search Ledger for “${trimmed}”`,
        hint: 'Filter suppliers, descriptions & amounts',
        icon: 'search',
        run: () => onSearchLedger(trimmed),
      })
    }
    return [...dynamic, ...base]
  }, [actions, trimmed, saMatch, onOpenAudit, onSearchLedger])

  const safeCursor = items.length ? Math.min(cursor, items.length - 1) : 0

  function closeAndReset() {
    setQuery('')
    setCursor(0)
    onClose()
  }

  function execute(item: CommandAction) {
    closeAndReset()
    item.run()
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="cmd-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.15 }}
          onClick={closeAndReset}
        >
          <motion.div
            className="cmd-dialog"
            role="dialog"
            aria-modal="true"
            aria-label="Command palette"
            initial={{ opacity: 0, y: -14, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -10, scale: 0.98 }}
            transition={{ duration: 0.2, ease: EASE_EXPO }}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault()
                closeAndReset()
              } else if (e.key === 'ArrowDown') {
                e.preventDefault()
                setCursor((c) => (items.length ? (c + 1) % items.length : 0))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setCursor((c) => (items.length ? (c - 1 + items.length) % items.length : 0))
              } else if (e.key === 'Enter' && items[safeCursor]) {
                e.preventDefault()
                execute(items[safeCursor])
              }
            }}
          >
            <div className="cmd-input-row">
              <CommandLensVisual hasQuery={trimmed.length > 0} pulse={typePulse} />
              <input
                ref={inputRef}
                type="search"
                className="cmd-input"
                placeholder="Jump to a screen, SA-0412, supplier, or agent action…"
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value)
                  setTypePulse((p) => p + 1)
                  setCursor(0)
                }}
              />
              <kbd className="cmd-esc">Esc</kbd>
            </div>

            <div className="cmd-list" role="listbox" aria-label="Commands">
              {items.length === 0 ? (
                <div className="cmd-empty">No matching commands. Type a supplier name to search the Ledger.</div>
              ) : (
                items.map((item, idx) => {
                  const selected = idx === safeCursor
                  return (
                    <button
                      key={item.id}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className={`cmd-item ${selected ? 'is-selected' : ''}`}
                      onMouseEnter={() => setCursor(idx)}
                      onClick={() => execute(item)}
                    >
                      {selected && (
                        <motion.span
                          layoutId="cmd-active-pill"
                          className="cmd-active-bg"
                          transition={SPRING_SNAPPY}
                          aria-hidden="true"
                        />
                      )}
                      <span className="cmd-item-icon" aria-hidden="true">
                        <Icon name={item.icon} size={15} />
                      </span>
                      <span className="cmd-item-text">
                        <strong>{item.label}</strong>
                        {item.hint && <span>{item.hint}</span>}
                      </span>
                      {item.shortcut && <kbd className="cmd-shortcut">{item.shortcut}</kbd>}
                    </button>
                  )
                })
              )}
            </div>

            <div className="cmd-foot">
              <span>
                <kbd>↑</kbd> <kbd>↓</kbd> to navigate
              </span>
              <span>
                <kbd>↵</kbd> to run
              </span>
              <span>Type an SA- code to jump straight to Audit trail</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
