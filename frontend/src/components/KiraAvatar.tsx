import { useId, type CSSProperties } from 'react'
import { motion, useReducedMotion } from 'motion/react'
import { RiveSlot } from './RiveSlot.tsx'
import type { KiraMotionState } from './voiceStatus.ts'

export interface KiraAvatarProps {
  state: KiraMotionState
  size?: 'mini' | 'hero' | 'stage'
  /** Normalised output audio level (0..1) that opens Kira's mouth while speaking. */
  outputVolume?: number
  /** Optional normalised gaze vector (-1..1 on x and y) for subtle living eye & face tracking. */
  gaze?: { x: number; y: number }
  /** Calms expression when the microphone is muted. */
  muted?: boolean
  className?: string
}

const STATE_INDEX: Record<KiraMotionState, number> = {
  idle: 0,
  listening: 1,
  thinking: 2,
  working: 3,
  speaking: 4,
  done: 5,
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v))

/**
 * Rive-ready animated Kira mascot (`src/assets/rive/kira.riv` · State Machine `KiraSM`)
 * with an expressive spring-driven SVG rig fallback (2D gaze parallax, tie sway,
 * glasses glint, blinking, audio-reactive lip-sync, and joyful done pop).
 */
export function KiraAvatar({
  state,
  size = 'stage',
  outputVolume = 0,
  gaze,
  muted = false,
  className = '',
}: KiraAvatarProps) {
  const gradId = useId()
  const sheenId = useId()
  const reduced = useReducedMotion()
  const vol = clamp(outputVolume, 0, 1)
  const gx = gaze ? clamp(gaze.x, -1, 1) : 0
  const gy = gaze ? clamp(gaze.y, -1, 1) : 0

  const faceStyle = {
    '--kira-gx': `${(gx * 2.2).toFixed(2)}px`,
    '--kira-gy': `${(gy * 1.6).toFixed(2)}px`,
    '--kira-eye-gx': `${(gx * 1.8).toFixed(2)}px`,
    '--kira-eye-gy': `${(gy * 1.4).toFixed(2)}px`,
  } as CSSProperties

  const mouthRx = state === 'speaking' ? 3.5 + vol * 1.6 : 3.8
  const mouthRy = state === 'speaking' ? 2.1 + vol * 4.8 : 0
  const dim = size === 'mini' ? 32 : size === 'hero' ? 80 : 136
  const effectiveState: KiraMotionState = muted && state === 'listening' ? 'idle' : state
  const isBusy = effectiveState === 'thinking' || effectiveState === 'working'

  const bodyAnimate = reduced
    ? undefined
    : effectiveState === 'done'
      ? { scale: [1, 1.07, 1], rotate: [0, -3, 2, 0] }
      : effectiveState === 'speaking'
        ? {
            scaleX: 1 - vol * 0.025,
            scaleY: 1 + vol * 0.04,
            rotate: gx * 3.5,
          }
        : effectiveState === 'listening'
          ? { scale: 1.03, rotate: gx * 4.5, y: -1 }
          : { scale: 1, rotate: gx * 3.2, y: 0 }

  const svgFallback = (
    <svg className="sa-kira-svg" width={dim} height={dim} viewBox="0 0 100 100" fill="none">
      <defs>
        <linearGradient id={gradId} x1="46" y1="10" x2="54" y2="92" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="var(--color-accent-bright)" />
          <stop offset="56%" stopColor="var(--color-accent)" />
          <stop offset="100%" stopColor="var(--color-accent-dark)" />
        </linearGradient>
        <radialGradient id={sheenId} cx="36%" cy="24%" r="54%">
          <stop offset="0%" stopColor="var(--color-bg)" stopOpacity="0.34" />
          <stop offset="100%" stopColor="var(--color-bg)" stopOpacity="0" />
        </radialGradient>
      </defs>

      <motion.g
        className="sa-kira-body-group"
        style={{ transformOrigin: '50px 84px' }}
        animate={bodyAnimate}
        transition={
          effectiveState === 'done'
            ? { duration: 0.48, ease: [0.22, 1, 0.36, 1] }
            : { type: 'spring', stiffness: 260, damping: 22, mass: 0.7 }
        }
      >
        {/* pear-shaped CFO body */}
        <path
          d="M50 12C31 12 20 26 16 49C13 66 15 80 24 85C32 90 68 90 76 85C85 80 87 66 84 49C80 26 69 12 50 12Z"
          fill={`url(#${gradId})`}
        />
        {/* subtle specular top sheen */}
        <path
          d="M50 12C31 12 20 26 16 49C13 66 15 80 24 85C32 90 68 90 76 85C85 80 87 66 84 49C80 26 69 12 50 12Z"
          fill={`url(#${sheenId})`}
        />

        <motion.g
          className="sa-kira-face"
          animate={reduced ? undefined : { x: gx * 1.4, y: gy * 1.1 }}
          transition={{ type: 'spring', stiffness: 320, damping: 26 }}
        >
          {/* subtle lens tint + diagonal glasses glint */}
          <circle cx="38" cy="46" r="10" fill="var(--color-bg)" fillOpacity="0.09" />
          <circle cx="62" cy="46" r="10" fill="var(--color-bg)" fillOpacity="0.09" />
          <motion.g
            animate={
              reduced || !isBusy
                ? { opacity: 0.45, x: 0 }
                : { opacity: [0.35, 0.9, 0.35], x: [-1.5, 2.2, -1.5] }
            }
            transition={isBusy ? { duration: 1.4, repeat: Infinity, ease: 'easeInOut' } : { duration: 0.25 }}
          >
            <path d="M32 41.5L36.2 38.5" stroke="var(--color-bg)" strokeWidth="1.6" strokeLinecap="round" />
            <path d="M56 41.5L60.2 38.5" stroke="var(--color-bg)" strokeWidth="1.6" strokeLinecap="round" />
          </motion.g>

          {/* glasses frames */}
          <circle cx="38" cy="46" r="10.5" stroke="var(--color-bg)" strokeWidth="2.4" />
          <circle cx="62" cy="46" r="10.5" stroke="var(--color-bg)" strokeWidth="2.4" />
          <path d="M48.5 46H51.5" stroke="var(--color-bg)" strokeWidth="2.4" strokeLinecap="round" />
          <path d="M24 44L27.5 45.5" stroke="var(--color-bg)" strokeWidth="2.2" strokeLinecap="round" />
          <path d="M76 44L72.5 45.5" stroke="var(--color-bg)" strokeWidth="2.2" strokeLinecap="round" />

          {/* eyes: expressive crescent on done, scanning on thinking/working, blinking tracked pupils otherwise */}
          {effectiveState === 'done' ? (
            <g className="sa-kira-eyes sa-kira-eyes--happy">
              <path d="M34.2 46.8C35.8 43.2 40.2 43.2 41.8 46.8" stroke="var(--color-bg)" strokeWidth="2.6" strokeLinecap="round" />
              <path d="M58.2 46.8C59.8 43.2 64.2 43.2 65.8 46.8" stroke="var(--color-bg)" strokeWidth="2.6" strokeLinecap="round" />
            </g>
          ) : (
            <motion.g
              className="sa-kira-eyes"
              animate={
                reduced
                  ? undefined
                  : isBusy
                    ? { x: [-2.2, 2.2, -2.2], y: -1.4 }
                    : { x: gx * 1.4, y: gy * 1.0 }
              }
              transition={
                isBusy
                  ? { duration: 1.5, repeat: Infinity, ease: 'easeInOut' }
                  : { type: 'spring', stiffness: 360, damping: 28 }
              }
            >
              <g className="sa-kira-blink">
                <ellipse cx="38" cy="46" rx="2.75" ry={muted ? 2.4 : 4.8} fill="var(--color-bg)" />
                <ellipse cx="62" cy="46" rx="2.75" ry={muted ? 2.4 : 4.8} fill="var(--color-bg)" />
              </g>
            </motion.g>
          )}

          {/* mouth: lip-synced while speaking, thoughtful on thinking/working, joyful on done */}
          {effectiveState === 'speaking' ? (
            <ellipse
              cx="50"
              cy="59"
              rx={mouthRx}
              ry={mouthRy}
              fill="var(--color-bg)"
              className="sa-kira-mouth-speaking"
            />
          ) : effectiveState === 'done' ? (
            <path d="M44 56.2C46.2 61.4 53.8 61.4 56 56.2" stroke="var(--color-bg)" strokeWidth="2.6" strokeLinecap="round" />
          ) : isBusy ? (
            <path d="M46.5 58.6C48.8 57.6 51.6 57.6 53.6 58.8" stroke="var(--color-bg)" strokeWidth="2.3" strokeLinecap="round" />
          ) : effectiveState === 'listening' ? (
            <path d="M46 57.5C48 60.4 52 60.4 54 57.5" stroke="var(--color-bg)" strokeWidth="2.4" strokeLinecap="round" />
          ) : (
            <path d="M46.5 57.6C48.2 59.8 51.8 59.8 53.5 57.6" stroke="var(--color-bg)" strokeWidth="2.3" strokeLinecap="round" />
          )}
        </motion.g>

        {/* tiny white CFO necktie with subtle counter-sway */}
        <motion.path
          d="M48 72.5H52L51.2 75.5H48.8L48 72.5ZM48.8 76.2H51.2L52.6 83.2L50 86.2L47.4 83.2L48.8 76.2Z"
          fill="var(--color-bg)"
          style={{ transformOrigin: '50px 73px' }}
          animate={reduced ? undefined : { rotate: -gx * 6 }}
          transition={{ type: 'spring', stiffness: 220, damping: 18 }}
        />
      </motion.g>
    </svg>
  )

  return (
    <span
      className={`sa-kira sa-kira--${size} sa-kira--${effectiveState} ${muted ? 'is-muted' : ''} ${className}`.trim()}
      data-kira-state={effectiveState}
      style={faceStyle}
      aria-hidden="true"
    >
      <RiveSlot
        name="kira"
        stateMachine="KiraSM"
        width={dim}
        height={dim}
        inputs={{
          state: STATE_INDEX[effectiveState],
          gazeX: gx,
          gazeY: gy,
          volume: vol,
          muted,
        }}
        fallback={svgFallback}
      />
    </span>
  )
}
