import type { PointerEvent } from 'react'

/** Someone who aims at the edge and misses by this many pixels did not mean to close it. */
const MARGIN = 12

/**
 * Whether a press was outside of a modal dialog, so that it may close. The browser reports a press on the dialog's own
 * edge or scroll bar with the same target as one on the backdrop, so only the place of the press tells them apart.
 */
export function pressedOutside(event: PointerEvent<HTMLDialogElement>): boolean {
  if (event.target !== event.currentTarget || event.button !== 0) return false
  const { left, right, top, bottom } = event.currentTarget.getBoundingClientRect()
  const { clientX: x, clientY: y } = event
  return x < left - MARGIN || x > right + MARGIN || y < top - MARGIN || y > bottom + MARGIN
}
