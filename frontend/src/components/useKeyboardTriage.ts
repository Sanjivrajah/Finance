import { useCallback, useEffect, useRef, useState } from 'react'

interface Options {
  /** Ordered visible row IDs across currently expanded groups. */
  ids: number[]
  /** Currently open inspector ID, if any. */
  openId: number | null
  onOpen: (id: number) => void
  onClose: () => void
}

function isEditableTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false
  if (el.isContentEditable) return true
  const tag = el.tagName
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  // Don't hijack Enter/arrows when the user is tabbed onto a button or link outside a table row
  if ((tag === 'BUTTON' || tag === 'A') && !el.closest('[role="row"]')) return true
  return false
}

/** Keyboard triage navigation for grouped list screens:
 *  - ↑ / ↓ moves the active row cursor across visible rows (skipping collapsed groups)
 *  - Enter opens the inspector for the focused row
 *  - Esc closes the inspector (or clears the row cursor if already closed) */
export function useKeyboardTriage({ ids, openId, onOpen, onClose }: Options) {
  const [rawFocusedId, setFocusedId] = useState<number | null>(null)
  const nodesRef = useRef(new Map<number, HTMLElement>())

  const focusedId =
    rawFocusedId != null && ids.includes(rawFocusedId)
      ? rawFocusedId
      : openId != null && ids.includes(openId)
        ? openId
        : null

  const registerRow = useCallback((id: number) => {
    return (el: HTMLElement | null) => {
      if (el) nodesRef.current.set(id, el)
      else nodesRef.current.delete(id)
    }
  }, [])

  const scrollIntoView = useCallback((id: number) => {
    const el = nodesRef.current.get(id)
    if (!el) return
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    el.scrollIntoView({ block: 'nearest', behavior: reduced ? 'auto' : 'smooth' })
  }, [])

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return
      // Yield to any open modal dialog or Voice CFO overlay
      if (document.querySelector('[role="dialog"], .voice-card')) return

      if (e.key === 'Escape') {
        if (openId != null) {
          e.preventDefault()
          onClose()
        } else if (focusedId != null && !isEditableTarget(e.target)) {
          e.preventDefault()
          setFocusedId(null)
        }
        return
      }

      if (isEditableTarget(e.target)) return
      if (!ids.length) return

      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        const current = focusedId ?? openId
        const idx = current != null ? ids.indexOf(current) : -1
        let nextIdx: number
        if (idx === -1) {
          nextIdx = e.key === 'ArrowDown' ? 0 : ids.length - 1
        } else {
          nextIdx = e.key === 'ArrowDown' ? Math.min(idx + 1, ids.length - 1) : Math.max(idx - 1, 0)
        }
        const nextId = ids[nextIdx]
        setFocusedId(nextId)
        scrollIntoView(nextId)
        return
      }

      if (e.key === 'Enter') {
        if (focusedId != null) {
          e.preventDefault()
          onOpen(focusedId)
        }
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [ids, focusedId, openId, onOpen, onClose, scrollIntoView])

  return {
    focusedId,
    setFocusedId,
    registerRow,
  }
}
