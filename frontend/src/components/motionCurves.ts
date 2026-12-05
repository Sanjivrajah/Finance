export const EASE_EXPO = [0.16, 1, 0.3, 1] as const
export const SPRING_SNAPPY = { type: 'spring', stiffness: 460, damping: 36, mass: 0.8 } as const
export const SPRING_SMOOTH = { type: 'spring', stiffness: 320, damping: 32, mass: 0.9 } as const

/** Height-collapse presence for list rows & groups: resolved rows fold away and their neighbours
 * reflow into the gap; rows that arrive in a group unfold in place. Use inside <AnimatePresence initial={false}>. */
export const COLLAPSE_PRESENCE = {
  initial: { opacity: 0, height: 0 },
  animate: { opacity: 1, height: 'auto' },
  exit: { opacity: 0, height: 0 },
  transition: {
    height: { duration: 0.34, ease: EASE_EXPO },
    opacity: { duration: 0.2, ease: 'easeOut' },
  },
} as const
