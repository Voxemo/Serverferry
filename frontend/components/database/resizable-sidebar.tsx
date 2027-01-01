'use client'

import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { clampSidebarWidth, type SidebarConfig } from '@/lib/db-layout'
import { tip } from '@/lib/tip'
import { Button } from '../ui/button'
import { SidebarLeftIcon } from '../ui/icons'

const STEP_PX = 16
const BIG_STEP_PX = 48

export function useSidebarToggleShortcut(onToggle: () => void, enabled = true) {
  useEffect(() => {
    if (!enabled) return
    const onKey = (ev: globalThis.KeyboardEvent) => {
      if (!(ev.ctrlKey || ev.metaKey) || ev.altKey || ev.shiftKey) return
      if (ev.key.toLowerCase() !== 'b') return
      if (document.querySelector('dialog[open]')) return
      ev.preventDefault()
      onToggle()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onToggle, enabled])
}

export function SidebarCollapseButton({
  label = 'Collapse sidebar',
  onClick,
}: {
  label?: string
  onClick: () => void
}) {
  return (
    <Button
      size="sm"
      variant="quiet"
      aria-label={label}
      {...tip(`${label} (Ctrl+B)`)}
      onClick={onClick}
      className="h-7! shrink-0 px-1.5 text-muted hover:text-ink max-md:hidden"
    >
      <SidebarLeftIcon />
    </Button>
  )
}

export function SidebarExpandButton({
  text,
  label = `Show ${text.toLowerCase()} sidebar`,
  onClick,
}: {
  text: string
  label?: string
  onClick: () => void
}) {
  return (
    <Button
      size="sm"
      variant="quiet"
      aria-label={label}
      {...tip(`${label} (Ctrl+B)`)}
      onClick={onClick}
      className="shrink-0 gap-1.5 max-md:hidden"
    >
      <SidebarLeftIcon />
      <span>{text}</span>
    </Button>
  )
}

export function ResizableSidebar({
  label,
  width,
  collapsed,
  config,
  mobileClassName = 'max-md:hidden',
  onWidthChange,
  onCollapseChange,
  onResetWidth,
  children,
}: {
  label: string
  width: number
  collapsed: boolean
  config: SidebarConfig
  mobileClassName?: string
  onWidthChange: (width: number, containerWidth?: number) => void
  onCollapseChange: (collapsed: boolean) => void
  onResetWidth: () => void
  children: ReactNode
}) {
  const asideRef = useRef<HTMLElement>(null)
  const dragRef = useRef<{ startX: number; startWidth: number; pointerId: number } | null>(null)
  const [dragging, setDragging] = useState(false)

  useEffect(() => {
    if (!dragging) return
    const prevCursor = document.body.style.cursor
    const prevSelect = document.body.style.userSelect
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    return () => {
      document.body.style.cursor = prevCursor
      document.body.style.userSelect = prevSelect
    }
  }, [dragging])

  if (collapsed) return null

  function containerWidth(): number | undefined {
    return asideRef.current?.parentElement?.clientWidth
  }

  function handlePointerDown(ev: PointerEvent<HTMLDivElement>) {
    if (ev.button !== 0) return
    ev.preventDefault()
    ev.currentTarget.setPointerCapture(ev.pointerId)
    dragRef.current = {
      startX: ev.clientX,
      startWidth: asideRef.current?.offsetWidth ?? width,
      pointerId: ev.pointerId,
    }
    setDragging(true)
  }

  function handlePointerMove(ev: PointerEvent<HTMLDivElement>) {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== ev.pointerId) return
    const rawNext = drag.startWidth + (ev.clientX - drag.startX)
    if (rawNext < config.collapseThreshold) {
      dragRef.current = null
      setDragging(false)
      onWidthChange(drag.startWidth, containerWidth())
      onCollapseChange(true)
      return
    }
    onWidthChange(rawNext, containerWidth())
  }

  function endDrag(ev: PointerEvent<HTMLDivElement>) {
    const drag = dragRef.current
    if (!drag || drag.pointerId !== ev.pointerId) return
    dragRef.current = null
    setDragging(false)
    try {
      ev.currentTarget.releasePointerCapture(ev.pointerId)
    } catch {}
  }

  function handleKeyDown(ev: KeyboardEvent<HTMLDivElement>) {
    const step = ev.shiftKey ? BIG_STEP_PX : STEP_PX
    const cWidth = containerWidth()
    if (ev.key === 'ArrowLeft') {
      ev.preventDefault()
      onWidthChange(width - step, cWidth)
    } else if (ev.key === 'ArrowRight') {
      ev.preventDefault()
      onWidthChange(width + step, cWidth)
    } else if (ev.key === 'Home') {
      ev.preventDefault()
      onWidthChange(config.minWidth, cWidth)
    } else if (ev.key === 'End') {
      ev.preventDefault()
      onWidthChange(config.maxWidth, cWidth)
    } else if (ev.key === 'Enter') {
      ev.preventDefault()
      onResetWidth()
    }
  }

  const maxAllowed = clampSidebarWidth(config.maxWidth, config.minWidth, config.maxWidth)

  return (
    <aside
      ref={asideRef}
      aria-label={label}
      style={{ '--sb-w': `${width}px` } as CSSProperties}
      className={`relative flex w-[var(--sb-w)] shrink-0 flex-col border-r bg-raised md:max-w-[55%] ${mobileClassName}`}
    >
      {children}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={`Resize ${label.toLowerCase()}`}
        aria-valuemin={config.minWidth}
        aria-valuemax={maxAllowed}
        aria-valuenow={width}
        tabIndex={0}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onDoubleClick={onResetWidth}
        onKeyDown={handleKeyDown}
        {...tip('Drag to resize · Double-click to reset · Drag far left to collapse')}
        className={`group/resize absolute inset-y-0 -right-1 z-10 flex w-2 cursor-col-resize touch-none items-center justify-center outline-none max-md:hidden ${
          dragging ? 'bg-link/30' : 'hover:bg-link/20 focus-visible:bg-link/30'
        }`}
      >
        <span
          aria-hidden
          className={`h-8 w-0.5 rounded-full transition-colors ${
            dragging ? 'bg-link' : 'bg-transparent group-hover/resize:bg-link/70 group-focus-visible/resize:bg-link'
          }`}
        />
      </div>
    </aside>
  )
}
