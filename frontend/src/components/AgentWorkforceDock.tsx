import { AnimatePresence, motion } from 'motion/react'
import { EASE_EXPO } from './motionCurves.ts'
import { WorkforcePipsVisual } from './RiveExtras.tsx'

export type SpecialistKey = 'collector' | 'auditor' | 'chaser' | 'treasury' | 'voice'

export interface AgentPulse {
  agent: SpecialistKey
  label: string
  detail: string
  at: number
}

const SPECIALISTS_COUNT = 5

interface Props {
  live: boolean
  provider?: string
  pulse: AgentPulse | null
  voiceLive: boolean
  collapsed: boolean
  onOpenActivity: () => void
}

/** Calm ambient 5-agent workforce presence dock in the sidebar. Lights up softly on live SSE events. */
export function AgentWorkforceDock({ live, provider, pulse, voiceLive, collapsed, onOpenActivity }: Props) {
  const activeKey: SpecialistKey | null = voiceLive ? 'voice' : pulse?.agent ?? null

  return (
    <button
      type="button"
      className={`wf-dock ${live ? 'is-live' : ''} ${activeKey ? 'is-active' : ''}`}
      onClick={onOpenActivity}
      title={
        pulse
          ? `${pulse.label}: ${pulse.detail}`
          : live
            ? `5 agents standing by (${provider ?? 'live'} mode) · Open Agent activity`
            : 'Reconnecting to live agent stream…'
      }
    >
      <div className="wf-dock-top">
        <span className={`wf-live-dot ${live ? 'on' : ''}`} aria-hidden="true" />
        {!collapsed && (
          <>
            <span className="wf-dock-title">{live ? `${SPECIALISTS_COUNT} agents live` : 'Offline'}</span>
            {provider && <span className="wf-dock-mode mono-id">{provider}</span>}
          </>
        )}
      </div>

      {!collapsed && (
        <>
          <WorkforcePipsVisual activeKey={activeKey} live={live} />

          <AnimatePresence mode="wait">
            {voiceLive ? (
              <motion.div
                key="voice-live"
                className="wf-status"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.18, ease: EASE_EXPO }}
              >
                <strong>Voice CFO</strong> · Live session active
              </motion.div>
            ) : pulse ? (
              <motion.div
                key={pulse.at}
                className="wf-status"
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.18, ease: EASE_EXPO }}
              >
                <strong>{pulse.label}</strong> · {pulse.detail}
              </motion.div>
            ) : (
              <motion.div
                key="idle"
                className="wf-status is-quiet"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                exit={{ opacity: 0 }}
                transition={{ duration: 0.18 }}
              >
                Watching bank, Telegram &amp; inbox
              </motion.div>
            )}
          </AnimatePresence>
        </>
      )}
    </button>
  )
}
