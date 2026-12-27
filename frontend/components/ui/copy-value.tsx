'use client'

import { useState } from 'react'
import { copyText } from '@/lib/clipboard'
import { cx } from '@/lib/cx'
import { tip } from '@/lib/tip'

/** A path, a name or an id that copies in full when clicked. */
export function CopyValue({
  name,
  value,
  shown = value,
  className,
}: {
  /** What it is, for the tooltip: "Copy the folder". */
  name: string
  value: string
  shown?: string
  className?: string
}) {
  const [copied, setCopied] = useState(false)
  return (
    <button
      type="button"
      {...tip(`Copy the ${name}: ${value}`)}
      onClick={async () => {
        if (!(await copyText(value))) return
        setCopied(true)
        setTimeout(() => setCopied(false), 1400)
      }}
      className={cx(
        '-mx-1 grid h-6 max-w-[calc(100%+8px)] min-w-0 items-center rounded px-1 text-left font-mono text-ink-2 hover:bg-line hover:text-ink',
        className,
      )}
    >
      {/* Both texts share one cell, so nothing moves when it says "Copied". */}
      <span className={cx('col-start-1 row-start-1 truncate', copied && 'invisible')}>{shown}</span>
      <span aria-live="polite" className="col-start-1 row-start-1 font-sans">
        {copied ? 'Copied' : ''}
      </span>
    </button>
  )
}

/** Docker's own short form. The full id is copied. */
export const ContainerId = ({ id, className }: { id: string; className?: string }) => (
  <CopyValue name="container id" value={id} shown={id.slice(0, 12)} className={cx('text-xs', className)} />
)
