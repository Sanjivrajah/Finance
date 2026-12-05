import { useEffect } from 'react'
import { Alignment, Fit, Layout, useRive } from '@rive-app/react-canvas'
import type { RiveInputs } from './RiveSlot.tsx'

export interface RiveCanvasInnerProps {
  src: string
  stateMachine?: string
  inputs?: RiveInputs
  triggers?: Record<string, number>
  className?: string
  width?: number
  height?: number
  onError: () => void
}

export default function RiveCanvasInner({
  src,
  stateMachine,
  inputs,
  triggers,
  className,
  width,
  height,
  onError,
}: RiveCanvasInnerProps) {
  const { rive, RiveComponent } = useRive({
    src,
    stateMachines: stateMachine,
    autoplay: true,
    layout: new Layout({ fit: Fit.Contain, alignment: Alignment.Center }),
    onLoadError: onError,
  })

  useEffect(() => {
    if (!rive || !stateMachine || !inputs) return
    const smInputs = rive.stateMachineInputs(stateMachine)
    if (!smInputs) return
    for (const [key, val] of Object.entries(inputs)) {
      if (val === undefined) continue
      const match = smInputs.find((i) => i.name === key)
      if (match) match.value = val
    }
  }, [rive, stateMachine, inputs])

  useEffect(() => {
    if (!rive || !stateMachine || !triggers) return
    const smInputs = rive.stateMachineInputs(stateMachine)
    if (!smInputs) return
    for (const [key, count] of Object.entries(triggers)) {
      if (!count) continue
      const match = smInputs.find((i) => i.name === key)
      if (match && typeof match.fire === 'function') match.fire()
    }
  }, [rive, stateMachine, triggers])

  return (
    <span
      className={`sa-rive-slot ${className ?? ''}`.trim()}
      style={width || height ? { width, height, display: 'inline-block' } : undefined}
      aria-hidden="true"
    >
      <RiveComponent style={{ width: '100%', height: '100%' }} />
    </span>
  )
}
