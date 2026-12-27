'use client'

import { useId, useState, type KeyboardEvent, type ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { useAnchored } from '@/hooks/use-anchored'
import { MoreIcon } from './icons'

/**
 * A button that opens a short list of actions. The list is in the browser's top layer, so tables cannot clip it.
 * `children` is only rendered while open.
 */
export function Menu({
  label,
  trigger,
  className,
  children,
}: {
  /** Names the button when it only shows dots, and the list. */
  label: string
  trigger?: ReactNode
  className?: string
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const id = useId()

  const { button, popup: list } = useAnchored(open, (popover) => itemsOf(popover)[0]?.focus())

  function onKeyDown(event: KeyboardEvent) {
    const items = itemsOf(list.current)
    const at = items.indexOf(document.activeElement as HTMLElement)
    const step = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[event.key]
    if (event.key === 'Tab' || event.key === 'Escape') {
      // Escape closes the menu only, not the panel around it.
      event.preventDefault()
      event.stopPropagation()
      list.current?.hidePopover()
      button.current?.focus()
    } else if (step !== undefined && items.length) {
      event.preventDefault()
      items[(step + items.length) % items.length]?.focus()
    }
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        aria-label={trigger ? undefined : label}
        data-tip={trigger ? undefined : label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onPointerDown={(event) => {
          // The browser closes the list on this press. Without this, the click would open it again.
          if (open) event.currentTarget.dataset.closing = 'true'
        }}
        onClick={(event) => {
          const closing = event.currentTarget.dataset.closing
          delete event.currentTarget.dataset.closing
          if (!closing) setOpen(true)
        }}
        className={cx(
          'inline-flex h-7 shrink-0 items-center justify-center gap-1.5 rounded font-medium whitespace-nowrap transition-colors duration-100',
          trigger
            ? 'border border-line-strong bg-surface px-2.5 text-ink hover:border-control hover:bg-hover'
            : 'w-7 text-muted hover:bg-line hover:text-ink aria-expanded:bg-line aria-expanded:text-ink',
          className,
        )}
      >
        {trigger ?? <MoreIcon />}
      </button>
      {open && (
        <div
          ref={list}
          id={id}
          popover="auto"
          role="menu"
          aria-label={label}
          onToggle={(event) => event.newState === 'closed' && setOpen(false)}
          onKeyDown={onKeyDown}
          onClick={(event) => {
            const item = (event.target as HTMLElement).closest('[role="menuitem"]')
            if (item && item.getAttribute('aria-disabled') !== 'true') event.currentTarget.hidePopover()
          }}
          className="fixed inset-auto m-0 max-w-[min(320px,calc(100vw-16px))] min-w-44 rounded border-0 bg-raised p-1 text-ink shadow-float"
        >
          {children}
        </div>
      )}
    </>
  )
}

/** Items can be hidden by container width. */
const itemsOf = (list: HTMLElement | null) =>
  [...(list?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])].filter((item) => item.offsetParent !== null)

const itemClass =
  'flex min-h-8 w-full items-center justify-between gap-6 rounded-sm px-2.5 py-1 text-left hover:bg-hover focus-visible:bg-accent-wash focus-visible:outline-none dark:hover:bg-line'

export function MenuItem({
  children,
  note,
  blocked,
  className,
  onSelect,
}: {
  children: ReactNode
  /** Small text under the label. */
  note?: ReactNode
  /** Why it cannot be used now. */
  blocked?: string | null | false
  className?: string
  onSelect: () => void
}) {
  return (
    <button
      type="button"
      role="menuitem"
      tabIndex={-1}
      aria-disabled={blocked ? true : undefined}
      onClick={() => !blocked && onSelect()}
      className={cx(itemClass, className, blocked && 'cursor-default! text-muted')}
    >
      <span className="min-w-0">
        {children}
        {(blocked || note) && (
          <span className="block text-xs text-muted first-letter:uppercase">{blocked || note}</span>
        )}
      </span>
    </button>
  )
}

/** A download, as a real link. */
export function MenuDownload({ href, children, note }: { href: string; children: ReactNode; note?: ReactNode }) {
  return (
    <a role="menuitem" tabIndex={-1} href={href} download className={itemClass}>
      <span className="min-w-0">
        {children}
        {note && <span className="block text-xs text-muted">{note}</span>}
      </span>
    </a>
  )
}

export const MenuLine = () => <div role="separator" className="-mx-1 my-1 h-px bg-line" />
