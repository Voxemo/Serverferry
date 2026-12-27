'use client'

import { useEffect, useRef } from 'react'
import { Button, IconButton } from '../ui/button'
import { inputClass } from '../ui/field'
import { DownIcon, UpIcon } from '../ui/icons'

/** Finds text in the lines on screen, and on request in the whole log on the server. */
export function LogSearch({
  value,
  matches,
  match,
  whole,
  onType,
  onStep,
  onWhole,
}: {
  value: string
  matches: number
  match: number
  /** The text the whole log is filtered by now. */
  whole: string
  onType: (value: string) => void
  onStep: (by: number) => void
  onWhole: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'f') return
      if (document.querySelector('dialog[open]')) return
      event.preventDefault()
      input.current?.select()
      input.current?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const search = value.trim()
  return (
    <div
      role="search"
      className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-1 max-md:basis-full max-md:justify-start"
    >
      {search && (
        <span className="mr-1 text-xs whitespace-nowrap text-muted tabular-nums" aria-live="polite">
          {matches
            ? `${(((match % matches) + matches) % matches) + 1} of ${matches.toLocaleString()} lines`
            : 'No match here'}
        </span>
      )}
      <input
        ref={input}
        type="search"
        value={value}
        aria-label="Search the lines shown"
        aria-keyshortcuts="Control+F"
        placeholder="Search these lines"
        onChange={(event) => onType(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter') onStep(event.shiftKey ? -1 : 1)
          if (event.key === 'Escape') onType('')
        }}
        className={`${inputClass} h-7! w-48! max-md:order-first max-md:w-full!`}
      />
      {search && (
        <>
          <IconButton label="Previous match" className="size-7!" disabled={!matches} onClick={() => onStep(-1)}>
            <UpIcon />
          </IconButton>
          <IconButton label="Next match" className="size-7!" disabled={!matches} onClick={() => onStep(1)}>
            <DownIcon />
          </IconButton>
          {search !== whole && (
            <Button
              size="sm"
              onClick={onWhole}
              title="Reads the whole log on the server, not only the lines shown here"
            >
              Search the whole log
            </Button>
          )}
        </>
      )}
    </div>
  )
}
