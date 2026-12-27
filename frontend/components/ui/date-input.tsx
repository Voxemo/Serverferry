'use client'

import { useEffect, useState, type KeyboardEvent } from 'react'
import { cx } from '@/lib/cx'
import { useAnchored } from '@/hooks/use-anchored'
import { IconButton } from './button'
import { inputClass } from './field'
import { ChevronIcon } from './icons'

// Dates are "2026-01-15", as in the address. They are counted in UTC only so that no day is skipped or doubled.
const toDate = (day: string) => new Date(`${day}T00:00:00Z`)
const toDay = (date: Date) => date.toISOString().slice(0, 10)
const today = () => {
  const now = new Date()
  return toDay(new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())))
}
const addDays = (day: string, count: number) => toDay(new Date(toDate(day).getTime() + count * 86_400_000))
/** The same day of another month, or its last day. */
function addMonths(day: string, count: number) {
  const date = toDate(day)
  const [year, month] = [date.getUTCFullYear(), date.getUTCMonth() + count]
  const last = new Date(Date.UTC(year, month + 1, 0)).getUTCDate()
  return toDay(new Date(Date.UTC(year, month, Math.min(date.getUTCDate(), last))))
}
const write = (day: string, options: Intl.DateTimeFormatOptions) =>
  toDate(day).toLocaleDateString('en-GB', { ...options, timeZone: 'UTC' })

const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

/** A day from a small calendar. The browser's own date field opens a calendar that ignores the theme. */
export function DateInput({
  label,
  value,
  min,
  max,
  className,
  onChange,
}: {
  label: string
  value?: string
  min?: string
  max?: string
  className?: string
  onChange: (value: string) => void
}) {
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState(value || today())
  const { button, popup } = useAnchored(open)

  // The day that the arrow keys are on.
  useEffect(() => {
    if (open) popup.current?.querySelector<HTMLElement>(`[data-day="${at}"]`)?.focus()
  }, [open, at, popup])

  const allowed = (day: string) => (!min || day >= min) && (!max || day <= max)
  const first = `${at.slice(0, 8)}01`
  const blanks = (toDate(first).getUTCDay() + 6) % 7
  const days = Array.from({ length: +addDays(addMonths(first, 1), -1).slice(8) }, (_, index) => addDays(first, index))

  function close() {
    popup.current?.hidePopover()
    button.current?.focus()
  }
  function choose(day: string) {
    if (!allowed(day)) return
    onChange(day)
    close()
  }
  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      return close()
    }
    if (!(event.target as HTMLElement).dataset.day) return
    const next = {
      ArrowLeft: addDays(at, -1),
      ArrowRight: addDays(at, 1),
      ArrowUp: addDays(at, -7),
      ArrowDown: addDays(at, 7),
      PageUp: addMonths(at, -1),
      PageDown: addMonths(at, 1),
    }[event.key]
    if (!next) return
    event.preventDefault()
    setAt(next)
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        onPointerDown={(event) => {
          // The browser closes the calendar on this press. Without this, the click would open it again.
          if (open) event.currentTarget.dataset.closing = 'true'
        }}
        onClick={(event) => {
          const closing = event.currentTarget.dataset.closing
          delete event.currentTarget.dataset.closing
          if (closing) return
          setAt(value || (max && max < today() ? max : today()))
          setOpen(true)
        }}
        className={cx(inputClass, 'inline-flex items-center justify-between gap-2 text-left', className)}
      >
        <span className={cx('truncate', !value && 'text-muted')}>
          <span className="sr-only">{label}: </span>
          {value ? write(value, { day: 'numeric', month: 'short', year: 'numeric' }) : 'Choose a day'}
        </span>
        <ChevronIcon className="shrink-0 text-muted" />
      </button>
      {open && (
        <div
          ref={popup}
          popover="auto"
          role="dialog"
          aria-label={`${label}, choose a day`}
          onToggle={(event) => event.newState === 'closed' && setOpen(false)}
          onKeyDown={onKeyDown}
          className="fixed inset-auto m-0 w-[252px] rounded border-0 bg-raised p-2 text-ink shadow-float"
        >
          <div className="mb-1 flex items-center">
            <IconButton label="Month before" onClick={() => setAt(addMonths(at, -1))}>
              <ChevronIcon className="rotate-90" />
            </IconButton>
            <p aria-live="polite" className="flex-1 text-center font-medium">
              {write(at, { month: 'long', year: 'numeric' })}
            </p>
            <IconButton label="Month after" onClick={() => setAt(addMonths(at, 1))}>
              <ChevronIcon className="-rotate-90" />
            </IconButton>
          </div>
          <div className="grid grid-cols-7 text-center">
            {WEEKDAYS.map((name) => (
              <span key={name} aria-hidden className="pb-1 text-xs text-muted">
                {name.slice(0, 2)}
              </span>
            ))}
            {days.map((day, index) => (
              <button
                key={day}
                type="button"
                data-day={day}
                tabIndex={day === at ? 0 : -1}
                aria-label={write(day, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}
                aria-pressed={day === value}
                aria-current={day === today() ? 'date' : undefined}
                aria-disabled={!allowed(day) || undefined}
                onClick={() => choose(day)}
                style={index ? undefined : { gridColumnStart: blanks + 1 }}
                className={cx(
                  'h-8 rounded tabular-nums focus-visible:outline-2!',
                  day === value
                    ? 'bg-accent font-semibold text-on-accent'
                    : allowed(day)
                      ? 'hover:bg-hover dark:hover:bg-line'
                      : 'cursor-default! text-muted opacity-50',
                  day === today() && day !== value && 'font-semibold underline underline-offset-4',
                )}
              >
                {+day.slice(8)}
              </button>
            ))}
          </div>
          {value && (
            <button
              type="button"
              onClick={() => {
                onChange('')
                close()
              }}
              className="mt-1 h-8 w-full rounded font-medium text-ink-2 hover:bg-hover"
            >
              Clear the day
            </button>
          )}
        </div>
      )}
    </>
  )
}
