import { useLayoutEffect, useRef } from 'react'

/**
 * Shows a popover next to its button and keeps it there. It is in the browser's top layer, so tables cannot clip it, and
 * it goes when the button scrolls away.
 */
export function useAnchored(open: boolean, onShown?: (popup: HTMLElement) => void) {
  const button = useRef<HTMLButtonElement>(null)
  const popup = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const popover = popup.current
    const anchor = button.current
    if (!open || !popover || !anchor) return
    popover.showPopover()
    const start = anchor.getBoundingClientRect()
    const place = () => {
      const from = anchor.getBoundingClientRect()
      const { offsetWidth: width, offsetHeight: height } = popover
      const below = from.bottom + 4 + height <= innerHeight - 8
      popover.style.top = `${below ? from.bottom + 4 : Math.max(8, from.top - 4 - height)}px`
      popover.style.left = `${Math.min(Math.max(8, from.right - width), innerWidth - width - 8)}px`
    }
    place()
    // Items can arrive after opening, for example once the containers are known.
    const observer = new ResizeObserver(place)
    observer.observe(popover)
    onShown?.(popover)
    const scrolled = () => Math.abs(anchor.getBoundingClientRect().top - start.top) > 4 && popover.hidePopover()
    document.addEventListener('scroll', scrolled, true)
    return () => {
      observer.disconnect()
      document.removeEventListener('scroll', scrolled, true)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only opening shows it
  }, [open])
  return { button, popup }
}
