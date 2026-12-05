import { Suspense, lazy, useState, type ReactNode } from 'react'
import { useReducedMotion } from 'motion/react'

export type RiveAssetName =
  | 'kira'
  | 'capture-gate'
  | 'proof-match'
  | 'all-clear'
  | 'let-jer-loader'
  | 'workforce-dock'
  | 'cash-buffer'
  | 'undo-dispatch'
  | 'audit-seal'
  | 'policy-shield'
  | 'handled-ring'
  | 'toast-outcome'
  | 'nav-icons'
  | 'voice-orb'
  | 'cmd-lens'
  | 'memory-pulse'

export type RiveInputs = Record<string, number | boolean | undefined>

const RiveCanvasInner = lazy(() => import('./RiveCanvasInner.tsx'))

const BUNDLED_RIVE = import.meta.glob('../assets/rive/*.riv', {
  query: '?url',
  import: 'default',
  eager: true,
}) as Record<string, string>

function resolveBundledSrc(name: RiveAssetName): string | null {
  const suffix = `/${name}.riv`
  for (const [path, url] of Object.entries(BUNDLED_RIVE)) {
    if (path.endsWith(suffix)) return url
  }
  return null
}

export interface RiveSlotProps {
  /** Matches `src/assets/rive/<name>.riv` when present. */
  name: RiveAssetName
  /** Optional explicit `.riv` URL override. */
  src?: string
  stateMachine?: string
  inputs?: RiveInputs
  /** Map of trigger input names to monotonically increasing counters. */
  triggers?: Record<string, number>
  width?: number
  height?: number
  className?: string
  /** Rendered when no `.riv` file is dropped in yet, while loading, on load error, or under reduced motion. */
  fallback: ReactNode
}

/**
 * Progressive Rive runtime slot:
 * - Lazy-loads `@rive-app/react-canvas` only when `src/assets/rive/<name>.riv` exists.
 * - Falls back cleanly to our brand-matched vector + Motion animation when no `.riv` is present
 *   or when the user prefers reduced motion.
 */
export function RiveSlot({
  name,
  src,
  stateMachine,
  inputs,
  triggers,
  width,
  height,
  className,
  fallback,
}: RiveSlotProps) {
  const reduced = useReducedMotion()
  const [failed, setFailed] = useState(false)
  const resolved = src ?? resolveBundledSrc(name)

  if (!resolved || failed || reduced) {
    return <>{fallback}</>
  }

  return (
    <Suspense fallback={fallback}>
      <RiveCanvasInner
        src={resolved}
        stateMachine={stateMachine}
        inputs={inputs}
        triggers={triggers}
        width={width}
        height={height}
        className={className}
        onError={() => setFailed(true)}
      />
    </Suspense>
  )
}
