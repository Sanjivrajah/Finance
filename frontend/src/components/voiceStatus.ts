export type VoicePhase = 'idle' | 'connecting' | 'live' | 'ended'
export type VoiceActivity = 'idle' | 'connecting' | 'listening' | 'thinking' | 'speaking' | 'typing' | 'ended'

export interface VoiceStatus {
  open: boolean
  phase: VoicePhase
  activity: VoiceActivity
}

const ACTIVITY_LABEL: Record<VoiceActivity, string> = {
  idle: 'Ask Susun AI',
  connecting: 'Connecting…',
  listening: 'Listening…',
  thinking: 'Thinking…',
  speaking: 'Speaking…',
  typing: 'Typing mode',
  ended: 'Call ended',
}

export function activityLabel(a: VoiceActivity): string {
  return ACTIVITY_LABEL[a]
}

/** Kira (the Voice CFO mascot) motion states; styles/app-shell.css animates each one. */
export type KiraMotionState = 'idle' | 'listening' | 'thinking' | 'working' | 'speaking' | 'done'

/** Map the Voice CFO's live activity onto Kira's motion. */
export function kiraStateFor(activity: VoiceActivity): KiraMotionState {
  switch (activity) {
    case 'listening':
      return 'listening'
    case 'connecting':
    case 'thinking':
      return 'thinking'
    case 'speaking':
      return 'speaking'
    case 'ended':
      return 'done'
    default:
      return 'idle'
  }
}
