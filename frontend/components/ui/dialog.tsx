'use client'

import { useCallback, useId, useRef, type ReactNode } from 'react'
import { pressedOutside } from '@/lib/backdrop'
import { cx } from '@/lib/cx'
import { IconButton } from './button'
import { CloseIcon } from './icons'

/** Native modal dialog: the browser traps focus and gives it back when it closes. */
export function Dialog({
  mark,
  title,
  onClose,
  children,
  footer,
  wide,
}: {
  /** Shown before the title, for the environment. */
  mark?: ReactNode
  title: ReactNode
  onClose: () => void
  children: ReactNode
  footer?: ReactNode
  wide?: boolean
}) {
  const titleId = useId()
  // Once something is typed, a press outside must not throw it away. Escape, Cancel and the x still close.
  const typed = useRef(false)
  // Opened from its first child, which React attaches before the rest. A field with autoFocus can only
  // take the focus once the dialog is visible.
  const opener = useCallback((node: HTMLElement | null) => {
    const dialog = node?.closest('dialog')
    if (!dialog) return
    if (!dialog.open) dialog.showModal()
    return () => dialog.close()
  }, [])

  return (
    <dialog
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onInput={(event) => {
        if ((event.target as Element).matches('textarea, input:not([type=checkbox], [type=radio])')) typed.current = true
      }}
      onPointerDown={(event) => pressedOutside(event) && !typed.current && onClose()}
      className={cx(
        'enter-up m-auto max-h-[min(720px,calc(100dvh-32px))] w-[calc(100vw-32px)] overflow-hidden rounded bg-raised shadow-float open:flex',
        wide ? 'max-w-[640px]' : 'max-w-[480px]',
      )}
    >
      <span ref={opener} hidden />
      {/* min-w-0: a long line of .env scrolls in its own box. Without it the whole dialog would. */}
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <div className="flex items-start gap-2 px-5 pt-4 pb-3">
          {mark}
          <h2 id={titleId} className="min-w-0 flex-1 font-display text-lg font-semibold text-balance">
            {title}
          </h2>
          <IconButton label="Close" onClick={onClose} className="-mt-1 -mr-2">
            <CloseIcon />
          </IconButton>
        </div>
        {/* pt-1: room for the focus ring of a first field, which the scrolling box would cut off. */}
        <div className="-mt-1 min-h-0 flex-1 overflow-y-auto px-5 pt-1 pb-5">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 border-t px-5 py-3">{footer}</div>}
      </div>
    </dialog>
  )
}
