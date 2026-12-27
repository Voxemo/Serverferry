'use client'

import { useEffect, useRef } from 'react'

const DELAY = 450

/** Shows the hover texts made with `tip()`, in the colours of the theme. */
export function Tooltips() {
  const tip = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const box = tip.current
    if (!box?.showPopover) return
    let owner: HTMLElement | null = null
    let timer = 0

    function hide() {
      clearTimeout(timer)
      if (box!.matches(':popover-open')) box!.hidePopover()
    }

    function show(x: number, y: number) {
      const text = owner?.isConnected && owner.dataset.tip
      if (!text) return
      box!.textContent = text
      box!.showPopover()
      const { width, height } = box!.getBoundingClientRect()
      const below = y + 18 + height < innerHeight
      box!.style.left = `${Math.max(4, Math.min(x, innerWidth - width - 4))}px`
      box!.style.top = `${below ? y + 18 : Math.max(4, y - height - 8)}px`
    }

    function onOver(event: PointerEvent) {
      if (event.pointerType === 'touch') return
      const next = (event.target as Element).closest<HTMLElement>('[data-tip]')
      // Still on the same one: a click or a scroll hid the text, and it stays away until the mouse comes back.
      if (next === owner) return
      hide()
      owner = next
      if (next) timer = window.setTimeout(() => show(event.clientX, event.clientY), DELAY)
    }

    function onLeave() {
      hide()
      owner = null
    }

    document.addEventListener('pointerover', onOver)
    document.documentElement.addEventListener('pointerleave', onLeave)
    document.addEventListener('pointerdown', hide, true)
    document.addEventListener('keydown', hide, true)
    document.addEventListener('scroll', hide, true)
    return () => {
      hide()
      document.removeEventListener('pointerover', onOver)
      document.documentElement.removeEventListener('pointerleave', onLeave)
      document.removeEventListener('pointerdown', hide, true)
      document.removeEventListener('keydown', hide, true)
      document.removeEventListener('scroll', hide, true)
    }
  }, [])

  return <div ref={tip} popover="manual" aria-hidden className="tooltip" />
}
